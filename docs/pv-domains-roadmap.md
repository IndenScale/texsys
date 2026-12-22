# 六大基础验证域（GRC / EEO-RC / SRC / FRC / TRC / TSRC）架构与防误签红线

> 本文定义 TexSys 六大基础检查域的正交分层架构、红队防误签边界与当前代码基线；后续跨阶段能力缺口统一维护在 [缺口清单](gaps.md)。长期内核领域中立与近期 AIDC 聚焦策略遵循 [ADR-0039](adr/0039-industrial-complex-sysda-paradigm-and-short-term-aidc-focus.md)。

## 1. 六域正交分层架构

依据 [UL 共享词表](ul/glossary.md#规则检查与检查方法) 与 [签核卷宗契约](../spec/engineering/03-signoff-deck.md)，工程验证分为三层正交体系：

1. **底层——六大基础检查域（正交完备）**：
   - **GRC（几何规则检查）**：布置、净距、碰撞、弯曲半径、Wet-over-Dry 垂直投影与重载运输扫掠；
   - **EEO-RC（电子电气光学规则检查）**：强电供配电（含弧闪与直流无过零点分断）、弱电高速互连与光学互连；
   - **SRC（结构规则检查）**：静力（含窄轮冲切与长管热推力）与动力振动；
   - **FRC（流体规则检查）**：液/气系统输配、封闭热膨胀超压、漏液收容、介质兼容、流道堵塞与防结露边界；
   - **TRC（热学规则检查）**：产热、传热、热惯性、器件热点热阻链与高海拔/热羽流降额；
   - **TSRC（时序规则检查）**：离散时间、因果依赖与状态机安全边界（冷/黑启动、故障穿越、LOTO 与在线割接）。
2. **中层——验证原语与横向机制**：**LVS**（原理-物理网表一致）、**PEX**（三维路由寄生提取与反注）及**广义 DRC**（静态属性断言 + Rule-Based / Model-Based 双轴）。
3. **顶层——专项签核卷宗（Sign-Off Deck）**：消防、防雷接地、GB 50174 分级、OCP 合规、投运 IST 等专题**不单设独立检查域**，而是通过 `.deck.json` 组合调用底层六域与静态断言，打包生成不可变 `.txdeck`（[ADR-0041](adr/0041-declarative-signoff-decks-and-immutable-attestation-bundles.md)）。

## 2. 红队审计：乐观建模陷阱与防误签红线

严禁将“概念切片 `pass`”误读为整站或施工图级安全已签核：

| 原型位置                                                                                                                                                                                      | 现行实现行为                                                                                             | 乐观建模陷阱（严禁误签的边界）                                                    |
| :-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | :------------------------------------------------------------------------------------------------------- | :-------------------------------------------------------------------------------- |
| [evaluator.py](../packages/ocp-standards/src/texsys_ocp_standards/evaluator.py#L299-L368) (`OCP-LC-CDU-002`)                                                                                  | 仅校验 `leak_detection` 非空、`coolant` 为指定枚举名称                                                   | **不等于**已验证漏液收容体积、接液盘防溢流、Wet-over-Dry 电水隔离或电偶腐蚀兼容   |
| [cosim.py](../packages/datacenter/src/texsys_datacenter/cosim.py#L64-L77,L183-L215)                                                                                                           | 单节点 `rack_thermal_capacity_kj_k` 集总推进；停电 FSM `safety_critical: False` 且采用固定延时 `assumed` | **不等于**已验证 GPU/NIC/光模块局部结温安全、黑启动 DAG 无环或阀门失电安全位      |
| [protection.py](../packages/datacenter/src/texsys_datacenter/protection.py#L142-L146)                                                                                                         | 仅覆盖代表性三相径向短路，且标记 `formal_review: pending`                                                | **不等于**已验证 IEEE 1584 弧闪能量/PPE、厂商实测选择性或 48V/800V 直流分断       |
| [openings.py](../packages/structure/src/texsys_structure/openings.py#L59-L73) 与 [fire_systems.py](../packages/datacenter-reference/src/texsys_datacenter_reference/fire_systems.py#L50-L120) | `slab_regions` 划分洞口平面区域；`fire_systems` 建模管网几何与喷嘴坐标                                   | **不等于**已验算重载轮压洞口冲切、锂电 UL 9540A 产气、灭火泄压面积或 HDD 声压冲击 |

## 3. 六大检查域与签核基线现状

| 检查域 / 层级        | 当前已落地能力（实代码基线 + 六域深度算子）                                                                                                                                                                       | 后续缺口追踪                         |
| -------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------ |
| **GRC**（几何）      | 正交 AABB / BVH 碰撞、`clearance-profile`、`quarter-turn`、6 面净距、`GRC-TRANSIT-001`、`Wet-over-Dry`、`grc-extended-study`（弯曲半径、桥架占积、抽出包络、带载扩建隔离 `GRC-LIVEEXP-003`、旋转扫掠）            | [GAP-01](gaps.md)、[GAP-03](gaps.md) |
| **EEO-RC**（电/光）  | 芯线 LVS、TN-S 接地、UPS/柴发、母线损耗、`eeo-interconnect-study`（CPO OE/ELS、IEC 60825 APR、Pre-FEC）、`aidc-safety-study`（AC/DC 弧闪、直流 `Icu/Ics`）、`eeo-power-integrity-study`（脉冲跌落、800VDC、纹波） | [GAP-05](gaps.md)、[GAP-15](gaps.md) |
| **SRC**（结构）      | 钢梁/板/基础、局部承压、等效地震、`SRC-WHEEL-002` 冲切、`src-dynamics-piping-study`（隔振/模态、ASCE 7-22 锚栓、B31.3 热推力、1D MOC→SRC 水锤推力反注）                                                           | [GAP-15](gaps.md)                    |
| **FRC**（流体/厂务） | 稳态水网、`makeup_endurance`、1D MOC、`FRC-LEAK-001`、`frc-liquid-cooling-study`（材质兼容、冲洗洁净度、微沸腾气塞、NPSH、支路隔离缺冷导出 `trc_branch_heat_deficits`、防结露）                                   | [GAP-15](gaps.md)                    |
| **TRC**（热学）      | 电-液-风量热闭合、FMI 2.0 联仿、`trc-thermal-envelope-study`（JEDEC 热阻链与 `Psi_JT` 误用拒斥、两相 CHF、高海拔降额、消费 `FRC` 支路缺冷闭合）                                                                   | [GAP-15](gaps.md)、[GAP-17](gaps.md) |
| **TSRC**（时序）     | `tsrc-sequence-study`：黑启动 DAG 与 `scheduled_start_s` 传播、ISO 8528-5 恢复窗、LOTO `zero_energy_verified` 与安全位 `FO/FC/FL`；已接入 `cosim.py` 停电时序反注                                                 | [GAP-08](gaps.md)、[GAP-20](gaps.md) |
| **Sign-Off Deck**    | `*.deck.json` 规约、`.txdeck` 封存、Ed25519 分离签章；`aidc-6domain-signoff` 六域端到端算例、[aidc-judge-benchmarks](../examples/aidc-judge-benchmarks) 与 [Harbor 评测](../benchmarks/harbor/README.md)          | [GAP-08](gaps.md)、[GAP-24](gaps.md) |
