# SDL 一等文本语法规范（`.sdl`）

> 状态：草案。本文定义面向工程人员与 LLM 的一等声明式 `.sdl` 文本语法、合法单位校验以及与 `.sdl.json` 交换格式之间的确定性无损往返契约。

## 定位与设计目标

`.sdl` 是 SDL 核心语义模型（见 [核心模型](01-core-model.md)）的一等可读文本载体，与 [JSON 交换子集](02-json-exchange.md) 共享同一份结构与静态语义契约：

1. **声明式且与顺序无关**：采用清晰的块语法声明元件（`component`）、端口（`port`）、实例（`instance`）、连接（`connection`）、v2 显式网络（`net`）与行为参数（`behavior` / `param`），支持 `//` 与 `#` 单行注释。
2. **严格无损往返**：任一合法的 `.sdl.json`（含 `examples/minimal/src/system.sdl.json` 与 `examples/hvac-dynamic-station/src/system.sdl.json`）均可通过 `json_to_sdl_text` 与 `sdl_text_to_json` 实现全字段无损往返，并保留任意扩展属性与精确整数/浮点类型。
3. **确定性格式化与精确诊断**：规范化格式化器 `format_sdl_text` 满足严格幂等；任何词法、语法、必填块缺失、重复定义、越界约束或非法/缺失单位均抛出携带精确 1-based `line`、`column`、错误码与行上下文的 `SdlSyntaxError`。

## 词法规则

- **编码与空白**：UTF-8 纯文本；空格、制表符与换行仅用于分隔记号，不携带缩进语义。
- **单行注释**：支持 `// ...` 与 `# ...` 两种行注释形式，直至行尾。
- **标识符**：遵循与交换子集一致的 ASCII 标识规则 `[A-Za-z][A-Za-z0-9_-]*`（注意连字符 `-` 在紧邻 `->` 箭头前不作为标识符一部分，以保证无空格连接 `pump-01.outlet->pump-02.inlet` 正确切分）。特殊键名可通过双引号字符串或 `attr "key" = ...` 声明。
- **字面量**：
  - 字符串：双引号 `"..."`，支持标准 JSON 转义（`\"`、`\\`、`\/`、`\\b`、`\\f`、`\\n`、`\\r`、`\\t` 与 `\uXXXX`）；禁止未闭合字符串或未转义控制字符。
  - 数值：严格区分整数（如 `1`、`2`、`120`）与浮点数（如 `0.065`、`4.5e-05`）；禁止前导零（如 `01`）、悬空小数点（如 `1.`）以及 `NaN`、`Infinity` 等非标准数值。
  - 布尔与空值：`true`、`false`、`null`。
- **分隔与运算符**：`{`、`}`、`[`、`]`、`:`、`=`、`,`、`.`、`->`。

## 顶层文档结构

顶层语句必须包含 `schema_version`、`root` 以及至少一个 `component` 块，并可按需声明 `$schema`（`schema` 关键字）、`imports` 与顶层扩展属性：

```sdl
// 单行注释示例
# 井号单行注释同样有效
schema_version 2
root ColdStation

imports {
  PumpGroup = "library/modules/pump-group/pump-group.sdl.json"
}
```

| 顶层声明         | 对应 JSON 字段   | 约束与说明                                         |
| ---------------- | ---------------- | -------------------------------------------------- |
| `schema_version` | `schema_version` | 必填，仅允许整数 `1` 或 `2`                        |
| `root`           | `root`           | 必填，合法标识符，且必须在 `components` 中已声明   |
| `schema`         | `$schema`        | 可选，非空字符串                                   |
| `imports`        | `imports`        | 可选映射块，键为唯一别名标识符，值为非空路径字符串 |
| `component`      | `components`     | 至少一个组件块；同一文档内组件名称不可重复         |
| `attributes`     | `attributes`     | 可选扩展属性块，按原键名无损映射                   |

## 组件内部声明

### 端口（`port`）

`port <name> { ... }` 声明组件端口边界，必填 `direction`（`in` / `out` / `inout`）与非空 `kind`，可选正整数 `max_connections`（`>= 1`）及任意扩展属性：

```sdl
component Pump {
  port inlet {
    direction = in
    kind = "water"
    max_connections = 1
    nominal_dn = 65
  }
}
```

### 实例与参数覆盖（`instance`）

`instance <name> : <ComponentRef>` 声明子实例；若存在参数覆盖、`geometry_budget` 或扩展属性，则附加 `{ ... }` 块：

```sdl
instance P-CHW-01 : ChilledWaterPump {
  param nominal_flow_m3_s = 0.005 "m3/s" {
    state = assumed
    source = "实例工况覆盖"
  }
}
```

### 连接（`connection`）与 v2 显式网络（`net`）

- **v1 连接**：`connection <src_inst>.<src_port> -> <dst_inst>.<dst_port>`，可附加 `{ ... }` 声明连接级扩展属性。
- **v2 具名连接**：`connection <id>: <src_inst>.<src_port> -> <dst_inst>.<dst_port>`，同一组件内 `<id>` 必须唯一；`schema_version 1` 禁止声明连接 `id` 与 `net`。
- **v2 显式网络**：`net <name> { ... }` 声明网络类型 `kind`、成员连接列表 `members = [...]`（序列化为交换格式中的 `"connections"`，允许空列表 `[]`，禁止重复成员）以及可选 `attributes { ... }` 或自定义扩展属性：

```sdl
component ColdStation {
  connection chilled-pump-to-chiller: P-CHW-01.outlet -> CH-01.chilled-in

  net CHW {
    kind = "chilled-water"
    members = ["chilled-pump-to-chiller"]
    attributes {
      design_delta_t_k = 5.0
    }
  }
}
```

### 行为定义与带单位参数（`behavior` / `param`）

`behavior` 块必须声明非空 `reference`、`state`（六态之一：`known`、`assumed`、`unknown`、`missing`、`not-applicable`、`failed`）与非空 `source`，并在内部使用 `param` 声明参数绑定：

```sdl
behavior {
  reference = "assets/physics/pipe.physics.json"
  state = assumed
  source = "版本化集总水系统本构模型 v1；参数采用概念假设。"

  param diameter_m = 0.065 "m" {
    state = assumed
    source = "可重跑概念工况"
  }

  param reserved_kw "kW" {
    state = unknown
    source = "待上游热负荷冻结后确定"
  }
}
```

参数绑定约束：

1. `unit` 必须为非空字符串且属于规范单位注册表 `ALLOWED_UNITS`（含无量纲 `"1"`、`"%"`、`"count"` 与工程单位 `"m"`、`"m3/s"`、`"kW"`、`"Pa"`、`"degC"`、`"J/(kg.K)"`、`"s2/m5"` 等）；缺失单位报 `SDL-UNIT-001`，非法或未知单位报 `SDL-UNIT-002`。
2. `state` 为 `known` 或 `assumed` 时必须提供有限数值 `value`（布尔值无效）；`state` 为 `unknown`、`missing`、`not-applicable` 或 `failed` 时禁止声明 `value`（违反报 `SDL-SEM-007`）。

### 无损扩展属性与空集合保留

在文档顶层、`component`、`port`、`instance`、`connection`、`net`、`behavior` 与 `param` 内部，未占用的标识符键 `key = value`、结构块 `attributes { ... }` 与 `attr "<key>" = value` 均按原字段类型与结构无损写入 JSON，并在 `json_to_sdl_text` 中完整还原。显式空集合（如 `connections = []`、`nets {}`、`imports {}`）同样精确保留。

## 诊断错误码契约

`SdlSyntaxError` 始终携带 `code`、`message`、`line`（1-based）、`column`（1-based）与 `context`：

| 错误码区间     | 类别           | 典型触发场景                                                    |
| -------------- | -------------- | --------------------------------------------------------------- |
| `SDL-LEX-001`  | 词法非法字符   | 出现未定义符号（如 `@`、`;`）                                   |
| `SDL-LEX-002`  | 未闭合字符串   | 字符串跨行或到达文件尾仍未闭合                                  |
| `SDL-LEX-003`  | 非法转义/控制  | 字符串中存在非法转义或未转义控制字符                            |
| `SDL-LEX-004`  | 非法数值字面量 | 前导零、`1.`、溢出或 `NaN` / `Infinity`                         |
| `SDL-SYN-001`  | 语法结构错误   | 缺少 `{`、`}`、`=`、`->`、`.` 或关键字误用                      |
| `SDL-SYN-002`  | 空白或非文本   | 空字符串、仅含注释或非 `str` / `Mapping` 输入                   |
| `SDL-SYN-003`  | 交换格式类型   | 非法 JSON 字符串或根/字段类型不匹配                             |
| `SDL-SEM-001`  | 缺失必填项     | 缺少 `schema_version`、`root`、`components`、端口/行为必填字段  |
| `SDL-SEM-002`  | 重复定义       | 重复 `component`、`port`、`instance`、连接 `id`、`net`、`param` |
| `SDL-SEM-003`  | 非法引用/标识  | `schema_version` 非 `1`/`2`、未声明 `root`、非法标识符格式      |
| `SDL-SEM-004`  | 枚举越界       | 非法 `direction` 或 `state` 取值                                |
| `SDL-SEM-005`  | 数值越界       | `max_connections < 1`、`geometry_budget` 逆序或非有限数值       |
| `SDL-SEM-006`  | 版本不兼容     | 在 `schema_version 1` 中使用 `net` 或连接 `id`                  |
| `SDL-SEM-007`  | 状态值冲突     | 在 `unknown`/`missing`/`not-applicable`/`failed` 下声明 `value` |
| `SDL-UNIT-001` | 缺失单位       | 参数未声明 `unit` 或单位为空白                                  |
| `SDL-UNIT-002` | 非法/未知单位  | 单位不在 `ALLOWED_UNITS` 工程单位注册表内                       |

## 编程接口

核心入口位于 `src/texsys/sdl_text.py`：

- `parse_sdl_text(text: str, *, validate_units: bool = True) -> dict[str, Any]`
- `format_sdl_text(text: str, *, validate_units: bool = True) -> str`
- `sdl_text_to_json(text: str, *, validate_units: bool = True, indent: int = 2) -> str`
- `json_to_sdl_text(payload: str | Mapping[str, Any], *, validate_units: bool = True) -> str`
- `is_valid_unit(unit: object) -> bool` 与 `ALLOWED_UNITS: frozenset[str]`
- `SdlSyntaxError(ValueError)`
