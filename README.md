# Hakowire Comic

**1.0.0** · 插件 ID `hakowire-comic` · MIT · 独立漫画分镜工作台（Hermes Desktop 插件）

- **2×2 四格 / 1×N 条漫 Canvas 排版**：支持横排居中与竖排从右向左中文断行、导出合成 PNG。
- **可拖拽气泡**：支持拖动位置、拖动尾尖、拖动右下角缩放手柄、一键「自适应大小」，导出时自动隐藏选中框与手柄。
- **系列文件夹收纳**：支持创建新分组、重命名/解散分组、卡片一键调整分组、筛选与折叠。
- **异步生图队列**：单格异步生成与串行逐格生成（每 1.5s 自动轮询），不受桌面端 30s 请求超时限制；支持暂停/继续与后端/模型记忆。
- **内置无状态视觉适配器**：默认提供零成本 `mock` 后端，可选接入本地 ComfyUI（含 `anima-v1.1` 与 `qwen-image-2.1-turbo` 工作流模板）、SD WebUI、OpenAI Images 兼容接口或 Gemini Images。

## 安装与更新

通过 Hermes 官方插件机制更新：

```bash
hermes plugins update hakowire-comic
```

或在 Hermes Market 界面点击更新。

## 安全与目录外访问

详见 [SECURITY.md](SECURITY.md)。本插件默认不启动任何外部进程、不读取 `.env` / `config.yaml` / `state.db`、工作区按 `HERMES_PROFILE` 严格隔离。
