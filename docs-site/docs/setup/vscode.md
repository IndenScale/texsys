---
title: Visual Studio Code 扩展指南
description: 在 VS Code 中安装 texsys-vscode 扩展，获得 LSP 3.17 双锚定诊断、PEX 内联提示、Schema 补全、标准任务与 ViewBridge 图形预览。
related:
  - title: Antigravity IDE 集成
    desc: 在 Antigravity 中同时打通 VSIX 扩展界面与 MCP 智能体安全协作。
    cta: 查看 Antigravity 指南 →
    href: /docs/setup/antigravity
  - title: 计划式安全改图指南
    desc: 了解智能体如何在读取基线后通过 plan → apply 安全落盘修改。
    cta: 阅读协作闭环 →
    href: /docs/ai-agents/plan-and-apply
---

# Visual Studio Code 扩展指南

**`texsys-vscode`（v0.1.1）** 是 TexSys 官方提供的轻量化 VS Code 协议客户端。它把底层确定性内核的语言检查、设计索引树、三维/图纸预览、可视化布局编辑与标准任务直接融入你每天使用的 VS Code 窗口——无需切换软件，所有逻辑依然由本机 `texsys` CLI 唯一承载。

<DocCallout
  eyebrow="下载安装包"
  title="获取 texsys-vscode-0.1.1.vsix"
  desc="从下载中心获取最新构建的扩展包，要求 VS Code 1.90.0 或更高版本，并在本机可调用 texsys CLI。"
  ctaLabel="前往下载 VSIX →"
  ctaHref="/download"
/>

## 前置条件与安装步骤

1. 确保本机已安装可用的 `texsys` 命令（通过单行安装脚本或源码仓库内的 `uv run --locked texsys`）；
2. 从[下载中心](/download)下载 `texsys-vscode-0.1.1.vsix`，然后在终端安装：

   ```bash
   code --install-extension texsys-vscode-0.1.1.vsix
   ```

   （也可以在 VS Code 扩展视图右上角菜单 `...` 中选择 `Install from VSIX...`。）

3. 打开包含 `texsys.toml` 的工程根目录，扩展会在检测到清单文件时自动激活。

## 扩展内置的核心能力

| 集成入口                       | 实现细节                                                                                                               | 为你节省什么工作                                                 |
| :----------------------------- | :--------------------------------------------------------------------------------------------------------------------- | :--------------------------------------------------------------- |
| **LSP 3.17 语言服务**          | 启动 `texsys lsp`，提供实时双锚定诊断波浪线、悬停文档、跳转定义、补全、文档符号                                        | 保存与编辑期间即时抓出 `S001` / `L001~L015` / `PEX` 错误与预算项 |
| **PEX Hints 与快速修复**       | 在布局/路由文件旁展示 PEX 实测反注 Inlay Hints、CodeLens 与 `F001` 一键规范格式化操作                                  | 不用切终端翻报告，直接在 JSON 行内看清实测压降/线长占用比例      |
| **5 份 JSON Schema**           | 自动为 `*.sdl.json`、`*.placement.json`、`*.routing.json`、`*.intent.json`、`*.ir.json` 校验                           | 写字段名时即时自动补全与类型提示，避免拼写错漏                   |
| **活动栏 Texsys Design**       | 左侧新增 `Texsys Design` 图标，提供「Template Library」与「Project Instances」双树视图                                 | 按专业与组合层级快速浏览所有模板模块与设备实例并跳转源码         |
| **ViewBridge 自定义预览**      | 为 `.usda` / `.drawio` / `.svg` 提供 `Texsys Engineering Preview`，为 `.placement.json` 提供布局编辑器与机柜规划工作台 | 直接在 VS Code 标签页旋转检查 3D 模型、同源图纸与机柜排布        |
| **标准任务与 Problem Matcher** | 注册 `type: "texsys"` 任务类型与 `texsys` 诊断匹配器，串联 `texsys run --list` 与状态输出                              | 报错输出直接点击跳转对应文件行列，与 VS Code 原生终端无缝打通    |

## 同步工作区配置与可用命令

打开目标工程后，在终端运行一次配置同步命令（或直接在命令面板运行 **`Texsys: Sync VS Code Tasks, Launch & MCP Configs`**），即可在 `.vscode/` 下生成标准的 `tasks.json` 与 `launch.json`（追加 `--mcp` 可同时生成 `.vscode/mcp.json`）：

```bash
texsys ide sync --vscode --mcp -p .
```

日常高频使用的 7 条命令面板（`Cmd+Shift+P` / `Ctrl+Shift+P`）指令如下：

- `Texsys: Run Verification / Build Task`（`texsys.runTask`）— 列出 `texsys run --list` 发现的工程任务并执行
- `Texsys: Refresh Dual-Anchored Diagnostics`（`texsys.refreshDiagnostics`）— 全量刷新 Tier 1 / 2 / 3 诊断
- `Texsys: Sync VS Code Tasks, Launch & MCP Configs`（`texsys.syncIdeConfigs`）— 同步标准工作区 JSON 配置
- `Texsys: Export SARIF 2.1.0 Diagnostics`（`texsys.exportSarif`）— 一键导出标准 SARIF 2.1.0 审查报告
- `Texsys: Show Engineering Semantic Diff (vs HEAD)`（`texsys.semanticDiff`）— 对比当前修改与 Git `HEAD` 的工程语义差异
- `Texsys: Refresh Template Library & Instances`（`texsys.refreshDesignIndex`）— 刷新母版库与项目实例设计索引
- `Texsys: Open Rack Planner Workbench`（`texsys.openRackPlanner`）— 打开机柜安装规划交互视图

## 扩展设置项（`settings.json`）

打开 VS Code 设置搜索 `Texsys`，可配置两项核心参数：

```json
{
  "texsys.executablePath": "",
  "texsys.enableLsp": true
}
```

- **`texsys.executablePath`**：当系统存在多个环境，或图形界面进程无法自动拾取 Shell 中的 `texsys` 时，在此填入 `texsys` 可执行文件的绝对路径（留空时自动按 `.venv/bin/texsys` → `PATH` → `uv run texsys` 顺序解析）。
- **`texsys.enableLsp`**：是否启用 `texsys lsp`（默认 `true`），提供实时诊断、悬停、PEX 内联提示与 CodeLens。

## 常见问题排查

- **活动栏没有出现 Texsys Design 图标或 LSP 无反应**：检查当前打开文件夹的根目录是否存在 `texsys.toml`；若是多根工作区，确保工程根目录包含在已打开的 workspace folder 内，并在 Output 面板检查 `texsys.executablePath` 是否能被图形窗口执行到。
- **双击 `.usda` 或 `.placement.json` 打开了纯文本而不是图形视图**：在文件上右键选择 `Open With...`，即可在纯文本编辑器与 `Texsys Engineering Preview` / `Texsys Layout Editor` 之间随时切换并设为默认。

## 下一步

- 如果团队主力用 Antigravity IDE 进行人机协同改图：[Antigravity IDE 集成](/docs/setup/antigravity)
- 详细了解工作区配置文件字段及热键配合：[texsys.toml 与工作区配置参考](/docs/reference/manifest)
- 了解更多编辑智能提示特性：[编辑 SDL 与智能辅助](/docs/studio/editing-and-lsp)
