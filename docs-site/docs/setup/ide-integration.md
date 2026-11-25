---
title: IDE 扩展概览
description: 在 VS Code、Antigravity IDE 与支持 LSP 3.17 的第三方编辑器中接入 texsys 实时检查、任务同步、MCP 与三维预览。
related:
  - title: Visual Studio Code 扩展指南
    desc: 查看 texsys-vscode v0.1.1 的 7 条命令、5 份 Schema 与自定义预览。
    cta: 查看 VS Code 指南 →
    href: /docs/setup/vscode
  - title: Antigravity IDE 集成
    desc: 同时配置 VSIX 扩展与 MCP 工具，在对话框里安全协作改图。
    cta: 查看 Antigravity 指南 →
    href: /docs/setup/antigravity
---

# IDE 扩展概览

如果你习惯留在自己常用的 **VS Code**、**Antigravity IDE**、**Neovim** 或 **Zed** 里工作，无需更换编辑器——TexSys 通过标准 VSIX 扩展 `texsys-vscode` 与无界面开放协议 `texsys lsp` / `texsys mcp` 把底层确定性能力接入你的常用环境，并与桌面端共用同一份内核与任务契约。

<DocCallout
  eyebrow="选你的常用宿主"
  title="在现有编辑器里直接获得实时报错与 3D 预览"
  desc="从下载中心获取 texsys-vscode-0.1.1.vsix，或在任意项目执行 texsys ide sync --vscode --mcp -p . 同步标准工作区配置。"
  ctaLabel="前往下载扩展安装包 →"
  ctaHref="/download"
/>

## 按宿主选择集成指南

<CapabilityGrid
  :columns="3"
  :items="[
    {
      tag: 'VSIX 扩展',
      title: 'Visual Studio Code',
      desc: 'LSP 3.17 实时诊断、PEX 内联提示、Design Index 侧栏与 .usda/.svg 预览。',
      href: '/docs/setup/vscode',
    },
    {
      tag: 'VSIX + MCP',
      title: 'Antigravity IDE',
      desc: '一键同步 tasks/mcp 配置，将扩展界面与智能体 plan/apply 安全护栏打通。',
      href: '/docs/setup/antigravity',
    },
    {
      tag: 'LSP 3.17 + Schema',
      title: '其他编辑器与 LSP / ACP',
      desc: '面向 Neovim、Zed、Helix 等客户端接入 texsys lsp（stdio）与 JSON Schema。',
      href: '/docs/setup/other-editors',
    },
  ]"
/>

## 两种接入深度对比

| 能力项                         | 安装 `texsys-vscode` 扩展（推荐）                       | 零扩展模式（`texsys ide sync --vscode`）                   |
| :----------------------------- | :------------------------------------------------------ | :--------------------------------------------------------- |
| **工程检查与任务运行**         | 原生任务目录自动查询 `texsys run --list`                | 生成纯标准 `type: "shell"` `.vscode/tasks.json`            |
| **问题面板定位（Problems）**   | 实时 Tier 1 / 2 / 3 双锚定报错与警告                    | 通过内嵌 `$texsys` Problem Matcher 解析 CLI 输出           |
| **悬停参数 / 跳转 / 行内提示** | 完整支持（悬停看参数出处，行内显示 PEX 提取与预算裕量） | 仅基础 JSON Schema 校验与补全                              |
| **源码调试与仿真观测**         | 标准 `debugpy` 调试求解器 + 波形/场预览视图             | 标准 `debugpy`（`module: "texsys"`）+ 结构化轨迹与证据报告 |
| **3D OpenUSD / 图纸 / 布局器** | 内置跨宿主 3D 预览器与 `.placement.json` 可视化布局器   | 打开原始文本或外部预览                                     |
| **AI MCP 工具**                | 支持兼容宿主自动发现并注册 `texsys mcp`                 | 加 `--mcp` 参数自动生成标准 `.vscode/mcp.json`             |

## 安装与同步工作区（分步）

1. **确认本机已安装 `texsys` CLI**：在终端运行 `texsys --version`，确认能正常输出版本号（如尚未安装，前往[快速入门](/docs/?tab=cli)执行单行安装）。
2. **安装扩展包（如采用扩展模式）**：从[下载中心](/download)下载 `texsys-vscode-0.1.1.vsix`，然后运行：

   ```bash
   code --install-extension texsys-vscode-0.1.1.vsix
   ```

   在 Antigravity IDE 或图形界面中，也可按 `Cmd + Shift + X`（Windows/Linux 为 `Ctrl + Shift + X`）打开扩展侧栏，点击右上角 `···` 选择 **「从 VSIX 安装...」**。

3. **一键同步工作区标准任务、调试与 MCP 配置**（扩展模式与零扩展模式均可运行）：

   ```bash
   texsys ide sync --vscode --mcp --github-actions -p <项目目录>
   ```

   - 默认**不会覆盖**你已经手改过的文件，仅当明确传入 `--force` 时才刷新覆盖；
   - 生成的 `.vscode/tasks.json` 与 `.vscode/launch.json` 与 **Tex Studio 桌面端** 双向兼容，团队里不同成员用不同工具打开同一份仓库都能立刻运行一致任务。

## 编辑器内日常工作流

安装好扩展并打开包含 `texsys.toml` 的工程目录后，日常高频操作如下：

- **输入与保存瞬间抓错**：编辑 `*.sdl.json` 等源文件时，端口错接、缺少字段或依赖漂移会在编辑区直接画出波浪线，并在底部「问题（Problems）」面板附带规范条款与实体路径定位。
- **悬停与行内预算提示（Hover & InlayHint）**：鼠标悬停在设备实例或管道参数上即可看到完整工程摘要与数据来源；跑过 PEX 后，源码字段旁会自动显示实际提取管长与压降裕量。
- **一眼看清工程语义变化**：按 `Cmd + Shift + P`（Windows/Linux 为 `Ctrl + Shift + P`）运行 `Texsys: Show Engineering Semantic Diff (vs HEAD)`，直接汇总本次改图增加了多少功耗、移动了哪几台机柜。
- **直接在侧栏预览 3D / 图纸 / 编辑布局**：右键资源管理器中的任意 `.usda`、`.drawio`、`.svg` 或 `.placement.json` 文件，选择 **Open With...**：
  - 选择 **Texsys Engineering Preview**：打开交互式三维场景（支持 CAE 色标叠加与点击构件跳回源码）或矢量图纸预览，源文件保存后热更新；
  - 选择 **Texsys Layout Editor**：可视化拖放调整设备或机柜位置，与源码共享缓冲区和 `Undo/Redo`，拖动生成器产物时自动写入 `detached_from` 脱离标记。

## 扩展设置与命令面板速查

如需自定义内核路径或启停语言服务，可在工作区 `.vscode/settings.json` 中配置：

```json
{
  "texsys.executablePath": "/Users/yourname/.local/bin/texsys",
  "texsys.enableLsp": true
}
```

- `texsys.executablePath`：显式指定 `texsys` 可执行文件路径。留空时按 `.venv/bin/texsys` → 系统 `PATH` 中的 `texsys` → `uv run texsys` 顺序自动解析。
- `texsys.enableLsp`：是否启用语言服务实时诊断与补全（默认 `true`）。

按 `Cmd + Shift + P` / `Ctrl + Shift + P` 在命令面板中可直接调用的核心命令：

- `Texsys: Run Verification / Build Task` — 选择并运行当前工程检查、构建或仿真任务
- `Texsys: Refresh Dual-Anchored Diagnostics` — 手动全量刷新三级双锚定诊断
- `Texsys: Sync VS Code Tasks, Launch & MCP Configs` — 同步生成工作区标准任务与 MCP 配置
- `Texsys: Export SARIF 2.1.0 Diagnostics` — 导出标准 SARIF 审查报告
- `Texsys: Show Engineering Semantic Diff (vs HEAD)` — 查看工程语义改动摘要
- `Texsys: Refresh Template Library & Instances` — 刷新母版库与项目实例视图
- `Texsys: Open Rack Planner Workbench` — 打开 47U 机柜规划工作台

## 常见问题排查

- **扩展已启用但提示找不到 `texsys` 命令**：检查终端中 `which texsys` 能否找到路径；如果是独立安装到 `~/.local/bin/texsys` 且 GUI 应用未读取 shell `PATH`，直接在设置 `texsys.executablePath` 填入完整路径即可。
- **修改保存后「问题」面板没有新诊断**：确认项目根目录有 `texsys.toml`，且 `texsys.enableLsp` 为 `true`；也可打开命令面板运行 `Texsys: Refresh Dual-Anchored Diagnostics` 手动触发一次全量诊断。
- **右键 `.usda` 或 `.placement.json` 菜单里没有 Open With 预览选项**：确认已成功安装 `texsys-vscode` 扩展并重新加载编辑器窗口（`Developer: Reload Window`）。

## 下一步

- 深入了解声明式 SDL 建模格式、三级诊断与工程语义 Diff：[声明式建模与双锚定诊断](/docs/workflows/modeling-and-diagnostics)
- 为你的 AI 编程助手接入确定性工程工具：[MCP Server 与智能体协作](/docs/ai-agents/mcp)
- 了解 5 组跨宿主开放协议边界：[跨宿主互操作协议总览](/docs/ai-agents/protocols)
