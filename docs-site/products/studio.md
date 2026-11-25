---
title: Tex Studio 桌面端
description: 内置便携式 Python 3.12 的独立本地工程工作台，集成本地编辑、Git 差异对比、3D OpenUSD、布局编辑器与运行验证。
---

# Tex Studio 桌面端

**Tex Studio** 是 TexSys 的原生本地桌面工作台：所有模型文件与派生图纸均以普通文件保存在你的文件夹里，围绕每一次设计修改与签核判断提供连续工作区。

![Tex Studio 三栏工作台实机界面：文件树、Markdown 与 SDL 编辑、问题与人工复核卡片](/showcase/studio-workbench-real.webp)

_Tex Studio 实机工作台：集成工程浏览器、源码/预览双栏、底部诊断与人工复核任务条以及文件属性面板。_

## 核心工作区能力

| 模块                           | 能力说明                                                                                                | 参考文档                                              |
| :----------------------------- | :------------------------------------------------------------------------------------------------------ | :---------------------------------------------------- |
| **文件浏览器与代码编辑器**     | 统一编辑 `texsys.toml`、`*.sdl.json`、`*.placement.json`、Markdown 与构建产物，内置实时双锚定诊断与补全 | [工作台与预览指南](/docs/studio/workbench)            |
| **3D OpenUSD 与 CAE 叠加**     | 直接打开 `.usda` 场景，支持轴向剖切、两点测距、构件过滤、CAE 温升/压降色标及实体点击跳转源码            | [工作台与预览指南](/docs/studio/workbench)            |
| **可编辑布局器与机柜规划**     | 直接编辑 `.placement.json`（保留 `detached_from` 脱离溯源）与独立 47U 机柜规划工具                      | [工作台与预览指南](/docs/studio/workbench)            |
| **运行与验证（Run & Verify）** | 自动发现 `texsys.toml` 与 `.vscode/tasks.json` / `launch.json` 任务，追踪当前与过期仿真证据产物         | [运行验证与仿真可观测性](/docs/studio/run-and-verify) |
| **源代码管理与内置终端**       | 原生 Git 状态与行级 Diff 审查、集成终端与 DeepSeek Harness（DSH）智能体面板                             | [工作台与预览指南](/docs/studio/workbench)            |

![Tex Studio 源代码管理与行级 Diff 审查界面](/showcase/studio-scm-real.webp)

_原生 Git 源代码管理视图：支持暂存提交、提交历史图与行级 Diff 对比。_

## 方式一：下载独立安装包（免装 Python）

`Tex Studio` 独立安装包已内置可重定位 Python 3.12 运行环境与全套官方工程能力包及工作台插件，打开即可直接运行工程校验与三维预览。

- **macOS（Apple Silicon）**：`Tex-Studio-0.1.1-darwin-arm64.dmg`（`361.2 MB`，SHA-256 `36de542aea00242d3bcf8a8298751328df09d944f84b2cff0f69cdb093499caa`）
- **Linux（x86_64）与 Windows（x64）**：随版本发布产出 `Tex-Studio-<ver>-linux-x64.tar.gz` 与 `Tex-Studio-<ver>-win32-x64.zip`。

在 macOS 拖入 `/Applications` 后，若系统因预览版尚未启用 Apple Developer 公证而提示无法验证开发者，在终端执行一次解除隔离标记即可正常打开：

```bash
xattr -dr com.apple.quarantine "/Applications/Tex Studio.app"
open -a "Tex Studio"
```

## 方式二：从源码树一键打包或开发运行

如需自行构建内嵌便携式 Python 运行时的独立安装包（或参与桌面端源码调试），从源码仓执行：

```bash
git clone --branch v0.1.1 https://github.com/IndenScale/texsys.git
cd texsys
uv sync --locked
npm ci --ignore-scripts --no-audit --no-fund
npm --prefix desktop ci --ignore-scripts --no-audit --no-fund
npm --prefix desktop run setup

# 打包包含独立 Python 运行时的跨平台产物
npm --prefix desktop run package:standalone

# 或直接运行本地开发版工作台打开冷站示例
npm --prefix desktop run build
uv run --locked texsys studio -p examples/hvac-dynamic-station
```

> 快速上手建议直接查看[快速入门](/docs/?tab=studio)；如需离线部署、开发热重载（`npm --prefix desktop run dev`）或自打包详细参数，请前往[下载中心](/download)或查阅[进阶安装与源码构建](/docs/setup/installation)。
