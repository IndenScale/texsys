---
title: 10 分钟交互式实操教程
description: 从空文件夹初始化第一个 TexSys 工程、故意触发一次水电接口错接报错、修复格式化并用 Git 核对语义 Diff。
related:
  - title: 核心概念与术语速译
    desc: 对照理解单一事实来源（SSOT）、SDL 与三层规则边界。
    cta: 阅读概念速译 →
    href: /docs/get-started/concepts
  - title: 声明式建模与双锚定诊断
    desc: 深入了解端口、实例、网络声明以及 Tier 1~3 报错结构。
    cta: 深入建模工作流 →
    href: /docs/workflows/modeling-and-diagnostics
---

# 10 分钟交互式实操教程

学一套工程工具最快的办法不是背概念表，而是**亲手把一个模型改错、看它怎么精确指出来、再把它改对并用 Git 对比前后差异**。下面用内置的最小双泵回路完成一轮完整闭环，全程约需 10 分钟。

<DocCallout
  eyebrow="边看边做"
  title="喜欢直接在命令行对照运行？"
  desc="本页每一步均附带实际终端输出口径；如果在本地运行遇到 PATH 或工具缺失提示，可随时查阅故障排查手册。"
  ctaLabel="查看快速入门控制台"
  ctaHref="/docs/"
/>

## 前置条件

- 已通过单行安装脚本拥有全局 `texsys` 命令（或在 `texsys` 源码根目录可使用 `uv run --locked texsys`）；
- 本机已安装 `git`（可选，用于第 5 步体验行级 Diff 与语义 Diff 联动）；
- 如希望顺带查看图形界面，建议同时安装 **Tex Studio** 或 **VS Code**（[下载中心](/download)）。

## 第 1 步：初始化一个干净的工程骨架

新建空目录 `my-first-station` 并初始化，TexSys 会创建最小项目清单、源码目录与示例系统文件（且绝不覆盖已有文件）：

```bash
texsys init -p ./my-first-station
cd ./my-first-station
```

查看目录结构，核心只有三项：

- `texsys.toml`：声明 `schema_version = 1`、项目名称及 `source = "src"`、`assets = "assets"`、`build = "build"`；
- `src/system.sdl.json`：声明两台串联水泵组件 `Pump`（带 `water` 类型进出口）及系统根模型 `TwoPumpLoop`；
- `assets/`：预留用于放置工况场景、图纸模板或外部参考数据。

## 第 2 步：运行首次静态检查（预期 `pass`）

在项目根目录执行结构与 SDL 语义检查：

```bash
texsys check
```

当拓扑完全合法时，终端返回：

```text
Status: pass
Files: 1
```

此时命令退出码为 `0`（仅 `0` 允许在 CI 或质量门禁中放行）。

## 第 3 步：故意错接端口，观察双锚定拦截

现在我们来制造一个工程中最常见也最致命的低级错误：**把 2 号泵的入口性质从冷水口改成强电电源口，却保留从 1 号泵水口直接连过来的管路**。

打开 `src/system.sdl.json`，按如下方式修改，或者用下面结构确认（注意 `pump-01` 仍连接 `Pump`，但这里为演示将 `Pump` 新增或将接口拆错，更直接的做法是追加一个 `Motor` 组件或修改示例中的 `Pump` 连接）：

在 `src/system.sdl.json` 的 `"components"` 中保留 `"Pump"`，新增一个带电源接口的 `"Heater"` 组件并在 `"TwoPumpLoop"` 中把 `pump-01.outlet` 错连到电源口：

```json
{
  "components": {
    "Pump": {
      "ports": {
        "inlet": { "direction": "in", "kind": "water" },
        "outlet": { "direction": "out", "kind": "water" }
      }
    },
    "Heater": {
      "ports": {
        "power_in": { "direction": "in", "kind": "power" }
      }
    },
    "TwoPumpLoop": {
      "connections": [
        {
          "from": "pump-01.outlet",
          "to": "pump-02.power_in"
        }
      ],
      "instances": {
        "pump-01": { "component": "Pump" },
        "pump-02": { "component": "Heater" }
      }
    }
  },
  "root": "TwoPumpLoop",
  "schema_version": 1
}
```

保存文件后再次检查，并追加一次 JSON 双锚定诊断：

```bash
texsys check
texsys diagnostics --tier 1 --json
```

`texsys check` 立刻拦截失败并退出码 `1`，同时在终端与 JSON 中同时给出**源码行号列号（`span`）**和**工程实体路径（`anchor`）**：

```text
src/system.sdl.json: fail L005: Port kinds differ: water vs power [TwoPumpLoop.connections[0]]
```

- 在编辑器或 Tex Studio 中，波浪线直接停在 `"from": "pump-01.outlet"` 这一连接块；
- 对下游自动化或 AI 工具而言，`L005`（端口介质类别不匹配）会精确标明实体对象 `TwoPumpLoop.connections[0]`。

## 第 4 步：修错、风格校验与规范格式化

将 `src/system.sdl.json` 恢复为正确的两台 `"Pump"` 水口串联。顺便故意在某行末尾多留几个空格或打乱键顺序，然后分别运行代码风格检查与一键格式化：

```bash
texsys lint
texsys format
texsys check
```

- 若格式不符合规范，`texsys lint` 会报告 `F001` 规则提醒（退出码 `1`）；
- `texsys format` 以规范键序与 2 空格缩进原地重写文件，确保团队协作时 Git Diff 不会出现无意义的缩进噪音；
- 最终 `texsys check` 重新回归 `Status: pass`（退出码 `0`）。

## 第 5 步：提交 Git 基线并查看工程语义 Diff

传统图纸遇到改动只能靠“大家来找茬”，而纯文本模型可以直接结合 Git 做结构化工程评审。先把当前干净工程纳入版本控制：

```bash
git init
git add .
git commit -m "chore: baseline two pump loop"
```

接下来尝试在 `Pump` 中把 `outlet` 的 `max_connections` 设为 `2` 或调整一段参数绑定，无需立刻提交，直接运行：

```bash
texsys diff --base HEAD
```

你会看到一份面向工程师阅读的语义变更报告：不仅列出哪些文件改动，还直接归纳设备实例、连接拓扑与生效诊断状态相比 `HEAD` 发生了什么变化（配合 `--format json` 还能接入 PR 自动审查机器人）。

## 第 6 步：在 Tex Studio 或 IDE 中继续可视化查看

如果本机已安装桌面端或扩展，可以直接从当前终端一键拉起图形工作台，查看文件树、问题跳转与 Git 红绿行级差异：

```bash
texsys studio -p .
```

或同步标准 IDE 配置文件，在 VS Code / Antigravity 中获得同样的实时提示：

```bash
texsys ide sync --vscode --mcp -p .
```

## 常见问题排查

- **执行 `texsys init` 时提示当前目录已有文件**：`texsys init` 采用非破坏设计，如果已存在合法 `texsys.toml` 则跳过改写；若目录内包含冲突的非目录文件，请换一个空目录或清理同名冲突。
- **在终端看到乱码或退出码疑问**：加上 `--json` 参数可以查看结构化英文与字段路径；各类退出码语义（`0/1/2/3`）详见[退出码与证据速查](/docs/reference/exit-codes)。

## 下一步

- 系统学习 SDL 的组件、端口、网络与状态机制：[声明式建模与双锚定诊断](/docs/workflows/modeling-and-diagnostics)
- 在自己习惯的编辑器里启用实时校验与 3D 预览：[VS Code 扩展指南](/docs/setup/vscode) 或 [Antigravity IDE 集成](/docs/setup/antigravity)
- 把冷站、机柜与双循环综合实例跑一遍：[AIDC 智算中心实战](/docs/domains/aidc)
