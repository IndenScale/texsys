# 08 · 电力域（Power Domain）与强电辅材三层资产及求解规范

## 1. 目标与工程边界

本规范定义 AIDC 数据中心从 **10kV 外电变配电接入** 到 **机柜 400V AC / 800V DC 终端供电** 全链路的三大资产层级、14 项核心强电辅材与变配电单元模型，以及基于真实物理与几何底座的 `texsys_electrical.power_domain` 校核契约：

- **存量强电资产高标准改造（13 个模块）**：升级 `packages/aidc-vendor-pdk` 7 个强电模块与 `packages/ocp-pdk` 6 个供电框/母排模块，补全四态美术外壳（`promo_mesh` + `engineeringValid=false`）、工程 B-rep 与 1D 公差链（`geometry_engineering.json` / `payloads/internal.usda`）、L0–L3 仿真边界（`simulation.json`）及 SimReady SSOT 单向投影。
- **关键强电辅材与保护构件（10 个 `elec-*` 模块）**：异形折弯铜排、搭接与软连接搭建副、微型空开、主馈线 ACB/MCCB 断路器、UFES 主动灭弧室（< 4 ms）、XLPE 电力线缆、带防呆快插分接器、高压绝缘与防火封堵材料、油浸变防火卵石层、P8 抗渗隔油槽与事故集油池。
- **工厂 10kV 变电接入与配电骨干（4 个 `elec-*` 模块）**：10kV 中压开关柜、2500kVA 油浸式主变压器、低压主配电柜 MSB 与梯级热镀锌电缆桥架。
- **L3 耦合电磁热有限元（NGSolve + Netgen-OCCT 原生闭合）**：在 L0–L2（`pandapower` 潮流/IEC 60909 短路、`protection.check_radial_fault`、`IEEE 1584` / DC 电弧能量、GPU 同步脉冲 RLC 暂态、油池/卵石容积、OCCT B-rep 碰撞与公差链）基础上，默认通过 `texsys_electrical.em_fem_ngsolve` 调用原生 `NGSolve` 执行三相异形铜排涡流/邻近效应（`H1` 二阶复有限元 Picard 耦合非线性稳态导热 + 峰值短路洛伦兹力与悬臂抗弯应力）与油浸变绕组轴对称热场求解，并导出 `em_thermal_fields.vtu` 场文件；仅当显式关闭（`--no-l3-fem`）或缺少求解器时才诚实维持 `l3_em_fem_status = "indeterminate"`。

## 2. 电力域校核规则（L0–L2）

| 规则编号                  | 工程依据与物理模型                                                       | 触发条件与证据边界                                                   |
| ------------------------- | ------------------------------------------------------------------------ | -------------------------------------------------------------------- |
| `PWR-PDK-TIER-001`        | 三层资产与标定门禁（`asset_tiers`）                                      | 模块未补齐三层资产或 `specification.state == "uncalibrated"` 阻断    |
| `PWR-VDROP-001`           | `pandapower.runpp` 交流潮流                                              | 母线电压越出 `[vmin_pu, vmax_pu]` 或变压器负载率超限                 |
| `PWR-SC-ICU-001`          | `pandapower.shortcircuit.calc_sc` (IEC 60909) + 绝热热稳定               | 最大三相短路电流 `Ik''` / 峰值 `ip` 超出开断能力或线缆绝热耐受极限   |
| `PWR-CABLE-AMPACITY-001`  | 敷设温度与并排降容（`liberty.json` 双线性插值）                          | 线缆实际运行电流大于降容载流量                                       |
| `PWR-CABLE-BEND-001`      | XLPE 最小弯曲半径校核                                                    | `actual_bend_radius_mm < min_bend_radius_factor * outer_diameter_mm` |
| `PWR-TRAY-FILL-001`       | 梯级桥架截面填充率校核                                                   | 线缆总截面积占比超过桥架允许最大填充率（默认 `0.40`）                |
| `PWR-TCC-SELECTIVITY-001` | `texsys_electrical.protection.check_radial_fault`（消费 `tcc.json`）     | 上下游断路器开断容量不足、动作超时或级差 `< grading_s`               |
| `PWR-ARC-FLASH-001`       | IEEE 1584-2018 AC 与 Ammerman 800V DC 电弧入射能量（含 UFES < 4ms 抑制） | 入射能量（`cal/cm^2`）超出 `max_incident_cal_cm2` 阈值               |
| `PWR-OIL-PEBBLE-001`      | GB 50059 / NFPA 850 卵石防火降温层                                       | 卵石层厚 `< 250 mm`、粒径不在 `50–80 mm` 或孔隙率 `< 0.35`           |
| `PWR-OIL-CONTAINMENT-001` | 110% 变压器事故储油与排油管径                                            | 隔油槽有效容积 `< 1.1 * oil_volume_m3` 或排油管径 `< DN150`          |
| `PWR-BUSBAR-THERMAL-001`  | 异形铜排 `liberty.json` 温升 + 搭接接触损耗 `I^2 R` + 防火封堵           | 铜排温升超出 `max_temp_rise_k`（65 K）或封堵耐火极限/爬电不足        |
| `PWR-TOLERANCE-001`       | `asset_tiers.evaluate_tolerance_chain` 1D 极值/RSS 公差链                | 折弯/搭接/插入公差链未能在补偿槽位或碟簧余量内闭合                   |
| `PWR-GPU-PULSE-001`       | 800V DC / 48V GPU 训练同步阶跃脉冲 RLC + 下垂暂态仿真                    | 暂态母线最低电压跌破 `min_bus_v` 或过冲超过 `max_bus_v`              |
| `PWR-OCCT-CLASH-001`      | `ifcopenshell` `IFC4X3` + OCCT `clash_intersection_many`                 | 强电构件与辅材之间出现未声明允许接触的非零贯穿碰撞                   |
| `PWR-L3-THERMAL-001`      | `NGSolve` L3 涡流-热耦合 Picard 有限元（含邻近与集肤效应）               | 三相铜排热点温度超出 `max_busbar_hotspot_c`（默认 `105.0 °C`）       |
| `PWR-L3-LORENTZ-001`      | `NGSolve` L3 峰值短路电磁洛伦兹力 $\int J_z \partial_x A_z\,dA$          | 绝缘支柱受力超 `max_support_force_kn` 或铜排弯曲应力超 `160 MPa`     |
| `PWR-L3-TX-HOTSPOT-001`   | `NGSolve` L3 油浸式主变二维轴对称稳态热有限元                            | 变压器绕组热点温度超出 IEC 60076-7 上限 `98.0 °C`                    |

## 3. SPI、CLI 与 MCP 入口

- **SPI**：`src/texsys/providers.py:load_power_provider()` 通过 `texsys.power` 入口加载 `texsys_electrical.power_domain:get_power_provider`，维持核心内核对物理求解包零直接依赖的架构边界。
- **CLI**：
  - `uv run --locked texsys power inspect <module_dir>`：审计强电 PDK 模块三层完整性。
  - `uv run --locked texsys power check examples/aidc-power-substation`：执行全链路电力域校核。
  - `uv run --locked texsys power build examples/aidc-power-substation --output build/power`：生成 `power.report.json`、`power.bom.json`、`power.ifc`（`IFC4X3` + EXPRESS 校验）、`power.simready.usda` 与 `em-thermal-handoff.json`。
- **MCP**：`texsys_power_evaluate`（支持仅评估或设置 `write_artifacts=true` 构建交付物）。

## 三相辐射线路投影

锁定 electrical 包的项目可选择 `electrical:radial-schedule`，从 `src/system.sdl.json` 生成回路表、电缆表、材料量、各节点唯一路径与复算记录。目标完成代表投影有结果，`assessment` 单独记录越限、未知量或初筛状态。参数表由 `texsys_electrical.radial` 的 CIRCUIT_UNITS 与 LINE_UNITS 定义。每网由一柜、一出线保护器、一条首段和树状受电点组成。每段有网内唯一编号、两端、载流量、折减系数、截面、长度、电抗和管径。网内节点标签保留原编号，跨网不得用同一负荷实例。缺失的非必要计算量可用 unknown，误填角色、单位、重复受电端或未归网的线路阻断投影。

该模型限于 20°C、四芯铜线、RV-K、穿管埋地、固定设计功率与平衡三相额定电压近似。汇总下游有功，再沿树累计各段压降。按截面和型号统计电缆延米。短路等值及热稳定时间使用报告中给定的假设，缺项不签核。模型摘要和计算依据共同构成输入摘要。案例、误差和证据范围见[梅诺卡 ME-1](../../examples/menorca-me1/README.md)。

## 电气分析与主接线

`power.study.json` 声明 `topology_source` 为 `system.sdl.json` 时，读取相邻的 v2 模型，校验项目锁及目录。母线表与 PowerBus 实例一一匹配。以分析条目的 ID 查找具名连接，从端点导出变压器高低压母线、支路起止母线和负荷所在母线。设备和桥架角色由局部实例绑定，设备规格从其导入模块确定。重复声明端点、设备模块或长度、错用角色、悬空引用和未消费连接均阻断分析。独立专业文件仍可直接给出全部输入，不能引用不存在的桥架。

支路工程量为长度乘并联数，按模块汇总。PDK 的 `properties.mass_reference_length_m` 明确给出质量对应的长度基准才换算线性质量。桥架填充按未舍入比值判断。输入摘要含设计与所选 PDK 参数，工程量表携带同一摘要。
