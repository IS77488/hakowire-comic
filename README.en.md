# Hakowire Comic

**1.0.0** · Plugin ID `hakowire-comic` · MIT · [中文说明](README.md) · [Usage Guide (ZH)](docs/usage-guide.md) · [Security Policy](SECURITY.md) · [Changelog](CHANGELOG.md)

**Hakowire Comic** is a **headless comic storyboard extension plugin** for Hermes Desktop (no separate sidebar entry) with a built-in stateless multi-backend image adapter. When enabled, it mounts inside the **Hakowire** workbench via the top **写作 / 漫画** switcher.

> **Companion Plugin**: [Hakowire Novel Workbench](https://github.com/IS77488/hakowire) (long-form novel writing, outline, and world-building studio providing the unified `/hakowire` sidebar entry). Both plugins remain separate repositories; when installed in the same `HERMES_PROFILE`, Hakowire Comic can optionally **read** novel chapters for one-click storyboard import.

![Hakowire Comic Workbench](assets/screenshot-comic.png)

## Highlights

- **Dual-Layout Canvas**: supports `2×2` 4-koma grids and `1×N` (1–12 panels) vertical strips with horizontal/vertical CJK text wrapping, `Fit / 75% / 100%` zoom, and clean PNG export.
- **Series / Folder Management**: create empty folders (`+ 分组`), rename or dissolve folders inline, quick-move any project between folders, search/filter, and collapse groups.
- **Interactive Speech Bubbles**: supports `speech`, `narration`, `shout`, `cloud`, and `sfx` styles; drag to move, drag the tail tip, drag the bottom-right corner handle to resize, or click **Auto-fit**. Selection outlines and handles are stripped automatically during PNG export.
- **Async Generation Queue**: non-blocking single-panel and serial batch generation with 1.5s live polling (avoids desktop 30s IPC timeouts), pause/resume, and sticky backend/model selection across panels.
- **Built-in Stateless Visual Adapter**: ships with a zero-cost `mock` backend out of the box, plus optional ComfyUI (`anima-v1.1` & `qwen-image-2.1-turbo` workflow templates), SD WebUI, OpenAI-compatible Images, and Gemini Images.
- **Optional Read-Only Novel Linkage**: automatically discovers books and chapters from the sibling `hakowire` novel workspace (same `HERMES_PROFILE`, strictly read-only) for one-click chapter import and jump-back navigation to `/hakowire`.
- **Safe State Machine**: `draft.json` is the single source of truth with atomic writes and `revision` optimistic concurrency control; redraws preserve prior assets, and interrupted jobs never auto-retry paid API calls.

## Quick Start

1. Enable both **Hakowire** and **Hakowire Comic**, open **写作台** from the Hermes Desktop sidebar, and switch to **漫画** in the top bar (or run `/comic`).
2. Click **+ 新建** to create a project (optionally assign a series/folder).
3. Enter a panel prompt, pick a backend/model (`mock` requires no setup), and click **生成此格** or **逐格生成**.
4. Add and arrange speech bubbles on the canvas, then click **导出 PNG**.

## Optional Backend Configuration

Hakowire Comic **never reads `.env`, `config.yaml`, or `state.db`**. All optional backend settings are passed strictly via process environment variables:

| Backend | Environment Variables | Notes |
|---|---|---|
| `mock` (default) | None | Zero-cost pure-stdlib PNG generator for layout tests |
| Local ComfyUI | `HAKOWIRE_VISUAL_LOCAL_URL`, `HAKOWIRE_VISUAL_LOCAL_KIND=comfyui` | Built-in `anima-v1.1` & `qwen-image-2.1-turbo` templates |
| Local SD WebUI | `HAKOWIRE_VISUAL_LOCAL_URL`, `HAKOWIRE_VISUAL_LOCAL_KIND=sdwebui` | Calls `/sdapi/v1/txt2img` |
| Opt-in ComfyUI Auto-Launch | `HAKOWIRE_VISUAL_LOCAL_AUTOSTART=1`, `HAKOWIRE_VISUAL_COMFYUI_DIR` | **Disabled (`0`) by default**; loopback-only |
| Loopback GPU Release Hook | `HAKOWIRE_VISUAL_GPU_RELEASE_URL` | **Empty by default**; strictly loopback-only |
| OpenAI-Compatible Images | `HAKOWIRE_VISUAL_OPENAI_API_KEY`, `HAKOWIRE_VISUAL_OPENAI_BASE_URL` | Supports OpenAI and compatible `/images/generations` endpoints |
| Gemini Images | `HAKOWIRE_VISUAL_GEMINI_API_KEY` (or `GEMINI_API_KEY`) | Google AI Studio image generation |

See [SECURITY.md](SECURITY.md) for the complete outside-folder access table and security boundaries.

## Agent Tool & Command

- Tool: `hakowire_comic` (`list`, `create`, `read`, `update_panel`, `add_bubble`, `set_characters`, `set_series`, `rename_series`)
- Command: `/comic`

## Workspace Isolation

Workspaces are isolated per `HERMES_PROFILE`:
- Default profile: `~/Documents/hakowire-comic-workspaces/`
- Named profile: `~/Documents/hakowire-comic-workspaces/profiles/<profile>/`
- Explicit override: `HAKOWIRE_COMIC_WORKSPACES_DIR`

## Updating & Tests

```bash
hermes plugins update hakowire-comic
python scripts/build-desktop.py --check
pytest tests/test_comic_plugin.py -v
```

## License

[MIT License](LICENSE) © 2026 IS77488
