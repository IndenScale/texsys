---
title: 快速入门
description: 选择 Tex Studio 桌面端、texsys CLI、IDE 扩展或 AI 智能体，在统一上手控制台中从安装到 5 分钟跑通第一个工程。
aside: false
pageClass: tx-quickstart-page
aiSummary: |
  TexSys 快速入门控制台（支持 ?tab=studio|cli|vscode|mcp 联动切换）：
  1. 选择工作环境：
     - Tex Studio 桌面端（推荐新手，免装 Python）：下载独立安装包；macOS 首次打开如遇系统拦截，执行 `xattr -dr com.apple.quarantine "/Applications/Tex Studio.app" && open -a "Tex Studio"`。
     - texsys CLI：macOS/Linux 单行安装 `curl -fsSL https://github.com/IndenScale/texsys/releases/download/v0.1.1/install.sh | sh`；Windows PowerShell 执行 `irm https://github.com/IndenScale/texsys/releases/download/v0.1.1/install.ps1 | iex`；运行 `texsys --version` 验证输出 `texsys 0.1.1`。
     - IDE 扩展（VS Code / Antigravity IDE / 零扩展模式）：下载 `texsys-vscode-0.1.1.vsix` 或运行 `texsys ide sync --vscode --mcp -p .`。
     - AI 智能体（MCP）：在项目根目录运行 `texsys ide sync --vscode --mcp -p .` 自动写入 `.vscode/mcp.json`。
  2. 5 分钟跑通第一个最小项目（无需克隆源码仓库）：
     - `mkdir my-first-station && cd my-first-station && texsys init` 创建 `texsys.toml`、`src/`、`assets/`、`build/`、`.gitignore`。
     - 写入包含 `Pump` 与 `TwoPumpLoop` 的 `src/system.sdl.json`，运行 `texsys check` 输出 `Status: pass` / `Files: 1`（退出码 `0`）。
     - 将 `Pump.ports.inlet.kind` 从 `"water"` 改为 `"power"`，重跑 `texsys check` 观察精确报错：`src/system.sdl.json: fail L005: Port kinds differ: water vs power [TwoPumpLoop.connections[0]]`（退出码 `1`）。
  3. 文档四大域导航：
     - 快速入门（/docs/）
     - 功能特性（/docs/workflows/modeling-and-diagnostics、/docs/domains/aidc）
     - 命令与参考（/docs/reference/cli、/docs/reference/exit-codes、/docs/reference/schemas）
     - 能力包与协议（/docs/packages/overview、/docs/ai-agents/mcp）
---

<QuickStartGuide />
