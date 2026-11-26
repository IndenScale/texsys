# RFC-0005：TSRC 时序规则检查领域契约（冷启动、失效恢复与运维操作）

> 状态：试行。v1 切片随 `domain-rc` 能力包交付，将离散时间、因果依赖、状态机互锁与操作并发边界升格为第六基础验证域。术语口径见 [UL 共享词表](../ul/glossary.md#规则检查与检查方法)，全景规划见 [六大 PV 域演进路线图](../pv-domains-roadmap.md)。

## 1. 为什么必须设立第六基础验证域（TSRC）

传统机房与现代智算中心（AIDC）中，大量灾难级事故并非发生在静态或稳态时刻——几何净空（`GRC`）、供电容量（`EEO-RC`）、结构承载（`SRC`）、稳态流量压差（`FRC`）和稳态传热（`TRC`）全部合格的方案，仍然可能在**动态切换与人为操作窗口**瞬间崩溃：

1. **冷启动／黑启动死锁与涌流**：全站失电后，冷机依赖水泵流量、水泵依赖电网/柴发、柴发并机与辅助阀门又依赖控制电源，形成循环先决依赖；或分批上电涌流叠加超过母线/柴发阶跃承受极限。
2. **失效恢复窗口失配与安全位误配**：市电闪断或冷源跳闸后，UPS/BBU 放电支撑时间或蓄冷时间低于“检测 + 隔离切换 + 冷机锁止 + 重新爬坡”链路总耗时；或关键电动冷却阀在断电/失信时误配为 `Fail-Close`（`FC`），导致水泵憋压爆管与集群瞬间断流。
3. **运维操作与在线割接越界**：维护旁路未经同期校验直接并列、缺少挂牌上锁（LOTO）隔离即拆装带压部件、液冷托盘热插拔超出允许并发台数、或泄压/排气/开闭阀操作逆序。

这些检查既无法归入几何 `GRC`，也不属于单个连续物理场的 `EEO-RC / SRC / FRC / TRC`，本质上对应芯片 EDA 里的**静态时序分析（STA）与上电复位/低功耗模式切换序列签核**。因此，TexSys 在底层设立与物理五域并列的第六基础验证域——**时序规则检查（TSRC，Timing & Sequence Rule Check）**（缩写采用 `TSRC` 以严格区分于热学 `TRC` 与结构 `SRC`）。

## 2. 三大支柱子域与核心规则

| 子域                  | 工程对象与验证范围                               | v1 规则码                                                                                                                                                                                                                           |
| --------------------- | ------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **1. 冷启动与黑启动** | 启动先决 DAG、总就绪时限、分批上电涌流与母线阶跃 | `TSRC-COLDSTART-DEADLOCK`（黑启动先决依赖环拦截）<br>`TSRC-COLDSTART-DEADLINE`（总启动耗时超限）<br>`TSRC-COLDSTART-INRUSH`（单批阶跃涌流或累计总功率超母线限值）                                                                   |
| **2. 失效恢复与穿越** | 缓冲支撑时间窗、执行器失效安全位、应急联动偏序   | `TSRC-RECOVERY-GAP`（`hold_up_s < 恢复链路各段之和 + 安全裕量`）<br>`TSRC-FAILSAFE-MISCONFIG`（`fail_position` 不在安全集合 `FO/FC/FL` 内）<br>`TSRC-INTERLOCK-ORDER`（如关闭防火风阀早于气体喷放至少 `min_gap_s` 的偏序违例）      |
| **3. 运维操作与割接** | 状态步进防呆、LOTO 门禁、在线维护并发度与步序    | `TSRC-LOTO-VIOLATION`（需隔离步骤未先启用 LOTO）<br>`TSRC-OPS-CONCURRENCY`（热插拔/检修并发单元数超上限）<br>`TSRC-OPS-UNSAFE-STATE`（步进中命中禁止状态如非同期合闸、双路全断）<br>`TSRC-OPS-STEP-ORDER`（缺步或必守前置步骤逆序） |

## 3. 与声明式 FSM（ADR-0040）的分工边界

- **[ADR-0040](../adr/0040-declarative-fsm-and-hierarchical-control-contracts.md)** 规范控制器内部状态机（L0–L3）的语义格式、安全级别标记及与连续仿真（FMU/Modelica）的接口契约；
- **TSRC** 位于系统级规则验证层，既可以直接消费声明式静态拓扑、执行器配置、操作规程（SOP）与故障事件时间线执行图论/偏序/状态步进审计，也可以将各执行步提取到的安全状态与时序边界交由连续热/流/电耦合模型（`TRC`/`FRC`/`EEO-RC`）完成故障穿越联合闭环。

## 4. 交换格式与认识论 `indeterminate` 边界

v1 交换格式定义于 [TSRC 时序交换 Schema](../../packages/domain-rc/assets/tsrc-sequence.schema.json)，由系统规约 `tsrc-system`（`buses`、`boot_nodes`、`actuators`、`forbidden_states`）与规程工况 `tsrc-procedures`（`boot_batches`、`recovery_cases`、`op_sequences`）组成，输出 `tsrc-sequence-study`。

遵循 TexSys 认识论红线，以下情况严禁默认放行，必须返回 `indeterminate`：

- 启动节点缺少 `startup_s`、涌流/稳态功率或引用未定义先决节点；
- 关键执行器未声明断电/失信安全位 `fail_position`；
- 故障恢复场景缺少 `hold_up_s`、各恢复阶段耗时或必守联动事件时间戳；
- 规程清单声明 `complete = false`。

## 5. 验证与可重跑入口

- 实现模块：[tsrc_sequence.py](../../packages/domain-rc/src/texsys_domain_rc/tsrc_sequence.py)（注册构建目标 `domain-rc:tsrc-sequence-study`）。
- 单元测试：[test_tsrc_sequence.py](../../packages/domain-rc/tests/test_tsrc_sequence.py)。

```bash
uv run --locked --no-sync pytest packages/domain-rc/tests/test_tsrc_sequence.py
```
