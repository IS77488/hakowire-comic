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


def test_c4_concurrency_atomic_writes_and_no_resurrection(tmp_path):
    import base64
    import threading

    cm = _load("hc_comic_c4_t", ROOT / "hakowire_comic.py")
    va = _load("hc_va_c4_t", ROOT / "visual_adapter.py")
    png_b64 = base64.b64encode(va._make_panel_png(16, 16, (10, 20, 30), (40, 50, 60))).decode("ascii")

    cm.create_comic(tmp_path, comic_id="race", title="Race", backend="mock")
    cdir = cm.comic_dir_for(tmp_path, "race")

    # (a) Concurrent atomic writes never collide on .tmp filenames
    errors = []

    def _writer(idx: int):
        try:
            for k in range(15):
                cm._atomic_write_text(cdir / f"concurrent-{idx}.txt", f"{idx}-{k}")
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=_writer, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5.0)
    assert not errors
    assert not list(cdir.glob("*.tmp"))

    # (b) Concurrent save_draft vs _apply_panel_result serialized cleanly by _dir_lock
    key, job_id, draft, target = cm._prepare_panel_job(cdir, "panel-001")
    d = cm.load_draft(cdir, recover_orphans=False)
    d["title"] = "Updated Title"
    saved = cm.save_draft(cdir, d, expected_revision=d["revision"])
    res_draft = cm._apply_panel_result(cdir, "panel-001", job_id, status="succeeded", asset_id="assets/a.png")
    assert res_draft["title"] == "Updated Title"
    assert res_draft["revision"] == saved["revision"] + 1
    assert res_draft["panels"][0]["status"] == "succeeded"

    # (c) _dir_lock is NOT held across adapter.generate() and deleted comics are NOT resurrected
    entered = threading.Event()
    proceed = threading.Event()
    lock_held_during_generate = []

    class SlowDeleteAdapter:
        def generate(self, req):
            # Verify _dir_lock(cdir) can be acquired from another thread while generate runs
            entered.set()
            proceed.wait(timeout=5.0)
            return {"ok": True, "image_b64": png_b64}

    cm.create_comic(tmp_path, comic_id="delrace", title="DelRace", backend="mock")
    del_dir = cm.comic_dir_for(tmp_path, "delrace")
    cm.start_panel_job_async(del_dir, "panel-001", adapter=SlowDeleteAdapter())
    assert entered.wait(timeout=5.0)

    # Delete while adapter.generate() is still running (must NOT deadlock on _dir_lock!)
    deleted_done = threading.Event()

    def _do_delete():
        cm.delete_comic(tmp_path, "delrace")
        deleted_done.set()

    dt = threading.Thread(target=_do_delete)
    dt.start()
    assert deleted_done.wait(timeout=3.0), "_dir_lock must not be held across adapter.generate()"
    assert not del_dir.exists()

    # Now let SlowDeleteAdapter finish; it must NOT recreate del_dir/assets or draft.json
    proceed.set()
    time.sleep(0.25)
    assert not del_dir.exists()
    assert not (del_dir / cm.DRAFT_FILE).exists()
    assert not (del_dir / cm.ASSETS_DIR).exists()


def test_c4_batch_timeout_and_generation_fencing(tmp_path):
    import base64
    import threading

    cm = _load("hc_comic_c4_batch_t", ROOT / "hakowire_comic.py")
    va = _load("hc_va_c4_batch_t", ROOT / "visual_adapter.py")
    assert cm._COMFYUI_DEFAULT_TIMEOUT >= 420
    png_b64 = base64.b64encode(va._make_panel_png(16, 16, (20, 30, 40), (50, 60, 70))).decode("ascii")

    cm.create_comic(tmp_path, comic_id="batchfence", title="Fence", backend="mock")
    cdir = cm.comic_dir_for(tmp_path, "batchfence")

    panel1_entered = threading.Event()
    panel1_release = threading.Event()
    calls = []

    class ControlledAdapter:
        def generate(self, req):
            calls.append(req["prompt"])
            if len(calls) == 1:
                panel1_entered.set()
                panel1_release.wait(timeout=5.0)
            return {"ok": True, "image_b64": png_b64}

    cm.start_batch_serial(cdir, adapter=ControlledAdapter())
    assert panel1_entered.wait(timeout=5.0)
    # Pause and immediately restart a new generation while old worker is fenced
    cm.pause_batch(cdir)
    cm.start_batch_serial(cdir, adapter=ControlledAdapter())
    panel1_release.set()

    deadline = time.time() + 10.0
    while time.time() < deadline:
        cur = cm.load_draft(cdir, recover_orphans=False)
        if all(p["status"] == "succeeded" for p in cur["panels"]):
            break
        time.sleep(0.1)
    cur = cm.load_draft(cdir, recover_orphans=False)
    assert all(p["status"] == "succeeded" for p in cur["panels"])
    # Each of the 4 panels generated once by the active generation (plus at most 1 in-flight panel-001 from gen 1)
    assert len(calls) <= 5


def test_c6_multivolume_upload_validation_and_id_rejection(tmp_path, monkeypatch):
    import base64
    from fastapi import FastAPI
    from starlette.testclient import TestClient

    cm = _load("hc_comic_c6_t", ROOT / "hakowire_comic.py")
    va = _load("hc_va_c6_t", ROOT / "visual_adapter.py")
    api_mod = _load("hc_api_c6_t", ROOT / "dashboard" / "plugin_api.py")

    comic_root = tmp_path / "comics_ws"
    novel_root = tmp_path / "novel_ws"
    monkeypatch.setenv("HAKOWIRE_COMIC_WORKSPACES_DIR", str(comic_root))
    monkeypatch.setenv("HAKOWIRE_WORKSPACES_DIR", str(tmp_path / "hw_ws"))

    # Multi-volume novel structure + .versions / hidden dir skipping + punctuation in book title
    book_name = "长夜：序章"
    book_dir = tmp_path / "hw_ws" / "novel" / book_name
    vol1 = book_dir / "正文" / "第一卷"
    vol2 = book_dir / "正文" / "第二卷"
    versions = book_dir / "正文" / ".versions"
    hidden = book_dir / "正文" / ".drafts"
    for d in (vol1, vol2, versions, hidden):
        d.mkdir(parents=True)
    (vol1 / "第001章.md").write_text("# 第一章\n\n雨夜灯塔。\n\n船长推门。\n", encoding="utf-8")
    (vol2 / "第005章.md").write_text("# 第五章\n\n晨雾散去。\n\n港口苏醒。\n", encoding="utf-8")
    (versions / "第099章.md").write_text("# 版本\n\n不应出现。\n", encoding="utf-8")
    (hidden / "第088章.md").write_text("# 隐藏\n\n不应出现。\n", encoding="utf-8")

    discovered = cm.list_novel_books()
    assert discovered["available"] is True
    assert discovered["books"] == [{"name": book_name, "chapters": [1, 5]}]

    app = FastAPI()
    app.include_router(api_mod.router, prefix="/api/plugins/hakowire-comic")
    client = TestClient(app)

    # Dot-only / empty ID rejection
    for bad_id in ["...", ".", "..", "   "]:
        r = client.post("/api/plugins/hakowire-comic/comic/create", json={"id": bad_id})
        assert r.status_code == 400
        r_del = client.post("/api/plugins/hakowire-comic/comic/delete", json={"comic_id": bad_id})
        assert r_del.status_code == 400

    # Asset upload requires existing draft.json (404) & valid base64 (400)
    png_bytes = va._make_panel_png(12, 12, (1, 2, 3), (4, 5, 6))
    valid_b64 = base64.b64encode(png_bytes).decode("ascii")
    r_missing = client.post(
        "/api/plugins/hakowire-comic/comic/asset/upload",
        json={"comic_id": "nonexistent", "data_b64": valid_b64},
    )
    assert r_missing.status_code == 404
    assert not (comic_root / "comics" / "nonexistent").exists()

    r_create = client.post(
        "/api/plugins/hakowire-comic/comic/create",
        json={"id": "ep-mv", "title": "MultiVol", "mode": "novel-linked", "linked_book": book_name},
    )
    assert r_create.status_code == 200

    r_bad_b64 = client.post(
        "/api/plugins/hakowire-comic/comic/asset/upload",
        json={"comic_id": "ep-mv", "data_b64": "not-valid-b64!@#"},
    )
    assert r_bad_b64.status_code == 400

    r_ok_up = client.post(
        "/api/plugins/hakowire-comic/comic/asset/upload",
        json={"comic_id": "ep-mv", "data_b64": f"data:image/png;base64,{valid_b64}", "name_hint": "hero"},
    )
    assert r_ok_up.status_code == 200
    assert r_ok_up.json()["asset_id"].startswith("assets/hero-")

    # Import multi-volume chapter using exact punctuated book name (not mangled by _safe_id)
    r_imp = client.post(
        "/api/plugins/hakowire-comic/comic/import-from-chapter",
        json={"comic_id": "ep-mv", "book": book_name, "chapter": 5},
    )
    assert r_imp.status_code == 200
    imp_draft = r_imp.json()["draft"]
    assert imp_draft["linked_book"] == book_name
    assert "晨雾散去" in imp_draft["panels"][0]["prompt"]

    # Path traversal in book name rejected
    r_trav = client.post(
        "/api/plugins/hakowire-comic/comic/import-from-chapter",
        json={"comic_id": "ep-mv", "book": "../escape", "chapter": 1},
    )
    assert r_trav.status_code == 400


def test_c7_visual_adapter_timeouts_http_seeds_quoting_proxy_and_posix(tmp_path, monkeypatch):
    import io
    import json
    import urllib.error
    import urllib.request

    va = _load("hc_va_c7_t", ROOT / "visual_adapter.py")

    # 1. TimeoutError and URLError(reason=TimeoutError) both -> error_type="timeout" across all 4 backends
    for exc_factory in [
        lambda: TimeoutError("timed out"),
        lambda: urllib.error.URLError(TimeoutError("socket timed out")),
    ]:
        monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **kw: (_ for _ in ()).throw(exc_factory()))

        class FakeOpener:
            def open(self, *a, **kw):
                raise exc_factory()

        monkeypatch.setattr(urllib.request, "build_opener", lambda *a, **kw: FakeOpener())

        r_oai = va._gen_openai_compat({"prompt": "hi"}, {"HAKOWIRE_VISUAL_OPENAI_API_KEY": "sk-test-1234"})
        assert r_oai["error_type"] == "timeout"

        r_gem = va._gen_gemini({"prompt": "hi"}, {"HAKOWIRE_VISUAL_GEMINI_API_KEY": "gm-test-1234"})
        assert r_gem["error_type"] == "timeout"

        r_sd = va._gen_sdwebui("http://127.0.0.1:7860", {"prompt": "hi"}, {})
        assert r_sd["error_type"] == "timeout"

        r_comfy = va._gen_comfyui(
            "http://127.0.0.1:8188",
            {"prompt": "hi", "workflow": {"1": {}}},
            {},
            {"HAKOWIRE_VISUAL_LOCAL_AUTOSTART": "0"},
        )
        assert r_comfy["error_type"] == "timeout"

    # 2. ComfyUI catches HTTPError BEFORE URLError -> error_type="http_error"
    class HttpErrOpener:
        def open(self, req, timeout=15):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if url.endswith("/system_stats"):
                class _OkResp:
                    status = 200
                    def __enter__(self): return self
                    def __exit__(self, *a): pass
                return _OkResp()
            raise urllib.error.HTTPError(url, 400, "Bad Request", {}, io.BytesIO(b'{"error":"bad node"}'))

    monkeypatch.setattr(urllib.request, "build_opener", lambda *a, **kw: HttpErrOpener())
    r_http = va._gen_comfyui(
        "http://127.0.0.1:8188",
        {"prompt": "hi", "workflow": {"1": {}}},
        {},
        {"HAKOWIRE_VISUAL_LOCAL_AUTOSTART": "0"},
    )
    assert r_http["error_type"] == "http_error"
    assert "400" in r_http["error"]

    # 3. Negative seeds normalized to random positive int for ComfyUI
    class DummyOpener:
        pass

    wf_neg, err_neg, _ = va._build_comfyui_workflow(DummyOpener(), "http://127.0.0.1:8188", {"prompt": "cat", "seed": -1})
    assert err_neg is None
    assert isinstance(wf_neg["7"]["inputs"]["noise_seed"], int)
    assert wf_neg["7"]["inputs"]["noise_seed"] >= 1

    wf_zero, err_zero, _ = va._build_comfyui_workflow(DummyOpener(), "http://127.0.0.1:8188", {"prompt": "cat", "seed": 0})
    assert err_zero is None
    assert wf_zero["7"]["inputs"]["noise_seed"] == 0

    # 4. Gemini URL-quotes model parameter & OpenAI-compat bypasses proxy for loopback URLs
    seen_urls = []
    proxy_bypassed = []

    class CaptureResp:
        def __init__(self, payload):
            self._data = json.dumps(payload).encode("utf-8")
        def read(self): return self._data
        def __enter__(self): return self
        def __exit__(self, *a): pass

    def fake_urlopen(req, timeout=120):
        seen_urls.append(req.full_url)
        return CaptureResp({"candidates": [{"content": {"parts": [{"inlineData": {"mimeType": "image/png", "data": "AA=="}}]}}]})

    class CaptureLoopbackOpener:
        def open(self, req, timeout=120):
            proxy_bypassed.append(req.full_url)
            return CaptureResp({"data": [{"b64_json": "AA=="}]})

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(urllib.request, "build_opener", lambda *a, **kw: CaptureLoopbackOpener())

    r_gem_q = va._gen_gemini(
        {"prompt": "hi", "model": "models/gemini-2.5?bad=1"},
        {"HAKOWIRE_VISUAL_GEMINI_API_KEY": "gm-key-9999"},
    )
    assert r_gem_q["ok"] is True
    assert "models%2Fgemini-2.5%3Fbad%3D1:generateContent" in seen_urls[0]

    r_oai_loop = va._gen_openai_compat(
        {"prompt": "hi"},
        {"HAKOWIRE_VISUAL_OPENAI_API_KEY": "sk-key-9999", "HAKOWIRE_VISUAL_OPENAI_BASE_URL": "http://127.0.0.1:8000/v1"},
    )
    assert r_oai_loop["ok"] is True
    assert proxy_bypassed == ["http://127.0.0.1:8000/v1/images/generations"]

    # 5. POSIX .venv/bin/python detection in _ensure_comfyui_running
    comfy_posix = tmp_path / "comfy_posix"
    bin_dir = comfy_posix / ".venv" / "bin"
    bin_dir.mkdir(parents=True)
    py_posix = bin_dir / "python"
    py_posix.write_text("#!/bin/sh\n", encoding="utf-8")
    (comfy_posix / "main.py").write_text("print('hi')\n", encoding="utf-8")

    assert va._default_comfyui_python(comfy_posix, is_windows=False) == py_posix
    assert va._default_comfyui_python(comfy_posix, is_windows=True) == comfy_posix / ".venv" / "Scripts" / "python.exe"

    spawned_cmds = []

    class FakeProc:
        pid = 1234
        def poll(self): return 1

    monkeypatch.setattr(va, "_default_comfyui_python", lambda d: va._default_comfyui_python.__wrapped__(d) if hasattr(va._default_comfyui_python, "__wrapped__") else d / ".venv" / "bin" / "python")
    monkeypatch.setattr(va.subprocess, "Popen", lambda cmd, **kw: (spawned_cmds.append(cmd), FakeProc())[1])
    res_posix = va._ensure_comfyui_running(
        type("O", (), {"open": lambda *a, **kw: (_ for _ in ()).throw(OSError("down"))})(),
        "http://127.0.0.1:8188",
        {"HAKOWIRE_VISUAL_LOCAL_AUTOSTART": "1", "HAKOWIRE_VISUAL_COMFYUI_DIR": str(comfy_posix)},
    )
    assert spawned_cmds and spawned_cmds[0][0] == str(py_posix)
    assert res_posix["started"] is True and res_posix["ok"] is False


@pytest.mark.parametrize("profile_name", ["另一个", "测试-Profile", "Café-1"])
def test_unicode_hermes_profile_parity(tmp_path, monkeypatch, profile_name):
    cm = _load("hc_unicode_profile_t", ROOT / "hakowire_comic.py")
    monkeypatch.delenv("HAKOWIRE_COMIC_WORKSPACES_DIR", raising=False)
    monkeypatch.delenv("HAKOWIRE_WORKSPACES_DIR", raising=False)
    monkeypatch.setenv("HERMES_PROFILE", profile_name)

    comic_root, mode = cm.resolve_comic_root(tmp_path)
    novel_root = cm.resolve_novel_root(tmp_path)
    assert mode == "profile"
    assert comic_root == tmp_path / "hakowire-comic-workspaces" / "profiles" / profile_name
    assert novel_root == tmp_path / "hakowire-workspaces" / "profiles" / profile_name / "novel"


def test_resolve_novel_root_coexistence_and_legacy_fallback(tmp_path, monkeypatch):
    cm = _load("hc_novel_coexist_t", ROOT / "hakowire_comic.py")
    monkeypatch.delenv("HAKOWIRE_WORKSPACES_DIR", raising=False)
    monkeypatch.delenv("HERMES_PROFILE", raising=False)

    # 1. Only legacy ink-workspaces exists -> falls back to ink-workspaces/novel
    legacy_novel = tmp_path / "ink-workspaces" / "novel"
    legacy_novel.mkdir(parents=True)
    assert cm.resolve_novel_root(tmp_path) == legacy_novel

    # 2. hakowire-workspaces exists (e.g. only profiles/scribe created, novel not yet created)
    #    alongside legacy ink-workspaces/novel -> default profile MUST resolve to hakowire-workspaces/novel
    (tmp_path / "hakowire-workspaces" / "profiles" / "scribe").mkdir(parents=True)
    assert cm.resolve_novel_root(tmp_path) == tmp_path / "hakowire-workspaces" / "novel"


def test_rename_series_returns_updated_revisions(tmp_path):
    cm = _load("hc_rename_rev_t", ROOT / "hakowire_comic.py")
    d1 = cm.create_comic(tmp_path, comic_id="r1", title="R1", series="OldGrp")
    d2 = cm.create_comic(tmp_path, comic_id="r2", title="R2", series="OtherGrp")
    assert d1["revision"] == 1 and d2["revision"] == 1

    res = cm.rename_series(tmp_path, "OldGrp", "NewGrp")
    assert res["updated_count"] == 1
    assert res["updated_comics"] == [
        {"id": "r1", "mode": "standalone", "linked_book": "", "series": "NewGrp", "revision": 2}
    ]
    # Saving with revision=2 succeeds; stale revision=1 fails
    cdir1 = cm.comic_dir_for(tmp_path, "r1")
    loaded = cm.load_draft(cdir1, recover_orphans=False)
    assert loaded["revision"] == 2
    with pytest.raises(cm.RevisionConflictError):
        cm.save_draft(cdir1, loaded, expected_revision=1)
    saved = cm.save_draft(cdir1, loaded, expected_revision=2)
    assert saved["revision"] == 3


