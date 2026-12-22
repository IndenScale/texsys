# 09 · 传热—风冷—液冷域（Thermal Domain）三层资产与多物理场规范

## 1. 目标与分层求解边界

本规范定义 AIDC 数据中心从芯片冷板、机柜歧管到 CDU、一次侧排热与机房末端 CRAH 的专项参考校核范围。每项结论限于本次工程声明的输入与模型。

- **12 类热工/液冷/风冷三层 PDK 单元**（位于 `packages/hvac-equipment/src/library/modules/therm-*`）：微通道冷板、无滴漏盲插快换接头（UQD/BMQC）、18 支路并联机柜歧管、25 μm 精密滤网、2 MW 板换 CDU、绝热干冷器、闭式冷却塔、磁悬浮离心冷机、精密空调 CRAH、一次侧预制绝热管道、二次侧防渗透 EPDM 柔性软管、闭式定压与蓄冷缓冲罐；全部通过 SSOT 单向派生 SimReady OpenUSD 表层校验。
- **L0–L2**。CoolProp 计算水、防冻液和湿空气物性。pandapipes 计算规定循环流量下的二次侧管路压降与回水温度。过滤器、冷板和快接损失另计，歧管不均匀性按动压与支路阻力比估算。泵扬程校核仅能检验给定工况，不能由此推断实际泵工作点、一次侧流量或某一实柜内部的支路分配。关阀水击采用一维特征线法。热阻链、蓄冷穿越、电偶腐蚀和工程几何分别校核。
- **L3-A**。NGSolve 在二维硅片、热界面材料（TIM）、铜基板上求解稳态固体导热与平面应力。均布热流、理想界面、固定铜侧边与经验 Robin 换热边界均须随结果披露。最细档场输出至 `coldplate_cht_fields.vtu`。CoolProp 饱和温度和热流上限仅用于筛查单相适用域，沸腾、流固共轭传热、夹持接触和尖角应力不在模型内。
- **L3-B**。Podman 运行 OpenFOAM v2606 的 `blockMesh`、`buoyantBoussinesqSimpleFoam` 和 `foamToVTK`。计算域为两柜空气切片，采用稳态层流、浮力和体热源。进风探针与回流指标只适用于该切片，不能证明冷板液体域或整间机房的气流组织。

## 2. 传热域核心校核规则

| 规则编号                    | 工程依据与求解底座                                       | 触发条件                                                       |
| --------------------------- | -------------------------------------------------------- | -------------------------------------------------------------- |
| `THM-DEWPOINT-001`          | `CoolProp.HumidAirProp.HAPropsSI` 湿空气露点             | 二次侧供液温度低于机房空气露点 + 安全裕量（结露风险）          |
| `THM-FREEZE-001`            | `CoolProp.PropsSI("T_freeze")` 丙二醇溶液冰点            | 冬季极端低温与防冻液冰点安全裕量 `< 3.0 K`                     |
| `THM-HYDRAULIC-001`         | `pandapipes.pipeflow` + UQD $K_v$ + 滤网压降 + 软管弯曲  | 环路总压降超泵扬程、流速越限、超耐压或软管弯曲半径不足         |
| `THM-NPSH-001`              | 泵吸入端有效汽蚀余量（基于 `CoolProp` 饱和蒸汽压）       | $\text{NPSH}_a < \text{NPSH}_r + 0.5\text{ m}$                 |
| `THM-MANIFOLD-PORTS-001`    | 歧管额定支路数与机柜托盘映射                             | `trays_per_rack` 与所选族的 `branch_count` 不一致              |
| `THM-COLDPLATE-RATING-001`  | 芯片负荷与冷板额定热功率                                 | `gpu_die_power_w` 超出所选冷板的 `rated_q_w`                   |
| `THM-MALDIST-001`           | 18 支路并联机柜歧管动压/支路阻损均流分布                 | 最不利末端托盘流量比低于 `min_manifold_flow_ratio`             |
| `THM-JUNCTION-001`          | 室外排热（含热风回流）→ CDU → TCS → 冷板+TIM 全热阻链    | 最不利 GPU 稳态结温超 `max_junction_c`（默认 `85 °C`）         |
| `THM-WATERHAMMER-001`       | 1D 特征线法（MOC）关阀水击压力波                         | 峰值冲击压力超管件/软管 PN 等级或最小压力 `< 0.2 bar` 负压汽蚀 |
| `THM-AIR-BALANCE-001`       | 机柜风冷占比（10–20%）与 CRAH 显冷/风量守恒              | 机房风侧显冷负荷或所需风量超出 CRAH 额定能力                   |
| `THM-TRANSIENT-001`         | GPU 脉冲阶跃与冷机/市电失电缓冲罐热容故障穿越            | 暂态结温超出 `max_transient_junction_c`（默认 `95 °C`）        |
| `THM-GALVANIC-001`          | 闭式 TCS 环路涉液材料电偶相容性                          | 环路中铝制涉液部件与铜/不锈钢混用                              |
| `THM-TOLERANCE-001`         | `asset_tiers.evaluate_tolerance_chain` 1D 公差链         | 盲插/法兰/吊架公差链未能在补偿余量内闭合                       |
| `THM-OCCT-CLASH-001`        | `ifcopenshell` `IFC4X3` + OCCT `clash_intersection_many` | 设备与管件间存在未声明允许接触的非零贯穿碰撞                   |
| `THM-L3-CHF-001`            | `NGSolve` 固体温度场与相变适用域筛查                     | 有限元结温超限、热流密度超 CHF 极限或壁面过热度越界            |
| `THM-L3-THERMAL-STRESS-001` | `NGSolve` L3 `VectorH1` 热弹性 von Mises 应力            | 硅片或铜层平均等效应力超出 `max_thermal_stress_mpa`            |
| `THM-L3-CFD-HOTSPOT-001`    | `OpenFOAM v2606` Podman 3D 浮力流 CFD                    | 机柜进风最高温度超 `max_rack_inlet_c` 或 `SHI > max_shi`       |

## 3. 工况、参数与复核证据

工程检查只接受 `texsys.lock` 闭包内的提供器和唯一模块。按 `equipment_refs` 逐项选型。工程文件、锁、模块声明及所用规格、行为、几何与仿真的摘要记入 `source_digests`，共同形成 `input_digest`。计算前后复核输入。缺依据、超模型适用域或未证明收敛为 `indeterminate`，依赖不一致或执行异常为 `error`，明确越限为 `fail`。必需专项未执行不得 `pass`。重建不得复用上次的场文件。

露点与防冻计算须显式提供室内温湿度和大气压、二次供水温度及露点裕量、冬季最低气温、一次侧供液温度、介质和质量分数。相对湿度超域或 PG 牌号与浓度不一致时不得裁剪后代入。对冷板、快接、歧管、过滤器、CDU 和软管逐族核对接液材料，项目 `tcs_wetted_materials` 仅能追加接液材料。缺依据时 `unresolved` 明确指出 `rule`、`target`、`field` 和 `reason=missing-evidence`。

1. 冷板快模型与有限元共同使用所选模块 `simulation.json#/ancillaries` 中唯一 `thermal-interface` 层。按芯片覆盖面积计算 `R_TIM = t / (k A)`。示例 52 mm × 52 mm、0.15 mm、8.5 W/(m·K) 对应约 6.526 K/kW。原专项 0.10 mm、12 W/(m·K) 保存在 `legacy_discrepancies`，族行为中的 4.2 K/kW 作为分歧记录。任何不一致的活动覆盖值均阻断。芯片功率和冷却液温度来自热链，表压加现场大气压得到饱和温度计算所需绝压。
2. 强制冷板复核采用 2、1.5、1 mm 三档最大网格尺寸，单元数须递增。热、弹性自由度相对残差和热量相对误差均小于 `1e-7`。末两档结温和硅片、铜层中较大的面积平均等效应力之差分别小于 0.25 K 和 1 MPa，且不侵入剩余裕量。等宽层板用 `ΔT = (Q/A) (Σ tᵢ/kᵢ + 1/h)` 独立复算。铜板较宽时该式忽略横向扩散，仅作比较。快模型、层板参考和有限元偏差分别记录。
3. 关阀水击取 12、24、48 段，按 Courant 数 1 同步缩短时间步。末两档压力极值差须小于 0.05 bar 且小于剩余裕量。
4. `l3_airflow_cfd.required` 必须为布尔值。仅显式指定 `false` 且未请求运行时，允许该项以 `indeterminate` 留在本次门禁范围外。示例 `aidc-thermal-cooling` 要求执行。镜像以摘要锁定且禁用拉取，热源由机柜数和风侧热负荷派生。三档网格为 1,584、12,672、42,768 单元。末次 SIMPLE 的三向速度、温度、压力初末残差和局部、全局连续性误差绝对值均不得大于 `1e-4`。进出口流量相对偏差小于 0.1%，排热相对偏差小于 1%。末两档进风热点、排风和回风温差均小于 0.5 K 且小于进风剩余裕量。输出探针或 VTK 文件本身不构成收敛证据。

以上数值公差用于参考算例的离散误差筛查。制造公差、TIM 实际压紧厚度、接触热阻、换热系数与泵曲线仍需独立依据。该示例不得替代 180 kW/柜工程的局部或系统结论。

## 4. SPI、CLI 与 MCP 入口

- **SPI**：`src/texsys/providers.py:load_thermal_provider()` 通过 `texsys.thermal` 入口加载 `texsys_hvac.thermal_domain:get_thermal_provider`。
- **CLI**：
  - `uv run --locked texsys thermal inspect <module_dir>`
  - `uv run --locked texsys thermal check examples/aidc-thermal-cooling [--l3-fem/--no-l3-fem] [--l3-cfd/--no-l3-cfd]`
  - `uv run --locked texsys thermal build examples/aidc-thermal-cooling --output build/thermal`
- **MCP**：`texsys_thermal_evaluate`（支持 `run_l3_fem`、`run_l3_cfd` 与 `write_artifacts`）。
