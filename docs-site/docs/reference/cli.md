---
title: CLI 命令参考手册
description: 由 texsys.cli 内核自动导出的完整命令行参考（v0.1.1）
---

# CLI 命令参考手册

> 本文档由 `docs-site/scripts/generate_references.py` 从 `src/texsys/cli.py`（当前包版本 `texsys 0.1.1`）自动提取生成，确保命令树、选项与默认值与可执行内核严格一致。

在仓库源码环境中统一通过 `uv run --locked texsys <子命令>` 调用；配置好全局路径后可直接运行 `texsys <子命令>`。所有无界面校验、构建与综合命令均遵守[四态退出码](/docs/reference/exit-codes)（`0=pass`、`1=fail`、`2=error`、`3=indeterminate`）。

## 命令速览总表

| 入口命令             | 分类     | 中文职责摘要                                                                                                   |
| :------------------- | :------- | :------------------------------------------------------------------------------------------------------------- |
| `texsys init`        | 顶层命令 | 初始化最小 `texsys` 工程目录结构（`texsys.toml`、`src/`、`assets/`、`build/`、`.gitignore`），不覆盖已有文件。 |
| `texsys info`        | 顶层命令 | 扫描并报告项目元数据、布局目录、依赖声明与 `texsys.lock` 锁定状态。                                            |
| `texsys add`         | 顶层命令 | 向项目添加本地开发路径包或只读包源（Registry）版本包，重新解析依赖图、写入锁文件并同步。                       |
| `texsys remove`      | 顶层命令 | 移除指定的直接依赖项，重新锁定并同步依赖目录。                                                                 |
| `texsys lock`        | 顶层命令 | 解析声明的设计依赖并写入或核验 `texsys.lock`（加 `--check` 时只检不写）。                                      |
| `texsys sync`        | 顶层命令 | 严格按照 `texsys.lock` 将工程能力包内容还原至构建依赖目录，不修改锁文件。                                      |
| `texsys check`       | 顶层命令 | 校验项目布局、解析并执行 SDL 形式检查及所声明的领域静态规则，返回规范四态退出码。                              |
| `texsys lint`        | 顶层命令 | 报告 SDL 源文件的风格与静态规则问题，不修改源文件内容。                                                        |
| `texsys format`      | 顶层命令 | 规范化格式化 SDL JSON 交换文件，不改变语义取值（别名 `texsys fmt`）。                                          |
| `texsys build`       | 顶层命令 | 校验锁定输入与依赖，按拓扑顺序确定性构建选定的工程目标与交付物，支持监听模式。                                 |
| `texsys test`        | 顶层命令 | 执行声明的行为与容量测试工况（激励、求解与断言），可选输出 JUnit XML 报告。                                    |
| `texsys sim`         | 顶层命令 | 执行几何安装事件与独立碰撞断言验证。                                                                           |
| `texsys studio`      | 顶层命令 | 启动本地 Electron 桌面工作台 Tex Studio，可选直接绑定指定项目目录。                                            |
| `texsys diagnostics` | 顶层命令 | 汇总 Tier 1（形式检查）、Tier 2（领域规则）与 Tier 3（构建/PV：DRC/LVS/PEX）双锚定诊断，支持导出 SARIF 2.1.0。 |
| `texsys diff`        | 顶层命令 | 计算工程语义差异（SDL、IR、布局移动/脱离、依赖与活动诊断对比），支持 Markdown 与 JSON。                        |
| `texsys run`         | 顶层命令 | 发现并无界面执行项目验证、构建、PEX、SysDA 与工作区 `.vscode/tasks.json` 任务。                                |
| `texsys mcp`         | 顶层命令 | 通过标准 stdio 启动 Model Context Protocol（MCP）服务端，为外部智能体提供确定性工程工具与只读资源。            |
| `texsys lsp`         | 顶层命令 | 通过标准 stdio 启动 Texsys Language Server（LSP 3.17），提供三级双锚定诊断、Hover、补全与 InlayHint。          |
| `texsys design`      | 子命令组 | 检查、预览并应用经过版本校验的 SDL 设计编辑或布局生成结果。                                                    |
| `texsys engineering` | 子命令组 | 检查工程适配器输入并在独立工作进程中执行可复现的工程判据评价。                                                 |
| `texsys package`     | 子命令组 | 打包、发布、浏览并管理带版本与适用范围声明的工程能力包。                                                       |
| `texsys pex`         | 子命令组 | 执行空间路由寄生参数提取（PEX）、LVS 对账、Layout 后仿真与 3D CAE 场叠加刷新。                                 |
| `texsys sysda`       | 子命令组 | 检视多视图灰盒 PDK、解析 FMI/FMU 灰盒包，并运行快/慢双循环 AIDC 综合与签核。                                   |
| `texsys ide`         | 子命令组 | 同步生成无工具锁定的跨 IDE（VS Code / Antigravity）与 CI 配置文件。                                            |
| `texsys schema`      | 子命令组 | 导出用于跨 IDE 校验与自动补全的标准 JSON Schema（Draft 2020-12）。                                             |
| `texsys scene`       | 子命令组 | 无界面读取并检查 OpenUSD（`.usda` / `.usd`）工程三维场景。                                                     |

## 顶层命令详解

### `texsys init`

初始化最小 `texsys` 工程目录结构（`texsys.toml`、`src/`、`assets/`、`build/`、`.gitignore`），不覆盖已有文件。

```bash
uv run --locked texsys init [选项]
```

| 参数 / 选项    | 类型   | 必填 | 默认值 | 说明                                     |
| :------------- | :----- | :--- | :----- | :--------------------------------------- |
| `--path`, `-p` | `path` | 否   | `.`    | 目标工程根目录路径，默认为当前工作目录。 |

### `texsys info`

扫描并报告项目元数据、布局目录、依赖声明与 `texsys.lock` 锁定状态。

```bash
uv run --locked texsys info [选项]
```

| 参数 / 选项    | 类型   | 必填 | 默认值 | 说明                                     |
| :------------- | :----- | :--- | :----- | :--------------------------------------- |
| `--path`, `-p` | `path` | 否   | `.`    | 目标工程根目录路径，默认为当前工作目录。 |

### `texsys add`

向项目添加本地开发路径包或只读包源（Registry）版本包，重新解析依赖图、写入锁文件并同步。

```bash
uv run --locked texsys add <source> [选项]
```

| 参数 / 选项    | 类型   | 必填 | 默认值 | 说明                                     |
| :------------- | :----- | :--- | :----- | :--------------------------------------- |
| `source`       | `str`  | 是   | 无     | 本地路径、源文件名或能力包目录路径。     |
| `--path`, `-p` | `path` | 否   | `.`    | 目标工程根目录路径，默认为当前工作目录。 |
| `--version`    | `str`  | 否   | 无     | 要求精确匹配的能力包版本号。             |
| `--registry`   | `str`  | 否   | 无     | 共享包目录路径或只读 HTTP 包源地址。     |

### `texsys remove`

移除指定的直接依赖项，重新锁定并同步依赖目录。

```bash
uv run --locked texsys remove <name> [选项]
```

| 参数 / 选项    | 类型   | 必填 | 默认值 | 说明                                     |
| :------------- | :----- | :--- | :----- | :--------------------------------------- |
| `name`         | `str`  | 是   | 无     | 直接依赖或目标能力包的名称。             |
| `--path`, `-p` | `path` | 否   | `.`    | 目标工程根目录路径，默认为当前工作目录。 |

### `texsys lock`

解析声明的设计依赖并写入或核验 `texsys.lock`（加 `--check` 时只检不写）。

```bash
uv run --locked texsys lock [选项]
```

| 参数 / 选项    | 类型      | 必填 | 默认值  | 说明                                     |
| :------------- | :-------- | :--- | :------ | :--------------------------------------- |
| `--path`, `-p` | `path`    | 否   | `.`     | 目标工程根目录路径，默认为当前工作目录。 |
| `--check`      | `boolean` | 否   | `false` | 仅执行检查，不写入或修改任何文件。       |

### `texsys sync`

严格按照 `texsys.lock` 将工程能力包内容还原至构建依赖目录，不修改锁文件。

```bash
uv run --locked texsys sync [选项]
```

| 参数 / 选项    | 类型   | 必填 | 默认值 | 说明                                     |
| :------------- | :----- | :--- | :----- | :--------------------------------------- |
| `--path`, `-p` | `path` | 否   | `.`    | 目标工程根目录路径，默认为当前工作目录。 |

### `texsys check`

校验项目布局、解析并执行 SDL 形式检查及所声明的领域静态规则，返回规范四态退出码。

```bash
uv run --locked texsys check [选项]
```

| 参数 / 选项    | 类型      | 必填 | 默认值  | 说明                                     |
| :------------- | :-------- | :--- | :------ | :--------------------------------------- |
| `--path`, `-p` | `path`    | 否   | `.`     | 目标工程根目录路径，默认为当前工作目录。 |
| `--json`       | `boolean` | 否   | `false` | 以机器可读的结构化 JSON 格式输出。       |

### `texsys lint`

报告 SDL 源文件的风格与静态规则问题，不修改源文件内容。

```bash
uv run --locked texsys lint [选项]
```

| 参数 / 选项    | 类型      | 必填 | 默认值  | 说明                                     |
| :------------- | :-------- | :--- | :------ | :--------------------------------------- |
| `--path`, `-p` | `path`    | 否   | `.`     | 目标工程根目录路径，默认为当前工作目录。 |
| `--json`       | `boolean` | 否   | `false` | 以机器可读的结构化 JSON 格式输出。       |

### `texsys format`

规范化格式化 SDL JSON 交换文件，不改变语义取值（别名 `texsys fmt`）。

```bash
uv run --locked texsys format [选项]
```

| 参数 / 选项    | 类型      | 必填 | 默认值  | 说明                                     |
| :------------- | :-------- | :--- | :------ | :--------------------------------------- |
| `--path`, `-p` | `path`    | 否   | `.`     | 目标工程根目录路径，默认为当前工作目录。 |
| `--check`      | `boolean` | 否   | `false` | 仅执行检查，不写入或修改任何文件。       |
| `--diff`       | `boolean` | 否   | `false` | 输出统一文本差异而不修改文件。           |

### `texsys build`

校验锁定输入与依赖，按拓扑顺序确定性构建选定的工程目标与交付物，支持监听模式。

```bash
uv run --locked texsys build [选项]
```

| 参数 / 选项    | 类型          | 必填 | 默认值  | 说明                                          |
| :------------- | :------------ | :--- | :------ | :-------------------------------------------- |
| `--path`, `-p` | `path`        | 否   | `.`     | 目标工程根目录路径，默认为当前工作目录。      |
| `--target`     | `str`         | 否   | 无      | 指定构建目标及其上游依赖，可重复传入。        |
| `--profile`    | `str`         | 否   | 无      | 覆盖目标默认使用的构建配置档案（profile）。   |
| `--scope`      | `str`         | 否   | 无      | 以 JSON 对象字符串覆盖目标构建范围（scope）。 |
| `--watch`      | `boolean`     | 否   | `false` | 监听源输入落盘稳定后自动重新触发构建。        |
| `--debounce`   | `float range` | 否   | `2.0`   | `--watch` 模式的防抖静默时间（秒）。          |

### `texsys test`

执行声明的行为与容量测试工况（激励、求解与断言），可选输出 JUnit XML 报告。

```bash
uv run --locked texsys test [选项]
```

| 参数 / 选项    | 类型   | 必填 | 默认值  | 说明                                            |
| :------------- | :----- | :--- | :------ | :---------------------------------------------- |
| `--path`, `-p` | `path` | 否   | `.`     | 目标工程根目录路径，默认为当前工作目录。        |
| `--scenario`   | `str`  | 否   | 无      | 工程 `assets/` 目录下的固定测试或仿真工况路径。 |
| `--backend`    | `str`  | 否   | `scipy` | 物理求解后端选择（`scipy` 或 `openmodelica`）。 |
| `--junit`      | `path` | 否   | 无      | 将测试结果导出为标准 JUnit XML 报告路径。       |

### `texsys sim`

执行几何安装事件与独立碰撞断言验证。

```bash
uv run --locked texsys sim [选项]
```

| 参数 / 选项    | 类型   | 必填 | 默认值  | 说明                                     |
| :------------- | :----- | :--- | :------ | :--------------------------------------- |
| `--path`, `-p` | `path` | 否   | `.`     | 目标工程根目录路径，默认为当前工作目录。 |
| `--kind`       | `str`  | 否   | `event` | 仿真模型类型（当前实现为 `event`）。     |

### `texsys studio`

启动本地 Electron 桌面工作台 Tex Studio，可选直接绑定指定项目目录。

```bash
uv run --locked texsys studio [选项]
```

| 参数 / 选项       | 类型   | 必填 | 默认值 | 说明                                     |
| :---------------- | :----- | :--- | :----- | :--------------------------------------- |
| `--project`, `-p` | `path` | 否   | 无     | 目标工程根目录路径，默认为当前工作目录。 |

### `texsys diagnostics`

汇总 Tier 1（形式检查）、Tier 2（领域规则）与 Tier 3（构建/PV：DRC/LVS/PEX）双锚定诊断，支持导出 SARIF 2.1.0。

```bash
uv run --locked texsys diagnostics [选项]
```

| 参数 / 选项      | 类型      | 必填 | 默认值  | 说明                                                        |
| :--------------- | :-------- | :--- | :------ | :---------------------------------------------------------- |
| `--path`, `-p`   | `path`    | 否   | `.`     | 目标工程根目录路径，默认为当前工作目录。                    |
| `--tier`         | `str`     | 否   | `all`   | 筛选诊断层级：`all`、`1`、`2`、`3` 或逗号组合（如 `1,2`）。 |
| `--format`       | `str`     | 否   | `text`  | 输出格式选择（如 `text`、`json`、`sarif`、`markdown`）。    |
| `--output`, `-o` | `path`    | 否   | 无      | 输出文件路径（相对工程根目录或绝对路径）。                  |
| `--json`         | `boolean` | 否   | `false` | 以机器可读的结构化 JSON 格式输出。                          |

### `texsys diff`

计算工程语义差异（SDL、IR、布局移动/脱离、依赖与活动诊断对比），支持 Markdown 与 JSON。

```bash
uv run --locked texsys diff [选项]
```

| 参数 / 选项      | 类型   | 必填 | 默认值     | 说明                                                     |
| :--------------- | :----- | :--- | :--------- | :------------------------------------------------------- |
| `--path`, `-p`   | `path` | 否   | `.`        | 目标工程根目录路径，默认为当前工作目录。                 |
| `--base`         | `str`  | 否   | `HEAD`     | 用于差异对比的 Git 基线引用（默认 `HEAD`）。             |
| `--base-dir`     | `path` | 否   | 无         | 指定另一目录替代 Git 引用进行对比。                      |
| `--format`       | `str`  | 否   | `markdown` | 输出格式选择（如 `text`、`json`、`sarif`、`markdown`）。 |
| `--output`, `-o` | `path` | 否   | 无         | 输出文件路径（相对工程根目录或绝对路径）。               |

### `texsys run`

发现并无界面执行项目验证、构建、PEX、SysDA 与工作区 `.vscode/tasks.json` 任务。

```bash
uv run --locked texsys run [task_id] [选项]
```

| 参数 / 选项    | 类型      | 必填 | 默认值  | 说明                                              |
| :------------- | :-------- | :--- | :------ | :------------------------------------------------ |
| `task_id`      | `str`     | 否   | 无      | 由 `texsys run --list` 发现的任务标识或唯一名称。 |
| `--path`, `-p` | `path`    | 否   | `.`     | 目标工程根目录路径，默认为当前工作目录。          |
| `--list`, `-l` | `boolean` | 否   | `false` | 列出当前工程与工作区发现的所有可执行任务。        |
| `--dry-run`    | `boolean` | 否   | `false` | 仅打印解析后的任务命令而不实际执行。              |
| `--json`       | `boolean` | 否   | `false` | 以机器可读的结构化 JSON 格式输出。                |

### `texsys mcp`

通过标准 stdio 启动 Model Context Protocol（MCP）服务端，为外部智能体提供确定性工程工具与只读资源。

```bash
uv run --locked texsys mcp [选项]
```

| 参数 / 选项    | 类型   | 必填 | 默认值 | 说明                                     |
| :------------- | :----- | :--- | :----- | :--------------------------------------- |
| `--path`, `-p` | `path` | 否   | `.`    | 目标工程根目录路径，默认为当前工作目录。 |

### `texsys lsp`

通过标准 stdio 启动 Texsys Language Server（LSP 3.17），提供三级双锚定诊断、Hover、补全与 InlayHint。

```bash
uv run --locked texsys lsp [选项]
```

| 参数 / 选项    | 类型   | 必填 | 默认值 | 说明                                     |
| :------------- | :----- | :--- | :----- | :--------------------------------------- |
| `--path`, `-p` | `path` | 否   | 无     | 目标工程根目录路径，默认为当前工作目录。 |

## 设计编辑与索引（`texsys design`）

检查、预览并应用经过版本校验的 SDL 设计编辑或布局生成结果。

### `texsys design inspect`

返回当前 SDL 或布局源文件及其输入修订摘要 JSON。

```bash
uv run --locked texsys design inspect [选项]
```

| 参数 / 选项    | 类型   | 必填 | 默认值            | 说明                                     |
| :------------- | :----- | :--- | :---------------- | :--------------------------------------- |
| `--path`, `-p` | `path` | 否   | `.`               | 目标工程根目录路径，默认为当前工作目录。 |
| `--source`     | `str`  | 否   | `system.sdl.json` | 本地路径、源文件名或能力包目录路径。     |

### `texsys design index`

索引项目部件库定义、模块清单（`module.toml`）及实例组合层级。

```bash
uv run --locked texsys design index [选项]
```

| 参数 / 选项    | 类型      | 必填 | 默认值 | 说明                                     |
| :------------- | :-------- | :--- | :----- | :--------------------------------------- |
| `--path`, `-p` | `path`    | 否   | `.`    | 目标工程根目录路径，默认为当前工作目录。 |
| `--json`       | `boolean` | 否   | `true` | 以机器可读的结构化 JSON 格式输出。       |

### `texsys design plan`

从文件或标准输入读取编辑请求并生成带内容摘要的变更预览。

```bash
uv run --locked texsys design plan <request> [选项]
```

| 参数 / 选项    | 类型   | 必填 | 默认值 | 说明                                                |
| :------------- | :----- | :--- | :----- | :-------------------------------------------------- |
| `request`      | `str`  | 是   | 无     | 变更请求 JSON 文件路径，或传入 `-` 从标准输入读取。 |
| `--path`, `-p` | `path` | 否   | `.`    | 目标工程根目录路径，默认为当前工作目录。            |

### `texsys design apply`

在输入修订未漂移的前提下应用已预览的设计变更请求。

```bash
uv run --locked texsys design apply <request> [选项]
```

| 参数 / 选项    | 类型   | 必填 | 默认值 | 说明                                                |
| :------------- | :----- | :--- | :----- | :-------------------------------------------------- |
| `request`      | `str`  | 是   | 无     | 变更请求 JSON 文件路径，或传入 `-` 从标准输入读取。 |
| `--plan`       | `str`  | 是   | 无     | 由 `plan` 预览命令返回的输入摘要指纹。              |
| `--path`, `-p` | `path` | 否   | `.`    | 目标工程根目录路径，默认为当前工作目录。            |

### `texsys design generate`

将布局生成器的输出以显式归属记录写入 `.placement.json` 布局源文件。

```bash
uv run --locked texsys design generate <generator> [选项]
```

| 参数 / 选项    | 类型   | 必填 | 默认值 | 说明                                             |
| :------------- | :----- | :--- | :----- | :----------------------------------------------- |
| `generator`    | `str`  | 是   | 无     | 布局生成器标识，格式为 `<package>:<generator>`。 |
| `--apply`      | `str`  | 否   | 无     | 配合先前预览返回的摘要指纹直接应用生成结果。     |
| `--path`, `-p` | `path` | 否   | `.`    | 目标工程根目录路径，默认为当前工作目录。         |

## 工程适配与评价（`texsys engineering`）

检查工程适配器输入并在独立工作进程中执行可复现的工程判据评价。

### `texsys engineering inspect`

以 JSON 返回工程适配器输入、运行历史、当前适用性与诊断。

```bash
uv run --locked texsys engineering inspect [选项]
```

| 参数 / 选项    | 类型   | 必填 | 默认值 | 说明                                                                     |
| :------------- | :----- | :--- | :----- | :----------------------------------------------------------------------- |
| `--path`, `-p` | `path` | 否   | `.`    | 目标工程根目录路径，默认为当前工作目录。                                 |
| `--adapter`    | `str`  | 否   | 无     | 工程适配器标识（如 `datacenter:fws-change` 或 `hvac:capacity-change`）。 |

### `texsys engineering run`

针对固定设计基线执行工程检查并保留可追溯证据；工程不满足时返回退出码 `1`。

```bash
uv run --locked texsys engineering run <adapter> [选项]
```

| 参数 / 选项    | 类型   | 必填 | 默认值 | 说明                                                                     |
| :------------- | :----- | :--- | :----- | :----------------------------------------------------------------------- |
| `adapter`      | `str`  | 是   | 无     | 工程适配器标识（如 `datacenter:fws-change` 或 `hvac:capacity-change`）。 |
| `--path`, `-p` | `path` | 否   | `.`    | 目标工程根目录路径，默认为当前工作目录。                                 |

## 工程能力包管理（`texsys package`）

打包、发布、浏览并管理带版本与适用范围声明的工程能力包。

### `texsys package pack`

将能力包源码、资产及声明依赖打包为可移植 `.texpkg` 不可变归档。

```bash
uv run --locked texsys package pack <source> [选项]
```

| 参数 / 选项      | 类型   | 必填 | 默认值 | 说明                                 |
| :--------------- | :----- | :--- | :----- | :----------------------------------- |
| `source`         | `path` | 是   | 无     | 本地路径、源文件名或能力包目录路径。 |
| `--output`, `-o` | `path` | 否   | 无     | 导出文件或交付物输出目录路径。       |

### `texsys package publish`

将不可变精确版本的能力包发布到本地或共享仓库（Registry），禁止覆盖同版本。

```bash
uv run --locked texsys package publish <source> [选项]
```

| 参数 / 选项  | 类型   | 必填 | 默认值 | 说明                                 |
| :----------- | :----- | :--- | :----- | :----------------------------------- |
| `source`     | `path` | 是   | 无     | 本地路径、源文件名或能力包目录路径。 |
| `--registry` | `path` | 是   | 无     | 共享包目录路径或只读 HTTP 包源地址。 |

### `texsys package list`

浏览指定包源中的可用能力包与版本，不修改当前项目。

```bash
uv run --locked texsys package list [选项]
```

| 参数 / 选项     | 类型   | 必填 | 默认值 | 说明                                 |
| :-------------- | :----- | :--- | :----- | :----------------------------------- |
| `--registry`    | `path` | 是   | 无     | 共享包目录路径或只读 HTTP 包源地址。 |
| `--query`, `-q` | `str`  | 否   | ``     | 按关键字搜索能力包名称或描述。       |

### `texsys package show`

查看已发布能力包的内容清单、声明能力、适用范围与运行时要求。

```bash
uv run --locked texsys package show <name> [选项]
```

| 参数 / 选项  | 类型  | 必填 | 默认值 | 说明                                 |
| :----------- | :---- | :--- | :----- | :----------------------------------- |
| `name`       | `str` | 是   | 无     | 直接依赖或目标能力包的名称。         |
| `--version`  | `str` | 是   | 无     | 要求精确匹配的能力包版本号。         |
| `--registry` | `str` | 是   | 无     | 共享包目录路径或只读 HTTP 包源地址。 |

### `texsys package status`

分别报告项目声明、锁定、同步与运行时依赖的真实状态。

```bash
uv run --locked texsys package status [选项]
```

| 参数 / 选项    | 类型   | 必填 | 默认值 | 说明                                     |
| :------------- | :----- | :--- | :----- | :--------------------------------------- |
| `--path`, `-p` | `path` | 否   | `.`    | 目标工程根目录路径，默认为当前工作目录。 |

### `texsys package plan`

在应用前预览能力包版本与内容变更影响。

```bash
uv run --locked texsys package plan <request> [选项]
```

| 参数 / 选项    | 类型   | 必填 | 默认值 | 说明                                                |
| :------------- | :----- | :--- | :----- | :-------------------------------------------------- |
| `request`      | `path` | 是   | 无     | 变更请求 JSON 文件路径，或传入 `-` 从标准输入读取。 |
| `--path`, `-p` | `path` | 否   | `.`    | 目标工程根目录路径，默认为当前工作目录。            |

### `texsys package test`

运行能力包自带单元测试（包测试通过不代表消费项目设计签核通过）。

```bash
uv run --locked texsys package test <name> [选项]
```

| 参数 / 选项    | 类型   | 必填 | 默认值 | 说明                                     |
| :------------- | :----- | :--- | :----- | :--------------------------------------- |
| `name`         | `str`  | 是   | 无     | 直接依赖或目标能力包的名称。             |
| `--path`, `-p` | `path` | 否   | `.`    | 目标工程根目录路径，默认为当前工作目录。 |

### `texsys package apply`

仅在输入未漂移时应用已明确预览的依赖变更请求。

```bash
uv run --locked texsys package apply <request> [选项]
```

| 参数 / 选项    | 类型   | 必填 | 默认值 | 说明                                                |
| :------------- | :----- | :--- | :----- | :-------------------------------------------------- |
| `request`      | `path` | 是   | 无     | 变更请求 JSON 文件路径，或传入 `-` 从标准输入读取。 |
| `--plan`       | `str`  | 是   | 无     | 由 `plan` 预览命令返回的输入摘要指纹。              |
| `--path`, `-p` | `path` | 否   | `.`    | 目标工程根目录路径，默认为当前工作目录。            |

## 寄生参数提取与后仿（`texsys pex`）

执行空间路由寄生参数提取（PEX）、LVS 对账、Layout 后仿真与 3D CAE 场叠加刷新。

### `texsys pex extract`

从三维路由几何提取物理寄生参数，执行 LVS 与预算校核，并刷新诊断与叠加层。

```bash
uv run --locked texsys pex extract [选项]
```

| 参数 / 选项    | 类型      | 必填 | 默认值  | 说明                                                           |
| :------------- | :-------- | :--- | :------ | :------------------------------------------------------------- |
| `--path`, `-p` | `path`    | 否   | `.`     | 目标工程根目录路径，默认为当前工作目录。                       |
| `--routing`    | `str`     | 否   | 无      | 指定相对工程根目录的路由 JSON 文件路径。                       |
| `--discipline` | `str`     | 否   | 无      | 按专业过滤（如 `hvac`、`electrical`、`optical`）。             |
| `--scene`      | `boolean` | 否   | `false` | 同时生成与 PEX `prim_path` 对应的三维 OpenUSD（`.usda`）场景。 |
| `--json`       | `boolean` | 否   | `false` | 以机器可读的结构化 JSON 格式输出。                             |

### `texsys pex eval`

按 Pre-Layout 或 Post-Layout（PEX 反注）模式运行动态工况评估并刷新 Tier 3 诊断。

```bash
uv run --locked texsys pex eval [选项]
```

| 参数 / 选项        | 类型   | 必填 | 默认值        | 说明                                                  |
| :----------------- | :----- | :--- | :------------ | :---------------------------------------------------- |
| `--scenario`, `-s` | `str`  | 是   | 无            | 工程 `assets/` 目录下的固定测试或仿真工况路径。       |
| `--path`, `-p`     | `path` | 否   | `.`           | 目标工程根目录路径，默认为当前工作目录。              |
| `--mode`           | `str`  | 否   | `post-layout` | 仿真参数模式：`auto`、`pre-layout` 或 `post-layout`。 |
| `--backend`        | `str`  | 否   | `scipy`       | 物理求解后端选择（`scipy` 或 `openmodelica`）。       |

### `texsys pex status`

展示当前项目的 PEX 提取产物、LVS 一致性状态与性能预算余量摘要。

```bash
uv run --locked texsys pex status [选项]
```

| 参数 / 选项    | 类型      | 必填 | 默认值  | 说明                                     |
| :------------- | :-------- | :--- | :------ | :--------------------------------------- |
| `--path`, `-p` | `path`    | 否   | `.`     | 目标工程根目录路径，默认为当前工作目录。 |
| `--json`       | `boolean` | 否   | `false` | 以机器可读的结构化 JSON 格式输出。       |

## SysDA 多视图 PDK 与综合（`texsys sysda`）

检视多视图灰盒 PDK、解析 FMI/FMU 灰盒包，并运行快/慢双循环 AIDC 综合与签核。

### `texsys sysda pdk-inspect`

检视包含 `module.toml` 的多视图 PDK 标准单元（LEF、Symbol、Liberty `.lib`、Behavior 与 FMU）。

```bash
uv run --locked texsys sysda pdk-inspect <module_dir> [选项]
```

| 参数 / 选项  | 类型      | 必填 | 默认值  | 说明                                     |
| :----------- | :-------- | :--- | :------ | :--------------------------------------- |
| `module_dir` | `path`    | 是   | 无      | 包含 `module.toml` 的 PDK 模块目录路径。 |
| `--json`     | `boolean` | 否   | `false` | 以机器可读的结构化 JSON 格式输出。       |

### `texsys sysda fmu-inspect`

在不执行原生二进制代码的前提下静态解析标准 FMI 2.0/3.0 `.fmu` 归档清单与端口。

```bash
uv run --locked texsys sysda fmu-inspect <fmu_path> [选项]
```

| 参数 / 选项 | 类型      | 必填 | 默认值  | 说明                                   |
| :---------- | :-------- | :--- | :------ | :------------------------------------- |
| `fmu_path`  | `path`    | 是   | 无      | 标准 FMI 2.0/3.0 `.fmu` 归档文件路径。 |
| `--json`    | `boolean` | 否   | `false` | 以机器可读的结构化 JSON 格式输出。     |

### `texsys sysda synthesize`

从 `aidc.intent.json` 出发运行快循环帕累托综合，并将 Top-K 方案送入慢循环多灰盒动态签核。

```bash
uv run --locked texsys sysda synthesize <intent_file> [选项]
```

| 参数 / 选项      | 类型      | 必填 | 默认值  | 说明                                                          |
| :--------------- | :-------- | :--- | :------ | :------------------------------------------------------------ |
| `intent_file`    | `path`    | 是   | 无      | `aidc.intent.json` 综合意图文件路径。                         |
| `--output`, `-o` | `path`    | 否   | 无      | 综合交付物输出目录路径。                                      |
| `--top-k`        | `int`     | 否   | `8`     | 送入慢循环灰盒联合仿真的帕累托候选方案上限数量。              |
| `--pdk-root`     | `path`    | 否   | 无      | 包含官方 PDK 模块的 `texsys` 仓库根目录（可选）。             |
| `--fmu`          | `path`    | 否   | 无      | 在慢循环签核中挂载到首台 CDU 的原生 FMI 2.0 `.fmu` 灰盒路径。 |
| `--json`         | `boolean` | 否   | `false` | 以机器可读的结构化 JSON 格式输出。                            |

## 跨 IDE 与 CI 配置同步（`texsys ide`）

同步生成无工具锁定的跨 IDE（VS Code / Antigravity）与 CI 配置文件。

### `texsys ide sync`

生成纯标准 `.vscode/tasks.json`、`.vscode/launch.json`，可选同步 `.vscode/mcp.json` 与 GitHub Actions 工作流。

```bash
uv run --locked texsys ide sync [选项]
```

| 参数 / 选项        | 类型      | 必填 | 默认值  | 说明                                                      |
| :----------------- | :-------- | :--- | :------ | :-------------------------------------------------------- |
| `--path`, `-p`     | `path`    | 否   | `.`     | 目标工程根目录路径，默认为当前工作目录。                  |
| `--vscode`         | `boolean` | 否   | `true`  | 生成标准 `.vscode/tasks.json` 与 `.vscode/launch.json`。  |
| `--mcp`            | `boolean` | 否   | `false` | 生成标准 `.vscode/mcp.json` 供外部 AI 客户端连接。        |
| `--github-actions` | `boolean` | 否   | `false` | 生成无界面 `.github/workflows/texsys-verify.yml` 工作流。 |
| `--force`          | `boolean` | 否   | `false` | 强制覆盖工作区中已有的配置文件。                          |
| `--json`           | `boolean` | 否   | `false` | 以机器可读的结构化 JSON 格式输出。                        |

## JSON Schema 导出（`texsys schema`）

导出用于跨 IDE 校验与自动补全的标准 JSON Schema（Draft 2020-12）。

### `texsys schema export`

导出 5 份标准 JSON Schema 文件至目标目录，支持零扩展编辑校验。

```bash
uv run --locked texsys schema export [选项]
```

| 参数 / 选项      | 类型      | 必填 | 默认值    | 说明                               |
| :--------------- | :-------- | :--- | :-------- | :--------------------------------- |
| `--output`, `-o` | `path`    | 否   | `schemas` | 导出文件或交付物输出目录路径。     |
| `--json`         | `boolean` | 否   | `false`   | 以机器可读的结构化 JSON 格式输出。 |

## OpenUSD 场景无界面检视（`texsys scene`）

无界面读取并检查 OpenUSD（`.usda` / `.usd`）工程三维场景。

### `texsys scene inspect`

将 OpenUSD 场景无界面解析为 ViewBridge 兼容的 SceneRenderer JSON（含对象、源映射与 CAE 色标）。

```bash
uv run --locked texsys scene inspect <scene_file> [选项]
```

| 参数 / 选项       | 类型      | 必填 | 默认值  | 说明                                                 |
| :---------------- | :-------- | :--- | :------ | :--------------------------------------------------- |
| `scene_file`      | `str`     | 是   | 无      | 相对项目目录或绝对路径的 `.usda` / `.usd` 场景文件。 |
| `--path`, `-p`    | `path`    | 否   | `.`     | 目标工程根目录路径，默认为当前工作目录。             |
| `--geometry-only` | `boolean` | 否   | `false` | 省略 authored prim 属性以减小 JSON 负载体积。        |
| `--json`          | `boolean` | 否   | `false` | 以机器可读的结构化 JSON 格式输出。                   |
