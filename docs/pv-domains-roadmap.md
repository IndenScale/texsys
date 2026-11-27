# 六大基础验证域（GRC / EEO-RC / SRC / FRC / TRC / TSRC）与专项签核 Deck 演进路线图

> 状态：演进路线图（2026-11-27 经六大基础验证域深度扩展与 Codex 对抗复审校准）。本文基于仓库实有代码与已验收能力，如实区分**已验证基线**、**本轮已交付能力**与**后续演进规划**；长期聚焦原则遵循 [ADR-0039](adr/0039-industrial-complex-sysda-paradigm-and-short-term-aidc-focus.md)（内核保持大型工业综合体领域中立，近期全力打穿 AIDC），现行交付红线以 [当前范围](scope.md) 与 [工程 POC 台账](engineering-poc.md) 为准。

## 1. 定位与六域正交分层架构

依据 [UL 共享词表](ul/glossary.md#规则检查与检查方法) 与 [签核卷宗契约](../spec/engineering/03-signoff-deck.md)，TexSys 将工程验证组织为覆盖“空间 + 连续物理场 + 离散因果时序”的三层正交体系：

1. **底层——六大基础检查域（正交完备）**：
   - **GRC（几何规则检查）**：对标 EDA 几何 DRC，以几何与空间规则核查布置、净距、碰撞、弯曲半径、Wet-over-Dry 垂直投影与重载运输扫掠；
   - **EEO-RC（电子电气光学规则检查）**：统一强电供配电（含弧闪与直流无过零点分断）、弱电高速互连与光学互连；
   - **SRC（结构规则检查）**：拆分为**静力（Static）**（含窄轮冲切与长管热推力）与**动力与振动（Dynamic & Vibration）**；
   - **FRC（流体规则检查）**：覆盖**液系统与气（空）系统**输配，以及封闭热膨胀超压、漏液收容、水质/介质退化、电偶腐蚀、流道堵塞与防结露厂务边界；
   - **TRC（热学规则检查）**：聚焦产热、传热（传导/对流/辐射/相变）、储热/热惯性、器件热点热阻链与高海拔/热羽流降额；
   - **TSRC（时序规则检查）**：聚焦离散时间、因果依赖与状态机安全边界，涵盖**冷启动／黑启动**、**失效恢复与故障穿越**、**运维操作与在线割接**三大子域（[RFC-0005](rfc/0005-tsrc-timing-sequence-rc.md)）。
2. **中层——验证原语与横向机制**：由 **LVS**（原理-物理网表一致）、**PEX**（三维路由寄生提取与反注）以及**广义 DRC**（含静态材料/构造属性断言与 Rule-Based / Model-Based 双轴）组成。
3. **顶层——专项签核卷宗（Sign-Off Deck）**：消防、防雷接地、GB 50174 分级、OCP 合规、投运 IST 等跨领域专题**不单设独立基础检查域**，而是通过声明式 `.deck.json` 规约组合调用底层六大基础域检查与静态属性断言，生成不可变存证卷宗 `.txdeck`（[ADR-0041](adr/0041-declarative-signoff-decks-and-immutable-attestation-bundles.md)）。

## 2. 存量基线、乐观建模陷阱与真实缺口台账

### 2.1 乐观建模陷阱与防误签红线（红队审计校准）

经对代码库实有原型开展红队对抗审计，必须严防将“概念切片 `pass`”误读为“整站或施工图级安全已签核”：

| 原型位置                                                                                                                                                                                      | 现行实现行为                                                                                             | 乐观建模陷阱（严禁误签的边界）                                                    |
| :-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | :------------------------------------------------------------------------------------------------------- | :-------------------------------------------------------------------------------- |
| [evaluator.py](../packages/ocp-standards/src/texsys_ocp_standards/evaluator.py#L299-L368) (`OCP-LC-CDU-002`)                                                                                  | 仅校验 `leak_detection` 为非空字符串、`coolant` 为指定枚举名称                                           | **不等于**已验证漏液收容体积、接液盘防溢流、Wet-over-Dry 电水隔离或电偶腐蚀兼容   |
| [cosim.py](../packages/datacenter/src/texsys_datacenter/cosim.py#L64-L77,L183-L215)                                                                                                           | 单节点 `rack_thermal_capacity_kj_k` 集总推进；停电 FSM `safety_critical: False` 且采用固定延时 `assumed` | **不等于**已验证 GPU/NIC/光模块局部结温安全、黑启动 DAG 无环或阀门失电安全位      |
| [protection.py](../packages/datacenter/src/texsys_datacenter/protection.py#L142-L146)                                                                                                         | 仅覆盖代表性三相径向短路，且明确标记 `formal_review: pending`                                            | **不等于**已验证 IEEE 1584 弧闪能量/PPE、厂商实测选择性或 48V/800V 直流分断       |
| [openings.py](../packages/structure/src/texsys_structure/openings.py#L59-L73) 与 [fire_systems.py](../packages/datacenter-reference/src/texsys_datacenter_reference/fire_systems.py#L50-L120) | `slab_regions` 划分洞口平面区域；`fire_systems` 建模管网几何与喷嘴坐标                                   | **不等于**已验算重载轮压洞口冲切、锂电 UL 9540A 产气、灭火泄压面积或 HDD 声压冲击 |

### 2.2 六大基础域与 Sign-Off Deck 现状及缺口全景

| 检查域 / 层级        | 当前已落地能力（实代码基线 + 六域深度扩展算子）                                                                                                                                                                                                                                                                                                                         | 仍需补齐的后续演进项                                           |
| -------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------- |
| **GRC**（几何）      | 正交 AABB 碰撞、`clearance-profile`、`quarter-turn`、`disk-coverage`、6 面净距、USD 穿模、`GRC-TRANSIT-001`、`Wet-over-Dry`、以及 `domain-rc:grc-extended-study`（Menger 曲率/牵引弯曲半径、桥架占积、带容差抽出包络、带载扩建物理隔离 `GRC-LIVEEXP-003`、旋转扫掠）                                                                                                    | 异形斜向场地自动化网格与综合器三维自动布线反注                 |
| **EEO-RC**（电/光）  | 芯线 LVS、TN-S 接地、UPS/柴发、母线损耗、径向保护；`eeo-interconnect-study` v1（含 CPO OE/ELS 去重与共因隔离、IEC 60825 APR 复核、Pre-FEC 置信上界）；`aidc-safety-study`（AC/DC 弧闪、IEC 60947-2 直流 `Icu/Ics`）；以及 `eeo-power-integrity-study`（GPU 脉冲跌落、Mt. Diablo ±0.5% 800VDC、HPR V2 20MHz 纹波、EOL 腐蚀接地 `EEO-BONDAGE-002`）                       | 暂态谐波电磁场全波仿真与综合器全自动拓扑替换耦合               |
| **SRC**（结构）      | 钢梁/板/基础/地梁、局部承压 `bearing-contacts`、等效地震 `seismic.py`、`SRC-WHEEL-002` 冲切；以及 `src-dynamics-piping-study`（隔振传递率与楼板模态避让、ASCE 7-22 §13.3.1 与 ACI 318 ω0 锚栓拉剪、B31.3 轴向热推力初筛 `SRC-THERMEXP-003`、Joukowsky/MOC 水锤推力，已接入 ADR-0042 `strict_derived` 与 `derived_pipeline` 1D MOC→SRC 推力反注）                        | 复杂空间管系三维柔度有限元应力分析与双向实时 FSI 求解器联动    |
| **FRC**（流体/厂务） | 稳态水网、`makeup_endurance`、1D MOC 示例、`FRC-LEAK-001`、`FRC-THERMEXP-002`；以及 `frc-liquid-cooling-study`（水化学/电偶/弹性体 `FRC-MATCOMP-001`、过滤与返工后冲洗 `FRC-CLEAN-001`、微沸腾气塞 `FRC-BOIL-002`、NPSH、BMQC/UQD04 支路隔离缺冷导出 `trc_branch_heat_deficits`、`FRC×TRC` 防结露，已接入 ADR-0042 `strict_derived`）                                   | 两相流网格级压降与现场水力平衡实测自动对账                     |
| **TRC**（热学）      | 电-液-风量热闭合、FMI 2.0 联仿 `cosim.py`、平壁稳态导热；以及 `trc-thermal-envelope-study`（JEDEC 热点热阻链与 `Psi_JT` 误用拒斥 `TRC-HOTSPOT-001`、两相 CHF、ASHRAE H1/A1–A4 高海拔降额 `TRC-DERATE-002`、消费 `FRC` 支路缺冷的机柜能量闭合校验，已接入 ADR-0042 `strict_derived`）                                                                                    | 高保真三维 CFD 共轭传热降阶模型在线同化                        |
| **TSRC**（时序）     | `domain-rc:tsrc-sequence-study`（[RFC-0005](rfc/0005-tsrc-timing-sequence-rc.md)）：黑启动 DAG 与 `scheduled_start_s` 传播、ISO 8528-5 Class G1/G2/G3 分项恢复时间窗、不可减弱的序列级 LOTO `zero_energy_verified` 与安全位 `FO/FC/FL`；已接入 ADR-0042 `strict_derived` 与 `cosim.py` 停电恢复时序反注（`derive_scenario_from_tsrc`、`safety_critical=True`）          | 与 FMI 2.0 多速率混合仿真深度融合及现场 IST 回放自动比对       |
| **Sign-Off Deck**    | `src/**/*.deck.json` 规约、`.txdeck` 打包、Ed25519 分离签章；`aidc-safety-study` 与 `signoff-readiness-study` 全量接入 ADR-0042 `strict_derived` 防自报门禁（含六大基础域 GRC/EEO/SRC/FRC/TRC/TSRC 全覆盖），配套 [aidc-6domain-signoff](../examples/aidc-6domain-signoff) 六域端到端算例与 [aidc-judge-benchmarks](../examples/aidc-judge-benchmarks) 四尺度强派生基准 | 跨行业工业综合体模板复用（如半导体洁净厂房 VC 微振与特气系统） |

## 3. 三阶段演进路线图与验收判据

### Phase 1：补齐声明式契约、Rule-Based RC 与高危安全防线（高 ROI 优先）

聚焦不依赖重型三维有限元/CFD 即可确定性落地的高价值规则与解析模型：

1. **EEO-RC 与 TSRC 首版闭环（本轮已交付 v1 切片，持续深化）**：
   - 已落地 [RFC-0004](rfc/0004-eeo-interconnect-rc.md)（`domain-rc:eeo-interconnect-study`）、[RFC-0005](rfc/0005-tsrc-timing-sequence-rc.md)（`domain-rc:tsrc-sequence-study`）及 `domain-rc:aidc-safety-study`；
   - 下一批补齐 **800V HVDC 全链路保护级配**、**GPU 同步脉动电流母排 PI 解析校核**、**高功率激光安全与 Pre-FEC BER 裕量（`EEO-OPT-SAFETY-001`）**，以及接地网寿命末期腐蚀阻抗裕量（`EEO-BONDAGE-002`）。
2. **FRC 厂务介质、微流道防堵塞与微沸腾防线**：
   - 新增冷却液化学/电偶腐蚀/弹性体溶胀兼容矩阵（`FRC-MATCOMP-001`）、冷板微流道过滤与结垢演化、水泵 NPSH 气蚀与定压膨胀罐校核、**单相冷板出口过冷度防微沸腾（`FRC-BOIL-002`）**、投运冲洗钝化洁净度门禁（`FRC-CLEAN-001`）以及 **FRC × TRC 防结露跨域耦合器**。
3. **SRC 动力振动、热膨胀推力与 GRC/TRC 细部工艺**：
   - SRC 补齐旋转设备隔振传递率、楼板模态避让、抗震支吊架/锚栓拉剪与**长直管轴向热膨胀推力（`SRC-THERMEXP-003`）**；
   - TRC 补齐**器件级热阻链（`TRC-HOTSPOT-001`）**与**高海拔空气密度/室外热羽流再循环降额（`TRC-DERATE-002`）**；
   - GRC 补齐线缆三维弯曲半径与盘留扫掠、门扇/导轨抽出净空及带载扩建物理隔离门禁（`GRC-LIVEEXP-003`）。

> **Phase 1 验收判据**：每项新增算子均须提供 JSON Schema、至少一组正例/反例/缺失输入 `indeterminate` 单元测试，并通过 `texsys build` 跑通端到端消费示例。

### Phase 2：PEX 双向反注与快／慢双循环综合深度耦合

打通“布局路由 → 寄生反注 → 多物理联合校核 → 方案寻优”的数据闭环：

1. **互连物理悬崖接入综合器**：将 `EEO-RC` 多级铜/有源铜/光互连选型、端头功耗与桥架线束占积（`cross_domain_exports`）接入 `packages/datacenter/src/texsys_datacenter/synthesis.py` 与 `pnr.py`，替代固定单一 `copper_max_reach_m` 阈值。
2. **流固冲击与安全时序接入联仿**：从 1D MOC 水锤仿真提取管道弯头与固定支架瞬态推力（`FRC → SRC`）；将 `TSRC` 黑启动 DAG、阀门失电安全位与真实控制延迟注入 `cosim.py` 替代硬编码 `assumed` 延时。
3. **热-风轻量降阶模型（ROM）**：在快循环引入机柜局部热回流（SHI/RHI）与器件热点估算；当进风裕量落入不确定边界时自动标为 `indeterminate`，要求挂载外部高保真 CFD 场证据（对齐 `surface-field` 契约）方可放行。

> **Phase 2 验收判据**：在 `aidc-sysda-synthesis` 或等效真实带柱机房算例中，验证互连成本/功耗/桥架占积与 TSRC 恢复时序能真实改变帕累托前沿，且跨领域失效反例可被确定性检出。

### Phase 3：专项 Sign-Off Deck 模板化与跨工业综合体复审

1. **消防、防雷与投运 IST 标准 Deck 模板沉淀**：
   - 基于 [签核卷宗契约](../spec/engineering/03-signoff-deck.md) 与 [ADR-0041](adr/0041-declarative-signoff-decks-and-immutable-attestation-bundles.md)，提供标准化的 `fire-safety.deck.json`、`lightning-grounding.deck.json` 与 `ist-commissioning.deck.json` 模板；
   - **消防 Deck** 聚合 `GRC`（分区、疏散与防火间距）、`FRC`（消防水力、气体喷放泄压面积 `FIRE-ROOM-002`、锂电 9540A 排风 `FIRE-BAT-001`、防排烟与吸气式感烟稀释 `FIRE-VESDA-003`）、`TRC`（火灾热环境）、`SRC`（荷载与抗震支吊架）、`EEO-RC + LVS`（消防电源、FAS 回路与喷嘴声压 HDD 限值）、**`TSRC`（消防切电、关阀、喷放与门禁解锁联动偏序）**，以及装修燃烧性能、耐火极限等**静态属性断言**；
   - **投运 IST Deck** 强制校验需求-工况-测点覆盖充分性（`IST-COVERAGE-002`），拒绝仅用平均稳态假负载替代瞬态与脉冲负载验收。
2. **跨工业综合体泛化复审（ADR-0039 门禁）**：
   - 当 AIDC 端到端闭环（厂商 PDK + 真实带障碍 P&R/PEX + 专项 Sign-Off Deck）完成后，复审启动第二类大型工业综合体（如半导体晶圆厂 Foundry 的微振 VC 曲线、UPW/CDA/特气 FRC、洁净室压差梯度），实证检验六大基础检查域与 `texsys` 无界面内核的跨行业复用性。
