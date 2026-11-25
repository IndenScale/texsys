---
title: VS Code / Antigravity 扩展
description: 通过极薄协议客户端 texsys-vscode 或零扩展标准配置，在 VS Code 与 Antigravity IDE 中无缝使用 TexSys 工程能力。
---

# VS Code / Antigravity 扩展（`texsys-vscode`）

如果你习惯在 **Visual Studio Code**、**Antigravity IDE** 或兼容 Open VSX 的编辑器中工作，可以直接安装扩展 `texsys-vscode`，或通过 `texsys ide sync` 生成标准工作区配置。

扩展本身不包含独立的工程计算逻辑，所有检查、图纸编译与仿真都在底层调用同一套无界面 `texsys` 内核，保证结果与桌面端及命令行一致（协议详情见[跨宿主互操作协议总览](/docs/ai-agents/protocols)）。

## 扩展提供的四大协议能力

1. **LSP 3.17 智能语言前端**：后台拉起 `texsys lsp`，提供 Tier 1（编辑态）、Tier 2（保存态）与 Tier 3（构建 / PEX / DRC 产物）双锚定诊断、Hover 悬浮窗（含 PEX 提取反注数值）、定义跳转、补全、文档符号大纲、CodeAction 与 PEX 预算 InlayHint。
2. **原生任务与语义差异（`TaskProvider`）**：对接 `texsys run --list --json`，在「运行任务」面板列出检查、构建、PEX、SysDA 与仿真项（带 `$texsys` Problem Matcher），并提供 `Texsys: Show Engineering Semantic Diff (vs HEAD)` 语义对比命令；Python 求解器源码调试通过 `texsys ide sync --vscode` 生成标准 `debugpy` 配置，仿真可观测性由结构化轨迹证据与 `ViewBridge` 视图提供。
3. **JSON Schema 与 MCP 自动注册**：内置 5 份 Draft 2020-12 Schema 自动校验 `*.sdl.json`、`*.placement.json`、`*.routing.json`、`*.intent.json` 与 `*.ir.json`；在支持的宿主中自动发现并注册 `texsys mcp`。
4. **ViewBridge 跨宿主工程视图**：提供侧栏 **Template Library** 与 **Project Instances** 树视图、`.usda` / `.drawio` / `.svg` 工程预览器（点击 3D 构件跳回源码）、`.placement.json` 可编辑布局器以及兼容的机柜规划工作台。

## 下载与安装 `v0.1.1` VSIX

- **安装包文件**：`texsys-vscode-0.1.1.vsix`（`659 KB`，适配 `vscode ^1.90.0`）
- **SHA-256**：`a775337939e931356c7eb4738d6e1d08911bd722a76a3603ba843af69526fbe9`

在 [下载中心](/download) 获取 `.vsix` 文件后，执行以下命令安装：

```bash
code --install-extension texsys-vscode-0.1.1.vsix
```

扩展安装完成后，需确保当前项目或系统环境中可执行 `texsys`（默认优先查找 `.venv/bin/texsys`、`PATH` 中的 `texsys` 或 `uv run texsys`，也可在设置 `texsys.executablePath` 中手动指定）。

## 零扩展接入方案（不装插件也可用）

在受限或只允许标准配置文件的环境中，直接在工程根目录运行：

```bash
uv run --locked texsys ide sync --vscode --mcp -p <你的项目目录>
```

命令会生成纯标准 `type: "shell"` 的 `.vscode/tasks.json`、标准 `debugpy` 的 `.vscode/launch.json` 与 `.vscode/mcp.json`，零专用插件即可跑通检查并送入原生 Problems 面板。详情请参阅 [VS Code / Antigravity 集成指南](/docs/setup/ide-integration)。
