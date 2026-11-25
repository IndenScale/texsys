---
title: texsys CLI 与无界面内核
description: System Design Automation 的唯一权威无界面引擎：支持单行脚本脱离源码安装、OCI 容器与完整命令行能力。
---

# `texsys` CLI 与无界面内核

`texsys` CLI 是整个 System Design Automation（系统设计自动化，SysDA）生态的**唯一权威计算与校验核心**。Tex Studio 桌面端、VS Code 扩展、GitHub Actions 流水线与 MCP 智能体调用的每一步工程操作，底层均由同一套无界面 Python 内核执行。

## 核心指令矩阵

| 场景阶段               | 核心命令                                                  | 作用与关键产物                                                              |
| :--------------------- | :-------------------------------------------------------- | :-------------------------------------------------------------------------- |
| **工程初始化与依赖**   | `texsys init` / `info` / `add` / `lock` / `sync`          | 声明并内容寻址锁定工程能力包（`texsys.lock`），保障跨机器可复现还原         |
| **静态检查与格式化**   | `texsys check` / `lint` / `format` / `diagnostics`        | 执行形式校验、领域静态规则与 Tier 1–3 双锚定诊断，支持 `--format sarif`     |
| **确定性构建与差异**   | `texsys build` / `diff` / `run`                           | 编译 OpenUSD 场景、SVG/DXF 图纸、BOM 与检查报告；支持 `--watch` 与语义 Diff |
| **PEX 反注与动态验证** | `texsys test` / `sim` / `pex extract` / `pex eval`        | 路由寄生参数提取、LVS 网表对账、Pre/Post-Layout 动态评估与 JUnit 报告       |
| **PDK 与双循环综合**   | `texsys sysda pdk-inspect` / `fmu-inspect` / `synthesize` | 检视 `.lib` 与 `.fmu` 灰盒，运行快循环帕累托 P&R 综合与慢循环动态签核       |
| **多宿主与 AI 协议**   | `texsys lsp` / `mcp` / `ide sync` / `schema export`       | 暴露标准协议端点与 JSON Schema，支持无界面跨平台互操作                      |

## 方式一：脱离源码树单行安装（推荐）

仅需本机已有 `uv`，无需 `git clone` 整个开发仓库，即可独立安装 `texsys` 与全套官方工程能力包：

```bash
# macOS / Linux（默认安装至 ~/.local/bin/texsys）
curl -fsSL https://github.com/IndenScale/texsys/releases/download/v0.1.1/install.sh | sh

# 若已下载离线轮子归档 texsys-cli-0.1.1-wheels.tar.gz：
sh install.sh --from-local texsys-cli-0.1.1-wheels.tar.gz
```

Windows PowerShell 安装命令（详细参数见 [下载中心](/download)）：

```powershell
irm https://github.com/IndenScale/texsys/releases/download/v0.1.1/install.ps1 | iex
```

## 方式二：从源码仓运行（面向贡献者）

```bash
git clone --branch v0.1.1 https://github.com/IndenScale/texsys.git
cd texsys
uv sync --locked
uv run --locked texsys check -p examples/minimal
```

## 方式三：无界面 OCI 容器运行

无需配置宿主机 Python 或桌面环境，即可通过 `integrations/ci/Containerfile` 构建标准容器镜像并在 CI 或本地运行检查：

```bash
docker build -f integrations/ci/Containerfile -t texsys-headless:local .
docker run --rm -v "$PWD/examples/minimal:/workspace" texsys-headless:local check
docker run --rm -v "$PWD/examples/minimal:/workspace" texsys-headless:local diagnostics --format sarif -o build/diagnostics.sarif
```

- 前往 [CLI 命令参考手册](/docs/reference/cli) 查看自动提取的全量命令、参数与默认值。
- 前往 [无界面 CI/CD 与质量门禁](/docs/workflows/ci-devops) 接入 GitHub Actions 与 SARIF 2.1.0。
