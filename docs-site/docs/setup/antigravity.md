---
title: Antigravity IDE 集成
description: 在 Google Antigravity IDE 中同时启用 texsys-vscode VSIX 扩展与 stdio MCP 服务，让 AI 智能体通过确定性工具读取诊断并安全预览改图。
related:
  - title: Visual Studio Code 扩展指南
    desc: 了解扩展自带的 LSP 3.17、Design Index 树与 ViewBridge 图形预览能力。
    cta: 查看扩展能力 →
    href: /docs/setup/vscode
  - title: MCP Server 与智能体协作
    desc: 查阅 texsys mcp 暴露的 24 项确定性工程工具与 6 项只读上下文资源。
    cta: 深入 MCP 工具手册 →
    href: /docs/ai-agents/mcp
---

# Antigravity IDE 集成

**Antigravity IDE** 兼容 VS Code 扩展生态并原生支持 **Model Context Protocol（MCP）**。把这两层同时接入同一个工程目录后，你在编辑区内拥有实时诊断高亮、3D/图纸预览与 Schema 补全；在右侧智能体对话里，AI 则会自动通过 `texsys mcp` 获取真实检查结论并在修改源码前向你呈递预览计划。

<DocCallout
  eyebrow="一步同步"
  title="在任何工程目录一键写入双端配置"
  desc="一条 texsys ide sync 命令即可同时生成 .vscode/tasks.json、launch.json 与 mcp.json，无需手工拼接长路径。"
  ctaLabel="查看安全协作闭环 →"
  ctaHref="/docs/ai-agents/plan-and-apply"
/>

## 前置条件

- 已在 Antigravity IDE 中通过 Extensions 面板安装 `texsys-vscode-0.1.1.vsix`（与 [VS Code 扩展指南](/docs/setup/vscode) 共用同一安装包）；
- 本机已安装 `texsys` CLI（建议采用单行脚本全球安装或工程 `.venv/bin/texsys`）。

## 第一步：同步工作区配置与 MCP 声明

在待协作的工程根目录执行：

```bash
texsys ide sync --vscode --mcp -p .
```

该命令会在工作区生成三份标准 JSON 文件（遇到已有文件会安全跳过，需全量重刷可显式加 `--force`）：

- `.vscode/tasks.json`：注入 `texsys check`、`texsys build`、PEX 提取、综合等标准任务；
- `.vscode/launch.json`：预置无界面任务观察与核心求解调试模板；
- `.vscode/mcp.json`：声明标准 `stdio` 方式的 `texsys` MCP Server。

> 图形化桌面客户端启动子进程时有时不会加载交互式 Shell（如 `.zshrc`）里的用户 `PATH`。如果 Antigravity 提示找不到 `texsys` 或 `uv`，请将 `.vscode/mcp.json` 中的 `"command"` 改为绝对路径（如 `/Users/<用户名>/.local/bin/texsys`），并同步填写 Antigravity 设置中的 `"texsys.executablePath"`。

## 第二步：验证扩展与 MCP 双端就绪

1. 在 Antigravity 打开该工程文件夹：左侧活动栏应出现 **`Texsys Design`** 图标，展开即可浏览当前项目的模板母版库与设备实例树。
2. 打开 `src/system.sdl.json`，悬停任意组件或端口，确认 LSP 悬停提示与 JSON Schema 自动补全已工作。
3. 打开 Antigravity 智能体面板，询问一条无需改盘的只读指令：

   > _“调用 TexSys MCP 检查当前工程的基础清单、任务目录以及是否存在 Tier 1~3 报错。”_

4. 观察智能体是否按顺序调用 `texsys_project_info`、`texsys_list_tasks` 与 `texsys_diagnostics`（说明 MCP 工具通道已完全打通）。

## 第三步：推荐的日常人机协作工作流

在 Antigravity 里用好 TexSys 的秘诀是**把“探索、算账与计划起草”交给智能体，把“预览确认与最终签核”留给自己**：

1. **只读定位问题**：遇到检查或仿真未通过，直接让智能体运行 `texsys_diagnostics` 与 `texsys_pex_status` 汇总根因，并点选它返回的源码行号跳回问题现场；
2. **计划式安全改参（`plan` → 确认 → `apply`）**：要求调整设备规格或连接时，让智能体先调用 `texsys_design_plan` 输出绑定输入修订的计划摘要；你核对影响后再指示它调用 `texsys_design_apply` 写入 `src/`；
3. **直观验图与提交前语义 Diff**：写入完成后，一边在 `Texsys Engineering Preview` 自定义标签页中查看重新生成的 `.svg` 或 `.usda` 三维场景，一边让智能体调用 `texsys_run_task` 与 `texsys_semantic_diff` 汇总前后功耗、压降与连接指标变化，最后走常规 Git 提交。

## 常见问题排查

- **扩展已安装但 `texsys_design_apply` 提示文件版本冲突被拒绝**：这是防漂移保护机制生效——说明在智能体生成 `plan` 与你点击确认之间，文件被编辑器自动保存或人为改动过。让智能体重新读取并重新生成一份 `plan` 即可，不会盲目覆盖你的修改。
- **只需要纯 MCP 对话、不想装扩展可不可以**：完全可以。`texsys mcp` 独立运行于 Python/CLI 内核中，只要工作区配置了 `.vscode/mcp.json` 或在宿主的全局 MCP 设置里注册了 `texsys mcp -p <项目目录>` 即可使用全部 24 项确定性工程工具与 6 项只读上下文资源。

## 下一步

- 逐项了解 24 个 MCP 工具与 6 个只读资源：[MCP Server 与智能体协作](/docs/ai-agents/mcp)
- 掌握安全修改的完整四步机制：[计划式安全改图指南](/docs/ai-agents/plan-and-apply)
- 查看其它编辑器（Neovim / Helix / Zed 等）如何接入：[其他编辑器与 LSP / ACP](/docs/setup/other-editors)
