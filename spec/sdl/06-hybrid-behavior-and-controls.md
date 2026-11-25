# 混合行为、状态机与分层控制契约

> 状态：草案。本规范定义与领域无关的声明式有限状态机（`fsm`）、控制网表（`control-graph`）与模型预测控制（`mpc-spec`）资产契约、静态检验规则及多速率联仿语义，落实 [ADR-0040](../../docs/adr/0040-declarative-fsm-and-hierarchical-control-contracts.md)。

## 总体定位与分层原则

复杂工程单元的完整行为由四部分协同表达：

1. **静态结构与端口契约**：由 `.sdl.json` 承载 Component、Instance、Port、Connection 与 Net；
2. **连续/准稳态物理响应**：由物理行为描述、N 维 Liberty 曲线或 FMI `.fmu` 灰盒承载；
3. **离散状态机与安全联锁（FSM）**：由 `kind = "fsm"` 资产声明设备模态、驻留时间、去抖、抢占条件与安全不变式；
4. **分层控制策略（PID 族与 MPC）**：由 `kind = "control-graph"` 与 `kind = "mpc-spec"` 声明闭环调节回路、前瞻优化器与确定性降级链。

运行时仲裁优先级严格遵循 **`L0 硬联锁/安全保护 > L1/L2 本地保守闭环与群控 > L3 优化型 MPC`**。任何 L3 控制器必须声明合法的 L0/L1 降级策略。

## 声明式有限状态机契约（`fsm`）

### 顶层结构

状态机资产（推荐扩展名 `.fsm.json`）通过 `module.toml` 中 `kind = "fsm"` 注册，核心字段如下：

| 字段                | 类型     | 说明                                                                                         |
| ------------------- | -------- | -------------------------------------------------------------------------------------------- |
| `schema_version`    | 整数     | 固定为 `1`                                                                                   |
| `kind`              | 字符串   | 固定为 `"fsm"`                                                                               |
| `model`             | 字符串   | 状态机模型标识                                                                               |
| `state`             | 字符串   | `"known"`、`"calibrated-reference"` 或 `"assumed"`                                           |
| `source`            | 字符串   | 模型与安全逻辑依据说明                                                                       |
| `safety_critical`   | 布尔值   | 为 `true` 时必须显式声明 `fail_safe_state`                                                   |
| `initial_state`     | 字符串   | 初始状态名称                                                                                 |
| `fail_safe_state`   | 字符串   | 可选（安全关键模块必填），故障锁定/安全退避状态名称                                          |
| `inputs`            | 对象数组 | 声明 `name`、`unit`、`type`（`real`/`integer`/`boolean`）                                    |
| `outputs`           | 对象数组 | 声明 `name`、`unit`、`type`、`default`                                                       |
| `parameters`        | 对象     | 参数名到 `{"value", "unit", "state", "source"}` 的映射                                       |
| `states`            | 对象     | 状态映射：含 `index`、`min_dwell_s`、`max_dwell_s`、`is_terminal`、`is_fail_safe`、`outputs` |
| `transitions`       | 对象数组 | 有序迁徙列表                                                                                 |
| `safety_invariants` | 对象数组 | 可选静态与运行时安全不变式                                                                   |

### 安全结构化守卫 AST

`transitions[].guard` 与 `safety_invariants[].condition` 禁止包含任意脚本或 `eval` 表达式，仅接受可静态分析的 JSON AST：

- 数值/布尔比较：`{"var": "<input_or_internal>", "op": "<|<=|>|>=|==|!=", "value": <number|bool|{"param": "..."}|{"var": "..."}>}`
- 信号质量检查：`{"quality": "<input>", "op": "==|!=", "value": "good|bad|stale"}`
- 逻辑组合：`{"all": [...]}`、`{"any": [...]}`、`{"not": <expr>}`

内部可读隐式变量包括 `time_in_state_s`（当前状态已驻留时长）与 `now_s`（当前仿真时间）。

### 静态形式检验规则（`FSM001–FSM007`）

- `FSM001`：结构与引用完整性（初态、安全态、迁徙起止状态合法，迁徙 `id` 唯一）。
- `FSM002`：不可达状态检出（从 `initial_state` 出发的广度优先搜索无法到达的状态）。
- `FSM003`：非预期死锁检出（既非 `is_terminal` 也非 `is_fail_safe` 的状态无任何出边）。
- `FSM004`：超时逃逸缺失检出（声明了 `max_dwell_s` 的状态缺少 `after_s <= max_dwell_s` 的超时出边或 `preemptive=true` 的逃逸出边）。
- `FSM005`：故障安全态可达性检出（当声明 `fail_safe_state` 时，所有非终态状态均须存在至少一条到达 `fail_safe_state` 的路径）。
- `FSM006`：守卫引用完备性检出（守卫中引用的 `var`、`quality`、`param` 必须在契约中已声明）。
- `FSM007`：静态不变式冲突检出（检查每个状态的 Moore `outputs` 是否直接违反声明的 `safety_invariants`）。

## 声明式控制网表契约（`control-graph`）

控制网表（推荐扩展名 `.control.json`）描述控制实验或控制子系统的外部激励、多速率联仿配置、组件参数覆盖及断言：

- 顶层必填：`schema_version = 1`、`kind = "control-graph"`、`duration_s > 0`、`step_size_s > 0`；
- 可选：`step_mode`（`"jacobi"` 或 `"gauss-seidel"`，默认 `"jacobi"`）、`sample_periods_s`（按实例覆盖采样周期）、`delays`（按连接键 `"src.port->dst.port"` 声明步数延迟）、`signals`（外部激励点序列）、`parameters`（实例级参数覆盖）、`assertions`（`<=` / `>=` / `==` 上下界或终态校验）。

## 声明式模型预测控制契约（`mpc-spec`）

MPC 资产（推荐扩展名 `.mpc.json`）通过 `module.toml` 中 `kind = "mpc-spec"` 注册，核心字段如下：

- `schema_version = 1`、`kind = "mpc-spec"`、`model`、`state`、`source`；
- `sample_time_s > 0`、`prediction_horizon >= control_horizon >= 1`；
- `states`：声明 `name`、`unit`、`min`、`max`、`soft_min`、`soft_max`、`weight`、`terminal_weight`；
- `controls`：声明 `name`、`unit`、`type`（`"continuous" | "integer" | "binary"`）、`min`、`max`、`rate_min`、`rate_max`、`nominal`、`weight`、`delta_weight`、`economic_weight`；
- `disturbances`：声明 `name`、`unit`、`nominal`；
- `prediction_model`：支持 `"linear-discrete-ss"`（直接给定维度匹配的 $A, B, E, c$）与 `"linear-continuous-ss"`（给定 $A_c, B_c, E_c, c_c$，由求解器通过矩阵指数做精确零阶保持离散化）；
- `solver`：`method`（`"auto" | "qp-slsqp" | "milp-highs"`）、`max_solve_time_ms > 0`、`soft_constraint_penalty > 0`、`max_iter`；
- `fallback`：**强制声明**，`mode`（`"safe-nominal" | "hold-last"`）与完整的 `safe_outputs` 映射。

### MPC 静态与干跑校验规则（`MPC001–MPC006`）

- `MPC001`：时域与采样周期合法（`sample_time_s > 0` 且 $1 \le N_c \le N_p$）；
- `MPC002`：状态/控制/扰动变量边界与类型合法（`min <= max`、`rate_min <= rate_max`）；
- `MPC003`：状态空间矩阵 $(A, B, E, c)$ 维度与有限数值严格匹配；
- `MPC004`：降级契约 `fallback.safe_outputs` 完整覆盖所有控制变量且落入安全范围；
- `MPC005`：有界软约束罚项与求解超时预算大于零；
- `MPC006`：名义工作点单步可行性干跑验证通过。

## 无界面 CLI 入口

- `texsys sysda fsm-check <file.fsm.json> [--mermaid <out.mmd>] [--json]`
- `texsys sysda mpc-check <file.mpc.json> [--json]`
- `texsys sysda hybrid-sim <project_or_control_json> [--sdl <rel_path>] [--json]`
- `texsys schema export -o <dir>` 同步导出 `fsm.schema.json`、`control-graph.schema.json` 与 `mpc.schema.json`。
