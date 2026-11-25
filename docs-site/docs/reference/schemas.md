---
title: JSON Schema 数据契约参考
description: 由 texsys.schemas 自动导出的 5 份标准 Draft 2020-12 JSON Schema 参考手册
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

| Schema 文件             | 匹配文件名         | 用途说明                                                                                                             | 离线下载                                                     |
| :---------------------- | :----------------- | :------------------------------------------------------------------------------------------------------------------- | :----------------------------------------------------------- |
| `sdl.schema.json`       | `*.sdl.json`       | 声明式系统描述语言（SDL）交换子集 v2，表达组件定义、端口契约、实例化、显式连接、具名网络与参数行为状态。             | [下载 sdl.schema.json](/schemas/sdl.schema.json)             |
| `placement.schema.json` | `*.placement.json` | 记录工程实例在本地参考坐标系中的三维位姿、旋转角、固定/自由约束状态，以及手工编辑脱离生成器的 `detached_from` 溯源。 | [下载 placement.schema.json](/schemas/placement.schema.json) |
| `routing.schema.json`   | `*.routing.json`   | 描述暖通管路、电力母排、光缆与给排水通道的三维航点序列与关联实体映射，供 PEX 寄生参数提取消费。                      | [下载 routing.schema.json](/schemas/routing.schema.json)     |
| `intent.schema.json`    | `*.intent.json`    | 定义 AIDC 算力负载规模、多目标权重、搜索空间离散轴、约束红线及慢循环故障穿越工况清单。                               | [下载 intent.schema.json](/schemas/intent.schema.json)       |
| `ir.schema.json`        | `*.ir.json`        | 承载固化后的机房建筑边界、立柱障碍、机柜阵列、空调与 CDU 实体清单等结构化中间表示。                                  | [下载 ir.schema.json](/schemas/ir.schema.json)               |

## SDL JSON 交换文档（`*.sdl.json`）

- **标准标识 (`$id`)**：`https://indenscale.github.io/texsys/schemas/sdl.schema.json`
- **顶层必填字段**：`schema_version`, `root`, `components`
- **在线文件**：[sdl.schema.json](/schemas/sdl.schema.json)

| 顶层属性         | 类型                 | 中文说明                                                        |
| :--------------- | :------------------- | :-------------------------------------------------------------- |
| `$schema`        | `string`             | 可选 JSON Schema 校验地址，用于编辑器智能提示。                 |
| `schema_version` | `integer (常量 `1`)` | 数据模式版本号（整数）。                                        |
| `root`           | `string`             | 顶层根组件名称。                                                |
| `imports`        | `object`             | 外部引用映射表（别名到相对 `.sdl.json` 或 `@package/module`）。 |
| `components`     | `object`             | 组件定义字典，含端口、子实例、连接、具名网络与行为绑定。        |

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
