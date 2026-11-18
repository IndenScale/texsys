# 布局源

> 状态：草案。本文定义 SDL Layout 与 Placement 的最小可执行交换表示 v1。决策依据见 [ADR-0036](../../docs/adr/0036-manual-first-design-sources-and-generated-layouts.md)。

布局源描述一个 Component 的内部实例在共同空间上下文中的摆放。它与 SDL 组成文件分开存放：组成文件说明“有哪些实例、如何连接”，布局源说明“这些实例放在哪里”。一个 Component 可以拥有多份候选布局。语义依据见 [核心模型：Layout 与 Placement](01-core-model.md#layout)。

## 文件

布局源位于项目源目录，扩展名为 `.placement.json`，是独立的 UTF-8 JSON 文档。重复键和非标准数值无效，`texsys format` 使用与 SDL 相同的规范格式。

```json
{
  "schema_version": 1,
  "component": "system.sdl.json#HybridUnit",
  "frame": { "reference": "L01/Cooling", "units": "m", "up_axis": "Z" },
  "placements": {
    "CDU-A": { "state": "fixed", "position": [0.2, 6, 0] },
    "CDU-B": { "state": "fixed", "position": [1, 0, 0], "relative_to": "CDU-A" },
    "PrecisionAir-A": { "state": "partial", "position": [1.93, 7.15, 0], "free": ["x"] },
    "Spare": { "state": "unplaced" }
  }
}
```

| 字段             | 类型     | 含义                                                           |
| ---------------- | -------- | -------------------------------------------------------------- |
| `schema_version` | 整数 `1` | 布局源模式版本                                                 |
| `component`      | 字符串   | 归属 Component，写作源目录相对的 `.sdl.json` 路径加 `#` 和名称 |
| `frame`          | 对象     | 布局根坐标系                                                   |
| `placements`     | 对象     | 以实例名索引的 Placement                                       |

`frame.reference` 是非空字符串，标识布局根坐标系所对应的空间对象，例如房间或楼层，由消费它的专业包解释。`frame.units` 固定为 `m`，`frame.up_axis` 固定为 `Z`。

`component` 只能指向项目自身的 SDL 文档。部件库与依赖包中的定义不在项目布局源中摆放。

## Placement

`placements` 的键是归属 Component 的直接内部实例名。嵌套实例在其所属 Component 的布局中摆放。每个实例在同一份布局中至多一条记录；没有记录与 `unplaced` 都表示未放置，后者用于明确记录“已知待放置”。

| 字段            | 类型                           | 含义                                              |
| --------------- | ------------------------------ | ------------------------------------------------- |
| `state`         | `fixed`／`partial`／`unplaced` | 定位状态                                          |
| `position`      | 三个有限数值                   | 实例局部原点在参考 Frame 中的坐标（m）            |
| `rotation_deg`  | 有限数值，可选                 | 绕竖轴逆时针旋转角度，默认 `0`                    |
| `relative_to`   | 实例名，可选                   | 参考实例；缺省时参考布局根坐标系                  |
| `free`          | 数组，可选                     | 部分定位时开放的自由度：`x`、`y`、`z`、`rotation` |
| `origin`        | 对象，可选                     | 生成记录的来源                                    |
| `detached_from` | 对象，可选                     | 已脱离生成器的记录原先的来源                      |

- `fixed`：位姿已确定，生成器和自动布局器不得修改。必须有 `position`，不得有 `free`。
- `partial`：部分自由度固定。必须有 `position` 和非空、无重复的 `free`。`position` 中开放自由度的值是初始值。
- `unplaced`：位置未知，不能与坐标为零混淆。不得有 `position`、`rotation_deg`、`relative_to` 和 `free`。

`relative_to` 指向同一布局中另一条已定位（`fixed` 或 `partial`）的记录。相对位姿先按参考实例的旋转转换，再叠加参考实例的位置。相对引用不得指向自身、未放置的记录或形成环。

## 归属

| 归属   | 标记            | 生成器行为                     | 修改方式                             |
| ------ | --------------- | ------------------------------ | ------------------------------------ |
| 手工   | 无 `origin`     | 不得改写，报告与生成结果的差异 | 直接修改                             |
| 生成   | `origin`        | 可以更新或删除                 | 先 `detach` 再修改，或修改生成器输入 |
| 已脱离 | `detached_from` | 跳过，报告与生成结果的差异     | 直接修改                             |

`origin` 与 `detached_from` 结构相同，二者互斥：

```json
{
  "generator": "datacenter:cooling-row",
  "files": ["src/cooling-row.study.json"],
  "inputs": "sha256:…"
}
```

`generator` 是 `<包名>:<生成器名>`。`files` 是生成器读取的项目相对输入文件，非空、无重复，并位于项目源目录或资产目录内。`inputs` 是这些文件内容按 `files` 顺序计算的摘要，算法与项目输入修订一致。

## 静态校验

`texsys check` 读取源目录下全部 `*.placement.json`：

| 规则   | 状态    | 条件                                                   |
| ------ | ------- | ------------------------------------------------------ |
| `S001` | fail    | JSON 无法解析、重复键或非标准数值                      |
| `S003` | fail    | 布局源字段、类型或状态组合不符合本文                   |
| `L016` | fail    | `component` 指向的文档或 Component 不存在              |
| `L017` | fail    | Placement 引用的实例不是归属 Component 的直接内部实例  |
| `L018` | fail    | `relative_to` 指向自身、不存在或未放置的记录，或形成环 |
| `L019` | warning | 生成记录的输入文件缺失，或内容摘要与 `inputs` 不一致   |

`L019` 不改变检查结论：显式记录本身仍是有效设计，但它可能不再反映生成规则，需要重新生成或脱离。领域相关的净距、宿主、碰撞与维护空间由专业包检查。

## 写入与生成

布局源可以用任何编辑器直接修改。结构化写入使用 [SDL 批量编辑契约](03-design-edits.md#布局操作)，生成器写回见 [生成器](03-design-edits.md#生成器)。
