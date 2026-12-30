# Hakowire Comic

**1.0.0** · 插件 ID `hakowire-comic` · MIT · [英文说明](README.en.md) · [详细使用手册](docs/usage-guide.md) · [安全策略](SECURITY.md) · [更新日志](CHANGELOG.md)

**Hakowire Comic** 是面向 Hermes Desktop 的**无头漫画分镜扩展插件**（不占独立侧边栏入口），内置无状态多后端视觉适配器；启用后自动挂载到 **Hakowire 写作台** 内部，通过顶部「写作 / 漫画」一键切换。

> **配套插件**：[Hakowire 小说写作台](https://github.com/IS77488/hakowire)（长篇写作、大纲与世界观工作台，提供统一侧边栏入口 `/hakowire`）。两者代码与仓库完全独立；同 profile 安装后可**只读**导入小说章节到分镜提示词，并在写作台底部复用常驻对话栏。

![Hakowire Comic Workbench](assets/screenshot-comic.png)

## 核心特性

- **双版式 Canvas 排版**：支持 `2×2` 四格漫画与 `1×N`（1–12 格）条漫，自动计算横排居中 / 竖排从右向左中文断行，支持 `适应 / 75% / 100%` 缩放与无边框纯净 PNG 导出。
- **系列文件夹管理**：左侧支持创建空分组（`+ 分组`）、inline 重命名或解散分组、卡片一键调整所属分组、关键词筛选与文件夹折叠。
- **可拖拽与自适应气泡**：支持 `dialogue / narration / shout / cloud / sfx` 多种样式；直接拖拽气泡位置、拖拽紫色尾尖手柄、拖拽右下角缩放手柄，或一键点击「自适应大小」。导出 PNG 时自动剔除选中框与手柄。
- **异步队列与断点续跑**：单格异步生成与串行「逐格生成」每 1.5s 自动轮询刷新进度，彻底避开桌面端 30s IPC 请求超时；支持暂停/继续、后端与模型记忆（不再跳回 Mock）。
- **内置多后端视觉适配器**：默认内置零成本 `mock` 测试后端，无需任何 Key 即可完整体验排版与导出；按需可选接入本地 ComfyUI、SD WebUI、OpenAI Images 兼容接口或 Gemini Images。
- **与 Hakowire 小说台无耦合联动（可选）**：同 profile 下自动**只读**发现小说书目与章节（`GET /comic/novel-books`），支持一键导入章节段落到分镜提示词（`POST /comic/import-from-chapter`）并点击跳回小说台（`/hakowire`），绝不写入小说目录。
- **严谨的数据与并发模型**：以 `draft.json` 为单一事实来源（原子写入 + `revision` 乐观锁），同步生成人类可读的 `分镜.md`；重绘保留旧图资产，进程中断自动标记为 `interrupted` 且不会自动重发付费请求。

## 快速开始

1. 确保同时启用 **Hakowire** 与 **Hakowire Comic**，在 Hermes Desktop 侧边栏打开 **写作台**，点击顶部 **「漫画」** 切换进入（或命令面板执行 `打开 Hakowire 漫画视图` / 输入 `/comic`）。
2. 点击左侧 **「+ 新建」** 创建第一个漫画项目（可选填写「系列 / 文件夹」）。
3. 在右侧属性栏填写画面提示词、选择生图后端与模型（零成本测试选 `mock`），点击 **「生成此格」** 或工具栏 **「逐格生成」**。
4. 生成完成后点击 **「添加气泡」**，在画布上拖拽排版或点「自适应大小」，最后点击 **「导出 PNG」**。

## 后端配置说明（全部可选）

所有配置均通过环境变量传入，本插件**绝不直接读取 `.env`、`config.yaml` 或 `state.db`**。

| 后端 | 环境变量 | 说明 |
|---|---|---|
| `mock`（默认） | 无需配置 | 零成本纯标准库生成测试图，用于验证排版、气泡与导出 |
| 本地 ComfyUI | `HAKOWIRE_VISUAL_LOCAL_URL`、`HAKOWIRE_VISUAL_LOCAL_KIND=comfyui` | 内置 `anima-v1.1` 与 `qwen-image-2.1-turbo` 两套工作流模板 |
| 本地 SD WebUI | `HAKOWIRE_VISUAL_LOCAL_URL`、`HAKOWIRE_VISUAL_LOCAL_KIND=sdwebui` | 对接 `/sdapi/v1/txt2img` |
| 按需自启 ComfyUI | `HAKOWIRE_VISUAL_LOCAL_AUTOSTART=1`、`HAKOWIRE_VISUAL_COMFYUI_DIR` | **默认关闭（`0`）**；仅在显式开启且目标为 loopback 时触发 |
| 显存互斥释放 | `HAKOWIRE_VISUAL_GPU_RELEASE_URL` | **默认空**；仅限 loopback 地址（如本地 LLM 释放端点） |
| OpenAI 兼容接口 | `HAKOWIRE_VISUAL_OPENAI_API_KEY`、`HAKOWIRE_VISUAL_OPENAI_BASE_URL` | 支持 OpenAI / 硅基流动 / 兼容 `/images/generations` 服务 |
| Gemini Images | `HAKOWIRE_VISUAL_GEMINI_API_KEY`（或 `GEMINI_API_KEY`） | 支持 Google AI Studio 图像生成 |

> 完整参数与安全边界见 [SECURITY.md](SECURITY.md) 与 [docs/usage-guide.md](docs/usage-guide.md)。

## Agent 工具与命令

- 工具：`hakowire_comic`（受控读写，支持 `list` / `create` / `read` / `update_panel` / `add_bubble` / `set_characters` / `set_series` / `rename_series`）
- 命令：`/comic`

## 工作区目录与隔离

工作区按 `HERMES_PROFILE` 严格隔离：
- 默认 profile：`~/Documents/hakowire-comic-workspaces/`
- 命名 profile：`~/Documents/hakowire-comic-workspaces/profiles/<profile>/`
- 可通过 `HAKOWIRE_COMIC_WORKSPACES_DIR` 显式覆盖

每个项目目录结构如下：

```text
comics/<comic_id>/
├── draft.json       # 权威状态文件（含 revision 并发校验）
├── 分镜.md           # 自动同步的可读分镜摘要
└── assets/          # 各格成图与参考图资产（重绘不删旧图）
```

## 更新与测试

通过 Hermes 官方插件机制更新：

```bash
hermes plugins update hakowire-comic
```

本地开发验证：

```bash
python scripts/build-desktop.py --check
pytest tests/test_comic_plugin.py -v
```

## 许可证

[MIT License](LICENSE) © 2026 IS77488
