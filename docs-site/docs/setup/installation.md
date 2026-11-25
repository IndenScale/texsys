---
title: 进阶安装、离线部署与源码构建
description: 按场景选择离线命令行包、Docker/OCI 无界面容器、静态能力包源接入，或从源码编译与自打包桌面端与 IDE 扩展。
related:
  - title: 快速入门控制台
    desc: 普通用户推荐直接使用免装 Python 桌面端或在线单行脚本安装。
    cta: 前往快速入门 →
    href: /docs/
  - title: 下载中心
    desc: 集中下载桌面安装包、VSIX 扩展与离线轮子归档，并核对 SHA-256 指纹。
    cta: 打开下载中心 →
    href: /download
---

# 进阶安装、离线部署与源码构建

本指南覆盖 **离线/内网部署、Docker 容器运行、只读能力包源接入** 以及 **贡献者从源码自行构建与打包** 的完整操作流程。

<DocCallout
  eyebrow="初次体验推荐"
  title="只是想先试用桌面端或在线安装 CLI？"
  desc="如果当前电脑可以联网，无需折腾容器或源码构建——直接前往快速入门控制台下载免配环境的桌面安装包，或用单行脚本 30 秒装好 CLI。"
  ctaLabel="前往快速入门 →"
  ctaHref="/docs/"
/>

## 按场景选择安装方式

| 你的场景                                          | 推荐做法                                                       | 是否需要克隆源码 |
| :------------------------------------------------ | :------------------------------------------------------------- | :--------------- |
| **内网/隔离机房安装命令行**                       | 预先下载 `texsys-cli-0.1.1-wheels.tar.gz` 与安装脚本做离线安装 | 不需要           |
| **GitLab CI / 自动化集群无界面检查**              | 基于 `integrations/ci/Containerfile` 构建或运行 OCI 容器       | 仅构建镜像时需要 |
| **独立项目消费官方设备族库与规范包**              | 配置 `--registry <文档站>/registry` 直连静态包源               | 不需要           |
| **调试内核、二次开发或自行打包 `.dmg` / `.vsix`** | 克隆仓库并使用 `uv sync --locked` 与 `npm` 本地编译            | 需要             |

## 环境与系统前置要求

| 安装形态                  | 系统要求                                                        | 额外工具依赖                                   |
| :------------------------ | :-------------------------------------------------------------- | :--------------------------------------------- |
| **Tex Studio 独立桌面端** | macOS (Apple Silicon)、Windows x64、Linux x86_64 (GTK 图形会话) | 无（已内置便携式 Python 3.12）                 |
| **`texsys` CLI 离线安装** | macOS、Linux、Windows (PowerShell 5.1+ / 7+)                    | 需要本机已安装 `uv`                            |
| **OCI 无界面容器**        | 支持 Docker 或 Podman 的 Linux / macOS / Windows 环境           | Docker / Podman                                |
| **从源码树编译与自打包**  | macOS、Linux 或 Windows                                         | Git、`uv 0.12.19`、Node.js `>= 24.9`（含 npm） |

## 离线安装 `texsys` CLI（内网 / 无外网环境）

离线安装包将核心命令行、工程求解器与官方能力包打包为单一压缩归档，通过 `uv` 在本地创建独立 Python 3.12 虚拟环境，全程不访问公网 PyPI。

### 1. 准备离线资产

在可联网机器上前往[下载中心](/download)或 [GitHub Release](https://github.com/IndenScale/texsys/releases/tag/v0.1.1) 下载并核对 SHA-256 指纹：

- 安装脚本：`install.sh`（macOS / Linux）或 `install.ps1`（Windows）
- 离线轮子归档：`texsys-cli-0.1.1-wheels.tar.gz`（`1.66 MB`）

### 2. 在目标机器执行离线安装

- **macOS / Linux**：

  ```bash
  # 可通过 --prefix 自定义安装位置，默认为 $HOME/.local
  sh install.sh --from-local texsys-cli-0.1.1-wheels.tar.gz --prefix "$HOME/.local"
  ```

- **Windows（PowerShell）**：

  ```powershell
  .\install.ps1 -FromLocal .\texsys-cli-0.1.1-wheels.tar.gz
  ```

### 3. 验证、更新与卸载

1. 新开终端窗口执行版本验证（应输出 `texsys 0.1.1`）：

   ```bash
   texsys --version
   ```

2. 需要升级版本时，下载新版离线归档后重新运行同一条 `--from-local` 命令即可覆盖刷新；如需彻底卸载，执行：

   ```bash
   sh install.sh --uninstall
   # Windows PowerShell: .\install.ps1 -Uninstall
   ```

## 使用无界面 OCI 容器（Docker / Podman）

当你希望在隔离环境或 Linux CI Runner 上直接运行校验，而不想改动宿主机软件环境时，可以使用仓库自带的容器定义：

```bash
docker build -f integrations/ci/Containerfile -t texsys-headless:local .
docker run --rm -v "$PWD/examples/minimal:/workspace" texsys-headless:local check
```

将上述卷挂载路径替换为任意本地工程根目录，即可执行 `lock --check`、`build` 或导出 SARIF 报告（详细流水线模板见[无界面 CI/CD 与质量门禁](/docs/workflows/ci-devops)）。

## 接入静态只读工程包源（TPM）

无需搭建数据库或包管理后端：消费项目可以直接指向与本文档站同源托管的只读静态包源（`/registry/`）或你自己在内网静态服务器导出的目录，按版本号拉取官方设备族库与规范规则包。完整用法请见[能力包、TPM 与多视图 PDK](/docs/packages/overview)。

## 从源码构建与自行打包（贡献者指南）

当你需要修改 `texsys` 内核、调试桌面工作台界面或自行制作分发镜像时，按以下步骤从源码仓库起步：

1. **克隆仓库并同步锁定依赖**：

   ```bash
   git clone --branch v0.1.1 https://github.com/IndenScale/texsys.git
   cd texsys
   uv sync --locked
   npm ci --ignore-scripts --no-audit --no-fund
   ```

2. **运行开发版桌面端或自行打包独立应用**：

   ```bash
   npm --prefix desktop ci --ignore-scripts --no-audit --no-fund
   npm --prefix desktop run setup

   # 本地编译并打开冷站示例
   npm --prefix desktop run build
   uv run --locked texsys studio -p examples/hvac-dynamic-station

   # 打包内嵌便携式 Python 3.12 运行时的跨平台独立桌面安装包
   npm --prefix desktop run package:standalone

   # 或一次性导出全套发布资产（安装包 + CLI 轮子包 + VSIX + 静态包源 + SHA256SUMS.txt）
   uv run --locked tools/package_release.py
   ```

   如需在本地工作台侧栏启用 DeepSeek Harness（DSH）智能体运行时，先执行 `npm --prefix desktop run setup:agent`，打包时附加 `-- --with-agent`。

3. **重新打包 VS Code / Antigravity 扩展**：

   ```bash
   node integrations/vscode/build.mjs
   node integrations/vscode/package-vsix.mjs
   ```

4. **运行源码环境基础验收**：

   ```bash
   uv run --locked texsys check -p examples/minimal
   npm --prefix desktop run test:package
   ```

## 常见安装问题排查

- **离线安装后终端提示 `texsys: command not found`**：确认 `~/.local/bin`（macOS/Linux）或 `%LOCALAPPDATA%\TexSys\bin`（Windows）已加入系统 `PATH`，并重新开启一个新的终端窗口。
- **macOS 安装独立桌面版后首次双击被系统拦截**：当前预览版安装包尚未启用 Apple 公证签名。将 `Tex Studio.app` 拖入「应用程序」后，运行一次 `xattr -dr com.apple.quarantine "/Applications/Tex Studio.app"` 即可正常打开。
- **离线环境下缺少 `uv`**：`install.sh` 内部依赖 `uv` 管理独立虚拟环境；在完全断网机器上安装前，需提前准备好 `uv` 二进制文件并放到 `PATH` 可见位置。
- **内网使用自建静态包源报错重定向或校验失败**：静态包源协议要求服务端禁用 HTTP 重定向且保留完整 `index.json` 与 `artifact.texpkg` 路径结构，可使用 `uv run --locked tools/export_static_registry.py` 直接导出合规静态目录。

## 下一步

- 如果你刚装好工具，回到[快速入门控制台](/docs/)在 5 分钟内跑通第一个双泵检查
- 需要在 VS Code 或 Antigravity 中协作开发：[VS Code / Antigravity 集成指南](/docs/setup/ide-integration)
- 查看无界面团队审查接入方法：[无界面 CI/CD 与质量门禁](/docs/workflows/ci-devops)
