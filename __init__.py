"""Hakowire Comic standalone Hermes plugin entry point.

Registers the controlled ``hakowire_comic`` tool and ``/comic`` command.
No novel tools, hooks, or unused skill packs are bundled here.
"""

from __future__ import annotations

import importlib.util
import json
import logging
import sys
from pathlib import Path

logger = logging.getLogger(__name__)

PLUGIN_DIR = Path(__file__).resolve().parent

COMIC_TOOL = {
    "name": "hakowire_comic",
    "description": (
        "Read and mutate Hakowire Comic storyboards strictly through draft.json revision checks. "
        "Actions: list, create, read, update_panel, add_bubble, set_characters, set_series, rename_series."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["list", "create", "read", "update_panel", "add_bubble", "set_characters", "set_series", "rename_series"],
            },
            "comic_id": {"type": "string"},
            "title": {"type": "string"},
            "series": {"type": "string"},
            "old_series": {"type": "string"},
            "new_series": {"type": "string"},
            "layout": {"type": "string", "enum": ["grid-2x2", "strip-1xn"]},
            "mode": {"type": "string", "enum": ["standalone", "novel-linked"]},
            "book": {"type": "string"},
            "style_preset": {"type": "string"},
            "bubble_mode": {"type": "string", "enum": ["canvas", "embedded"]},
            "panel_count": {"type": "integer"},
            "panel_id": {"type": "string"},
            "prompt": {"type": "string"},
            "characters": {"type": "array"},
            "bubble": {"type": "object"},
            "expected_revision": {"type": "integer"},
        },
        "required": ["action"],
    },
}


def _comic_module():
    path = (PLUGIN_DIR / "hakowire_comic.py").resolve()
    cached = sys.modules.get("hakowire_comic_standalone")
    if cached is not None and getattr(cached, "__file__", None) and Path(cached.__file__).resolve() == path:
        return cached
    spec = importlib.util.spec_from_file_location("hakowire_comic_standalone", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["hakowire_comic_standalone"] = module
    spec.loader.exec_module(module)
    return module


def hakowire_comic(args: dict, **kwargs) -> str:
    """Controlled comic storyboard tool. Never overwrites draft.json directly."""
    try:
        cm = _comic_module()
        root, _ = cm.resolve_comic_root()
        action = str(args.get("action") or "").strip()
        mode = str(args.get("mode") or ("novel-linked" if args.get("book") else "standalone"))
        book = str(args.get("book") or "").strip()
        if action == "list":
            return json.dumps({"comics": cm.list_comics(root, book=book)}, ensure_ascii=False)
        if action == "rename_series":
            return json.dumps(
                cm.rename_series(root, str(args.get("old_series") or ""), str(args.get("new_series") or "")),
                ensure_ascii=False,
            )
        comic_id = str(args.get("comic_id") or "").strip()
        if not comic_id:
            raise ValueError("comic_id is required")
        if action == "create":
            draft = cm.create_comic(
                root,
                comic_id=comic_id,
                title=str(args.get("title") or comic_id),
                series=str(args.get("series") or "").strip(),
                layout=str(args.get("layout") or "grid-2x2"),
                mode=mode,
                linked_book=book,
                style_preset=str(args.get("style_preset") or ""),
                bubble_mode=str(args.get("bubble_mode") or "canvas"),
                panel_count=int(args.get("panel_count") or 4),
            )
            return json.dumps({"ok": True, "draft": draft}, ensure_ascii=False)
        if action == "set_series":
            return json.dumps(
                cm.set_comic_series(root, comic_id, str(args.get("series") or ""), mode=mode, book=book),
                ensure_ascii=False,
            )
        cdir = cm.comic_dir_for(root, comic_id, mode=mode, book=book)
        if action == "read":
            return json.dumps({"ok": True, "draft": cm.load_draft(cdir)}, ensure_ascii=False)
        draft = cm.load_draft(cdir)
        expected_rev = args.get("expected_revision")
        rev_to_check = int(expected_rev) if expected_rev is not None else draft["revision"]
        if action == "update_panel":
            pid = str(args.get("panel_id") or "").strip()
            target = next((p for p in draft["panels"] if p["id"] == pid), None)
            if target is None:
                raise ValueError(f"no such panel: {pid}")
            if "prompt" in args and args["prompt"] is not None:
                target["prompt"] = str(args["prompt"])
            if "characters" in args and isinstance(args["characters"], list):
                target["characters"] = [str(c) for c in args["characters"]]
            saved = cm.save_draft(cdir, draft, expected_revision=rev_to_check)
            return json.dumps({"ok": True, "draft": saved}, ensure_ascii=False)
        if action == "add_bubble":
            pid = str(args.get("panel_id") or "").strip()
            target = next((p for p in draft["panels"] if p["id"] == pid), None)
            if target is None:
                raise ValueError(f"no such panel: {pid}")
            raw_b = args.get("bubble") or {}
            if not isinstance(raw_b, dict):
                raise ValueError("bubble must be an object")
            target["bubbles"].append(cm.normalize_bubble(raw_b, len(target["bubbles"]) + 1))
            saved = cm.save_draft(cdir, draft, expected_revision=rev_to_check)
            return json.dumps({"ok": True, "draft": saved}, ensure_ascii=False)
        if action == "set_characters":
            raw_chars = args.get("characters")
            if not isinstance(raw_chars, list):
                raise ValueError("characters must be a list")
            draft["characters"] = raw_chars
            saved = cm.save_draft(cdir, draft, expected_revision=rev_to_check)
            return json.dumps({"ok": True, "draft": saved}, ensure_ascii=False)
        raise ValueError(f"unknown action: {action}")
    except Exception as exc:  # noqa: BLE001 — tools never raise
        return json.dumps({"error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False)


def _comic_command(raw_args: str = "", **kwargs) -> str:
    return (
        "[hakowire-comic] 漫画分镜工作区已就绪。请用 `hakowire_comic` 工具读写分镜项目；"
        f"桌面端可在侧栏打开「Hakowire 漫画台」。\n用户要求：{raw_args or '（未给出，先问要做什么）'}"
    )


def register(ctx):
    ctx.register_tool(
        name="hakowire_comic",
        toolset="hakowire_comic",
        schema=COMIC_TOOL,
        handler=hakowire_comic,
    )
    ctx.register_command("comic", _comic_command, description="打开 Hakowire 漫画台分镜工具", args_hint="<要做什么>")
    logger.info("hakowire-comic: registered 1 tool, 1 command")
