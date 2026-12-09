---
title: texsys.toml 与工作区配置参考
description: 完整查阅项目根目录清单 texsys.toml 的全部字段契约（schema_version、project、layout、dependencies、build、studio），以及 .vscode 协同配置文件分工。
related:
  - title: 项目目录与配置文件
    desc: 查看工程目录下 src/、assets/、build/ 与 .texsys-write.lock 的分工边界。
    cta: 查阅目录布局 →
    href: /docs/get-started/project-layout
  - title: 同源出图与多专业交付构建
    desc: 在实践中把 [build.targets] 跑成多专业 SVG、BOM 与三维场景。
    cta: 学习构建流水线 →
    href: /docs/workflows/build-and-deliverables
---

# `texsys.toml` 与工作区配置参考

每一个有效的 TexSys 工程根目录必须有且仅有一份 **`texsys.toml`**（当前强制要求 `schema_version = 1`）。它用声明式 TOML 把项目身份、目录布局、依赖需求、出图构建图以及工作台标签规则写在同一处，既可读可对比，又受内核启动阶段严格校验。

<DocCallout
  eyebrow="初始化即可生成最小模板"
  title="通过 texsys init 一键生成标准清单"
  desc="新目录只需运行 texsys init -p ./my-project 即可生成合规的 schema_version = 1 最小 texsys.toml 与默认 [layout] 三目录定义。"
  ctaLabel="查看 10 分钟初始化示例 →"
  ctaHref="/docs/get-started/tutorial"
/>

## `texsys.toml` 全节段参考（示例）

```toml
schema_version = 1

[project]
name = "hvac-dynamic-station"
version = "0.1.0"

[layout]
source = "src"
assets = "assets"
build = "build"

[dependencies]
diagram = { path = "../../packages/diagram", version = "0.2.0" }
hvac = { path = "../../packages/hvac", version = "0.2.0" }
aidc-vendor-pdk = { version = "0.1.0", registry = "https://docs.example.invalid/registry" }

[build]
default_targets = ["system-schematic", "drawing-system"]

[build.targets.system-schematic]
using = "hvac:system-schematic"
output = "build/drawings/schematics/system.json"

[build.targets.drawing-system]
using = "sheet:compose"
scope = { source = "assets/sheets/system.sheet.json" }
dependencies = ["system-schematic"]
output = "build/drawings/sheets/system.svg"

[studio.instance_tags."TwoPumpLoop.pump-01"]
floor = "B1"
discipline = "hvac"
lot = "Lot-1"
```

## 分节段字段规则字典

### 1. 顶层与 `[project]`

| 字段路径          | 是否必填      | 类型 / 约束                      | 作用说明                                   |
| :---------------- | :------------ | :------------------------------- | :----------------------------------------- |
| `schema_version`  | 必填          | 整数，当前必须等于 `1`           | 清单模式版本；不匹配时 `P001` 拒绝加载项目 |
| `project.name`    | 必填          | 非空字符串                       | 工程或能力包唯一名称标识                   |
| `project.version` | 选填/发布必填 | 语义版本号字符串（如 `"0.1.0"`） | 发布能力包与静态注册时为必选版本号字段     |

### 2. `[layout]`（目录相对路径契约）

| 字段路径        | 默认值     | 合法性强制约束                                                                        |
| :-------------- | :--------- | :------------------------------------------------------------------------------------ |
| `layout.source` | `"src"`    | 非空相对子路径；禁止 `.`、`..`、绝对路径、反斜杠或逃出项目根目录                      |
| `layout.assets` | `"assets"` | 同上，且 **source / assets / build 三路径必须互不相同且互不嵌套包含**                 |
| `layout.build`  | `"build"`  | 导出交付物公共目录；若首次构建尚未建立会自动重建（`source`/`assets` 不存在报 `P002`） |

### 3. `[dependencies]`（依赖声明，与 `texsys.lock` 配合）

每个子表（或独立表 `[dependencies.<pkg>]`）可声明：`path`（本地能力包相对路径）、`version`（精确版本号）与 `registry`（本地目录或只读 HTTP TPM 源 URL）。修改依赖后必须运行 `texsys lock` 与 `texsys sync` 对齐锁文件，否则触发 `P003`。

### 4. `[build]`、`[build.targets.<id>]` 与 `[build.hooks]`

| 配置节点               | 核心键名                                                                                                                                                                                      | 规则说明                                                                                                                           |
| :--------------------- | :-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | :--------------------------------------------------------------------------------------------------------------------------------- |
| `[build]`              | `default_targets`、`profiles`、`scopes`、`hooks`                                                                                                                                              | 指定不传 `--target` 时的默认构建列表及各目标默认配置档                                                                             |
| `[build.targets.<id>]` | `using`、`output`、`profile`、`scope`、`dependencies`                                                                                                                                         | `<id>` 限字母/数字/`-`/`_`；`output` 必须在 `layout.build` 内且不能重叠，且避开 `runs`/`dependencies`/`studio`/`build.json` 保留字 |
| `[[build.hooks]]`      | `id`、`target`、`phase`（`pre`/`post`）、`command`、`inputs`、`outputs`、`timeout_seconds`、`tool_version`（选填 `closure`: `authoritative`/`diagnostic`、`max_output_bytes`、`environment`） | 声明受契约约束的外部构建前后置扩展钩子，严格声明输入输出与超时上限                                                                 |

### 5. `[package]`（仅工程能力包根目录填写）

当开发并对外发布工程包时配置 `[package]`（`kind` = `"capability"` | `"component"`、`description`、`capabilities`、`scope`、`include`）、`[package.runtime]`（`api_version`、`modules`、`requires`）和 `[package.exports]`（`components` 导出路径列表）。详见[编写、测试与发布自定义能力包](/docs/packages/authoring)。

### 6. `[studio]`（工作台设计索引标签）

- `[studio.instance_tags.<id>]`：为具体模型实例绑定分类标签，支持 `floor`、`discipline`、`lot` 等维度分组；
- `[studio.library_tags.<id>]`：为模板母版分类（不允许配置具体建筑楼层 `floor` 与标段 `lot`）。

## 配套工作区标准文件（`.vscode/`）

执行 `texsys ide sync --vscode --mcp` 会在工作区生成行业标准的配置约定（同样支持 `.texsys/launch.json` 兼容读入与 JSONC 注释）：

| 配置文件                | 用途与消费宿主                                                                            |
| :---------------------- | :---------------------------------------------------------------------------------------- |
| `.vscode/settings.json` | 设置 `"texsys.executablePath"`、`"texsys.enableLsp"`，工作台同时尊重 `files.exclude` 过滤 |
| `.vscode/tasks.json`    | 标准 `type: "shell"` 任务与 `$texsys` Problem Matcher 诊断定位                            |
| `.vscode/launch.json`   | `debugpy`（`module: "texsys"`）源码调试配置及 Launch Bar 历史条目                         |
| `.vscode/mcp.json`      | 标准 `stdio` MCP 服务端接入声明（`texsys mcp -p ${workspaceFolder}`）                     |

## 下一步

- 看看如何实际运行出图依赖图：[同源出图与多专业交付构建](/docs/workflows/build-and-deliverables)
- 深入学习项目磁盘完整目录与锁文件：[项目目录与配置文件](/docs/get-started/project-layout)
