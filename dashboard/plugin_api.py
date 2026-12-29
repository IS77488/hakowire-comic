"""Authenticated Hermes gateway routes for Hakowire Comic.

Exposes only ``/comic/*`` routes. Never reads ``.env``, ``config.yaml``, or ``state.db``.
"""

from __future__ import annotations

import base64
import binascii
import importlib.util
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Query

router = APIRouter()
_COMIC_LOCK = threading.Lock()


def _load_comic():
    path = (Path(__file__).resolve().parent.parent / "hakowire_comic.py").resolve()
    with _COMIC_LOCK:
        cached = sys.modules.get("hakowire_comic_standalone")
        if cached is not None and getattr(cached, "__file__", None) and Path(cached.__file__).resolve() == path:
            return cached
        spec = importlib.util.spec_from_file_location("hakowire_comic_standalone", path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["hakowire_comic_standalone"] = mod
        spec.loader.exec_module(mod)
        return mod


def _root() -> Path:
    cm = _load_comic()
    root, _ = cm.resolve_comic_root()
    return root


def _adapter(cm):
    return cm.VisualProviderAdapter()


def _open_in_file_manager(target: Path) -> None:
    if sys.platform == "win32":
        os.startfile(str(target))
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(target)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        subprocess.Popen(["xdg-open", str(target)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


@router.get("/comic/providers")
def comic_providers() -> dict[str, Any]:
    cm = _load_comic()
    return _adapter(cm).list_providers()


@router.get("/comic/list")
def comic_list(book: str = Query(default="")) -> dict[str, Any]:
    cm = _load_comic()
    return {"comics": cm.list_comics(_root(), book=book)}


@router.post("/comic/create")
def comic_create(payload: dict = Body(...)) -> dict[str, Any]:
    cm = _load_comic()
    comic_id = str(payload.get("id") or "").strip()
    if not comic_id:
        raise HTTPException(status_code=400, detail="缺少漫画项目 ID")
    mode = str(payload.get("mode") or "standalone")
    book = str(payload.get("linked_book") or "").strip()
    if mode == "novel-linked" and not book:
        raise HTTPException(status_code=400, detail="小说联动模式必须指定书名")
    try:
        draft = cm.create_comic(
            _root(),
            comic_id=comic_id,
            title=str(payload.get("title") or comic_id),
            series=str(payload.get("series") or "").strip(),
            layout=str(payload.get("layout") or "grid-2x2"),
            mode=mode,
            linked_book=book,
            linked_chapter=int(payload["linked_chapter"]) if payload.get("linked_chapter") else None,
            style_preset=str(payload.get("style_preset") or ""),
            bubble_mode=str(payload.get("bubble_mode") or "canvas"),
            panel_count=int(payload.get("panel_count") or 4),
            backend=str(payload.get("backend") or "").strip(),
            model_id=str(payload.get("model_id") or "").strip(),
        )
        return {"ok": True, "draft": draft}
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/comic/draft")
def comic_get_draft(
    comic_id: str = Query(...),
    mode: str = Query(default="standalone"),
    book: str = Query(default=""),
) -> dict[str, Any]:
    cm = _load_comic()
    try:
        cdir = cm.comic_dir_for(_root(), comic_id, mode=mode, book=book)
        return {"ok": True, "draft": cm.load_draft(cdir, recover_orphans=True)}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/comic/draft")
def comic_put_draft(payload: dict = Body(...)) -> dict[str, Any]:
    cm = _load_comic()
    draft = payload.get("draft")
    if not isinstance(draft, dict):
        raise HTTPException(status_code=400, detail="缺少 draft 对象")
    comic_id = str(payload.get("comic_id") or draft.get("id") or "").strip()
    mode = str(payload.get("mode") or draft.get("mode") or "standalone")
    book = str(payload.get("book") or draft.get("linked_book") or "").strip()
    expected = payload.get("expected_revision")
    if expected is None:
        raise HTTPException(status_code=400, detail="缺少 expected_revision")
    try:
        cdir = cm.comic_dir_for(_root(), comic_id, mode=mode, book=book)
        saved = cm.save_draft(cdir, draft, expected_revision=int(expected))
        return {"ok": True, "draft": saved}
    except cm.RevisionConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/comic/panel/generate")
def comic_generate_panel(payload: dict = Body(...)) -> dict[str, Any]:
    cm = _load_comic()
    comic_id = str(payload.get("comic_id") or "").strip()
    panel_id = str(payload.get("panel_id") or "").strip()
    mode = str(payload.get("mode") or "standalone")
    book = str(payload.get("book") or "").strip()
    if not comic_id or not panel_id:
        raise HTTPException(status_code=400, detail="缺少 comic_id 或 panel_id")
    backend = str(payload["backend"]).strip() if payload.get("backend") else None
    model_id = str(payload["model_id"]).strip() if payload.get("model_id") else None
    seed = int(payload["seed"]) if payload.get("seed") is not None and str(payload.get("seed")).strip() != "" else None
    prompt = str(payload["prompt"]) if payload.get("prompt") is not None else None
    try:
        cdir = cm.comic_dir_for(_root(), comic_id, mode=mode, book=book)
        if bool(payload.get("async")):
            return cm.start_panel_job_async(
                cdir,
                panel_id,
                adapter=_adapter(cm),
                backend=backend,
                model_id=model_id,
                seed=seed,
                prompt=prompt,
            )
        draft = cm.run_panel_job_sync(
            cdir,
            panel_id,
            adapter=_adapter(cm),
            backend=backend,
            model_id=model_id,
            seed=seed,
            prompt=prompt,
        )
        panel = next((p for p in draft["panels"] if p["id"] == panel_id), None)
        return {"ok": bool(panel and panel["status"] == "succeeded"), "draft": draft, "panel": panel}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/comic/batch/start")
def comic_batch_start(payload: dict = Body(...)) -> dict[str, Any]:
    cm = _load_comic()
    comic_id = str(payload.get("comic_id") or "").strip()
    mode = str(payload.get("mode") or "standalone")
    book = str(payload.get("book") or "").strip()
    backend = str(payload["backend"]).strip() if payload.get("backend") else None
    model_id = str(payload["model_id"]).strip() if payload.get("model_id") else None
    panels_patch = payload.get("panels") if isinstance(payload.get("panels"), list) else None
    try:
        cdir = cm.comic_dir_for(_root(), comic_id, mode=mode, book=book)
        return cm.start_batch_serial(
            cdir,
            adapter=_adapter(cm),
            backend=backend,
            model_id=model_id,
            panels_patch=panels_patch,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/comic/batch/pause")
def comic_batch_pause(payload: dict = Body(...)) -> dict[str, Any]:
    cm = _load_comic()
    comic_id = str(payload.get("comic_id") or "").strip()
    mode = str(payload.get("mode") or "standalone")
    book = str(payload.get("book") or "").strip()
    try:
        cdir = cm.comic_dir_for(_root(), comic_id, mode=mode, book=book)
        return {"ok": True, "draft": cm.pause_batch(cdir)}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/comic/series/move")
def comic_series_move(payload: dict = Body(...)) -> dict[str, Any]:
    cm = _load_comic()
    comic_id = str(payload.get("comic_id") or "").strip()
    if not comic_id:
        raise HTTPException(status_code=400, detail="缺少 comic_id")
    mode = str(payload.get("mode") or "standalone")
    book = str(payload.get("book") or "").strip()
    series = str(payload.get("series") or "").strip()
    try:
        return cm.set_comic_series(_root(), comic_id, series, mode=mode, book=book)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/comic/series/rename")
def comic_series_rename(payload: dict = Body(...)) -> dict[str, Any]:
    cm = _load_comic()
    old_series = str(payload.get("old_series") or "").strip()
    new_series = str(payload.get("new_series") or "").strip()
    try:
        return cm.rename_series(_root(), old_series, new_series)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/comic/open-folder")
def comic_open_folder(payload: dict = Body(...)) -> dict[str, Any]:
    cm = _load_comic()
    comic_id = str(payload.get("comic_id") or "").strip()
    if not comic_id:
        raise HTTPException(status_code=400, detail="缺少 comic_id")
    mode = str(payload.get("mode") or "standalone")
    book = str(payload.get("book") or "").strip()
    try:
        cdir = cm.comic_dir_for(_root(), comic_id, mode=mode, book=book)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not cdir.is_dir():
        raise HTTPException(status_code=404, detail="找不到漫画项目目录")
    try:
        _open_in_file_manager(cdir)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"无法打开文件夹：{cdir}") from exc
    return {"ok": True, "path": str(cdir)}


@router.post("/comic/delete")
def comic_delete(payload: dict = Body(...)) -> dict[str, Any]:
    cm = _load_comic()
    comic_id = str(payload.get("comic_id") or "").strip()
    if not comic_id:
        raise HTTPException(status_code=400, detail="缺少 comic_id")
    mode = str(payload.get("mode") or "standalone")
    book = str(payload.get("book") or "").strip()
    try:
        return cm.delete_comic(_root(), comic_id, mode=mode, book=book)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/comic/asset/upload")
def comic_asset_upload(payload: dict = Body(...)) -> dict[str, Any]:
    cm = _load_comic()
    comic_id = str(payload.get("comic_id") or "").strip()
    mode = str(payload.get("mode") or "standalone")
    book = str(payload.get("book") or "").strip()
    data_b64 = str(payload.get("data_b64") or "").split(",", 1)[-1].strip()
    name_hint = str(payload.get("name_hint") or "ref")
    if not comic_id or not data_b64:
        raise HTTPException(status_code=400, detail="缺少 comic_id 或图片数据")
    try:
        cdir = cm.comic_dir_for(_root(), comic_id, mode=mode, book=book)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        raw = base64.b64decode(data_b64, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise HTTPException(status_code=400, detail=f"无效的 base64 图片数据：{exc}") from exc
    with cm._dir_lock(cdir):
        if not (cdir / cm.DRAFT_FILE).is_file():
            raise HTTPException(status_code=404, detail=f"找不到漫画项目：{comic_id}")
        try:
            rel = cm.save_asset_bytes(cdir, raw, name_hint=name_hint)
            return {"ok": True, "asset_id": rel}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/comic/novel-books")
def comic_novel_books() -> dict[str, Any]:
    cm = _load_comic()
    return cm.list_novel_books()


@router.post("/comic/import-from-chapter")
def comic_import_from_chapter(payload: dict = Body(...)) -> dict[str, Any]:
    cm = _load_comic()
    comic_id = str(payload.get("comic_id") or "").strip()
    book = str(payload.get("book") or "").strip()
    if not comic_id or not book:
        raise HTTPException(status_code=400, detail="缺少 comic_id 或 book")
    if "/" in book or "\\" in book or book in (".", "..") or book.startswith("."):
        raise HTTPException(status_code=400, detail="非法的书目名称")
    try:
        chapter = int(payload.get("chapter") or 1)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="chapter 必须为整数") from exc
    novel_root = cm.resolve_novel_root().resolve()
    novel_dir = (novel_root / book).resolve()
    if novel_dir.parent != novel_root or not novel_dir.is_dir():
        raise HTTPException(status_code=404, detail=f"未在小说工作区找到书目：{book}")
    try:
        cdir = cm.comic_dir_for(_root(), comic_id)
        return {"ok": True, "draft": cm.import_from_chapter(cdir, novel_dir, chapter)}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/comic/asset")
def comic_get_asset(
    comic_id: str = Query(...),
    asset_id: str = Query(...),
    mode: str = Query(default="standalone"),
    book: str = Query(default=""),
) -> dict[str, Any]:
    cm = _load_comic()
    try:
        cdir = cm.comic_dir_for(_root(), comic_id, mode=mode, book=book)
        raw, mime = cm.read_asset_bytes(cdir, asset_id)
        return {"ok": True, "asset_id": asset_id, "mime_type": mime, "data_b64": base64.b64encode(raw).decode("ascii")}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
