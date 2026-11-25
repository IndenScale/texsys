---
title: 故障排查手册
description: 按故障现象速查安装路径、macOS 应用隔离属性、并发写入锁、LSP 未激活、求解器后端缺失与 MCP 工具拒绝写入的解决办法。
related:
  - title: 诊断规则码与排障参考
    desc: 逐条查阅 S001 / F001 / P001~P003 / L001~L015 / PEX / SIM 规则含义。
    cta: 查阅规则码参考 →
    href: /docs/reference/diagnostic-codes
  - title: 安装、离线部署与容器
    desc: 检查单行安装脚本、独立安装包与 OCI 容器的环境要求。
    cta: 回到安装指南 →
    href: /docs/setup/installation
---

# 故障排查手册

遇到命令报错、图形界面打不开或扩展没响应时，按以下**实际报错症状**定位通常能在 1 分钟内解开。如果是模型本身的语法或物理超限错误，可直接跳转到[诊断规则码参考](/docs/reference/diagnostic-codes)。

<DocCallout
  eyebrow="先跑一次自检"
  title="多数问题由工作目录、PATH 或依赖锁版本引起"
  desc="在终端进入你的工程文件夹先运行 texsys --version 和 texsys info，往往一眼就能分清是环境问题还是项目问题。"
  ctaLabel="查看退出码速查 →"
  ctaHref="/docs/reference/exit-codes"
/>

## 1. 终端或客户端提示找不到 `texsys` / `uv`

- **症状 A（终端提示 `texsys: command not found`）**：
  - 安装脚本刚结束尚未刷新 Shell 配置。请重开一个终端窗口，或手动把用户二进制目录加入环境：
    - macOS / Linux：`export PATH="$HOME/.local/bin:$PATH"`
    - Windows PowerShell：确认 `%LOCALAPPDATA%\TexSys\bin` 在用户 `Path` 中。
- **症状 B（安装脚本报错缺少 `uv`）**：
  - 独立 CLI 安装与源码开发环境依赖 `uv` 管理锁定运行时。先执行 `curl -LsSf https://astral.sh/uv/install.sh | sh` 安装 `uv`，再重新执行 `install.sh`（或改用免配环境的 **Tex Studio** 桌面安装包）。
- **症状 C（终端能用，但 VS Code / Antigravity / MCP 启动失败）**：
  - 图形化桌面应用默认不读取 `.zshrc` / `.bashrc` 中的自定义 `PATH`。
  - **解法**：在 VS Code 设置填入完整绝对路径 `"texsys.executablePath": "/Users/<你的用户名>/.local/bin/texsys"`，并在 `.vscode/mcp.json` 中同样把 `"command"` 改为该绝对路径。

## 2. macOS 提示“无法打开 Tex Studio，因为无法验证开发者”

- **原因**：预览版桌面端 `.dmg` 尚未启用 Apple 公证签名，从浏览器下载时会携带系统隔离标记。
- **解法**：把 `Tex Studio.app` 拖入「应用程序」后，在终端执行一次解除隔离属性命令即可正常双击打开：

```bash
xattr -dr com.apple.quarantine "/Applications/Tex Studio.app"
```

## 3. 执行检查或改写时报错 `.texsys-write.lock`

- **典型报错**：`Project write is locked (.texsys-write.lock). Retry after the writer exits.`
- **原因**：内核写操作（如 `texsys add`、`lock`、`sync`、`design apply`）会在工程根目录创建 `.texsys-write.lock` 目录锁，防止多个终端或智能体同时写坏源文件与锁文件。
- **解法**：
  1. 先确认后台没有正在运行写入的进程或智能体任务；
  2. 如果上一次进程被强行 `kill -9` 导致残锁遗留，确认无并发写入后，手动删除项目根目录下的 `.texsys-write.lock` 目录后重试。

## 4. `P001` / `P002` / `P003` 项目初始化与锁校验失败

- **`P001`（`Project is not initialized` 或 `texsys.toml` 读取报错）**：确认你在包含合法 `texsys.toml`（且 `schema_version = 1`）的目录中运行，或显式传 `-p <工程根目录>`；空目录先跑 `texsys init`。
- **`P002`（`Project layout directory is missing`）**：检查 `texsys.toml` 的 `[layout]` 中声明的 `source`（默认 `src`）与 `assets`（默认 `assets`）目录是否存在于磁盘上。
- **`P003`（`texsys.lock` 校验未通过或依赖未同步）**：当编辑了 `texsys.toml` 的 `[dependencies]` 或拉取了同事更新的锁文件时，本地缓存尚未对齐。运行：

```bash
texsys lock -p .
texsys sync -p .
```

## 5. VS Code / Antigravity 中没有实时诊断或提示

按顺序排查三项：

1. **打开了错误的目录层级**：如果打开的是上层大文件夹而非含 `texsys.toml` 的工程目录，多根解析可能未触发扩展激活；请用工作区直接打开含 `texsys.toml` 的目录。
2. **检查设置开关**：确认工作区/用户设置中没有将 `"texsys.enableLsp"` 设为 `false`。
3. **查看输出通道日志**：在 VS Code 底部 `Output` 面板切换查看 Texsys 语言服务日志，按本页第 1 节配置绝对路径后重载窗口（`Developer: Reload Window`）。

## 6. `texsys test --backend openmodelica` 提示未安装或失败

- **设计约束**：当工程显式选择 `openmodelica` 外部后端而本机未配置可执行的 OpenModelica 环境时，TexSys **会明确报错（退出码 `2`）并保持未验证状态，绝不会悄悄回退到 `scipy` 冒充完成**。
- **解法**：
  - 如仅需跑内置行为与容量求解验证，请将后端切换为 `--backend scipy`；
  - 如必须执行 Modelica/FMU 全量外部验证，请安装 OpenModelica 并确认其 CLI（`omc`）位于有效 `PATH` 中，或使用带完整仿真依赖的环境容器。

## 7. `texsys_design_apply` 或 `package apply` 提示修订冲突被拒绝

- **原因**：从生成 `plan` 到执行 `apply` 期间，目标文件（或 `texsys.toml` / 锁文件）被编辑器自动保存、人工编辑或 Git 操作改动过，导致输入修订摘要失效。
- **解法**：切勿强行绕过保护——请重新运行一次 `inspect` + `plan` 生成基于最新文件状态的计划摘要，确认无误后再 `apply`。

## 下一步

- 查看每条规则码精确含义：[诊断规则码与排障参考](/docs/reference/diagnostic-codes)
- 深入学习安全修改护栏：[计划式安全改图指南](/docs/ai-agents/plan-and-apply)
- 查看其它常见问题：[常见问题解答（FAQ）](/docs/get-started/faq)
