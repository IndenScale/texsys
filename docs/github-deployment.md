# 从 GitHub 下载与部署 TexSys

本指南使用 GitHub 上同一版本的源码、示例、工程能力包与锁文件。准备 uv、Python 3.12、Node.js 24.9 或更高的 24.x（含 npm）和 Git。首次同步需要联网获取锁定的依赖。

## 下载与安装

在 [GitHub Releases](https://github.com/IndenScale/texsys/releases) 选择所需版本，下载该版本的 **Source code (zip)** 或 **Source code (tar.gz)**。解压后进入包含 `pyproject.toml` 和 `package-lock.json` 的目录，执行：

```bash
uv sync --locked
npm ci --ignore-scripts --no-audit --no-fund
uv run --locked texsys --version
```

如需使用 Studio 的 Git 历史和分支功能，可通过 Git 检出同一标签，并在检出的目录执行相同的安装步骤：

```bash
git clone --branch v0.1.1 https://github.com/IndenScale/texsys.git
cd texsys
uv sync --locked
npm ci --ignore-scripts --no-audit --no-fund
uv run --locked pre-commit install --hook-type pre-commit --hook-type pre-push
```

## 验证标准暖通案例

```bash
uv run --locked texsys check -p examples/hvac-dynamic-station
uv run --locked texsys build -p examples/hvac-dynamic-station --target drawing-system --target drawing-notes
uv run --locked tools/verify_hvac_engineering_poc.py
```

图页位于 `examples/hvac-dynamic-station/build/drawings/sheets/`。工程实验脚本创建独立的项目副本，验证基线、减容越限、修复和缺失输入。它打印本次实验的 `summary.json` 路径。判据适用于该概念冷站与声明工况。

## 启动 Tex Studio

含有 `desktop/package.json` 的源码版本使用 Electron 桌面入口。旧发布标签请使用对应标签的 README。完成仓库根目录的依赖安装后执行：

```bash
npm --prefix desktop ci --ignore-scripts --no-audit --no-fund
npm --prefix desktop run setup
npm --prefix desktop run build
uv run --locked texsys studio -p examples/hvac-dynamic-station
```

文件资源管理器可直接打开已生成的图页。每次启动可选择不同工程，省略工程路径打开空窗口。macOS 和 Linux 提供交互式 PTY。打包及独立安装的解释器选择见[桌面开发说明](development-container.md)。

原始图纸和客户资料统一保存到本地 `refs/`。在 Git 或工程包中使用自有或已获分发授权的模型和派生资料。 [参考资料管理](references.md)
