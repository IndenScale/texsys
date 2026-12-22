# 09 · 传热—风冷—液冷域（Thermal Domain）三层资产与多物理场规范

## 1. 目标与分层求解边界

本规范定义 AIDC 数据中心**芯片冷板 → 机柜液冷歧管 → CDU → 一次侧管网 → 绝热干冷器/闭式冷却塔/离心冷机 + 机房末端 CRAH 湿空气回路**的全链路风液耦合工程闭环：

- **12 类热工/液冷/风冷三层 PDK 单元**（位于 `packages/hvac-equipment/src/library/modules/therm-*`）：微通道冷板、无滴漏盲插快换接头（UQD/BMQC）、18 支路并联机柜歧管、25 μm 精密滤网、2 MW 板换 CDU、绝热干冷器、闭式冷却塔、磁悬浮离心冷机、精密空调 CRAH、一次侧预制绝热管道、二次侧防渗透 EPDM 柔性软管、闭式定压与蓄冷缓冲罐；全部通过 SSOT 单向派生 SimReady OpenUSD 表层校验。
- **Schematic Level（L0–L2）**：由 `CoolProp`（真实变物性水/PG25 防冻液与湿空气焓湿图）、`pandapipes`（1D 管网水力-热力顺序求解）、1D 特征线法（MOC）水锤波求解器、18 支路并联均流、$\varepsilon$-NTU 串联热阻链、电偶腐蚀门禁与 `ifcopenshell` `IFC4X3` + OCCT 三维碰撞构成确定性工程门禁。
- **FEM / CFD Level（L3）**：
  - **L3-A（NGSolve 冷板共轭传热与热应力 FEM）**：对硅芯片—TIM—微通道铜冷板执行二阶 `H1` 稳态导热与 `VectorH1` 平面热弹性应力求解，结合 `CoolProp` 饱和温度校核局部核态沸腾与临界热流密度（CHF）裕量，导出 `coldplate_cht_fields.vtu`。
  - **L3-B（OpenFOAM v2606 Podman 3D 机房气流组织 CFD）**：通过本地 `podman` 运行 `blockMesh` + `buoyantBoussinesqSimpleFoam` + `foamToVTK`，求解冷热通道浮力对流、机柜进风热点温度与 SHI/RHI 回流指数；当显式关闭（`--no-l3-cfd`）或缺少镜像时诚实报告 `l3_cfd_status = "indeterminate"`。

## 2. 传热域核心校核规则

| 规则编号                    | 工程依据与求解底座                                       | 触发条件                                                       |
| --------------------------- | -------------------------------------------------------- | -------------------------------------------------------------- |
| `THM-DEWPOINT-001`          | `CoolProp.HumidAirProp.HAPropsSI` 湿空气露点             | 二次侧供液温度低于机房空气露点 + 安全裕量（结露风险）          |
| `THM-FREEZE-001`            | `CoolProp.PropsSI("T_freeze")` 丙二醇溶液冰点            | 冬季极端低温与防冻液冰点安全裕量 `< 3.0 K`                     |
| `THM-HYDRAULIC-001`         | `pandapipes.pipeflow` + UQD $K_v$ + 滤网压降 + 软管弯曲  | 环路总压降超泵扬程、流速越限、超耐压或软管弯曲半径不足         |
| `THM-NPSH-001`              | 泵吸入端有效汽蚀余量（基于 `CoolProp` 饱和蒸汽压）       | $\text{NPSH}_a < \text{NPSH}_r + 0.5\text{ m}$                 |
| `THM-MALDIST-001`           | 18 支路并联机柜歧管动压/支路阻损均流分布                 | 最不利末端托盘流量比低于 `min_manifold_flow_ratio`             |
| `THM-JUNCTION-001`          | 室外排热（含热风回流）→ CDU → TCS → 冷板+TIM 全热阻链    | 最不利 GPU 稳态结温超 `max_junction_c`（默认 `85 °C`）         |
| `THM-WATERHAMMER-001`       | 1D 特征线法（MOC）快闭阀/泵跳闸水击压力波                | 峰值冲击压力超管件/软管 PN 等级或最小压力 `< 0.2 bar` 负压汽蚀 |
| `THM-AIR-BALANCE-001`       | 机柜风冷占比（10–20%）与 CRAH 显冷/风量守恒              | 机房风侧显冷负荷或所需风量超出 CRAH 额定能力                   |
| `THM-TRANSIENT-001`         | GPU 脉冲阶跃与冷机/市电失电缓冲罐热容故障穿越            | 暂态结温超出 `max_transient_junction_c`（默认 `95 °C`）        |
| `THM-GALVANIC-001`          | 闭式 TCS 环路涉液材料电偶相容性                          | 环路中铝制涉液部件与铜/不锈钢混用                              |
| `THM-TOLERANCE-001`         | `asset_tiers.evaluate_tolerance_chain` 1D 公差链         | 盲插/法兰/吊架公差链未能在补偿余量内闭合                       |
| `THM-OCCT-CLASH-001`        | `ifcopenshell` `IFC4X3` + OCCT `clash_intersection_many` | 设备与管件间存在未声明允许接触的非零贯穿碰撞                   |
| `THM-L3-CHF-001`            | `NGSolve` L3 微通道冷板 CHT + `CoolProp` 沸腾/CHF        | 有限元结温超限、热流密度超 CHF 极限或壁面过热度越界            |
| `THM-L3-THERMAL-STRESS-001` | `NGSolve` L3 `VectorH1` 热弹性 von Mises 应力            | 冷板/芯片叠层热应力超出 `max_thermal_stress_mpa`               |
| `THM-L3-CFD-HOTSPOT-001`    | `OpenFOAM v2606` Podman 3D 浮力流 CFD                    | 机柜进风最高温度超 `max_rack_inlet_c` 或 `SHI > max_shi`       |

## 3. SPI、CLI 与 MCP 入口

- **SPI**：`src/texsys/providers.py:load_thermal_provider()` 通过 `texsys.thermal` 入口加载 `texsys_hvac.thermal_domain:get_thermal_provider`。
- **CLI**：
  - `uv run --locked texsys thermal inspect <module_dir>`
  - `uv run --locked texsys thermal check examples/aidc-thermal-cooling [--l3-fem/--no-l3-fem] [--l3-cfd/--no-l3-cfd]`
  - `uv run --locked texsys thermal build examples/aidc-thermal-cooling --output build/thermal`
- **MCP**：`texsys_thermal_evaluate`（支持 `run_l3_fem`、`run_l3_cfd` 与 `write_artifacts`）。
