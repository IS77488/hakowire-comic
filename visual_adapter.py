"""Stateless multi-backend image generation adapter for Hakowire.

Design invariants:
- Headless: registers no desktop sidebar pane and no dashboard HTTP routes.
- Stateless: never writes to Hakowire's workspace directories or draft.json.
- Secret-safe: reads provider keys strictly from server-side env/mapping and
  never echoes raw keys in responses or errors.
- GPU-mutex aware: only ``local_gpu`` requests release of the local writer
  gateway (``POST /admin/release``); cloud providers never unload local LLM.
"""

from __future__ import annotations

import base64
import json
import os
import random
import re
import shlex
import struct
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zlib
from pathlib import Path
from typing import Any, Mapping

CONTRACT_VERSION = "1.0"
_WORKFLOWS_DIR = Path(__file__).resolve().parent / "workflows"
_COMFYUI_DEFAULT_TIMEOUT = 420
_COMFYUI_LAUNCH_LOCK = threading.Lock()
_COMFYUI_DEFAULT_DIR = ""
_COMFYUI_DEFAULT_STARTUP_TIMEOUT = 60

_ASPECT_SIZES = {
    "square": (1024, 1024),
    "landscape": (1280, 720),
    "portrait": (768, 1344),
}

_OPENAI_DEFAULT_BASE = "https://api.openai.com/v1"
_LOCAL_GW_RELEASE_DEFAULT = ""
_NO_BUBBLE_SUFFIX = (
    "no text, no speech bubbles, no captions, no watermark, "
    "clean composition with negative space reserved for dialogue bubbles"
)
_ANIMA_NEGATIVE_CANVAS = (
    "lowres, bad anatomy, bad hands, text, speech bubble, dialogue bubble, "
    "caption, watermark, blurry, messy lines, white border, white margins, "
    "comic border, panel frame, letterbox, vignette, cropped inset, miniature panel"
)
_ANIMA_NEGATIVE_EMBEDDED = (
    "lowres, bad anatomy, bad hands, watermark, blurry, messy lines, "
    "white border, white margins, letterbox, vignette"
)
_QWEN21_CANVAS_SUFFIX = (
    "full-bleed illustration filling the entire canvas edge to edge, detailed background, "
    "no text, no speech bubbles, no captions, no watermark, no white borders"
)


def _sanitize(text: str, secrets: list[str]) -> str:
    out = " ".join(str(text or "").split())
    for sec in secrets:
        if sec and len(sec) >= 4:
            out = out.replace(sec, "***")
    return out[:300]


def _compose_prompt(prompt: str, bubble_mode: str = "canvas") -> str:
    base = str(prompt or "").strip()
    if bubble_mode == "embedded":
        return base
    if "no speech bubbles" in base.lower():
        return base
    return f"{base}, {_NO_BUBBLE_SUFFIX}" if base else _NO_BUBBLE_SUFFIX


def _make_panel_png(width: int, height: int, rgb: tuple[int, int, int], accent: tuple[int, int, int]) -> bytes:
    """Pure-stdlib valid PNG generator with soft gradient + subtle horizon for layout tests."""
    r0, g0, b0 = rgb
    r1, g1, b1 = accent
    raw = bytearray()
    for y in range(height):
        t = y / max(1, height - 1)
        if y < int(height * 0.28):
            # Subtle upper negative space cue matching speech bubble reserve
            rr = min(255, int(r0 + (255 - r0) * 0.55))
            gg = min(255, int(g0 + (255 - g0) * 0.55))
            bb = min(255, int(b0 + (255 - b0) * 0.55))
        else:
            rr = int(r0 * (1 - t) + r1 * t)
            gg = int(g0 * (1 - t) + g1 * t)
            bb = int(b0 * (1 - t) + b1 * t)
        raw.append(0)
        raw.extend(bytes((rr, gg, bb)) * width)

    def chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(bytes(raw), level=6)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def _is_loopback_url(url: str) -> bool:
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    return host in ("127.0.0.1", "localhost", "::1")


def _is_timeout_exc(exc: BaseException) -> bool:
    if isinstance(exc, TimeoutError):
        return True
    if isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, TimeoutError):
        return True
    return False


def _open_url(req: urllib.request.Request | str, *, timeout: float, bypass_proxy: bool = False):
    if bypass_proxy:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        return opener.open(req, timeout=timeout)
    return urllib.request.urlopen(req, timeout=timeout)


def _release_local_gpu(release_url: str, reason: str = "local_gpu") -> dict[str, Any]:
    """Notify an explicitly configured loopback inference gateway to unload resident LLM."""
    clean_url = str(release_url or "").strip()
    if not clean_url:
        return {"called": False, "skipped": "unconfigured"}
    if not _is_loopback_url(clean_url):
        return {"called": False, "skipped": "non_loopback"}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    body = json.dumps({"reason": reason}).encode("utf-8")
    req = urllib.request.Request(
        clean_url,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with opener.open(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return {"called": True, "ok": 200 <= resp.status < 300, "status": resp.status, "body": raw[:200]}
    except Exception as exc:
        return {"called": True, "ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]}


def _fetch_url_as_b64(url: str, timeout: float = 60.0, max_bytes: int = 20 * 1024 * 1024) -> tuple[str, str]:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"unsupported image URL scheme: {parsed.scheme}")
    req = urllib.request.Request(url, headers={"User-Agent": "hakowire-visual/0.1"})
    with _open_url(req, timeout=timeout, bypass_proxy=_is_loopback_url(url)) as resp:
        ctype = (resp.headers.get("Content-Type") or "image/png").split(";", 1)[0].strip()
        data = resp.read(max_bytes + 1)
        if not data:
            raise ValueError("empty image response")
        if len(data) > max_bytes:
            raise ValueError("image response exceeded max size")
        return base64.b64encode(data).decode("ascii"), ctype or "image/png"


def _parse_data_url(item: str) -> tuple[str, str] | None:
    if not isinstance(item, str) or not item.startswith("data:") or ";base64," not in item:
        return None
    head, _, b64 = item.partition(";base64,")
    mime = head[5:].strip() or "image/png"
    return mime, b64.strip()


def list_providers_and_models(env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Return supported image backends and readiness without exposing any credentials."""
    e = env if env is not None else os.environ
    openai_key = bool((e.get("HAKOWIRE_VISUAL_OPENAI_API_KEY") or "").strip())
    openai_base = (e.get("HAKOWIRE_VISUAL_OPENAI_BASE_URL") or _OPENAI_DEFAULT_BASE).strip()
    gemini_key = bool((e.get("HAKOWIRE_VISUAL_GEMINI_API_KEY") or e.get("GEMINI_API_KEY") or "").strip())
    local_url = (e.get("HAKOWIRE_VISUAL_LOCAL_URL") or "").strip()
    local_kind = (e.get("HAKOWIRE_VISUAL_LOCAL_KIND") or "sdwebui").strip().lower()

    return {
        "contract_version": CONTRACT_VERSION,
        "providers": [
            {
                "id": "openai_compat",
                "label": "OpenAI Images 兼容接口（OpenAI / 硅基流动 / 中转）",
                "kind": "cloud",
                "configured": openai_key,
                "base_url": openai_base,
                "models": ["gpt-image-1", "Kwai-Kolors/Kolors", "black-forest-labs/FLUX.1-schnell"],
                "env_keys": ["HAKOWIRE_VISUAL_OPENAI_API_KEY", "HAKOWIRE_VISUAL_OPENAI_BASE_URL"],
            },
            {
                "id": "gemini",
                "label": "Google AI Studio Gemini Images",
                "kind": "cloud",
                "configured": gemini_key,
                "models": ["gemini-nano-banana-2.1", "gemini-3.1-flash-image", "gemini-2.5-flash-image"],
                "env_keys": ["HAKOWIRE_VISUAL_GEMINI_API_KEY", "GEMINI_API_KEY"],
            },
            {
                "id": "local_gpu",
                "label": f"本机 {local_kind.upper()}（自动触发显存互斥释放）",
                "kind": "local",
                "configured": bool(local_url),
                "endpoint": local_url or None,
                "local_kind": local_kind,
                "models": ["qwen-image-2.1-turbo", "anima-v1.1"] if local_kind == "comfyui" else ["sdxl-local", "flux-local"],
                "env_keys": ["HAKOWIRE_VISUAL_LOCAL_URL", "HAKOWIRE_VISUAL_LOCAL_KIND", "HAKOWIRE_VISUAL_GPU_RELEASE_URL"],
            },
            {
                "id": "mock",
                "label": "内置 Mock（零成本连通性与排版测试）",
                "kind": "mock",
                "configured": True,
                "models": ["mock-png-v1"],
                "env_keys": [],
            },
        ],
    }


def _gen_openai_compat(req: dict[str, Any], e: Mapping[str, str]) -> dict[str, Any]:
    api_key = (e.get("HAKOWIRE_VISUAL_OPENAI_API_KEY") or "").strip()
    if not api_key:
        return {"ok": False, "error_type": "not_configured", "error": "缺少 HAKOWIRE_VISUAL_OPENAI_API_KEY"}
    base = (e.get("HAKOWIRE_VISUAL_OPENAI_BASE_URL") or _OPENAI_DEFAULT_BASE).rstrip("/")
    w, h = _ASPECT_SIZES.get(str(req.get("aspect_ratio") or "square"), (1024, 1024))
    model = str(req.get("model") or "gpt-image-1")
    prompt = _compose_prompt(str(req.get("prompt") or ""), str(req.get("bubble_mode") or "canvas"))
    payload: dict[str, Any] = {
        "model": model,
        "prompt": prompt,
        "size": f"{w}x{h}",
        "response_format": "b64_json",
    }
    if req.get("seed") is not None:
        payload["seed"] = int(req["seed"])
    http_req = urllib.request.Request(
        f"{base}/images/generations",
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
    )
    try:
        with _open_url(http_req, timeout=120, bypass_proxy=_is_loopback_url(base)) as resp:
            obj = json.loads(resp.read().decode("utf-8"))
        item = (obj.get("data") or [{}])[0]
        b64 = item.get("b64_json")
        mime = "image/png"
        if not b64 and item.get("url"):
            b64, mime = _fetch_url_as_b64(str(item["url"]))
        if not b64:
            return {"ok": False, "error_type": "bad_response", "error": "服务端未返回 b64_json 或 url"}
        return {
            "ok": True,
            "contract_version": CONTRACT_VERSION,
            "job_id": str(req.get("job_id") or ""),
            "provider": "openai_compat",
            "model": model,
            "mime_type": mime,
            "image_b64": b64,
            "width": w,
            "height": h,
            "released_local_gpu": False,
            "meta": {"endpoint": f"{base}/images/generations"},
        }
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        return {"ok": False, "error_type": "http_error", "error": _sanitize(f"HTTP {exc.code}: {body}", [api_key])}
    except Exception as exc:
        err_type = "timeout" if _is_timeout_exc(exc) else "network_error"
        return {"ok": False, "error_type": err_type, "error": _sanitize(repr(exc), [api_key])}


def _gen_gemini(req: dict[str, Any], e: Mapping[str, str]) -> dict[str, Any]:
    api_key = (e.get("HAKOWIRE_VISUAL_GEMINI_API_KEY") or e.get("GEMINI_API_KEY") or "").strip()
    if not api_key:
        return {"ok": False, "error_type": "not_configured", "error": "缺少 HAKOWIRE_VISUAL_GEMINI_API_KEY / GEMINI_API_KEY"}
    model = str(req.get("model") or "gemini-2.5-flash-image")
    raw_prompt = str(req.get("prompt") or "").strip()
    bubble_mode = str(req.get("bubble_mode") or "canvas").strip().lower()
    if bubble_mode == "embedded" or "no speech bubbles" in raw_prompt.lower():
        prompt = raw_prompt
    else:
        prompt = f"{raw_prompt}, {_QWEN21_CANVAS_SUFFIX}" if raw_prompt else _QWEN21_CANVAS_SUFFIX
    parts_in: list[dict[str, Any]] = []
    for ref in req.get("references") or []:
        parsed = _parse_data_url(ref)
        if parsed:
            mime, b64 = parsed
            parts_in.append({"inlineData": {"mimeType": mime, "data": b64}})
    parts_in.append({"text": prompt})
    quoted_model = urllib.parse.quote(model, safe="")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{quoted_model}:generateContent"
    payload = {
        "contents": [{"parts": parts_in}],
        "generationConfig": {"responseModalities": ["IMAGE"]},
    }
    http_req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
    )
    try:
        with urllib.request.urlopen(http_req, timeout=120) as resp:
            obj = json.loads(resp.read().decode("utf-8"))
        parts = (((obj.get("candidates") or [{}])[0].get("content") or {}).get("parts") or [])
        for part in parts:
            inline = part.get("inlineData") or {}
            if inline.get("data"):
                w, h = _ASPECT_SIZES.get(str(req.get("aspect_ratio") or "square"), (1024, 1024))
                return {
                    "ok": True,
                    "contract_version": CONTRACT_VERSION,
                    "job_id": str(req.get("job_id") or ""),
                    "provider": "gemini",
                    "model": model,
                    "mime_type": inline.get("mimeType") or "image/png",
                    "image_b64": inline["data"],
                    "width": w,
                    "height": h,
                    "released_local_gpu": False,
                    "meta": {"endpoint": "generativelanguage.googleapis.com"},
                }
        return {"ok": False, "error_type": "bad_response", "error": "Gemini 未返回图像 inlineData"}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        return {"ok": False, "error_type": "http_error", "error": _sanitize(f"HTTP {exc.code}: {body}", [api_key])}
    except Exception as exc:
        err_type = "timeout" if _is_timeout_exc(exc) else "network_error"
        return {"ok": False, "error_type": err_type, "error": _sanitize(repr(exc), [api_key])}


def _gen_sdwebui(local_url: str, req: dict[str, Any], release_info: dict[str, Any]) -> dict[str, Any]:
    w, h = _ASPECT_SIZES.get(str(req.get("aspect_ratio") or "square"), (1024, 1024))
    prompt = _compose_prompt(str(req.get("prompt") or ""), str(req.get("bubble_mode") or "canvas"))
    payload = {
        "prompt": prompt,
        "negative_prompt": "text, watermark, speech bubble, blurry, bad anatomy",
        "width": w,
        "height": h,
        "steps": 24,
        "seed": int(req["seed"]) if req.get("seed") is not None else -1,
    }
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    http_req = urllib.request.Request(
        local_url.rstrip("/") + "/sdapi/v1/txt2img",
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with opener.open(http_req, timeout=180) as resp:
            obj = json.loads(resp.read().decode("utf-8"))
        imgs = obj.get("images") or []
        if not imgs:
            return {"ok": False, "error_type": "bad_response", "error": "SD WebUI 未返回图片", "released_local_gpu": True, "meta": {"release": release_info}}
        return {
            "ok": True,
            "contract_version": CONTRACT_VERSION,
            "job_id": str(req.get("job_id") or ""),
            "provider": "local_gpu",
            "model": str(req.get("model") or "sdwebui"),
            "mime_type": "image/png",
            "image_b64": str(imgs[0]).split(",", 1)[-1],
            "width": w,
            "height": h,
            "released_local_gpu": True,
            "meta": {"release": release_info, "local_kind": "sdwebui"},
        }
    except Exception as exc:
        return {
            "ok": False,
            "contract_version": CONTRACT_VERSION,
            "job_id": str(req.get("job_id") or ""),
            "provider": "local_gpu",
            "error_type": "timeout" if _is_timeout_exc(exc) else "local_error",
            "error": _sanitize(repr(exc), []),
            "released_local_gpu": True,
            "meta": {"release": release_info, "local_kind": "sdwebui"},
        }


def _upload_comfyui_image(opener: urllib.request.OpenerDirector, base: str, data_url: str, filename: str) -> str:
    parsed = _parse_data_url(data_url)
    if not parsed:
        raise ValueError("无效的参考图 data URL")
    mime, b64 = parsed
    img_bytes = base64.b64decode(b64)
    boundary = f"----HakowireBoundary{uuid.uuid4().hex}"
    parts: list[bytes] = []

    def add_field(name: str, val: str) -> None:
        parts.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
            f"{val}\r\n".encode("utf-8")
        )

    add_field("overwrite", "true")
    add_field("type", "input")
    parts.append(
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="image"; filename="{filename}"\r\n'
        f"Content-Type: {mime}\r\n\r\n".encode("utf-8")
        + img_bytes
        + f"\r\n--{boundary}--\r\n".encode("utf-8")
    )
    body = b"".join(parts)
    upload_req = urllib.request.Request(
        f"{base}/upload/image",
        data=body,
        method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    with opener.open(upload_req, timeout=30) as resp:
        info = json.loads(resp.read().decode("utf-8"))
    name = str(info.get("name") or filename)
    subfolder = str(info.get("subfolder") or "").strip("/")
    return f"{subfolder}/{name}" if subfolder else name


def _build_comfyui_workflow(
    opener: urllib.request.OpenerDirector,
    base: str,
    req: dict[str, Any],
) -> tuple[dict[str, Any] | None, str | None, str]:
    if isinstance(req.get("workflow"), dict):
        return req["workflow"], None, str(req.get("model") or "comfyui")

    model_raw = str(req.get("model") or "qwen-image-2.1-turbo").strip()
    model_lc = model_raw.lower()
    raw_prompt = str(req.get("prompt") or "").strip()
    bubble_mode = str(req.get("bubble_mode") or "canvas").strip().lower()
    raw_seed = req.get("seed")
    if raw_seed is not None and str(raw_seed).strip() != "":
        seed_val = int(raw_seed)
        seed = seed_val if seed_val >= 0 else random.randint(1, 2**31 - 1)
    else:
        seed = random.randint(1, 2**31 - 1)
    safe_job = re.sub(r"[^a-zA-Z0-9_-]", "", str(req.get("job_id") or ""))[:24] or uuid.uuid4().hex[:8]
    aspect = str(req.get("aspect_ratio") or "square")
    w, h = _ASPECT_SIZES.get(aspect, (1024, 1024))
    w = max(512, round(w / 32) * 32)
    h = max(512, round(h / 32) * 32)

    if "anima" in model_lc:
        tpl_path = _WORKFLOWS_DIR / "anima-v1.1-gguf.json"
        if not tpl_path.is_file():
            return None, "缺少 ComfyUI 模板 workflows/anima-v1.1-gguf.json", model_raw
        wf = json.loads(tpl_path.read_text(encoding="utf-8"))
        anima_pos = raw_prompt
        lower_pos = anima_pos.lower()
        if anima_pos and "white background" not in lower_pos and "character sheet" not in lower_pos:
            anima_pos = f"{anima_pos}, full-bleed anime illustration, detailed background"
        wf["4"]["inputs"]["text"] = anima_pos
        wf["5"]["inputs"]["text"] = _ANIMA_NEGATIVE_EMBEDDED if bubble_mode == "embedded" else _ANIMA_NEGATIVE_CANVAS
        wf["6"]["inputs"]["width"] = w
        wf["6"]["inputs"]["height"] = h
        wf["7"]["inputs"]["seed"] = seed
        wf["9"]["inputs"]["filename_prefix"] = f"hakowire_anima_{safe_job}"
        return wf, None, "anima-v1.1"

    tpl_path = _WORKFLOWS_DIR / "qwen-image-2.1-turbo-gguf.json"
    if not tpl_path.is_file():
        return None, "缺少 ComfyUI 模板 workflows/qwen-image-2.1-turbo-gguf.json", model_raw
    wf = json.loads(tpl_path.read_text(encoding="utf-8"))
    if bubble_mode == "embedded" or "no speech bubbles" in raw_prompt.lower():
        qwen_pos = raw_prompt
    else:
        qwen_pos = f"{raw_prompt}, {_QWEN21_CANVAS_SUFFIX}" if raw_prompt else _QWEN21_CANVAS_SUFFIX
    wf["6"]["inputs"]["prompt"] = qwen_pos
    wf["7"]["inputs"]["noise_seed"] = seed
    wf["13"]["inputs"]["filename_prefix"] = f"hakowire_qwen21_{safe_job}"

    refs = [r for r in (req.get("references") or []) if _parse_data_url(r)][:4]
    if refs:
        uploaded: list[str] = []
        for idx, ref in enumerate(refs, start=1):
            fname = f"hw_ref_{safe_job}_{idx}.png"
            uploaded.append(_upload_comfyui_image(opener, base, ref, fname))
        wf["5"]["inputs"]["image"] = uploaded[0]
        wf["6"]["inputs"]["images.image_1"] = ["5", 0]
        for idx in range(2, len(uploaded) + 1):
            node_id = str(500 + idx)
            wf[node_id] = {
                "class_type": "LoadImage",
                "_meta": {"title": f"REF_IMAGE_{idx}"},
                "inputs": {"image": uploaded[idx - 1]},
            }
            wf["6"]["inputs"][f"images.image_{idx}"] = [node_id, 0]
    else:
        wf.pop("5", None)
        wf["6"]["inputs"].pop("images.image_1", None)

    return wf, None, "qwen-image-2.1-turbo"


def _is_comfyui_ready(opener: urllib.request.OpenerDirector, base: str, timeout: float = 2.0) -> bool:
    try:
        with opener.open(f"{base}/system_stats", timeout=timeout) as resp:
            return 200 <= resp.status < 300
    except Exception:
        return False


def _build_comfyui_env(py_exe: Path) -> dict[str, str]:
    """Build a sanitized environment for ComfyUI's own venv."""
    strip_keys = {
        "PYTHONPATH",
        "PYTHONHOME",
        "PYTHONSTARTUP",
        "PYTHONUSERBASE",
        "PYTHONEXECUTABLE",
        "__PYVENV_LAUNCHER__",
        "VIRTUAL_ENV",
        "CONDA_PREFIX",
        "CONDA_DEFAULT_ENV",
        "CONDA_PYTHON_EXE",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() not in strip_keys}
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"

    path_key = next((k for k in env if k.upper() == "PATH"), "PATH")
    scripts_dir = str(py_exe.parent)
    existing_path = env.get(path_key, "")
    env[path_key] = f"{scripts_dir}{os.pathsep}{existing_path}" if existing_path else scripts_dir

    venv_dir = py_exe.parent.parent
    if (venv_dir / "pyvenv.cfg").is_file():
        env["VIRTUAL_ENV"] = str(venv_dir)
    return env


def _read_log_tail(log_path: Path, start_offset: int) -> str:
    """Return the last non-empty line written to log_path since start_offset."""
    try:
        with open(log_path, "rb") as fp:
            fp.seek(start_offset)
            data = fp.read().decode("utf-8", errors="replace")
    except OSError:
        return ""
    lines = [line.strip() for line in data.splitlines() if line.strip()]
    return lines[-1][:180] if lines else ""


def _default_comfyui_python(comfy_dir: Path, *, is_windows: bool | None = None) -> Path:
    win = (os.name == "nt") if is_windows is None else is_windows
    if win:
        return comfy_dir / ".venv" / "Scripts" / "python.exe"
    cand = comfy_dir / ".venv" / "bin" / "python"
    return cand if cand.is_file() else (comfy_dir / ".venv" / "bin" / "python3")


def _ensure_comfyui_running(
    opener: urllib.request.OpenerDirector,
    base: str,
    e: Mapping[str, str],
) -> dict[str, Any]:
    if _is_comfyui_ready(opener, base):
        return {"ok": True, "started": False}

    auto_flag = (e.get("HAKOWIRE_VISUAL_LOCAL_AUTOSTART") or "0").strip().lower()
    if auto_flag not in ("1", "true", "yes", "on"):
        return {"ok": False, "started": False, "skipped": "disabled"}

    parsed = urllib.parse.urlparse(base)
    host = (parsed.hostname or "").lower()
    if host not in ("127.0.0.1", "localhost", "::1"):
        return {"ok": False, "started": False, "skipped": "non_loopback"}

    with _COMFYUI_LAUNCH_LOCK:
        if _is_comfyui_ready(opener, base):
            return {"ok": True, "started": False}

        raw_dir = (e.get("HAKOWIRE_VISUAL_COMFYUI_DIR") or _COMFYUI_DEFAULT_DIR).strip()
        if not raw_dir:
            return {"ok": False, "started": False, "skipped": "dir_unconfigured"}
        comfy_dir = Path(raw_dir)
        py_override = (e.get("HAKOWIRE_VISUAL_COMFYUI_PYTHON") or "").strip()
        py_exe = Path(py_override) if py_override else _default_comfyui_python(comfy_dir)
        main_py = comfy_dir / "main.py"
        if not (py_exe.is_file() and main_py.is_file()):
            return {"ok": False, "started": False, "skipped": "not_installed"}

        listen_host = parsed.hostname or "127.0.0.1"
        listen_port = parsed.port or 8188
        extra_args = shlex.split(e.get("HAKOWIRE_VISUAL_COMFYUI_ARGS") or "--lowvram")
        cmd = [str(py_exe), str(main_py), "--listen", listen_host, "--port", str(listen_port), *extra_args]

        try:
            raw_startup = int(e.get("HAKOWIRE_VISUAL_COMFYUI_STARTUP_TIMEOUT") or _COMFYUI_DEFAULT_STARTUP_TIMEOUT)
        except ValueError:
            raw_startup = _COMFYUI_DEFAULT_STARTUP_TIMEOUT
        startup_timeout = max(5, min(180, raw_startup))

        win_kwargs: dict[str, Any] = {}
        if os.name == "nt":
            win_kwargs["creationflags"] = (
                getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            )
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 0
            win_kwargs["startupinfo"] = si

        log_path = comfy_dir / "comfyui_autostart.log"
        log_offset = log_path.stat().st_size if log_path.is_file() else 0
        t0 = time.time()
        log_fp = open(log_path, "ab")
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(comfy_dir),
                env=_build_comfyui_env(py_exe),
                stdin=subprocess.DEVNULL,
                stdout=log_fp,
                stderr=subprocess.STDOUT,
                close_fds=True,
                **win_kwargs,
            )
        finally:
            log_fp.close()

        deadline = t0 + startup_timeout
        while time.time() < deadline:
            if _is_comfyui_ready(opener, base):
                return {"ok": True, "started": True, "pid": proc.pid, "wait_s": round(time.time() - t0, 1)}
            rc = proc.poll()
            if rc is not None:
                tail = _read_log_tail(log_path, log_offset)
                msg = f"ComfyUI 启动后提前退出 (code={rc})：{tail}" if tail else f"ComfyUI 启动后提前退出 (code={rc})"
                return {"ok": False, "started": True, "pid": proc.pid, "error": msg}
            time.sleep(0.5)

        return {"ok": False, "started": True, "pid": proc.pid, "error": f"ComfyUI 静默启动超时（{startup_timeout}s）"}


def _gen_comfyui(local_url: str, req: dict[str, Any], release_info: dict[str, Any], e: Mapping[str, str]) -> dict[str, Any]:
    """ComfyUI API submit + history poll using built-in dual-model templates or caller workflow JSON."""
    base = local_url.rstrip("/")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    autostart_info = _ensure_comfyui_running(opener, base, e)
    if autostart_info.get("started") and not autostart_info.get("ok"):
        return {
            "ok": False,
            "contract_version": CONTRACT_VERSION,
            "job_id": str(req.get("job_id") or ""),
            "provider": "local_gpu",
            "error_type": "local_unreachable",
            "error": _sanitize(str(autostart_info.get("error") or "ComfyUI 静默启动失败"), []),
            "released_local_gpu": True,
            "meta": {"release": release_info, "autostart": autostart_info, "local_kind": "comfyui"},
        }
    try:
        workflow, wf_err, resolved_model = _build_comfyui_workflow(opener, base, req)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        return {
            "ok": False,
            "contract_version": CONTRACT_VERSION,
            "job_id": str(req.get("job_id") or ""),
            "provider": "local_gpu",
            "error_type": "http_error",
            "error": _sanitize(f"ComfyUI HTTP {exc.code}: {body}", []),
            "released_local_gpu": True,
            "meta": {"release": release_info, "autostart": autostart_info, "local_kind": "comfyui"},
        }
    except urllib.error.URLError as exc:
        return {
            "ok": False,
            "contract_version": CONTRACT_VERSION,
            "job_id": str(req.get("job_id") or ""),
            "provider": "local_gpu",
            "error_type": "timeout" if _is_timeout_exc(exc) else "local_unreachable",
            "error": _sanitize(f"无法连接本机 ComfyUI（{base}），请确认 ComfyUI 已启动：{exc}", []),
            "released_local_gpu": True,
            "meta": {"release": release_info, "autostart": autostart_info, "local_kind": "comfyui"},
        }
    except Exception as exc:
        return {
            "ok": False,
            "contract_version": CONTRACT_VERSION,
            "job_id": str(req.get("job_id") or ""),
            "provider": "local_gpu",
            "error_type": "timeout" if _is_timeout_exc(exc) else "local_error",
            "error": _sanitize(repr(exc), []),
            "released_local_gpu": True,
            "meta": {"release": release_info, "autostart": autostart_info, "local_kind": "comfyui"},
        }
    if wf_err or not isinstance(workflow, dict):
        return {
            "ok": False,
            "contract_version": CONTRACT_VERSION,
            "job_id": str(req.get("job_id") or ""),
            "provider": "local_gpu",
            "error_type": "missing_workflow",
            "error": wf_err or "ComfyUI 后端需要在请求中提供 workflow JSON",
            "released_local_gpu": True,
            "meta": {"release": release_info, "autostart": autostart_info, "local_kind": "comfyui"},
        }

    try:
        raw_timeout = int(e.get("HAKOWIRE_VISUAL_COMFYUI_TIMEOUT") or _COMFYUI_DEFAULT_TIMEOUT)
    except ValueError:
        raw_timeout = _COMFYUI_DEFAULT_TIMEOUT
    poll_timeout = max(30, min(1200, raw_timeout))

    try:
        submit = urllib.request.Request(
            f"{base}/prompt",
            data=json.dumps({"prompt": workflow}).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with opener.open(submit, timeout=30) as resp:
            pid = json.loads(resp.read().decode("utf-8")).get("prompt_id")
        if not pid:
            return {"ok": False, "error_type": "bad_response", "error": "ComfyUI 未返回 prompt_id", "released_local_gpu": True, "meta": {"release": release_info, "autostart": autostart_info}}
        deadline = time.time() + poll_timeout
        while time.time() < deadline:
            with opener.open(f"{base}/history/{pid}", timeout=15) as hresp:
                hist = json.loads(hresp.read().decode("utf-8"))
            entry = hist.get(pid)
            if isinstance(entry, dict):
                status_info = entry.get("status") or {}
                if status_info.get("status_str") == "error":
                    return {
                        "ok": False,
                        "contract_version": CONTRACT_VERSION,
                        "job_id": str(req.get("job_id") or ""),
                        "provider": "local_gpu",
                        "model": resolved_model,
                        "error_type": "comfyui_execution_error",
                        "error": _sanitize(f"ComfyUI 执行失败：{status_info.get('messages') or 'unknown error'}", []),
                        "released_local_gpu": True,
                        "meta": {"release": release_info, "autostart": autostart_info, "local_kind": "comfyui", "prompt_id": pid},
                    }
                for node in (entry.get("outputs") or {}).values():
                    images = node.get("images") or []
                    if images:
                        info = images[0]
                        qs = urllib.parse.urlencode({
                            "filename": info.get("filename", ""),
                            "subfolder": info.get("subfolder", ""),
                            "type": info.get("type", "output"),
                        })
                        with opener.open(f"{base}/view?{qs}", timeout=30) as vresp:
                            raw = vresp.read()
                        w, h = _ASPECT_SIZES.get(str(req.get("aspect_ratio") or "square"), (1024, 1024))
                        return {
                            "ok": True,
                            "contract_version": CONTRACT_VERSION,
                            "job_id": str(req.get("job_id") or ""),
                            "provider": "local_gpu",
                            "model": resolved_model,
                            "mime_type": "image/png",
                            "image_b64": base64.b64encode(raw).decode("ascii"),
                            "width": w,
                            "height": h,
                            "released_local_gpu": True,
                            "meta": {"release": release_info, "autostart": autostart_info, "local_kind": "comfyui", "prompt_id": pid},
                        }
            time.sleep(1.5)
        return {"ok": False, "error_type": "timeout", "error": "ComfyUI 生成超时", "released_local_gpu": True, "meta": {"release": release_info, "autostart": autostart_info, "prompt_id": pid}}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        return {
            "ok": False,
            "contract_version": CONTRACT_VERSION,
            "job_id": str(req.get("job_id") or ""),
            "provider": "local_gpu",
            "model": resolved_model,
            "error_type": "http_error",
            "error": _sanitize(f"ComfyUI HTTP {exc.code}: {body}", []),
            "released_local_gpu": True,
            "meta": {"release": release_info, "autostart": autostart_info, "local_kind": "comfyui"},
        }
    except urllib.error.URLError as exc:
        return {
            "ok": False,
            "contract_version": CONTRACT_VERSION,
            "job_id": str(req.get("job_id") or ""),
            "provider": "local_gpu",
            "error_type": "timeout" if _is_timeout_exc(exc) else "local_unreachable",
            "error": _sanitize(f"无法连接本机 ComfyUI（{base}），请确认 ComfyUI 已启动：{exc}", []),
            "released_local_gpu": True,
            "meta": {"release": release_info, "autostart": autostart_info, "local_kind": "comfyui"},
        }
    except Exception as exc:
        return {
            "ok": False,
            "error_type": "timeout" if _is_timeout_exc(exc) else "local_error",
            "error": _sanitize(repr(exc), []),
            "released_local_gpu": True,
            "meta": {"release": release_info, "autostart": autostart_info, "local_kind": "comfyui"},
        }


def _gen_local_gpu(req: dict[str, Any], e: Mapping[str, str]) -> dict[str, Any]:
    release_url = (e.get("HAKOWIRE_VISUAL_GPU_RELEASE_URL") or _LOCAL_GW_RELEASE_DEFAULT).strip()
    release_info = _release_local_gpu(release_url, reason="hakowire-visual-local-gpu")
    local_url = (e.get("HAKOWIRE_VISUAL_LOCAL_URL") or "").strip()
    if not local_url:
        return {
            "ok": False,
            "contract_version": CONTRACT_VERSION,
            "job_id": str(req.get("job_id") or ""),
            "provider": "local_gpu",
            "error_type": "not_configured",
            "error": "缺少 HAKOWIRE_VISUAL_LOCAL_URL（已先触发本机显存互斥释放）",
            "released_local_gpu": True,
            "meta": {"release": release_info},
        }
    local_kind = (req.get("local_kind") or e.get("HAKOWIRE_VISUAL_LOCAL_KIND") or "sdwebui").strip().lower()
    if local_kind == "comfyui":
        return _gen_comfyui(local_url, req, release_info, e)
    return _gen_sdwebui(local_url, req, release_info)


def _gen_mock(req: dict[str, Any]) -> dict[str, Any]:
    aspect = str(req.get("aspect_ratio") or "square")
    dims = {"square": (320, 320), "landscape": (480, 270), "portrait": (270, 480)}.get(aspect, (320, 320))
    seed = int(req.get("seed") if req.get("seed") is not None else 42)
    palettes = [
        ((198, 219, 255), (233, 215, 255)),
        ((255, 224, 214), (255, 240, 200)),
        ((204, 240, 228), (225, 238, 255)),
        ((244, 216, 238), (210, 226, 255)),
    ]
    base_rgb, accent_rgb = palettes[abs(seed) % len(palettes)]
    png_bytes = _make_panel_png(dims[0], dims[1], base_rgb, accent_rgb)
    return {
        "ok": True,
        "contract_version": CONTRACT_VERSION,
        "job_id": str(req.get("job_id") or ""),
        "provider": "mock",
        "model": str(req.get("model") or "mock-png-v1"),
        "mime_type": "image/png",
        "image_b64": base64.b64encode(png_bytes).decode("ascii"),
        "width": dims[0],
        "height": dims[1],
        "released_local_gpu": False,
        "meta": {
            "seed": seed,
            "prompt": _compose_prompt(str(req.get("prompt") or ""), str(req.get("bubble_mode") or "canvas")),
        },
    }


def generate_panel(request: dict[str, Any], *, env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Stateless single-panel generation contract called by Hakowire backend."""
    if not isinstance(request, dict):
        return {"ok": False, "error_type": "invalid_request", "error": "request must be a dict"}
    provider = str(request.get("provider") or "mock").strip().lower()
    e = env if env is not None else os.environ
    if provider == "mock":
        return _gen_mock(request)
    if provider == "openai_compat":
        return _gen_openai_compat(request, e)
    if provider == "gemini":
        return _gen_gemini(request, e)
    if provider == "local_gpu":
        return _gen_local_gpu(request, e)
    return {
        "ok": False,
        "contract_version": CONTRACT_VERSION,
        "error_type": "unknown_provider",
        "error": f"未知视觉后端: {provider}",
    }
