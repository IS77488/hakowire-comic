# Changelog

## 1.0.0 (2026-12-30)

- Initial standalone release extracted from the Hakowire suite for clean Hermes Market review.
- Added `2×2` 4-koma and `1×N` (1–12 panels) Canvas storyboard studio with clean PNG export.
- Added series/folder management: create empty groups, inline rename/dissolve, quick move per card, search filter, and collapsible folders.
- Added interactive speech bubbles: move with synced tail, draggable tail tip handle, bottom-right resize handle, corner-safe defaults, one-click auto-fit, and headroom prompt guidance.
- Added non-blocking async single-panel and serial batch generation with live 1.5s polling, pause/resume, sticky backend/model selection, open-folder, and 2-step project delete.
- Built-in stateless `visual_adapter.py` supporting `mock`, ComfyUI (`anima-v1.1` & `qwen-image-2.1-turbo` templates), SD WebUI, OpenAI-compatible Images, and Gemini Images.
- Enforced Market-safe defaults: `HERMES_PROFILE` workspace isolation, no `.env`/`config.yaml`/`state.db` reads, `HAKOWIRE_VISUAL_LOCAL_AUTOSTART=0` by default, empty default `COMFYUI_DIR` and loopback-only `GPU_RELEASE_URL`.
