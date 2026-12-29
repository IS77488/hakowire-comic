"""Hakowire comic studio backend: JSON-authoritative draft + lightweight job state machine.

Design invariants (Plan 2 v2.0):
- JSON authoritative (``draft.json``), Markdown projection (``分镜.md``).
- Atomic writes with ``revision`` optimistic concurrency control.
- Relative coordinates (0.0–1.0) and workspace-relative asset paths only.
- Persistent lightweight job state machine:
  ``pending -> running -> succeeded | failed | interrupted | unknown``.
- Crash recovery marks orphaned ``running`` panels as ``interrupted`` without
  auto-retrying paid image generation requests.
- Redraw generates a new ``job_id`` and new asset path without deleting the old
  asset; stale late completions cannot overwrite a newer ``job_id``.
- ``hakowire-visual`` is discovered strictly as a stateless sibling adapter and
  never writes to Hakowire's workspace.
"""

from __future__ import annotations

import base64
import importlib.util
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
DRAFT_FILE = "draft.json"
STORYBOARD_MD = "分镜.md"
ASSETS_DIR = "assets"
VALID_LAYOUTS = ("grid-2x2", "strip-1xn")
VALID_MODES = ("standalone", "novel-linked")
VALID_STYLES = ("chibi-2x2", "manga-strip")
VALID_BUBBLE_MODES = ("canvas", "embedded")
VALID_BUBBLE_KINDS = ("speech", "narration", "shout", "cloud", "sfx")
VALID_DIRECTIONS = ("horizontal", "vertical")
VALID_STATUSES = ("pending", "running", "succeeded", "failed", "interrupted", "unknown")
MAX_IMAGE_BYTES = 20 * 1024 * 1024
SUPPORTED_IMAGE_MIMES = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
}

_COMFYUI_DEFAULT_TIMEOUT = 420
_ACTIVE_JOBS: dict[str, str] = {}  # f"{comic_dir}|{panel_id}" -> job_id
_ACTIVE_LOCK = threading.Lock()
_BATCH_LOCK = threading.Lock()
_BATCH_THREADS: dict[str, threading.Event] = {}  # str(comic_dir) -> pause event
_BATCH_GENERATION: dict[str, int] = {}  # str(comic_dir) -> monotonic generation
_DIR_LOCKS: dict[str, threading.RLock] = {}
_DIR_LOCKS_GUARD = threading.Lock()


def _dir_lock(cdir: Path) -> threading.RLock:
    key = str(Path(cdir).resolve())
    with _DIR_LOCKS_GUARD:
        lock = _DIR_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _DIR_LOCKS[key] = lock
        return lock


def _require_valid_comic_id(comic_id: Any) -> str:
    raw = str(comic_id or "").strip()
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "-", raw).strip(" .")
    cleaned = re.sub(r"-{2,}", "-", cleaned)
    if not cleaned or cleaned in (".", ".."):
        raise ValueError(f"非法的漫画项目 ID：{comic_id!r}")
    return cleaned[:64]


class RevisionConflictError(ValueError):
    """Raised when expected_revision does not match current draft.json revision."""

    def __init__(self, expected: Any, current: int):
        super().__init__(f"版本冲突：期望 revision={expected}，当前磁盘 revision={current}")
        self.expected = expected
        self.current = current


def _clamp01(value: Any, default: float = 0.0) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    return max(0.0, min(1.0, round(num, 4)))


def _safe_id(name: str, fallback: str = "comic") -> str:
    raw = str(name or "").strip()
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "-", raw).strip(" .")
    cleaned = re.sub(r"-{2,}", "-", cleaned)
    if not cleaned or cleaned in (".", ".."):
        return fallback
    return cleaned[:64]


def _validate_rel_asset(value: Any) -> str | None:
    if value is None or value == "":
        return None
    s = str(value).replace("\\", "/").strip()
    if s.startswith("/") or re.match(r"^[A-Za-z]:", s) or ".." in s.split("/"):
        raise ValueError(f"非法资产路径（仅允许工作区内相对路径）: {value}")
    if not s.startswith(f"{ASSETS_DIR}/"):
        raise ValueError(f"资产路径必须位于 {ASSETS_DIR}/ 下: {value}")
    return s


def _sniff_image_ext(raw: bytes) -> str | None:
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if raw.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return ".webp"
    return None


def _default_bubbles(layout: str) -> list[dict[str, Any]]:
    return []


def _default_panel(idx: int, layout: str) -> dict[str, Any]:
    return {
        "id": f"panel-{idx:03d}",
        "prompt": "",
        "characters": [],
        "provider_id": "hakowire-visual",
        "backend": "mock",
        "model_id": "mock-png-v1",
        "seed": 100 + idx,
        "references": [],
        "asset_id": None,
        "job_id": None,
        "status": "pending",
        "error": None,
        "bubbles": _default_bubbles(layout),
    }


def normalize_bubble(item: dict[str, Any], idx: int = 1) -> dict[str, Any]:
    kind = str(item.get("kind") or "speech")
    if kind not in VALID_BUBBLE_KINDS:
        kind = "speech"
    direction = str(item.get("direction") or ("vertical" if kind == "speech" else "horizontal"))
    if direction not in VALID_DIRECTIONS:
        direction = "horizontal"
    return {
        "id": _safe_id(str(item.get("id") or f"b-{idx}"), f"b-{idx}"),
        "kind": kind,
        "text": str(item.get("text") or ""),
        "direction": direction,
        "x": _clamp01(item.get("x"), 0.08),
        "y": _clamp01(item.get("y"), 0.06),
        "w": max(0.06, _clamp01(item.get("w"), 0.42)),
        "h": max(0.06, _clamp01(item.get("h"), 0.24)),
        "tail_x": _clamp01(item.get("tail_x"), 0.32),
        "tail_y": _clamp01(item.get("tail_y"), 0.36),
        "font_size": max(10, min(96, int(item.get("font_size") or 24))),
        "bold": bool(item.get("bold", True)),
        "stroke": bool(item.get("stroke", kind == "sfx")),
    }


def normalize_draft(draft: dict[str, Any]) -> dict[str, Any]:
    layout = str(draft.get("layout") or "grid-2x2")
    if layout not in VALID_LAYOUTS:
        raise ValueError(f"unsupported layout: {layout}")
    mode = str(draft.get("mode") or "standalone")
    if mode not in VALID_MODES:
        mode = "standalone"
    style = str(draft.get("style_preset") or ("chibi-2x2" if layout == "grid-2x2" else "manga-strip"))
    if style not in VALID_STYLES:
        style = "chibi-2x2"
    bubble_mode = str(draft.get("bubble_mode") or "canvas")
    if bubble_mode not in VALID_BUBBLE_MODES:
        bubble_mode = "canvas"

    raw_panels = list(draft.get("panels") or [])
    panels: list[dict[str, Any]] = []
    for idx, p in enumerate(raw_panels, 1):
        if not isinstance(p, dict):
            continue
        status = str(p.get("status") or "pending")
        if status not in VALID_STATUSES:
            status = "pending"
        refs = []
        for r in p.get("references") or []:
            vr = _validate_rel_asset(r)
            if vr:
                refs.append(vr)
        bubbles = [normalize_bubble(b, bi) for bi, b in enumerate(p.get("bubbles") or [], 1) if isinstance(b, dict)]
        panels.append({
            "id": _safe_id(str(p.get("id") or f"panel-{idx:03d}"), f"panel-{idx:03d}"),
            "prompt": str(p.get("prompt") or ""),
            "characters": [str(c).strip() for c in (p.get("characters") or []) if str(c).strip()],
            "provider_id": str(p.get("provider_id") or "hakowire-visual"),
            "backend": str(p.get("backend") or "mock"),
            "model_id": str(p.get("model_id") or "mock-png-v1"),
            "seed": int(p["seed"]) if p.get("seed") is not None and str(p.get("seed")).strip() != "" else None,
            "references": refs,
            "asset_id": _validate_rel_asset(p.get("asset_id")),
            "job_id": str(p["job_id"]) if p.get("job_id") else None,
            "status": status,
            "error": str(p["error"])[:300] if p.get("error") else None,
            "bubbles": bubbles,
        })

    if layout == "grid-2x2":
        while len(panels) < 4:
            panels.append(_default_panel(len(panels) + 1, layout))
        panels = panels[:4]
    else:
        if not panels:
            panels = [_default_panel(i, layout) for i in range(1, 5)]
        panels = panels[:12]

    chars = []
    for ci, ch in enumerate(draft.get("characters") or [], 1):
        if not isinstance(ch, dict):
            continue
        name = str(ch.get("name") or "").strip()
        if not name:
            continue
        chars.append({
            "id": _safe_id(str(ch.get("id") or f"char-{ci}"), f"char-{ci}"),
            "name": name,
            "appearance": str(ch.get("appearance") or ""),
            "reference_asset": _validate_rel_asset(ch.get("reference_asset")),
        })

    return {
        "schema_version": SCHEMA_VERSION,
        "id": _safe_id(str(draft.get("id") or "comic-001"), "comic-001"),
        "revision": max(0, int(draft.get("revision") or 0)),
        "layout": layout,
        "title": str(draft.get("title") or ""),
        "series": str(draft.get("series") or (draft.get("linked_book") if mode == "novel-linked" else "") or "").strip()[:60],
        "default_backend": str(draft.get("default_backend") or "").strip(),
        "default_model_id": str(draft.get("default_model_id") or "").strip(),
        "mode": mode,
        "linked_book": str(draft.get("linked_book") or "") if mode == "novel-linked" else "",
        "linked_chapter": int(draft["linked_chapter"]) if draft.get("linked_chapter") else None,
        "style_preset": style,
        "bubble_mode": bubble_mode,
        "paused": bool(draft.get("paused", False)),
        "characters": chars,
        "panels": panels,
    }


def render_storyboard_md(draft: dict[str, Any]) -> str:
    """Human-readable Markdown projection derived strictly from draft.json."""
    lines = [
        f"# {draft.get('title') or draft['id']}",
        "",
        f"> 布局：`{draft['layout']}` · 风格：`{draft['style_preset']}` · 气泡：`{draft['bubble_mode']}` · 版本：`r{draft['revision']}`",
    ]
    if draft.get("mode") == "novel-linked" and draft.get("linked_book"):
        ch = f" 第{draft['linked_chapter']}章" if draft.get("linked_chapter") else ""
        lines.append(f"> 联动小说：《{draft['linked_book']}》{ch}")
    lines.append("")
    if draft.get("characters"):
        lines.append("## 角色外貌锚点")
        for c in draft["characters"]:
            ref = f"（参考图：`{c['reference_asset']}`）" if c.get("reference_asset") else ""
            lines.append(f"- **{c['name']}**：{c.get('appearance') or '（待补充）'}{ref}")
        lines.append("")
    lines.append("## 分镜")
    for idx, p in enumerate(draft["panels"], 1):
        lines.append(f"### 第 {idx} 格 · `{p['id']}` [{p['status']}]")
        if p.get("prompt"):
            lines.append(f"- 画面：{p['prompt']}")
        if p.get("characters"):
            lines.append(f"- 出场：{'、'.join(p['characters'])}")
        if p.get("asset_id"):
            lines.append(f"- 底图：`{p['asset_id']}`")
        for b in p.get("bubbles") or []:
            lines.append(f"- 气泡({b['kind']}/{b['direction']})：{b['text']}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fp:
            fp.write(data)
            fp.flush()
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _atomic_write_text(path: Path, text: str) -> None:
    _atomic_write_bytes(path, text.encode("utf-8"))


def comic_dir_for(root: Path, comic_id: str, *, mode: str = "standalone", book: str = "") -> Path:
    """All comic projects live strictly under ``root/comics/<id>`` (never writes inside novel workspace)."""
    return root / "comics" / _require_valid_comic_id(comic_id)


def list_comics(root: Path, *, book: str = "") -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    parent = root / "comics"
    if not parent.is_dir():
        return items
    book_filter = str(book or "").strip()
    for folder in sorted(parent.iterdir()):
        dp = folder / DRAFT_FILE
        if not dp.is_file():
            continue
        try:
            data = json.loads(dp.read_text(encoding="utf-8"))
            mode = data.get("mode") if data.get("mode") in VALID_MODES else "standalone"
            linked_book = str(data.get("linked_book") or "").strip() if mode == "novel-linked" else ""
            if book_filter and linked_book != book_filter:
                continue
            panels = data.get("panels") or []
            done = sum(1 for p in panels if p.get("status") == "succeeded")
            items.append({
                "id": data.get("id") or folder.name,
                "title": data.get("title") or folder.name,
                "series": str(data.get("series") or (linked_book if mode == "novel-linked" else "")).strip()[:60],
                "mode": mode,
                "linked_book": linked_book,
                "layout": data.get("layout") or "grid-2x2",
                "style_preset": data.get("style_preset") or "chibi-2x2",
                "revision": int(data.get("revision") or 0),
                "panel_count": len(panels),
                "succeeded_count": done,
            })
        except (OSError, ValueError):
            continue
    return items


def resolve_novel_root(docs_dir: Path | None = None) -> Path:
    """Read-only path to the active profile's sibling Hakowire novel workspace."""
    override = (os.environ.get("HAKOWIRE_WORKSPACES_DIR") or "").strip()
    if override:
        return Path(override).expanduser() / "novel"
    docs = docs_dir if docs_dir is not None else (Path.home() / "Documents")
    profile = _active_profile()
    if profile:
        return docs / "hakowire-workspaces" / "profiles" / profile / "novel"
    new_root = docs / "hakowire-workspaces"
    legacy_root = docs / "ink-workspaces"
    if not new_root.exists() and legacy_root.exists():
        return legacy_root / "novel"
    return new_root / "novel"


def _iter_chapter_files(prose_dir: Path):
    if not prose_dir.is_dir():
        return
    for fp in sorted(prose_dir.rglob("*.md")):
        try:
            rel_parts = fp.relative_to(prose_dir).parts
        except ValueError:
            continue
        if any(part.startswith(".") or part == ".versions" for part in rel_parts):
            continue
        if fp.is_file():
            yield fp


def list_novel_books(docs_dir: Path | None = None) -> dict[str, Any]:
    """Read-only discovery of books and chapter numbers in the sibling novel workspace."""
    novel_root = resolve_novel_root(docs_dir)
    if not novel_root.is_dir():
        return {"available": False, "books": []}
    books: list[dict[str, Any]] = []
    for folder in sorted(novel_root.iterdir()):
        if not folder.is_dir() or folder.name.startswith("."):
            continue
        chapters: set[int] = set()
        prose_dir = folder / "正文"
        for fp in _iter_chapter_files(prose_dir):
            m = re.search(r"第0*(\d+)章", fp.stem)
            if m:
                chapters.add(int(m.group(1)))
        books.append({"name": folder.name, "chapters": sorted(chapters)})
    return {"available": True, "books": books}


def create_comic(
    root: Path,
    *,
    comic_id: str,
    title: str = "",
    series: str = "",
    layout: str = "grid-2x2",
    mode: str = "standalone",
    linked_book: str = "",
    linked_chapter: int | None = None,
    style_preset: str = "",
    bubble_mode: str = "canvas",
    panel_count: int = 4,
    backend: str = "",
    model_id: str = "",
) -> dict[str, Any]:
    clean_id = _require_valid_comic_id(comic_id)
    cdir = comic_dir_for(root, clean_id, mode=mode, book=linked_book)
    with _dir_lock(cdir):
        if (cdir / DRAFT_FILE).is_file():
            raise FileExistsError(f"漫画项目已存在：{clean_id}")
        n_panels = 4 if layout == "grid-2x2" else max(1, min(12, int(panel_count or 4)))
        clean_backend = str(backend or "").strip()
        clean_model = str(model_id or "").strip()
        panels = []
        for i in range(1, n_panels + 1):
            panel = _default_panel(i, layout)
            if clean_backend:
                panel["backend"] = clean_backend
            if clean_model:
                panel["model_id"] = clean_model
            panels.append(panel)
        draft = normalize_draft({
            "schema_version": SCHEMA_VERSION,
            "id": clean_id,
            "revision": 0,
            "layout": layout,
            "title": title or clean_id,
            "series": str(series or (linked_book if mode == "novel-linked" else "")).strip()[:60],
            "default_backend": clean_backend,
            "default_model_id": clean_model,
            "mode": mode,
            "linked_book": linked_book if mode == "novel-linked" else "",
            "linked_chapter": linked_chapter,
            "style_preset": style_preset or ("chibi-2x2" if layout == "grid-2x2" else "manga-strip"),
            "bubble_mode": bubble_mode,
            "paused": False,
            "characters": [],
            "panels": panels,
        })
        (cdir / ASSETS_DIR).mkdir(parents=True, exist_ok=True)
        return save_draft(cdir, draft, expected_revision=0)


def load_draft(cdir: Path, *, recover_orphans: bool = True) -> dict[str, Any]:
    with _dir_lock(cdir):
        dp = cdir / DRAFT_FILE
        if not dp.is_file():
            raise FileNotFoundError(f"找不到漫画草稿：{dp}")
        data = normalize_draft(json.loads(dp.read_text(encoding="utf-8")))
        if recover_orphans:
            changed = False
            with _ACTIVE_LOCK:
                for p in data["panels"]:
                    if p["status"] == "running":
                        key = f"{cdir.resolve()}|{p['id']}"
                        if _ACTIVE_JOBS.get(key) != p.get("job_id"):
                            p["status"] = "interrupted"
                            p["error"] = "进程重启或任务中断，请手动决定是否重绘（不会自动重发付费请求）"
                            changed = True
            if changed:
                data = save_draft(cdir, data, expected_revision=data["revision"])
        return data


def save_draft(cdir: Path, draft: dict[str, Any], expected_revision: int | None) -> dict[str, Any]:
    with _dir_lock(cdir):
        dp = cdir / DRAFT_FILE
        current_rev = 0
        if dp.is_file():
            cur = json.loads(dp.read_text(encoding="utf-8"))
            current_rev = int(cur.get("revision") or 0)
            if expected_revision is not None and int(expected_revision) != current_rev:
                raise RevisionConflictError(expected_revision, current_rev)
        normalized = normalize_draft(draft)
        normalized["revision"] = current_rev + 1
        _atomic_write_text(dp, json.dumps(normalized, ensure_ascii=False, indent=2) + "\n")
        _atomic_write_text(cdir / STORYBOARD_MD, render_storyboard_md(normalized))
        return normalized


def save_asset_bytes(cdir: Path, raw: bytes, *, name_hint: str = "asset") -> str:
    if not raw or len(raw) > MAX_IMAGE_BYTES:
        raise ValueError(f"图片大小无效（上限 {MAX_IMAGE_BYTES // (1024*1024)} MiB）")
    ext = _sniff_image_ext(raw)
    if not ext:
        raise ValueError("仅支持有效的 PNG / JPEG / WEBP 图片")
    fname = f"{_safe_id(name_hint, 'asset')}-{uuid.uuid4().hex[:8]}{ext}"
    rel = f"{ASSETS_DIR}/{fname}"
    with _dir_lock(cdir):
        _atomic_write_bytes(cdir / rel, raw)
    return rel


def read_asset_bytes(cdir: Path, asset_rel: str) -> tuple[bytes, str]:
    rel = _validate_rel_asset(asset_rel)
    if not rel:
        raise ValueError("空资产路径")
    target = (cdir / rel).resolve()
    if not target.is_relative_to(cdir.resolve()) or not target.is_file():
        raise FileNotFoundError(f"找不到资产：{rel}")
    raw = target.read_bytes()
    ext = target.suffix.lower()
    mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}.get(ext, "application/octet-stream")
    return raw, mime


def _active_profile() -> str:
    raw = (os.environ.get("HERMES_PROFILE") or "").strip()
    if not raw or raw.lower() == "default":
        return ""
    safe = re.sub(r"[^\w.-]+", "_", raw).strip("._-")
    return safe if safe and safe.lower() != "default" else ""


def resolve_comic_root(docs_dir: Path | None = None) -> tuple[Path, str]:
    """Resolve the profile-isolated workspace root for Hakowire Comic.

    Returns ``(path, mode)``:
    - ``"override"``: explicit ``HAKOWIRE_COMIC_WORKSPACES_DIR`` env var
    - ``"profile"``: non-default ``HERMES_PROFILE`` isolated under ``profiles/<profile>``
    - ``"default"``: default profile under ``~/Documents/hakowire-comic-workspaces``
    """
    override = (os.environ.get("HAKOWIRE_COMIC_WORKSPACES_DIR") or "").strip()
    if override:
        return Path(override).expanduser(), "override"
    docs = docs_dir if docs_dir is not None else (Path.home() / "Documents")
    profile = _active_profile()
    if profile:
        return docs / "hakowire-comic-workspaces" / "profiles" / profile, "profile"
    return docs / "hakowire-comic-workspaces", "default"


class VisualProviderAdapter:
    """Built-in stateless adapter loading this plugin's own ``visual_adapter.py``."""

    def __init__(self, hermes_home: Path | None = None, *, plugin_dir: Path | None = None):
        self.hermes_home = hermes_home
        self.plugin_dir = plugin_dir

    def _load_module(self):
        entry = Path(__file__).resolve().parent / "visual_adapter.py"
        if not entry.is_file():
            return None, {
                "ok": False,
                "error_type": "adapter_missing",
                "error": "缺少内置 visual_adapter.py",
            }
        spec = importlib.util.spec_from_file_location("hakowire_comic_visual_adapter", entry)
        if spec is None or spec.loader is None:
            return None, {"ok": False, "error_type": "adapter_load_failed", "error": "无法加载 visual_adapter.py"}
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod, None

    def list_providers(self) -> dict[str, Any]:
        mod, err = self._load_module()
        if err:
            return {"ok": False, **err, "providers": []}
        data = mod.list_providers_and_models()
        return {"ok": True, **data}

    def generate(self, request: dict[str, Any]) -> dict[str, Any]:
        mod, err = self._load_module()
        if err:
            return err
        return mod.generate_panel(request)


def _compose_panel_prompt(draft: dict[str, Any], panel: dict[str, Any]) -> str:
    parts: list[str] = []
    if draft.get("style_preset") == "chibi-2x2":
        parts.append("cute chibi anime illustration, single full-frame scene, crisp dark outline, clean vibrant coloring")
    else:
        parts.append("soft pastel Japanese anime illustration, single full-frame scene, expressive characters, warm light")
    if (draft.get("bubble_mode") or "canvas") == "canvas":
        parts.append("medium shot, character framed in lower two-thirds, uncluttered upper background")
    char_map = {c["name"]: c for c in draft.get("characters") or []}
    for cname in panel.get("characters") or []:
        c = char_map.get(cname)
        if c and c.get("appearance"):
            parts.append(f"{cname}: {c['appearance']}")
        else:
            parts.append(cname)
    if panel.get("prompt"):
        parts.append(panel["prompt"])
    return ", ".join(p for p in parts if p)


def _refs_as_data_urls(cdir: Path, draft: dict[str, Any], panel: dict[str, Any]) -> list[str]:
    rels: list[str] = list(panel.get("references") or [])
    char_map = {c["name"]: c for c in draft.get("characters") or []}
    for cname in panel.get("characters") or []:
        c = char_map.get(cname)
        if c and c.get("reference_asset") and c["reference_asset"] not in rels:
            rels.append(c["reference_asset"])
    urls: list[str] = []
    for rel in rels[:4]:
        try:
            raw, mime = read_asset_bytes(cdir, rel)
            urls.append(f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}")
        except Exception:
            continue
    return urls


def _apply_panel_result(
    cdir: Path,
    panel_id: str,
    job_id: str,
    *,
    status: str,
    asset_id: str | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    """Commit a completed job result ONLY if panel.job_id still matches (stale-result guard)."""
    with _dir_lock(cdir):
        if not (cdir / DRAFT_FILE).is_file():
            return {}
        cur = load_draft(cdir, recover_orphans=False)
        for p in cur["panels"]:
            if p["id"] != panel_id:
                continue
            if p.get("job_id") != job_id:
                # Stale late completion from an earlier redraw — drop silently without overwriting.
                return cur
            p["status"] = status
            if asset_id is not None:
                p["asset_id"] = asset_id
            p["error"] = error
            return save_draft(cdir, cur, expected_revision=cur["revision"])
        return cur


def _prepare_panel_job(
    cdir: Path,
    panel_id: str,
    *,
    backend: str | None = None,
    model_id: str | None = None,
    seed: int | None = None,
    prompt: str | None = None,
) -> tuple[str, str, dict[str, Any], dict[str, Any]]:
    with _dir_lock(cdir):
        draft = load_draft(cdir, recover_orphans=False)
        target = next((p for p in draft["panels"] if p["id"] == panel_id), None)
        if target is None:
            raise ValueError(f"找不到分镜格：{panel_id}")
        job_id = f"job-{uuid.uuid4().hex[:10]}"
        target["job_id"] = job_id
        target["status"] = "running"
        target["error"] = None
        if backend is not None:
            target["backend"] = backend
        if model_id is not None:
            target["model_id"] = model_id
        if seed is not None:
            target["seed"] = int(seed)
        if prompt is not None:
            target["prompt"] = str(prompt)
        draft = save_draft(cdir, draft, expected_revision=draft["revision"])
        target = next(p for p in draft["panels"] if p["id"] == panel_id)

        key = f"{cdir.resolve()}|{panel_id}"
        with _ACTIVE_LOCK:
            _ACTIVE_JOBS[key] = job_id
        return key, job_id, draft, target


def _execute_panel_job(
    cdir: Path,
    panel_id: str,
    key: str,
    job_id: str,
    draft: dict[str, Any],
    target: dict[str, Any],
    *,
    adapter: VisualProviderAdapter,
) -> dict[str, Any]:
    try:
        aspect = "square" if draft["layout"] == "grid-2x2" else "landscape"
        with _dir_lock(cdir):
            if not (cdir / DRAFT_FILE).is_file():
                return {}
            refs = _refs_as_data_urls(cdir, draft, target)
        req = {
            "job_id": job_id,
            "prompt": _compose_panel_prompt(draft, target),
            "provider": target.get("backend") or "mock",
            "model": target.get("model_id") or "mock-png-v1",
            "aspect_ratio": aspect,
            "seed": target.get("seed"),
            "bubble_mode": draft.get("bubble_mode") or "canvas",
            "references": refs,
        }
        # NEVER hold _dir_lock(cdir) across adapter.generate(...)
        res = adapter.generate(req)
        with _dir_lock(cdir):
            if not (cdir / DRAFT_FILE).is_file():
                return {}
            if not res or not res.get("ok"):
                err_type = str((res or {}).get("error_type") or "error")
                err_msg = str((res or {}).get("error") or "生成失败")
                # Timeouts stay `unknown` so caller verifies before retrying a paid call.
                next_status = "unknown" if err_type == "timeout" else "failed"
                return _apply_panel_result(cdir, panel_id, job_id, status=next_status, error=err_msg)
            raw = base64.b64decode(str(res.get("image_b64") or ""))
            if not _sniff_image_ext(raw):
                return _apply_panel_result(cdir, panel_id, job_id, status="failed", error="视觉插件返回了无效图片字节")
            cur = load_draft(cdir, recover_orphans=False)
            cur_p = next((p for p in cur["panels"] if p["id"] == panel_id), None)
            if cur_p is None or cur_p.get("job_id") != job_id:
                return cur
            asset_rel = save_asset_bytes(cdir, raw, name_hint=f"{panel_id}-{job_id}")
            return _apply_panel_result(cdir, panel_id, job_id, status="succeeded", asset_id=asset_rel, error=None)
    except Exception as exc:
        with _dir_lock(cdir):
            if not (cdir / DRAFT_FILE).is_file():
                return {}
            err_status = "unknown" if isinstance(exc, TimeoutError) else "failed"
            return _apply_panel_result(cdir, panel_id, job_id, status=err_status, error=f"{type(exc).__name__}: {exc}")
    finally:
        with _ACTIVE_LOCK:
            if _ACTIVE_JOBS.get(key) == job_id:
                _ACTIVE_JOBS.pop(key, None)


def run_panel_job_sync(
    cdir: Path,
    panel_id: str,
    *,
    adapter: VisualProviderAdapter,
    backend: str | None = None,
    model_id: str | None = None,
    seed: int | None = None,
    prompt: str | None = None,
) -> dict[str, Any]:
    """Execute one panel generation job synchronously with full persistent state transitions."""
    key, job_id, draft, target = _prepare_panel_job(
        cdir,
        panel_id,
        backend=backend,
        model_id=model_id,
        seed=seed,
        prompt=prompt,
    )
    return _execute_panel_job(cdir, panel_id, key, job_id, draft, target, adapter=adapter)


def start_panel_job_async(
    cdir: Path,
    panel_id: str,
    *,
    adapter: VisualProviderAdapter,
    backend: str | None = None,
    model_id: str | None = None,
    seed: int | None = None,
    prompt: str | None = None,
) -> dict[str, Any]:
    """Persist ``running`` state and launch single-panel generation in a background thread."""
    key, job_id, draft, target = _prepare_panel_job(
        cdir,
        panel_id,
        backend=backend,
        model_id=model_id,
        seed=seed,
        prompt=prompt,
    )
    threading.Thread(
        target=_execute_panel_job,
        args=(cdir, panel_id, key, job_id, draft, target),
        kwargs={"adapter": adapter},
        daemon=True,
    ).start()
    return {"ok": True, "started": True, "job_id": job_id, "draft": draft, "panel": target}


def set_comic_series(
    root: Path,
    comic_id: str,
    series: str,
    *,
    mode: str = "standalone",
    book: str = "",
) -> dict[str, Any]:
    """Update a single comic project's series/folder label atomically."""
    cdir = comic_dir_for(root, comic_id, mode=mode, book=book)
    with _dir_lock(cdir):
        draft = load_draft(cdir, recover_orphans=False)
        draft["series"] = str(series or "").strip()[:60]
        saved = save_draft(cdir, draft, expected_revision=draft["revision"])
        return {"ok": True, "draft": saved}


def rename_series(root: Path, old_series: str, new_series: str) -> dict[str, Any]:
    """Batch-rename a series/folder label across all matching comic projects."""
    old_clean = str(old_series or "").strip()
    if not old_clean:
        raise ValueError("原分组名称不能为空")
    new_clean = str(new_series or "").strip()[:60]
    updated = 0
    updated_comics: list[dict[str, Any]] = []
    for item in list_comics(root):
        if str(item.get("series") or "").strip() != old_clean:
            continue
        cdir = comic_dir_for(
            root,
            item["id"],
            mode=item.get("mode") or "standalone",
            book=item.get("linked_book") or "",
        )
        try:
            with _dir_lock(cdir):
                draft = load_draft(cdir, recover_orphans=False)
                cur_series = str(
                    draft.get("series")
                    or (draft.get("linked_book") if draft.get("mode") == "novel-linked" else "")
                    or ""
                ).strip()
                if cur_series != old_clean:
                    continue
                draft["series"] = new_clean
                saved = save_draft(cdir, draft, expected_revision=draft["revision"])
                updated += 1
                updated_comics.append({
                    "id": saved["id"],
                    "mode": saved["mode"],
                    "linked_book": saved.get("linked_book") or "",
                    "series": saved.get("series") or "",
                    "revision": saved["revision"],
                })
        except (OSError, ValueError):
            continue
    return {
        "ok": True,
        "old_series": old_clean,
        "new_series": new_clean,
        "updated_count": updated,
        "updated_comics": updated_comics,
    }


def delete_comic(root: Path, comic_id: str, *, mode: str = "standalone", book: str = "") -> dict[str, Any]:
    """Safely delete a comic project directory inside ``root/comics``."""
    cdir = comic_dir_for(root, comic_id, mode=mode, book=book).resolve()
    expected_parent = (root / "comics").resolve()
    if cdir.parent != expected_parent:
        raise ValueError("非法的漫画项目路径")
    key = str(cdir)
    with _dir_lock(cdir):
        if not (cdir / DRAFT_FILE).is_file():
            raise FileNotFoundError(f"找不到漫画项目：{cdir.name}")
        with _BATCH_LOCK:
            _BATCH_GENERATION[key] = _BATCH_GENERATION.get(key, 0) + 1
            ev = _BATCH_THREADS.pop(key, None)
            if ev is not None:
                ev.set()
        shutil.rmtree(cdir)
        return {"ok": True, "id": cdir.name, "deleted": True}


def start_batch_serial(
    cdir: Path,
    *,
    adapter: VisualProviderAdapter,
    backend: str | None = None,
    model_id: str | None = None,
    panels_patch: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Start or resume serial per-panel generation for unfinished panels, honoring pause and backend."""
    key = str(cdir.resolve())
    with _dir_lock(cdir):
        with _BATCH_LOCK:
            prev_ev = _BATCH_THREADS.get(key)
            if prev_ev is not None:
                prev_ev.set()
            gen = _BATCH_GENERATION.get(key, 0) + 1
            _BATCH_GENERATION[key] = gen

        draft = load_draft(cdir, recover_orphans=True)
        draft["paused"] = False

        if isinstance(panels_patch, list):
            patch_map = {str(item.get("id") or ""): item for item in panels_patch if isinstance(item, dict)}
            for p in draft["panels"]:
                patch = patch_map.get(p["id"])
                if not patch:
                    continue
                if "prompt" in patch and patch["prompt"] is not None:
                    p["prompt"] = str(patch["prompt"])
                if patch.get("backend"):
                    p["backend"] = str(patch["backend"]).strip()
                if patch.get("model_id"):
                    p["model_id"] = str(patch["model_id"]).strip()
                if patch.get("seed") is not None and str(patch.get("seed")).strip() != "":
                    try:
                        p["seed"] = int(patch["seed"])
                    except (TypeError, ValueError):
                        pass

        eff_backend = str(backend or draft.get("default_backend") or "").strip()
        eff_model = str(model_id or draft.get("default_model_id") or "").strip()
        if eff_backend:
            draft["default_backend"] = eff_backend
        if eff_model:
            draft["default_model_id"] = eff_model
        if eff_backend and (backend is not None or eff_backend != "mock"):
            for p in draft["panels"]:
                if p["status"] in ("pending", "interrupted", "failed", "unknown"):
                    if backend is not None or p.get("backend") in ("", "mock", None):
                        p["backend"] = eff_backend
                        if eff_model:
                            p["model_id"] = eff_model

        draft = save_draft(cdir, draft, expected_revision=draft["revision"])
        ev = threading.Event()
        with _BATCH_LOCK:
            _BATCH_THREADS[key] = ev

    def _fenced() -> bool:
        if ev.is_set():
            return True
        with _BATCH_LOCK:
            return _BATCH_GENERATION.get(key) != gen

    def _worker():
        try:
            if not (cdir / DRAFT_FILE).is_file():
                return
            cur = load_draft(cdir, recover_orphans=False)
            for p in cur["panels"]:
                if _fenced() or not (cdir / DRAFT_FILE).is_file():
                    break
                latest = load_draft(cdir, recover_orphans=False)
                if latest.get("paused"):
                    break
                latest_p = next((x for x in latest["panels"] if x["id"] == p["id"]), None)
                if latest_p is None:
                    continue
                if latest_p["status"] == "running":
                    wait_deadline = time.time() + _COMFYUI_DEFAULT_TIMEOUT + 30.0
                    while time.time() < wait_deadline:
                        if _fenced() or not (cdir / DRAFT_FILE).is_file():
                            return
                        latest = load_draft(cdir, recover_orphans=False)
                        if latest.get("paused"):
                            return
                        latest_p = next((x for x in latest["panels"] if x["id"] == p["id"]), None)
                        if latest_p is None or latest_p["status"] != "running":
                            break
                        job_key = f"{cdir.resolve()}|{p['id']}"
                        with _ACTIVE_LOCK:
                            active_jid = _ACTIVE_JOBS.get(job_key)
                        if active_jid is not None and active_jid != latest_p.get("job_id"):
                            break
                        time.sleep(0.5)
                    if latest_p is None:
                        continue
                if _fenced() or not (cdir / DRAFT_FILE).is_file():
                    break
                if latest_p["status"] in ("pending", "interrupted", "failed", "unknown"):
                    run_panel_job_sync(cdir, p["id"], adapter=adapter)
        except FileNotFoundError:
            return
        finally:
            with _BATCH_LOCK:
                if _BATCH_THREADS.get(key) is ev:
                    _BATCH_THREADS.pop(key, None)

    threading.Thread(target=_worker, daemon=True).start()
    return {"started": True, "draft": draft}


def pause_batch(cdir: Path) -> dict[str, Any]:
    key = str(cdir.resolve())
    with _dir_lock(cdir):
        with _BATCH_LOCK:
            _BATCH_GENERATION[key] = _BATCH_GENERATION.get(key, 0) + 1
            ev = _BATCH_THREADS.get(key)
            if ev is not None:
                ev.set()
        draft = load_draft(cdir, recover_orphans=False)
        draft["paused"] = True
        return save_draft(cdir, draft, expected_revision=draft["revision"])


def import_from_chapter(cdir: Path, novel_book_dir: Path, chapter: int) -> dict[str, Any]:
    """Seed 4 panel prompts from a linked novel chapter (first 4 non-empty paragraphs)."""
    prose_dir = novel_book_dir / "正文"
    target_file = None
    for fp in _iter_chapter_files(prose_dir):
        m = re.search(r"第0*(\d+)章", fp.stem)
        if m and int(m.group(1)) == int(chapter):
            target_file = fp
            break
    if target_file is None:
        raise FileNotFoundError(f"找不到第 {chapter} 章正文")
    text = target_file.read_text(encoding="utf-8-sig", errors="replace")
    paras = [p.strip() for p in re.split(r"\n+", text) if p.strip() and not p.strip().startswith("#")]
    with _dir_lock(cdir):
        draft = load_draft(cdir, recover_orphans=False)
        for i, p in enumerate(draft["panels"]):
            if i < len(paras):
                snippet = paras[i][:120]
                p["prompt"] = f"场景：{snippet}"
        draft["mode"] = "novel-linked"
        draft["linked_book"] = novel_book_dir.name
        draft["linked_chapter"] = int(chapter)
        return save_draft(cdir, draft, expected_revision=draft["revision"])
