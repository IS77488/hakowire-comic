"""Standalone tests & static compliance audit for hakowire-comic."""

from __future__ import annotations

import importlib.util
import re
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_plugin_register_and_profile_isolation(tmp_path, monkeypatch):
    plugin = _load("hc_init_t", ROOT / "__init__.py")
    cm = _load("hc_comic_t", ROOT / "hakowire_comic.py")

    class FakeCtx:
        def __init__(self):
            self.tools = []
            self.commands = []

        def register_tool(self, **kw):
            self.tools.append(kw["name"])

        def register_command(self, name, handler, **kw):
            self.commands.append(name)

    ctx = FakeCtx()
    plugin.register(ctx)
    assert ctx.tools == ["hakowire_comic"]
    assert ctx.commands == ["comic"]

    monkeypatch.delenv("HAKOWIRE_COMIC_WORKSPACES_DIR", raising=False)
    monkeypatch.delenv("HERMES_PROFILE", raising=False)
    p_def, m_def = cm.resolve_comic_root(tmp_path)
    assert m_def == "default" and p_def == tmp_path / "hakowire-comic-workspaces"

    monkeypatch.setenv("HERMES_PROFILE", "scribe")
    p_scr, m_scr = cm.resolve_comic_root(tmp_path)
    assert m_scr == "profile" and p_scr == tmp_path / "hakowire-comic-workspaces" / "profiles" / "scribe"
    assert p_def != p_scr


def test_series_group_move_rename_delete_and_async_mock(tmp_path):
    cm = _load("hc_comic_ops_t", ROOT / "hakowire_comic.py")
    adapter = cm.VisualProviderAdapter()

    d1 = cm.create_comic(tmp_path, comic_id="ep1", title="EP1", series="S1", backend="mock", model_id="mock-png-v1")
    d2 = cm.create_comic(tmp_path, comic_id="ep2", title="EP2", series="")
    assert d1["series"] == "S1" and d2["series"] == ""

    cm.set_comic_series(tmp_path, "ep2", "S1")
    res = cm.rename_series(tmp_path, "S1", "S2")
    assert res["updated_count"] == 2
    assert {x["id"]: x["series"] for x in cm.list_comics(tmp_path)} == {"ep1": "S2", "ep2": "S2"}

    cdir = cm.comic_dir_for(tmp_path, "ep1")
    started = cm.start_panel_job_async(cdir, "panel-001", adapter=adapter, backend="mock", prompt="cafe")
    assert started["started"] is True
    deadline = time.time() + 10.0
    while time.time() < deadline:
        cur = cm.load_draft(cdir, recover_orphans=False)
        if cur["panels"][0]["status"] != "running":
            assert cur["panels"][0]["status"] == "succeeded"
            break
        time.sleep(0.1)

    cm.delete_comic(tmp_path, "ep2")
    assert [x["id"] for x in cm.list_comics(tmp_path)] == ["ep1"]


def test_visual_adapter_safe_defaults():
    va = _load("hc_va_t", ROOT / "visual_adapter.py")
    assert va._COMFYUI_DEFAULT_DIR == ""
    assert va._LOCAL_GW_RELEASE_DEFAULT == ""
    assert va._release_local_gpu("") == {"called": False, "skipped": "unconfigured"}
    assert va._release_local_gpu("https://example.com/release") == {"called": False, "skipped": "non_loopback"}


def test_static_market_compliance_audit():
    forbidden = re.compile(
        r"D:\\ComfyUI|run_comfyui_8gb_hidden\.vbs|_dotenv|127\.0\.0\.1:8090|"
        r"browser-cdp|dashboard-server|C:\\Users\\[A-Za-z0-9._-]+\\",
        re.IGNORECASE,
    )
    hits = []
    for path in ROOT.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in {".py", ".js", ".mjs", ".yaml", ".yml", ".json", ".md"}:
            continue
        if any(part in {".git", "__pycache__", ".pytest_cache"} for part in path.parts):
            continue
        if path.name == "test_comic_plugin.py":
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for m in forbidden.finditer(text):
            hits.append(f"{path.relative_to(ROOT)}:{m.group(0)}")
    assert not hits, f"Forbidden static hits: {hits}"


def test_novel_linkage_readonly_import(tmp_path, monkeypatch):
    cm = _load("hc_novel_link_t", ROOT / "hakowire_comic.py")
    monkeypatch.delenv("HAKOWIRE_WORKSPACES_DIR", raising=False)
    monkeypatch.delenv("HERMES_PROFILE", raising=False)

    # Create mock sibling novel workspace
    novel_book = tmp_path / "hakowire-workspaces" / "novel" / "长夜灯"
    prose_dir = novel_book / "正文"
    prose_dir.mkdir(parents=True)
    chap_file = prose_dir / "第003章.md"
    orig_text = "# 第003章 账本\n\n凌晨一点。\n\n沈砚推开木门。\n\n橘猫跳上桌面。\n\n两人相视一笑。\n"
    chap_file.write_text(orig_text, encoding="utf-8")

    discovered = cm.list_novel_books(tmp_path)
    assert discovered["available"] is True
    assert discovered["books"] == [{"name": "长夜灯", "chapters": [3]}]

    # Comic project always lives under comic_root/comics/<id> (never inside novel workspace)
    comic_root = tmp_path / "hakowire-comic-workspaces"
    created = cm.create_comic(comic_root, comic_id="ep-ch3", title="第3章四格", mode="novel-linked", linked_book="长夜灯")
    cdir = cm.comic_dir_for(comic_root, "ep-ch3", mode="novel-linked", book="长夜灯")
    assert cdir == comic_root / "comics" / "ep-ch3"
    assert not (novel_book / "漫画").exists()

    imported = cm.import_from_chapter(cdir, novel_book, 3)
    assert imported["linked_chapter"] == 3
    assert "凌晨一点" in imported["panels"][0]["prompt"]
    assert "橘猫跳上桌面" in imported["panels"][2]["prompt"]
    # Novel file untouched and no files written inside novel workspace
    assert chap_file.read_text(encoding="utf-8") == orig_text
    assert not (novel_book / "漫画").exists()
