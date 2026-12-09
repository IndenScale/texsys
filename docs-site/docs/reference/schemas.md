---
title: JSON Schema 数据契约参考
description: 由 texsys.schemas 自动导出的 10 份标准 Draft 2020-12 JSON Schema 参考手册
---

# JSON Schema 数据契约参考

> 本文档及可下载的 Schema 文件由 `docs-site/scripts/generate_references.py` 从 `src/texsys/schemas.py` 自动导出，遵循 JSON Schema Draft 2020-12 标准。

将以下任意 Schema 下载或通过 `texsys schema export` 导出到本地后，VS Code、Antigravity IDE 与各类编辑器无需安装专用插件即可直接获得结构校验与字段自动补全。

## 本地导出与编辑器零扩展接入

```bash
uv run --locked texsys schema export -o .vscode/schemas
```

也可以在工作区 `.vscode/settings.json` 中显式绑定文件模式：

```json
{
  "json.schemas": [
    {
      "fileMatch": ["*.sdl.json"],
      "url": "./.vscode/schemas/sdl.schema.json"
    },
    {
      "fileMatch": ["*.placement.json"],
      "url": "./.vscode/schemas/placement.schema.json"
    },
    {
      "fileMatch": ["*.routing.json"],
      "url": "./.vscode/schemas/routing.schema.json"
    },
    {
      "fileMatch": ["*.intent.json"],
      "url": "./.vscode/schemas/intent.schema.json"
    },
    {
      "fileMatch": ["*.ir.json"],
      "url": "./.vscode/schemas/ir.schema.json"
    }
  ]
}
```

## 模式总览与直接下载

| Schema 文件                 | 匹配文件名            | 用途说明                                                                                                             | 离线下载                                                             |
| :-------------------------- | :-------------------- | :------------------------------------------------------------------------------------------------------------------- | :------------------------------------------------------------------- |
| `sdl.schema.json`           | `*.sdl.json`          | 声明式系统描述语言（SDL）交换子集 v2，表达组件定义、端口契约、实例化、显式连接、具名网络与参数行为状态。             | [下载 sdl.schema.json](/schemas/sdl.schema.json)                     |
| `placement.schema.json`     | `*.placement.json`    | 记录工程实例在本地参考坐标系中的三维位姿、旋转角、固定/自由约束状态，以及手工编辑脱离生成器的 `detached_from` 溯源。 | [下载 placement.schema.json](/schemas/placement.schema.json)         |
| `routing.schema.json`       | `*.routing.json`      | 描述暖通管路、电力母排、光缆与给排水通道的三维航点序列与关联实体映射，供 PEX 寄生参数提取消费。                      | [下载 routing.schema.json](/schemas/routing.schema.json)             |
| `intent.schema.json`        | `*.intent.json`       | 定义 AIDC 算力负载规模、多目标权重、搜索空间离散轴、约束红线及慢循环故障穿越工况清单。                               | [下载 intent.schema.json](/schemas/intent.schema.json)               |
| `ir.schema.json`            | `*.ir.json`           | 承载固化后的机房建筑边界、立柱障碍、机柜阵列、空调与 CDU 实体清单等结构化中间表示。                                  | [下载 ir.schema.json](/schemas/ir.schema.json)                       |
| `requirements.schema.json`  | `*.requirements.json` | 声明工程指标预算、验证器绑定、分层验收档位（`fast`/`pr`/`nightly`）与显式豁免记录。                                  | [下载 requirements.schema.json](/schemas/requirements.schema.json)   |
| `signoff-deck.schema.json`  | `*.deck.json`         | 定义里程碑签核范围、跨专业责任角色、跨专业接口绑定、验证计划与不可变 `.txdeck` 打包策略。                            | [下载 signoff-deck.schema.json](/schemas/signoff-deck.schema.json)   |
| `fsm.schema.json`           | `*.fsm.json`          | 描述群控切换、故障保护与安全关键不变量的声明式有限状态机模型及参数状态溯源。                                         | [下载 fsm.schema.json](/schemas/fsm.schema.json)                     |
| `control-graph.schema.json` | `*.control.json`      | 定义多采样率、传输延迟、信号路由与时序断言的闭环控制图实验配置。                                                     | [下载 control-graph.schema.json](/schemas/control-graph.schema.json) |
| `mpc.schema.json`           | `*.mpc.json`          | 声明预测时域、控制时域、状态/控制量约束、预测模型及求解退化安全回退策略。                                            | [下载 mpc.schema.json](/schemas/mpc.schema.json)                     |

## SDL JSON 交换文档（`*.sdl.json`）

- **标准标识 (`$id`)**：`https://indenscale.github.io/texsys/schemas/sdl.schema.json`
- **顶层必填字段**：无强制字段
- **在线文件**：[sdl.schema.json](/schemas/sdl.schema.json)

| 顶层属性 | 类型 | 中文说明 |
| :------- | :--- | :------- |

## 权威空间布局源（`*.placement.json`）

- **标准标识 (`$id`)**：`https://indenscale.github.io/texsys/schemas/placement.schema.json`
- **顶层必填字段**：`schema_version`, `component`, `frame`, `placements`
- **在线文件**：[placement.schema.json](/schemas/placement.schema.json)

| 顶层属性         | 类型                 | 中文说明                                                                             |
| :--------------- | :------------------- | :----------------------------------------------------------------------------------- |
| `$schema`        | `string`             | 可选 JSON Schema 校验地址，用于编辑器智能提示。                                      |
| `schema_version` | `integer (常量 `1`)` | 数据模式版本号（整数）。                                                             |
| `component`      | `string`             | 该布局文件所属的 SDL 组件名称。                                                      |
| `frame`          | `object`             | 空间坐标参考系、长度单位（`m`）与垂直朝向轴（`Z`）。                                 |
| `placements`     | `object`             | 按实例路径索引的位姿记录集合，支持 `fixed`/`partial`/`unplaced` 及 `detached_from`。 |

## 三维空间路由源（`*.routing.json`）

- **标准标识 (`$id`)**：`https://indenscale.github.io/texsys/schemas/routing.schema.json`
- **顶层必填字段**：`schema_version`, `routes`
- **在线文件**：[routing.schema.json](/schemas/routing.schema.json)

| 顶层属性         | 类型                 | 中文说明                                                                       |
| :--------------- | :------------------- | :----------------------------------------------------------------------------- |
| `$schema`        | `string`             | 可选 JSON Schema 校验地址，用于编辑器智能提示。                                |
| `schema_version` | `integer (常量 `1`)` | 数据模式版本号（整数）。                                                       |
| `discipline`     | `string`             | 路由所属工程专业（`hvac`、`electrical`、`optical`、`plumbing`）。              |
| `routes`         | `array`              | 三维路由条目数组，每条包含 `id`、`entity_id`、`waypoints` 及可选 `prim_path`。 |

## SysDA 双循环综合意图（`*.intent.json`）

- **标准标识 (`$id`)**：`https://indenscale.github.io/texsys/schemas/intent.schema.json`
- **顶层必填字段**：`project_name`
- **在线文件**：[intent.schema.json](/schemas/intent.schema.json)

| 顶层属性          | 类型      | 中文说明                                                 |
| :---------------- | :-------- | :------------------------------------------------------- |
| `$schema`         | `string`  | 可选 JSON Schema 校验地址，用于编辑器智能提示。          |
| `schema_version`  | `integer` | 数据模式版本号（整数）。                                 |
| `project_name`    | `string`  | 综合项目名称。                                           |
| `it_load_mw`      | `number`  | 目标 IT 总功率（MW，必须大于 0）。                       |
| `constraints`     | `object`  | 场地尺寸、铜缆直连上限、通道净宽、PUE 上限等强约束对象。 |
| `objectives`      | `array`   | 帕累托优化目标键列表（如 CAPEX、PUE、占地）。            |
| `search_space`    | `object`  | 综合器遍历的离散参数空间定义。                           |
| `fault_scenarios` | `array`   | 慢循环动态仿真需要验证的阶跃、闪断与设备退出工况。       |

## 设施场地中间表示（`*.ir.json`）

- **标准标识 (`$id`)**：`https://indenscale.github.io/texsys/schemas/ir.schema.json`
- **顶层必填字段**：无强制字段
- **在线文件**：[ir.schema.json](/schemas/ir.schema.json)

| 顶层属性         | 类型      | 中文说明                                        |
| :--------------- | :-------- | :---------------------------------------------- |
| `$schema`        | `string`  | 可选 JSON Schema 校验地址，用于编辑器智能提示。 |
| `schema_version` | `integer` | 数据模式版本号（整数）。                        |
| `project`        | `object`  | 项目基础信息与元数据对象。                      |
| `room`           | `object`  | 机房几何边界与标高定义。                        |
| `racks`          | `array`   | 机柜实体清单及其功耗/冷却属性。                 |
| `aisles`         | `array`   | 冷热通道与检修走廊几何定义。                    |
| `columns`        | `array`   | 需要避让的建筑结构柱障碍清单。                  |
| `ac_units`       | `array`   | 风侧列间或精密空调设备清单。                    |
| `cdus`           | `array`   | 液冷冷却液分配单元（CDU）设备清单。             |

## 工程需求与预算追踪契约（`*.requirements.json`）

- **标准标识 (`$id`)**：`https://indenscale.github.io/texsys/schemas/requirements.schema.json`
- **顶层必填字段**：`schema_version`, `requirements`
- **在线文件**：[requirements.schema.json](/schemas/requirements.schema.json)

| 顶层属性         | 类型                 | 中文说明                                                     |
| :--------------- | :------------------- | :----------------------------------------------------------- |
| `$schema`        | `string`             | 可选 JSON Schema 校验地址，用于编辑器智能提示。              |
| `schema_version` | `integer (常量 `1`)` | 数据模式版本号（整数）。                                     |
| `suite`          | `string`             | 结构化字段。                                                 |
| `profiles`       | `object`             | 自定义需求验证档位及包含层级集合。                           |
| `budgets`        | `array`              | 可复用工程指标预算限值清单（含比较算子、限值与单位）。       |
| `requirements`   | `array`              | 需求条目清单，绑定目标对象、预算、自动验证器及审批豁免信息。 |

## 声明式签核卷宗规范（`*.deck.json`）

- **标准标识 (`$id`)**：`https://indenscale.github.io/texsys/schemas/signoff-deck.schema.json`
- **顶层必填字段**：`schema_version`, `deck_id`, `title`, `milestone`, `scope`, `verification_plan`
- **在线文件**：[signoff-deck.schema.json](/schemas/signoff-deck.schema.json)

| 顶层属性               | 类型                 | 中文说明                                                      |
| :--------------------- | :------------------- | :------------------------------------------------------------ |
| `$schema`              | `string`             | 可选 JSON Schema 校验地址，用于编辑器智能提示。               |
| `schema_version`       | `integer (常量 `1`)` | 数据模式版本号（整数）。                                      |
| `deck_id`              | `string`             | 签核卷宗唯一标识符。                                          |
| `title`                | `string`             | 签核卷宗或规范标题。                                          |
| `milestone`            | `string`             | 所属工程设计里程碑标识。                                      |
| `commitment_level`     | `string`             | 对应的设计承诺层级声明。                                      |
| `previous_deck_digest` | `string`             | 上一版已封存签核卷宗的 SHA-256 摘要链。                       |
| `scope`                | `object`             | 本次签核覆盖范围、工况角点、排除项及已批准遗留项。            |
| `disciplines`          | `any`                | 参与签核的各工程专业角色、当前阶段与必需交付物。              |
| `principals`           | `array`              | 各签核责任角色、组织、专业归属与期望公钥指纹。                |
| `verification_plan`    | `object`             | 封存前必须执行的检查、构建目标、工程适配器、工况与规则报告。  |
| `interface_bindings`   | `array`              | 跨专业提资与消费接口契约及对应产物路径。                      |
| `deliverables`         | `array`              | 随签核卷宗一同封存的交付物相对路径清单。                      |
| `policy`               | `object`             | 封存策略开关（如是否要求干净 Git 工作区、是否允许假设参数）。 |

## 混合有限状态机控制契约（`*.fsm.json`）

- **标准标识 (`$id`)**：`https://indenscale.github.io/texsys/schemas/fsm.schema.json`
- **顶层必填字段**：`schema_version`, `kind`, `model`, `state`, `source`, `initial_state`, `states`, `transitions`
- **在线文件**：[fsm.schema.json](/schemas/fsm.schema.json)

| 顶层属性            | 类型                  | 中文说明                                                           |
| :------------------ | :-------------------- | :----------------------------------------------------------------- |
| `$schema`           | `string`              | 可选 JSON Schema 校验地址，用于编辑器智能提示。                    |
| `schema_version`    | `integer (常量 `1`)`  | 数据模式版本号（整数）。                                           |
| `kind`              | `string (常量 `fsm`)` | 声明式契约类型常量标识。                                           |
| `model`             | `string`              | 控制或状态机模型名称。                                             |
| `state`             | `string`              | 模型参数证据状态（`known`、`calibrated-reference` 或 `assumed`）。 |
| `source`            | `string`              | 模型与参数的公开文献、标准或设计依据出处。                         |
| `safety_critical`   | `boolean`             | 是否为安全关键控制逻辑。                                           |
| `initial_state`     | `string`              | 状态机初始状态名称。                                               |
| `fail_safe_state`   | `string`              | 异常或越界时退入的故障安全状态名称。                               |
| `inputs`            | `array`               | 输入信号端口定义列表。                                             |
| `outputs`           | `array`               | 输出控制信号端口定义列表。                                         |
| `parameters`        | `object`              | 命名控制参数字典。                                                 |
| `states`            | `object`              | 状态定义或状态变量约束集合。                                       |
| `transitions`       | `array`               | 状态机迁移条件、守卫与动作列表。                                   |
| `safety_invariants` | `array`               | 运行全程必须满足的安全不变量断言列表。                             |

## 混合控制图联仿工况（`*.control.json`）

- **标准标识 (`$id`)**：`https://indenscale.github.io/texsys/schemas/control-graph.schema.json`
- **顶层必填字段**：`schema_version`, `kind`, `duration_s`, `step_size_s`
- **在线文件**：[control-graph.schema.json](/schemas/control-graph.schema.json)

| 顶层属性           | 类型                            | 中文说明                                           |
| :----------------- | :------------------------------ | :------------------------------------------------- |
| `$schema`          | `string`                        | 可选 JSON Schema 校验地址，用于编辑器智能提示。    |
| `schema_version`   | `integer (常量 `1`)`            | 数据模式版本号（整数）。                           |
| `kind`             | `string (常量 `control-graph`)` | 声明式契约类型常量标识。                           |
| `duration_s`       | `number`                        | 控制图仿真总时长（秒）。                           |
| `step_size_s`      | `number`                        | 基础推进步长（秒）。                               |
| `step_mode`        | `string`                        | 多组件步进耦合模式（`jacobi` 或 `gauss-seidel`）。 |
| `sample_periods_s` | `object`                        | 各控制器离散采样周期映射（秒）。                   |
| `delays`           | `object`                        | 信号链路传输或执行延迟配置。                       |
| `parameters`       | `object`                        | 命名控制参数字典。                                 |
| `signals`          | `object`                        | 外部激励与参考轨迹信号定义。                       |
| `assertions`       | `array`                         | 控制响应性能与安全断言清单。                       |

## 模型预测控制契约（`*.mpc.json`）

- **标准标识 (`$id`)**：`https://indenscale.github.io/texsys/schemas/mpc.schema.json`
- **顶层必填字段**：`schema_version`, `kind`, `model`, `state`, `source`, `sample_time_s`, `prediction_horizon`, `control_horizon`, `states`, `controls`, `prediction_model`, `fallback`
- **在线文件**：[mpc.schema.json](/schemas/mpc.schema.json)

| 顶层属性             | 类型                       | 中文说明                                                           |
| :------------------- | :------------------------- | :----------------------------------------------------------------- |
| `$schema`            | `string`                   | 可选 JSON Schema 校验地址，用于编辑器智能提示。                    |
| `schema_version`     | `integer (常量 `1`)`       | 数据模式版本号（整数）。                                           |
| `kind`               | `string (常量 `mpc-spec`)` | 声明式契约类型常量标识。                                           |
| `model`              | `string`                   | 控制或状态机模型名称。                                             |
| `state`              | `string`                   | 模型参数证据状态（`known`、`calibrated-reference` 或 `assumed`）。 |
| `source`             | `string`                   | 模型与参数的公开文献、标准或设计依据出处。                         |
| `sample_time_s`      | `number`                   | MPC 离散采样周期（秒）。                                           |
| `prediction_horizon` | `integer`                  | 预测步数时域长度。                                                 |
| `control_horizon`    | `integer`                  | 控制优化步数时域长度。                                             |
| `states`             | `array`                    | 状态定义或状态变量约束集合。                                       |
| `controls`           | `array`                    | 受控操纵变量及上下界/速率约束清单。                                |
| `disturbances`       | `array`                    | 可测或预测扰动变量清单。                                           |
| `prediction_model`   | `object`                   | 离散状态空间或灰盒预测模型定义。                                   |
| `solver`             | `object`                   | 在线优化求解器容差与迭代上限配置。                                 |
| `fallback`           | `object`                   | 求解不可行或超时时的安全回退模式与安全输出值。                     |
