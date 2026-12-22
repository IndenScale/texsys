# 08 · 电力域（Power Domain）与强电辅材三层资产及求解规范

## 1. 目标与工程边界

本规范定义 `texsys_electrical.power_domain` 的工程输入、资产层级与复核规则。10 kV 至 400 V 的交流供电与 800 V 直流增量脉冲分别计算，两者之间尚无经验证的整流和储能控制模型。

- **存量强电资产高标准改造（13 个模块）**：升级 `packages/aidc-vendor-pdk` 7 个强电模块与 `packages/ocp-pdk` 6 个供电框/母排模块，补全四态美术外壳（`promo_mesh` + `engineeringValid=false`）、工程 B-rep 与 1D 公差链（`geometry_engineering.json` / `payloads/internal.usda`）、L0–L3 仿真边界（`simulation.json`）及 SimReady SSOT 单向投影。
- **关键强电辅材与保护构件（10 个 `elec-*` 模块）**：异形折弯铜排、搭接与软连接搭建副、微型空开、主馈线 ACB/MCCB 断路器、UFES 主动灭弧室（< 4 ms）、XLPE 电力线缆、带防呆快插分接器、高压绝缘与防火封堵材料、油浸变防火卵石层、P8 抗渗隔油槽与事故集油池。
- **工厂 10kV 变电接入与配电骨干（4 个 `elec-*` 模块）**：10kV 中压开关柜、2500kVA 油浸式主变压器、低压主配电柜 MSB 与梯级热镀锌电缆桥架。
- **L3 电磁热复核**。交流潮流及短路解向 `texsys_electrical.em_fem_ngsolve` 提供边界。用 NGSolve 计算三相平直铜排的二维截面涡流、邻近效应、非线性稳态导热、短路电动力和简支弯曲应力。油浸变采用轴对称等效绕组稳态导热。最细档铜排场输出至 `em_thermal_fields.vtu`。本专项不覆盖搭接热点、三维弯折、故障动态放大或油的三维流动。

## 2. 电力域校核规则（L0–L3）

| 规则编号                  | 工程依据与物理模型                                                   | 触发条件与证据边界                                                   |
| ------------------------- | -------------------------------------------------------------------- | -------------------------------------------------------------------- |
| `PWR-PDK-TIER-001`        | 三层资产与标定门禁（`asset_tiers`）                                  | 模块未补齐三层资产或 `specification.state == "uncalibrated"` 阻断    |
| `PWR-VDROP-001`           | `pandapower.runpp` 交流潮流                                          | 母线电压越出 `[vmin_pu, vmax_pu]` 或变压器负载率超限                 |
| `PWR-SC-ICU-001`          | `pandapower.shortcircuit.calc_sc` (IEC 60909) + 绝热热稳定           | 最大三相短路电流 `Ik''` / 峰值 `ip` 超出开断能力或线缆绝热耐受极限   |
| `PWR-CABLE-AMPACITY-001`  | 敷设温度与并排降容（`liberty.json` 双线性插值）                      | 线缆实际运行电流大于降容载流量                                       |
| `PWR-CABLE-BEND-001`      | XLPE 最小弯曲半径校核                                                | `actual_bend_radius_mm < min_bend_radius_factor * outer_diameter_mm` |
| `PWR-TRAY-FILL-001`       | 梯级桥架截面填充率校核                                               | 线缆总截面积占比超过桥架允许最大填充率（默认 `0.40`）                |
| `PWR-TCC-SELECTIVITY-001` | `texsys_electrical.protection.check_radial_fault`（消费 `tcc.json`） | 上下游断路器开断容量不足、动作超时或级差 `< grading_s`               |
| `PWR-ARC-FLASH-001`       | 交流简化经验式与直流最大功率模型，灭弧时间仅用于匹配的交流工况       | 入射能量（`cal/cm^2`）超出 `max_incident_cal_cm2` 阈值               |
| `PWR-OIL-PEBBLE-001`      | GB 50059 / NFPA 850 卵石防火降温层                                   | 卵石层厚 `< 250 mm`、粒径不在 `50–80 mm` 或孔隙率 `< 0.35`           |
| `PWR-OIL-CONTAINMENT-001` | 110% 变压器事故储油与排油管径                                        | 隔油槽有效容积 `< 1.1 * oil_volume_m3` 或排油管径 `< DN150`          |
| `PWR-BUSBAR-AMPACITY-001` | 铜排族额定电流与显式降容系数                                         | 实际运行电流超过降容后的额定电流                                     |
| `PWR-BUSBAR-THERMAL-001`  | 异形铜排 `liberty.json` 温升 + 搭接接触损耗 `I^2 R` + 防火封堵       | 铜排温升超出 `max_temp_rise_k`（65 K）或封堵耐火极限/爬电不足        |
| `PWR-TOLERANCE-001`       | `asset_tiers.evaluate_tolerance_chain` 1D 极值/RSS 公差链            | 折弯/搭接/插入公差链未能在补偿槽位或碟簧余量内闭合                   |
| `PWR-PULSE-SOURCE-001`    | 直流电源的额定输出电压和装机容量                                     | 端电压与母线不符，或脉冲增量已超装机容量                             |
| `PWR-GPU-PULSE-001`       | GPU 电流斜坡、源响应与母线压降敏感性                                 | 暂态母线最低电压跌破 `min_bus_v` 或过冲超过 `max_bus_v`              |
| `PWR-OCCT-CLASH-001`      | `ifcopenshell` `IFC4X3` + OCCT `clash_intersection_many`             | 强电构件与辅材之间出现未声明允许接触的非零贯穿碰撞                   |
| `PWR-L3-THERMAL-001`      | `NGSolve` L3 涡流-热耦合 Picard 有限元（含邻近与集肤效应）           | 三相铜排热点温度超出 `max_busbar_hotspot_c`（默认 `105.0 °C`）       |
| `PWR-L3-LORENTZ-001`      | `NGSolve` L3 峰值短路电磁洛伦兹力 $\int J_z \partial_x A_z\,dA$      | 绝缘支柱受力超 `max_support_force_kn` 或铜排弯曲应力超 `160 MPa`     |
| `PWR-L3-TX-HOTSPOT-001`   | `NGSolve` L3 油浸式主变二维轴对称稳态热有限元                        | 变压器绕组热点温度超出项目指定上限                                   |

## 3. 项目输入与数值复核

工程检查只在项目 `texsys.lock` 验证通过的闭包内解析模块。提供器必须来自该闭包，裸模块名须唯一。工程文件、锁、模块声明及所用规格、行为、几何、仿真、降容与保护曲线的摘要记入 `source_digests`，共同形成 `input_digest`。计算前后复核输入。缺依据或模型超域为 `indeterminate`，依赖不一致和执行异常为 `error`，明确越限为 `fail`。必需的电磁热有限元停用或无有效结果时禁止 `pass`。重建不得复用上次的场文件。

- 每台油浸变须唯一绑定卵石层和油沟。项目须给出铺设厚度、粒径、孔隙率、实际油量、有效容积和排油管径。计入的油量取项目和族额定值的较大者，容积和管径取较小者，保留申报量供复核。电缆须有实际弯曲半径和唯一对应桥架，桥架须有项目可用面积和填充限额，母排须有项目温升限额。项目声明不得放宽族限值。删除安装证据时，`unresolved` 同时给出 `rule`、`target`、`field` 和 `reason=missing-evidence`，不得用目录标称值补齐。
- 当前支持单根交流母线支路与单台油浸变。铜排截面积须与锁定构件一致。用支路有效值电流、上游母线短路峰值和变压器负载率作为专项输入，灵敏度试算不得低于本次网络解。三相稳态电流平衡，故障相电流取 `+Ip, -Ip, 0`。均布横向线载荷为 `q`，简支跨距为 `L`。弯矩取 `q L² / 8`，绕 y 轴的截面模量取 `h w² / 6`。用平行线电流力 `μ₀ Ip² / (2π d)` 复算弯曲与支反力裕量，其中 `d` 为相间距。
- 铜区粗网格最大尺寸取半宽和 4 mm 中的较小值，示例三档依次为 4、3、2 mm，变压器同步按 1、0.75、0.5 加密。两组单元数均须递增。每档自由度相对残差与守恒相对误差均须小于 `1e-7`，铜排 Picard 末次变化小于 `1e-3`。末两档母排及绕组热点变化各小于 0.25 K，电动力相对变化小于 1%。网格差或线电流复核侵入限值时保留未决。
- 800 V 脉冲示例选取 `ocp-mt-diablo-power-rack-800vdc`。原 ORv3 HPR v2 电源框额定输出 50 V，原选择与原支撑跨距保留在 `legacy_discrepancies`。电流斜坡试算采用 2.5 ms 一阶跟踪和零阶保持，未计初始直流负荷。步长为 100、50、25 μs，末两档电压极值之差须同时小于 0.1 V 和剩余裕量。该试算不能证明整柜满载穿越。
- 上述公差为本专项的数值复核判据。设备实测、端子接触、支承件校核和责任签核须有独立依据。示例结果不代表 180 kW/柜工程结论。

## 4. SPI、CLI 与 MCP 入口

- **SPI**：`src/texsys/providers.py:load_power_provider()` 通过 `texsys.power` 入口加载 `texsys_electrical.power_domain:get_power_provider`，维持核心内核对物理求解包零直接依赖的架构边界。
- **CLI**：
  - `uv run --locked texsys power inspect <module_dir>`：审计强电 PDK 模块三层完整性。
  - `uv run --locked texsys power check examples/aidc-power-substation`：执行交流供电、直流敏感性和局部电磁热校核。
  - `uv run --locked texsys power build examples/aidc-power-substation --output build/power`：生成 `power.report.json`、`power.bom.json`、`power.ifc`（`IFC4X3` + EXPRESS 校验）、`power.simready.usda` 与 `em-thermal-handoff.json`。
- **MCP**：`texsys_power_evaluate`（支持仅评估或设置 `write_artifacts=true` 构建交付物）。

## 三相辐射线路投影

锁定 electrical 包的项目可选择 `electrical:radial-schedule`，从 `src/system.sdl.json` 生成回路表、电缆表、材料量、各节点唯一路径与复算记录。目标完成代表投影有结果，`assessment` 单独记录越限、未知量或初筛状态。参数表由 `texsys_electrical.radial` 的 CIRCUIT_UNITS 与 LINE_UNITS 定义。每网由一柜、一出线保护器、一条首段和树状受电点组成。每段有网内唯一编号、两端、载流量、折减系数、截面、长度、电抗和管径。网内节点标签保留原编号，跨网不得用同一负荷实例。缺失的非必要计算量可用 unknown，误填角色、单位、重复受电端或未归网的线路阻断投影。

该模型限于 20°C、四芯铜线、RV-K、穿管埋地、固定设计功率与平衡三相额定电压近似。汇总下游有功，再沿树累计各段压降。按截面和型号统计电缆延米。短路等值及热稳定时间使用报告中给定的假设，缺项不签核。模型摘要和计算依据共同构成输入摘要。案例、误差和证据范围见[梅诺卡 ME-1](../../examples/menorca-me1/README.md)。

## 电气分析与主接线

`power.study.json` 声明 `topology_source` 为 `system.sdl.json` 时，读取相邻的 v2 模型，校验项目锁及目录。母线表与 PowerBus 实例一一匹配。以分析条目的 ID 查找具名连接，从端点导出变压器高低压母线、支路起止母线和负荷所在母线。设备和桥架角色由局部实例绑定，设备规格从其导入模块确定。重复声明端点、设备模块或长度、错用角色、悬空引用和未消费连接均阻断分析。独立专业文件仍可直接给出全部输入，不能引用不存在的桥架。

支路工程量为长度乘并联数，按模块汇总。PDK 的 `properties.mass_reference_length_m` 明确给出质量对应的长度基准才换算线性质量。桥架填充按未舍入比值判断。输入摘要含设计与所选 PDK 参数，工程量表携带同一摘要。
