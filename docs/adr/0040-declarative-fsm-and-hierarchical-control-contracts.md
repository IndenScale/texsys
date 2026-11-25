# ADR-0040：声明式设备状态机、分层控制策略契约与多速率混合联仿

- 状态：已接受
- 日期：2026-11-25
- 取代：无
- 被取代：无
- 关联决策：补充 [ADR-0002](0002-design-time-vs-operation-time.md)、[ADR-0020](0020-python-physics-and-typescript-engineering-graphics.md)、[ADR-0039](0039-industrial-complex-sysda-paradigm-and-short-term-aidc-focus.md)
- 关联交互决策：无
- 受影响规范：[SDL 核心模型](../../spec/sdl/01-core-model.md)、[模块包目录与资产清单](../../spec/sdl/04-module-package.md)、[混合行为、状态机与分层控制契约](../../spec/sdl/06-hybrid-behavior-and-controls.md)

## 背景

[ADR-0002](0002-design-time-vs-operation-time.md) 确立了“运营侧运行调度不进入 SDL 核心设计模型”的原则，使早期静态拓扑、几何布局和稳态出图切片得以快速成型。但随着 [ADR-0039](0039-industrial-complex-sysda-paradigm-and-short-term-aidc-focus.md) 将目标推进到 AIDC 与大型工业综合体的赛博物理灰盒联仿，当前架构暴露出三项结构性缺口：

1. **静态全绿不代表动态可运行**：仅检查稳态 PUE、管网压降和静力边界无法发现保护性状态机超时锁定、并联回路 PID 耦合振荡、以及机组最短启停/防喘振约束导致的动态超温。
2. **离散状态机与控制策略被硬编码在业务 Python 中**：除 `ConfirmedChangeover` 与 `StagingStateMachine` 两个窄特例外，多态设备固件状态机（如启动预检、运行、降额、冷却停机、抢占式故障锁定）、复合调节架构（串级、前馈、分程、增益调度、覆盖选通）以及滚动时域优化（MPC）缺乏声明式契约，导致无法做静态形式检查、难以复用、也无法从 SDL 自动装配闭环仿真。
3. **官方物理求解通道与闭环联仿割裂**：`hvac-dynamics` 仅接受开环时间序列输入并拒绝控制端口，而闭环仿真只能绕开 SDL 手工组装组件，FMI 主控也缺少原生离散变量（Integer/Boolean）、多速率时钟与高斯-赛德尔拓扑推进能力。

## 决策

### 1. 清晰切分“设计期可验证控制架构”与“运营期现场动态排程”

补充 [ADR-0002](0002-design-time-vs-operation-time.md)，承认以下四层控制结构属于**设备或系统在设计期必须验证的固有赛博物理契约**，允许作为版本化声明资产纳入工程包与项目设计：

- **L0 安全联锁与设备固件保护**：硬联锁抢占、防短周期/喘振保护、传感失效保位；
- **L1 设备内部状态机与本地闭环**：单机运行模态迁徙、本地 PID / 串级 / 前馈 / 分程 / 增益调度调节；
- **L2 站级群控与故障重构**：多机加减载、主备反馈确认切换、限幅覆盖选通；
- **L3 预测优化控制（MPC）问题契约与降级链**：预测模型、时域 $(N_p, N_c, \Delta t)$、硬/软约束、目标权重以及**强制声明的 L1/L2 确定性降级策略**。

仍保留在运营侧、**不进入**设计期模型的内容为：实时电价响应策略、人工值班排程、工单派发、运维临时手动覆盖与长期能源交易计划。

### 2. 坚持领域中立内核与声明式资产分离（遵守 ADR-0039 红线）

- **内核层（`src/texsys/`）保持严格领域中立**：
  - `src/texsys/fsm.py`：提供通用的混合有限状态机 IR（`kind = "fsm"`）、静态形式检验器（`FSM001–FSM007`）、Mermaid 状态图投影与可执行运行时；
  - `src/texsys/mpc.py`：提供通用的离散/连续状态空间预测模型（含 ZOH 精确离散化）、连续 QP（SLSQP）与混合整数线性（MILP/HiGHS）滚动时域求解器，以及强制超时/不可行降级执行器；
  - `src/texsys/fmi.py`：升级 `NativeFmi2Instance` 补全 `Integer`/`Boolean` C-ABI 绑定，并在 `CoSimulationMaster` 中支持多速率采样时钟、`jacobi`/`gauss-seidel` 步进模式与离散事件日志；
  - `src/texsys/hybrid_sim.py`：提供 SDL + PDK → 混合联仿网表的自动编译器与工厂注册表。
- **领域层（`packages/*`）承接具体算法块与物理方程**：
  - `packages/controls` 负责工业控制策略族（串级、前馈、分程、增益调度、选通覆盖、L0/L1/L2/L3 分层降级多路器）与标准控制 PDK 模块；
  - `packages/hvac-dynamics`、`packages/datacenter` 等领域包负责将自身连续物理网络与通用 FSM/PID/MPC 控制器绑定并执行闭环守恒验证。
- 禁止在 `src/texsys/` 内核中出现任何行业专属设备名、规范条文或热工硬编码。

### 3. 强制“安全 AST 守卫”与“MPC 确定性降级”底线

- 声明式状态机禁止嵌入任意可执行 Python 字符串或 `eval` 表达式，守卫条件必须使用可静态分析的结构化逻辑/比较 AST。
- 声明式 MPC 契约**必须**显式声明 `fallback` 安全输出，不允许无降级路径的开环最优控制上线；一旦求解超时或不可行，必须立即切换至降级输出并留存审计事件。

## 备选方案

### 方案 A：在 SDL 核心语法中直接内嵌类 Modelica 方程与通用脚本语言

未采用。在当前阶段把 SDL 扩张为全功能命令式/方程混合编程语言，会破坏 JSON 交换子集的简洁性与静态可验证性，且无法复用现有独立求解器后端。

### 方案 B：继续在每个行业算例中手写 Python 状态机与控制循环

未采用。手写脚本无法做统一的死锁/安全态可达性形式检查，无法随组件 PDK 版本化锁定分发，也无法通过 `texsys sysda` 与 `texsys test` 统一消费与审查。

## 后果

### 收益

- 形成“**静态结构 + 瞬态连续物理 + 离散状态机 + 分层控制策略（PID/MPC）**”四位一体的可验证工程表达；
- 状态机定义可同时驱动静态形式检查、文档状态图生成与混合联仿执行，消除图-模-控三张皮；
- 领域中立的内核契约可以直接服务后续储能场站、半导体厂房与化工装置等大型工业综合体。

### 代价与风险

- SDL 交换子集仍保持标量参数校验，复杂向量/矩阵与状态图结构通过 `module.toml` 声明的专用资产文件（`.fsm.json`、`.control.json`、`.mpc.json`）承载，后续文本版 SDL 需再做语法汇总；
- 多速率采样数据联仿存在离散采样零阶保持误差，需要通过步长收敛与守恒审计控制数值误差。

## 验证与复审

- `src/texsys/fsm.py`、`src/texsys/mpc.py`、`src/texsys/hybrid_sim.py` 不包含任何 AIDC/HVAC 领域词条；
- 状态机静态校验全覆盖 `FSM001–FSM007`，并经标准 7 态机组模块验证；
- 连续 QP 与 MILP 滚动时域 MPC 通过前瞻控制收益验证与硬不可行/超时降级反例验证；
- `hvac-dynamics` 在同一声明模型下跑通闭环 PID 与闭环 MPC 工况并满足能量守恒容差（`< 0.1 W` 与 `< 1 J`）；
- 当后续需要跨步长连续回滚（FMI 2.0 `fmi2SetFMUState`）或正式推出文本态 SDL 语法时，复审本 ADR。

## 参考资料

- [ADR-0002：调度属于运行期，不进入 SDL 设计模型](0002-design-time-vs-operation-time.md)
- [ADR-0039：面向所有大型工业综合体的通用 SysDA 范式与近期 AIDC 聚焦边界](0039-industrial-complex-sysda-paradigm-and-short-term-aidc-focus.md)
- [混合行为、状态机与分层控制契约](../../spec/sdl/06-hybrid-behavior-and-controls.md)
