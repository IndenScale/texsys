# RFC-0004：EEO-RC 高速与光互连领域契约（Scale-Up / Scale-Out / Scale-Across）

> 状态：试行。v1 切片随 `domain-rc` 能力包交付，提供三层高速电/光互连规则检查及向 `TRC`、`GRC` 的跨域导出。术语口径见 [UL 共享词表](../ul/glossary.md#规则检查与检查方法)，整体演进顺序见 [六大 PV 域演进路线图](../pv-domains-roadmap.md)。

## 1. 问题与现状基线

现代智算中心（AIDC）中，算力互连不再是“机柜摆好后再布线”的附属工序，而是直接决定机柜间距、冷热通道尺度、配电功耗预算与园区选址的关键物理约束：

1. 既有综合器（`packages/datacenter/src/texsys_datacenter/synthesis.py`）仅用单一 `copper_max_reach_m` 二元阈值区分铜缆与光模块，无法表达无源铜（DAC）、有源铜（ACC/AEC）、盲插背板与共封装光学（CPO）在速率-线规-长度-功耗-时延上的分化。
2. 既有弱电光预算原型（`packages/datacenter-reference/src/texsys_datacenter_reference/telecom_study.py`）仅覆盖静态单模衰减与常数接头数，缺少多模/单模互斥、APC/UPC 端面互斥、MPO 极性追踪、LPO 线性直驱主板通道约束、光路交换（OCS）插损与重构时延、以及跨园区 DWDM 波分、OSNR、色散、光速往返时延（RTT）和共享风险链路组（SRLG）真双路由校核。

本提案在**电子电气光学规则检查（EEO-RC）**下建立统一的声明式互连数据契约与分级校验规则，同时严格遵守 `indeterminate` 非外推纪律：未标定规格、缺失盘留长度或未完成路由勘察的链路一律返回未决，禁止以默认值静默放行。

## 2. 三层互连域划分与物理边界

| 互连层级         | 典型拓扑与作用尺度                     | 主要物理媒体与关键器件                                          | 核心约束与典型失效模式                                                                                 |
| ---------------- | -------------------------------------- | --------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------ |
| **Scale-Up**     | 柜内 / 超节点跨柜（1–7 m 级）          | 盲插铜背板、无源铜 DAC、有源铜 ACC/AEC、近/共封装光学 NPO/CPO   | Nyquist 频点插损悬崖（线规 AWG × 速率 × 含盘留总长）、同组偏斜（Skew）、有源端头功耗与粗线束弯曲半径   |
| **Scale-Out**    | 集群计算网 / 存储网（5–500 m 级）      | 可插拔光模块（SR/DR/FR/LR/LPO）、AOC、MPO/LC 跳线、配线箱、OCS  | 笼子/散热上限、LPO 主机插损、SMF/MMF 混接、APC/UPC 混插、极性反转、OCS 插损与重构时延、Rail 共桥架 CCF |
| **Scale-Across** | 跨园区 / 跨城智算互联（km–100 km+ 级） | 相干光模块（400G/800G ZR/ZR+）、DWDM 合分波、EDFA/ROADM、DCI 框 | 同纤波道间距冲突、色度色散（CD）与 PMD、级联光放 OSNR、光速群时延与 oFEC RTT、SRLG 进线与管沟同沟失效  |

## 3. 声明式数据模型与端口／介质签名

v1 交换格式定义于 [互连交换 Schema](../../packages/domain-rc/assets/eeo-interconnect.schema.json)，由两份版本化输入与一份输出组成，均强制绑定统一 `frame`、`baseline` 与 `domain = "eeo"`：

1. **互连目录（`eeo-interconnect-catalog`）**：
   - `ports`：声明宿主设备端口所在实例 `device_id`、兼容封装笼子 `allowed_cages`（如 `OSFP-FIN`、`OSFP-FLAT`、`QSFP-DD`）、单口允许热功耗 `max_port_power_w`，以及可选 LPO 支持标记 `lpo_capable` 与主机侧 PCB 通道插损 `host_pcb_il_db`。
   - `transceivers`：声明光模块/组件封装 `form_factor`、功耗 `power_w`、调制/处理模式 `dsp_mode`（`dsp`、`lpo`、`coherent`、`passive`）、光纤介质 `fiber_media`（`OM4`、`OM5`、`OS2`）、端面研磨 `polish`（`UPC`、`APC`）、发射/接收光功率边界、以及相干模块对应的 `min_osnr_db`、`max_cd_tolerance_ps_nm`、`max_pmd_ps`、`dsp_latency_us`。
   - `copper_profiles`：按 `(media_type, lane_rate_gbps, awg)` 索引的标定物理包络，提供 `max_reach_m`、`il_db_per_m`、`connector_il_db`、`max_channel_il_db`、`end_power_w`、`latency_ns`、`prop_ns_per_m`、`outer_diameter_mm` 与 `min_bend_radius_m`。未登记的规格组合严禁插值或外推。
2. **互连物理拓扑（`eeo-interconnect-topology`）**：
   - `links`：逐条链路显式标明 `tier`（`scale-up`、`scale-out`、`scale-across`）、`src` / `dst` 端口与模块引用、可选 Breakout 通道守恒声明；Scale-Up 链路给出 `routed_length_m` 与 `service_loop_m`；Scale-Out / Scale-Across 链路给出有序物理 `segments`（`patch_cord`、`cassette`、`trunk`、`ocs`、`roadm`、`fiber`）。
   - 全局拓扑约束组：`skew_group_limits_ns`（Scale-Up 偏斜组）、`rail_isolation_groups`（Scale-Out 多平面桥架隔离组）与 `srlg_diverse_pairs`（Scale-Across 物理路由零共享风险组）。

## 4. 确定性规则集清单（v1 已实现 vs v2 演进）

### 4.1 v1 已实现规则（`domain-rc:eeo-interconnect-study`）

| 规则码                          | 层级         | 物理判据与工程语义                                                             | 未决（`indeterminate`）触发边界             |
| ------------------------------- | ------------ | ------------------------------------------------------------------------------ | ------------------------------------------- |
| `EEO-CAGE-MISMATCH`             | 公共/LVS     | 收发器 `form_factor` 必须落在宿主端口 `allowed_cages` 内                       | 端口或模块目录条目缺失                      |
| `EEO-PORT-POWER-CAP`            | 公共         | 模块单端功耗不得超过宿主端口 `max_port_power_w`                                | 模块未登记功耗或端口缺失                    |
| `EEO-BREAKOUT-MISMATCH`         | 公共/LVS     | 扇出源端通道数、单通道速率必须与分支子链路之和严格守恒                         | —                                           |
| `EEO-COPPER-REACH-CLIFF`        | Scale-Up     | 含两端盘留的有效长度 `routed_length_m + 2 * service_loop_m <= max_reach_m`     | 长度或 `service_loop_m` 为 `null`/缺失      |
| `EEO-SERDES-IL-BUDGET`          | Scale-Up     | 通道累计插损 `effective_length * il_db_per_m + connector_il <= max_channel_il` | `(media_type, lane_rate, awg)` 未在目录标定 |
| `EEO-SCALEUP-SKEW`              | Scale-Up     | 同一 `skew_group` 内各链路总传播+DSP 时延极差不超过 `max_skew_ns`              | 组内存在长度缺失链路                        |
| `EEO-LPO-HOST-INCOMPATIBLE`     | Scale-Out    | LPO 模块要求两端主机端口 `lpo_capable = true` 且 `host_pcb_il_db <= 上限`      | —                                           |
| `EEO-FIBER-MEDIA-MISMATCH`      | Scale-Out    | 两端模块与全路径所有光纤段介质类型（`OM4`/`OM5`/`OS2`）必须一致                | 缺少物理分段列表 `segments`                 |
| `EEO-CONNECTOR-POLISH-MISMATCH` | Scale-Out    | 相邻配接界面端面研磨（`APC` vs `UPC`）必须严格一致，禁止斜平混插               | —                                           |
| `EEO-OPTICAL-POLARITY-REVERSED` | Scale-Out    | 启用极性核对时，全路径端到端奇偶翻转必须使 `Tx` 落至对端 `Rx`                  | —                                           |
| `EEO-OPTICAL-MARGIN-LOW`        | Scale-Out    | 计入纤长、连接器、熔接、OCS 插损与老化余量后，最不利收光须满足灵敏度裕量       | OCS 段缺少 `insertion_loss_db`              |
| `EEO-OPTICAL-RX-OVERLOAD`       | Scale-Out    | 最大发射功率经最小无源损耗后不得超过接收机过载极限（含保护裕量）               | —                                           |
| `EEO-OCS-RECONFIG-SLOW`         | Scale-Out    | 路径上光路交换 `OCS` 重构时间 `reconfig_ms` 不得超出链路容许上限               | —                                           |
| `EEO-RAIL-SHARED-TRAY`          | Scale-Out    | 同一 `rail_isolation_groups` 内各逻辑平面链路禁止穿行同一桥架段（CCF 防护）    | 引用了未知链路标识                          |
| `EEO-DWDM-CHANNEL-COLLISION`    | Scale-Across | 同一 `shared_fiber_id` 上波道中心频率间隔不得小于相邻 `slot_width_ghz` 均值    | —                                           |
| `EEO-CD-EXCEEDED`               | Scale-Across | 残余色度色散 `abs(length_km * cd_coef - cd_compensation)` 不得越限             | —                                           |
| `EEO-PMD-EXCEEDED`              | Scale-Across | 平方和开方总偏振模色散不得超出相干模块容许 `max_pmd_ps`                        | —                                           |
| `EEO-OSNR-LOW`                  | Scale-Across | 级联光放按线性信噪比倒数叠加求得总 `osnr_db` 不得低于 `min_osnr_db`            | 设限值但未提供跨段或端到端 OSNR             |
| `EEO-LATENCY-RTT-EXCEEDED`      | Scale-Across | 石英光纤群时延（约 `4.897 us/km`）叠加 DSP/oFEC/ROADM 的 RTT 不得超训练同步窗  | —                                           |
| `EEO-SRLG-VIOLATION`            | Scale-Across | 跨园区真双路由主备链路的 `srlg_ids`（进线室/孔洞/管沟/人井）交集必须为空       | 任一端未声明 `srlg_complete = true`         |

### 4.2 v2 计划扩展能力

v1 仅以解析预算与离散配接规则完成静态校核；v2 将按 [六大 PV 域演进路线图](../pv-domains-roadmap.md) 逐步引入：

1. **Scale-Up S 参数频域耦合**：对接外部通道仿真给出的插损-回损-串扰（COM / ILD）边界，并与盲插背板机械公差耦合；
2. **强弱电交织暂态（PI / 800V HVDC）**：纳入 AI 集群同步 All-Reduce 电流阶跃导致的母排暂态压降，以及 800V HVDC 直流配电架构保护级配规则；
3. **综合器联动**：将本契约的多级介质选型、桥架占积与模块热功耗接入 `texsys sysda synthesize` 的布局布线求解闭环。

## 5. 跨域耦合接口（Cross-Domain Couplers）

`eeo-interconnect-study` 通过输出中的 `cross_domain_exports` 显式向其他基础检查域交付物理耦合边界：

- **EEO-RC → TRC（热功耗反注）**：`trc_equipment_power_w` 按宿主设备实例 ID 累加两端光模块与有源铜缆端头功耗（W），供 `rack-heat-coupling` 与机房制冷余量计算直接计入实际显热负荷与高密模块进风降额边界。
- **EEO-RC → GRC（空间占积与弯曲半径）**：`grc_pathway_bundles` 按桥架或通道段 ID 汇总穿行线缆数量、横截面积总和 `total_area_mm2` 与控制性最小弯曲半径 `min_bend_radius_m`，供几何规则检查校核桥架填充率与通道转弯净空。
- **EEO-RC → TSRC（OCS 与保护倒换时序）**：当路径经过 `OCS` 或相干双路由保护倒换时，重构时延 `reconfig_ms` 与 RTT 边界交由时序规则检查（[RFC-0005](0005-tsrc-timing-sequence-rc.md)）与声明式控制状态机（[ADR-0040](../adr/0040-declarative-fsm-and-hierarchical-control-contracts.md)）完成端到端故障恢复时间断言。

## 6. 验证与可重跑入口

- 实现模块：[eeo_interconnect.py](../../packages/domain-rc/src/texsys_domain_rc/eeo_interconnect.py)（注册目标 `domain-rc:eeo-interconnect-study`）。
- 交换格式：[eeo-interconnect.schema.json](../../packages/domain-rc/assets/eeo-interconnect.schema.json)。
- 单元测试：[test_eeo_interconnect.py](../../packages/domain-rc/tests/test_eeo_interconnect.py)，覆盖全绿正例与跨域导出守恒、Scale-Up 铜缆悬崖/偏斜/未标定 `indeterminate`、Scale-Out 光学 LVS/极性/端面/LPO/OCS/过载/Rail 共桥架、Scale-Across DWDM/OSNR/RTT/SRLG 以及 `texsys build` 集成闭环。

```bash
uv run --locked --no-sync pytest packages/domain-rc/tests/test_eeo_interconnect.py
```
