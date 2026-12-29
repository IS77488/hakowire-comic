# Hakowire Comic

**1.0.0** · Plugin ID `hakowire-comic` · MIT · Standalone comic storyboard workbench for Hermes Desktop.

- **2×2 4-koma & 1×N Strip Canvas**: horizontal/vertical CJK text layout and clean PNG export.
- **Interactive Speech Bubbles**: drag to move, drag tail tip, drag bottom-right corner to resize, one-click auto-fit; selection outlines and handles are stripped on export.
- **Series / Folder Management**: create empty groups, rename/dissolve groups, quick-move comics between groups, search/filter, and collapsible folders.
- **Async Generation Queue**: non-blocking single-panel and serial batch generation with live polling, pause/resume, and sticky backend/model selection.
- **Built-in Stateless Visual Adapter**: ships with zero-cost `mock` backend plus optional ComfyUI (`anima-v1.1` & `qwen-image-2.1-turbo` templates), SD WebUI, OpenAI-compatible Images, and Gemini Images.

## Updating

```bash
hermes plugins update hakowire-comic
```

or update directly from the Hermes Market UI.

## Security & Outside-Folder Access

See [SECURITY.md](SECURITY.md). All external subprocess auto-launch and loopback GPU release hooks are strictly opt-in and disabled by default. Workspaces are isolated per `HERMES_PROFILE`.
