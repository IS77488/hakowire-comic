# 安全策略 / Security Policy

## 设计上的安全边界 / By design

| 项 | 约束 |
|---|---|
| 监听 | 插件不自己监听端口；API 挂在 Hermes 网关的 `/api/plugins/hakowire-comic/*`，仅监听本机回环地址，需登录会话 |
| 工作区隔离 | 按 `HERMES_PROFILE` 隔离：`default` 使用 `~/Documents/hakowire-comic-workspaces/`，非默认 profile 隔离在 `~/Documents/hakowire-comic-workspaces/profiles/<profile>/` |
| 无凭据文件读取 | **不读取 `.env`、`config.yaml` 或 `state.db`**；云端图片 API Key 仅通过进程环境变量显式传入且绝不回显 |
| 本地 GPU 自动拉起 | 默认**关闭**（`HAKOWIRE_VISUAL_LOCAL_AUTOSTART=0`），无任何硬编码本机路径；仅当用户同时显式配置 `AUTOSTART=1` 与 `HAKOWIRE_VISUAL_COMFYUI_DIR` 且目标地址为回环地址时才允许启动 |
| 显存互斥释放 | `HAKOWIRE_VISUAL_GPU_RELEASE_URL` 默认为空；仅在显式配置且主机为回环地址（`127.0.0.1` / `localhost` / `::1`）时才会发送 `POST` 请求 |
| 更新指引 | 通过 Hermes 官方机制更新：`hermes plugins update hakowire-comic` 或在 Hermes Market 界面更新 |

## 插件目录外文件访问说明 / Outside-Folder File Access

| 路径 | 权限 | 用途 |
|---|---|---|
| `~/Documents/hakowire-comic-workspaces/`（或 `profiles/<profile>/` / `HAKOWIRE_COMIC_WORKSPACES_DIR`） | 读 / 写 / 删除（需用户二次确认） | 漫画项目 `draft.json`、`分镜.md` 与 `assets/` 图片（含联动漫画项目） |
| `~/Documents/hakowire-workspaces/[profiles/<profile>/]novel/`（可选） | **只读** | 若用户同时安装了 Hakowire 小说工作台，仅用于列出书目/章号并在用户点击「导入」时读取章节正文生成分镜提示词，绝不写入小说目录 |
| 用户通过 `POST /comic/open-folder` 主动打开的项目目录 | 系统文件管理器打开 | 仅限工作区内的现有漫画项目目录 |
| 用户显式配置的 `HAKOWIRE_VISUAL_COMFYUI_DIR`（默认未配置） | 仅在 `AUTOSTART=1` 时启动 | 可选按需启动本地 ComfyUI 服务并写入 `comfyui_autostart.log` |

## 已知可选环境变量 / Optional Environment Variables

| 变量名 | 默认值 | 说明 |
|---|---|---|
| `HAKOWIRE_COMIC_WORKSPACES_DIR` | 空 | 显式覆盖漫画工作区根目录 |
| `HAKOWIRE_VISUAL_LOCAL_URL` | 空 | 用户已启动的本地 ComfyUI / SD WebUI 地址 |
| `HAKOWIRE_VISUAL_LOCAL_KIND` | `sdwebui` | `comfyui` 或 `sdwebui` |
| `HAKOWIRE_VISUAL_LOCAL_AUTOSTART` | `0` | 设为 `1` 且配置 `COMFYUI_DIR` 时才允许按需启动本机 ComfyUI |
| `HAKOWIRE_VISUAL_COMFYUI_DIR` | 空 | 本机 ComfyUI 安装目录（默认空，无硬编码路径） |
| `HAKOWIRE_VISUAL_GPU_RELEASE_URL` | 空 | 可选回环显存释放端点（仅限 loopback） |
| `HAKOWIRE_VISUAL_OPENAI_API_KEY` | 空 | 可选 OpenAI Images 兼容接口密钥 |
| `HAKOWIRE_VISUAL_OPENAI_BASE_URL` | `https://api.openai.com/v1` | 可选 OpenAI 兼容端点 |
| `HAKOWIRE_VISUAL_GEMINI_API_KEY` / `GEMINI_API_KEY` | 空 | 可选 Google AI Studio Gemini Images 密钥 |
