---
title: 项目目录与配置文件
description: 了解 texsys init 创建的标准工程目录职责、texsys.toml 各配置节含义、能力包依赖锁与日常管理工作流。
related:
  - title: 快速入门控制台
    desc: 零克隆创建一个双泵最小工程，验证目录结构与检查结果。
    cta: 动手初始化 →
    href: /docs/?tab=cli
  - title: 声明式建模与双锚定诊断
    desc: 开始编写 src/system.sdl.json 并体验保存即查错。
    cta: 编写第一个模型 →
    href: /docs/workflows/modeling-and-diagnostics
---

# 项目目录与配置文件

很多工程协作事故，源自把原始输入文件、厂家资料和工具自动生成的图纸混在同一个文件夹里——改了几轮后既分不清哪份该进版本库，也不敢放心删掉重建。`texsys` 用一套固定的目录约定把**源输入、外部基准资产与自动生成物**彻底分开。

<DocCallout
  eyebrow="随时可试"
  title="先建一个空项目看看骨架？"
  desc="在任意空白文件夹运行 texsys init，只会补齐缺失的目录和默认配置文件，绝不覆盖已有文件。"
  ctaLabel="打开 CLI 快速入门 →"
  ctaHref="/docs/?tab=cli"
/>

## 认识标准目录布局

在任意工作目录运行 `texsys init -p <目录>`，会创建如下工程骨架：

```text
my-project/
├── texsys.toml      # 项目清单：名称、目录约定、出图目标与能力包依赖
├── src/             # 设计源文件（*.sdl.json、*.placement.json、*.routing.json、*.intent.json）
├── assets/          # 外部基准资产（建筑底图、工况场景 JSON、厂家 .fmu 灰盒模型）
├── build/           # 自动编译产物（SVG 图纸、.usda 三维场景、清册、报告与运行快照）
└── .gitignore       # 默认忽略 build/ 等可随时重建的派生文件
```

各目录职责与版本库管理方式如下：

| 路径          | 里面放什么                                        | 不要放什么                             | 是否入 Git     | 删了能否重建                         |
| :------------ | :------------------------------------------------ | :------------------------------------- | :------------- | :----------------------------------- |
| `texsys.toml` | 项目名称、目录映射、构建目标与依赖声明            | —                                      | 必须入库       | 需人工维护                           |
| `src/`        | 系统连接网表、设备位姿、三维路由与综合意图        | 不要把 `build/` 导出的图纸或快照放进来 | 必须入库       | 权威设计源                           |
| `assets/`     | 固定测试工况、外部底图、设备样本快照或 `.fmu`     | 不要存放编译生成的报告和中间缓存       | 按项目入库     | 外部基准输入                         |
| `build/`      | 编译生成的图纸、`.usda` 场景、BOM、PEX 与综合报告 | 不要直接手工修改其中数字               | 默认忽略       | 可随时运行 `build` / `test` 完整重建 |
| `texsys.lock` | 解析后的能力包精确版本与内容 SHA-256 校验摘要     | 不要手工篡改其中的摘要值               | 声明依赖后入库 | 由 `texsys lock` 生成                |

> **说明**：全新执行 `texsys init` 时不会生成空的 `texsys.lock`。只有当项目在 `texsys.toml` 声明了工程能力包并完成解析后，才由 `texsys lock` 或 `texsys add` 自动写入锁文件。

## 配置 `texsys.toml`

`texsys.toml` 是整个工程的根目录清单，当前模式固定为 `schema_version = 1`。下面是一个兼顾多视图出图与能力包依赖的典型配置：

```toml
schema_version = 1

[project]
name = "example-station"

[layout]
source = "src"
assets = "assets"
build = "build"

[build]
default_targets = ["drawing-system", "drawing-notes"]

[build.targets.drawing-system]
using = "sheet:compose"
scope = { source = "assets/sheets/system.sheet.json" }
output = "build/drawings/sheets/system.svg"

[build.targets.drawing-notes]
using = "sheet:compose"
scope = { source = "assets/sheets/notes.sheet.json" }
output = "build/drawings/sheets/general-notes.svg"

[dependencies]
aidc-vendor-pdk = { version = "0.1.0", registry = "https://<你的文档站域名>/registry" }
```

各配置节含义如下：

| 配置节                   | 关键字段                                   | 说明                                                            |
| :----------------------- | :----------------------------------------- | :-------------------------------------------------------------- |
| `[project]`              | `name`                                     | 项目名称，用于报告标题、工作台标题栏与构建摘要                  |
| `[layout]`               | `source`、`assets`、`build`                | 声明三类目录路径，支持自定义相对子目录名                        |
| `[build]`                | `default_targets`                          | 不带 `--target` 参数执行 `texsys build` 时默认编译的目标清单    |
| `[build.targets.<name>]` | `using`、`scope`、`dependencies`、`output` | 声明命名出图或导出目标；同一生成器可按不同 `scope` 产出多张图纸 |
| `[dependencies]`         | 本地 `path` 或静态 `registry` 版本         | 声明项目消费的设备族、规范规则包或求解能力包                    |
| `[studio.instance_tags]` | `floor`、`discipline`、`lot`（可选）       | 在 Tex Studio 实例面板按楼层、专业或标段分组定位设备            |

### 布局校验三条安全约定

为防止在不同电脑上运行或自动重建时误删源输入，系统会强制核对以下约定：

- `source`、`assets` 与 `build` 必须是项目内的相对路径，不允许写绝对路径、包含 `..` 或指向项目根目录之外的符号链接；
- 三个目录不能相互嵌套包含（例如不能把 `build` 设成 `src/out`）；
- 运行 `texsys check` 时会先检查目录布局，违规立即停止并返回错误码 `2`。

## 工程能力包锁 vs 软件运行环境锁

如果团队同时用到源码仓库里的运行工具和工程能力包，可以先厘清这两套锁文件的边界，避免混淆：

| 维度         | 软件运行环境锁（Python / Node）      | 工程设计依赖锁（能力包 / 规范包）        |
| :----------- | :----------------------------------- | :--------------------------------------- |
| **清单文件** | `pyproject.toml` / `package.json`    | `texsys.toml` 中的 `[dependencies]`      |
| **锁文件**   | `uv.lock` / `package-lock.json`      | `texsys.lock`                            |
| **同步命令** | `uv sync --locked` / `npm ci`        | `texsys sync`                            |
| **锁定内容** | 物理求解库、命令行框架与桌面界面代码 | 厂商 PDK 族库、GB 50174 规范包、出图模板 |

日常维护工程依赖锁的常用步骤：

1. 添加本地路径开发包或公开只读包源中的精确版本包：

   ```bash
   # 添加本地开发中的能力包
   texsys add ../my-package -p .

   # 或从静态包源按精确版本添加并锁定
   texsys add aidc-vendor-pdk --version 0.1.0 --registry https://<你的文档站域名>/registry -p .
   ```

2. 当你拉取队友的提交后，先校验锁文件是否一致，再同步还原到本地缓存：

   ```bash
   texsys lock --check -p .
   texsys sync -p .
   ```

3. 如不再需要某个能力包，使用 `texsys remove <包名> -p .` 干净移除并重算锁文件。

## 常见问题排查

- **报错 `layout` 路径越界或目录重叠**：检查 `texsys.toml` 中 `[layout]` 是否误用了绝对路径、`..` 或把 `build` 放进了 `src/` 下面。
- **执行 `texsys check` 提示 `texsys.lock` 与当前包内容不一致**：通常是修改了本地开发包或更新了 `texsys.toml` 后未重新锁定。若有意更新，运行 `texsys lock -p . && texsys sync -p .` 刷新锁文件；在 CI 或复核阶段请检查是否误改了引用包。
- **希望把能力包本地缓存放到非默认盘符**：默认缓存在 `~/.cache/texsys/packages/`；设置环境变量 `TEXSYS_CACHE_DIR=/custom/cache/dir` 即可指定缓存目录。

## 下一步

- 看看不同场景下的离线、容器与源码安装方式：[进阶安装、离线部署与源码构建](/docs/setup/installation)
- 查看 `init`、`info`、`add`、`lock`、`sync` 全部命令行选项：[CLI 命令参考手册](/docs/reference/cli)
- 学习如何在源目录编写声明式系统模型并启用实时诊断：[声明式建模与双锚定诊断](/docs/workflows/modeling-and-diagnostics)
