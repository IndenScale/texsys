# 五层表征与候选方案设计提案

> 本文保留原 PB 编号与技术依赖。文中的波次、优先级、命令示例和指标为设计时提案。实际排期以 [ROADMAP](../ROADMAP.md) 为准，工程证据见[验证记录](engineering-poc.md)。

>
> **文档分流约定**：战略级能力缺口继续以 [战略与工程缺口清单](gaps.md)（`GAP-01`—`GAP-24`）为交叉引用索引；本文聚焦将“纵向 L1–L5 同源穿透 × 横向多候选/多工况可能性空间”分解为可直接开发验收的 **5 大功能域（Epics）、12 项功能 Backlog（`PB-01`—`PB-12`）与 3 个交付波次**。所有条目严守 [AGENTS.md](../AGENTS.md) 验收标准（正例/反例/越界回归、守恒或参考校核、输入变更失效重算、可重跑 CLI 入口）及 `Tex Studio` 冻结隔离边界。

---

## 1. 全景功能矩阵（总览）

| 编号      | 功能名称                                                 | 优先级 | 金字塔层级 / 空间轴         | 关联 GAP                                                | 交付波次 | 核心产出物 / CLI 入口                                    |
| :-------- | :------------------------------------------------------- | :----: | :-------------------------- | :------------------------------------------------------ | :------: | :------------------------------------------------------- |
| **PB-01** | 全栈五层统一身份图谱（`CrossLayerIdentityIndex`）        |  `P0`  | `L1`↔`L5` 纵向锚点          | [GAP-02](gaps.md)、[GAP-13](gaps.md)                    |  Wave 1  | `texsys trace resolve-id` / 跨层双向反查表               |
| **PB-02** | 多候选 × 多 Scenario 演化轨迹契约（`PyramidSpaceTrace`） |  `P0`  | 横向 `Candidate × Scenario` | [GAP-05](gaps.md)、[GAP-08](gaps.md)、[GAP-10](gaps.md) |  Wave 1  | `*.pyrtrace.json` Schema v1 + `texsys sysda explore`     |
| **PB-03** | OpenUSD 多候选 `VariantSet` 与多工况 `SubLayer` 组装     |  `P1`  | `L1`/`L2` × 横向空间        | [GAP-02](gaps.md)、[GAP-18](gaps.md)                    |  Wave 2  | `texsys simready export-space`（单包多分支场景）         |
| **PB-04** | 带真梁柱、隔墙与净高博弈的三维空间路由器                 |  `P0`  | `L2` 工程几何 + `SRC`       | [GAP-03](gaps.md)、[GAP-04](gaps.md)                    |  Wave 1  | 绕梁 U 弯 / 受控穿梁套管 / 风管变径三维 P&R              |
| **PB-05** | `L2 → L3/L4` 多专业全域寄生提取与反注（Full-Loop PEX）   |  `P0`  | `L2`→`L3`→`L4` 因果链       | [GAP-03](gaps.md)、[GAP-13](gaps.md)                    |  Wave 1  | 弯头局部阻力、静压高差与母线折弯阻抗自动反注             |
| **PB-06** | 标准白底工程图框与综合平面/原理图同源编译器              |  `P1`  | `L3`/`L1` 工程图纸母体      | [GAP-19](gaps.md)                                       |  Wave 2  | `texsys export cad-sheet`（带标准图框/梁虚线/红圈云线）  |
| **PB-07** | SSOT 驱动的高密度末端构造细节单向展开器                  |  `P1`  | `L1` 美术具象化派生         | [GAP-04](gaps.md)、[GAP-18](gaps.md)                    |  Wave 2  | 单层数千级支管/法兰/抗震支吊架/UQD 受控实例派生          |
| **PB-08** | 多物理场危机显影与 `.vtu` / 水锤激波三维场映射           |  `P0`  | `L4`↔`L5`→`L1` 场显影       | [GAP-11](gaps.md)、[GAP-15](gaps.md)                    |  Wave 2  | 水锤压力波、冷板 CHF 热场、铜排涡流与 CFD 流线叠加       |
| **PB-09** | `2D→3D` 升维、纵向剥洋葱与反事实分屏无头渲染器           |  `P1`  | 五层全栈 × 平行候选对比     | [GAP-11](gaps.md)、[GAP-22](gaps.md)                    |  Wave 3  | 升级 `render_trace_headless.mjs` 四大叙事镜头原语        |
| **PB-10** | Harbor L4 与 `TexSysGymEnv` 可能性空间轨迹诊断器         |  `P1`  | 横向 RL / Agent 演化复盘    | [GAP-08](gaps.md)—[GAP-11](gaps.md)                     |  Wave 3  | 智能体跨步违例消减矩阵、反事实归因与帕累托轨迹报告       |
| **PB-11** | AIDC 五层全贯通标杆算例与 35 秒真物理反杀样片管线        |  `P1`  | 全栈端到端标杆闭环          | [GAP-15](gaps.md)、[GAP-18](gaps.md)                    |  Wave 3  | 一键重跑“0 几何碰撞→断电物理崩溃→梯度修复签核”样片       |
| **PB-12** | 五层检视与可能性空间跨宿主 `ViewBridge` 只读规范         |  `P2`  | 跨宿主协议预留              | [GAP-22](gaps.md)                                       |  Wave 3  | 更新 `spec/studio/03-host-adapters.md`（零 UI 代码改动） |

---

## 2. 分域功能 Backlog 详细规约

### Epic 1：跨层身份锚点与可能性空间轨迹底座

打通纵向 L1–L5 身份断链与横向多候选/多工况记录格式，为后续求解器联动、RL 复盘与可视化提供唯一机读事实底座。

#### `PB-01` 全栈五层统一身份图谱（`CrossLayerIdentityIndex`）

- **优先级 / 波次**：`P0` · Wave 1（关联 [GAP-02](gaps.md)、[GAP-13](gaps.md)）
- **工程问题与边界**：将 [usd_brep.py](../src/texsys/usd_brep.py) 中仅覆盖 SDL↔OpenUSD 的 `SdlUsdIdentityMap` 扩展为贯穿五层的双向确定性身份注册表，使同一个 `texsys:identity` 同时绑定：
  1. **L3 源码与图纸锚点**：`.sdl` / `.sdl.json` 对象路径（组件、端口、显式 `net`）及 SVG 原理图/平面图图元属性 `data-texsys-id`；
  2. **L2 工程几何锚点**：`IFC4X3` 确定性 `GlobalId`、B-rep 实体句柄与三维路由管段/弯头分段 ID；
  3. **L1 美术场景锚点**：SimReady OpenUSD Prim 路径（含单向展开的子级装饰件父身份引用 `texsys:parentIdentity`）；
  4. **L4 连续体/管网网格锚点**：`pandapower`/`pandapipes` 支路索引及 `.vtu` 网格 `CellData` 区域标签 `texsys_region_id`；
  5. **L5 诊断与违例锚点**：`Diagnostic`、`unsat_core` 条目及 `sensitivity_hints` 的目标身份引用。
- **建议落点与接口**：
  - 代码：`src/texsys/cross_layer_identity.py`、`src/texsys/usd_brep.py`、`src/texsys/diagnostics.py`
  - CLI：`uv run --locked texsys trace resolve-id <identity> -p <project> --json`
  - MCP：`texsys_trace_resolve_identity`
- **验收标准**：
  - **正例**：给定 L5 任意一条违例诊断码，单次查询返回对应的 `.sdl` 行列位置、SVG 图元 ID、`IFC4X3` `GlobalId`、USD Prim 路径与 `.vtu` 物理场区域 ID，双向反查 100% 闭合；
  - **反例 / 越界**：重复身份冲突、悬空子构件引用或跨候选篡改锚点时显式报 `IDENTITY-DRIFT`（退出码 `1`）；
  - **失效重算**：重命名或增删 `.sdl` 支路后，旧身份索引摘要自动失效并触发重派生。

#### `PB-02` 多候选 × 多 Scenario 演化轨迹契约（`PyramidSpaceTrace` Schema v1）

- **优先级 / 波次**：`P0` · Wave 1（关联 [GAP-05](gaps.md)、[GAP-08](gaps.md)、[GAP-10](gaps.md)）
- **工程问题与边界**：定义独立于渲染器与宿主 UI 的标准可能性空间轨迹包 `*.pyrtrace.json`，显式建模“非单一 Ground Truth”的搜索树与工况冲刷过程：
  - `candidates[]`：记录每个候选方案的输入快照摘要 `input_digest`、父候选 ID、变更算子摘要 `edit_diff`、五维评价得分与帕累托支配标记 `pareto_optimal`；
  - `scenarios[]`：显式登记 `S0_steady`、`S1_n_minus_1`、`S2_grid_outage_10s`、`S3_moc_water_hammer`、`S4_short_circuit_tcc`、`S5_hidden_eco` 等工况激励参数与边界条件；
  - `evaluations[candidate_id][scenario_id]`：记录四态结论（`pass`/`fail`/`error`/`indeterminate`）、时域关键帧序列 `frames[]`（采样时刻、关键节点压力/温度/电流极值、外置 `.vtu` 切片摘要引用）、触发的 `diagnostics[]`、`unsat_core` 与 `sensitivity_hints`。
- **建议落点与接口**：
  - 代码：`src/texsys/pyramid_trace.py`、`packages/datacenter/src/texsys_datacenter/synthesis.py`
  - CLI：`uv run --locked texsys sysda explore <intent.json> --emit-trace <out.pyrtrace.json>`
- **验收标准**：
  - **正例**：在 AIDC 综合算例上完整导出至少 3 个候选分支（含“仅几何零碰撞但在 `S2`/`S3` 阵亡的脆弱候选”与“帕累托幸存候选”）跨 ≥4 类 Scenario 的完整轨迹包，Schema 校验通过；
  - **反例 / 防伪造**：轨迹包中任一 `pass` 结论若缺失对应求解器输入快照摘要，或将 `indeterminate` 静默折叠为 `pass`，校验器直接拒斥（退出码 `1`）；
  - **失效重算**：修改任一 Scenario 激励（如断电时长 `10 s -> 15 s`）后，受影响候选分支的生存状态与帕累托前沿自动重算更新。

#### `PB-03` OpenUSD 多候选 `VariantSet` 与多工况 `SubLayer` 非破坏性组装

- **优先级 / 波次**：`P1` · Wave 2（关联 [GAP-02](gaps.md)、[GAP-18](gaps.md)）
- **工程问题与边界**：复用 OpenUSD 原生组合语义（LIVRPS），将 `PyramidSpaceTrace` 编译为单一可组合 USD 场景包，杜绝为每个候选方案复制整套三维资产：
  - 根 Prim 通过 `VariantSet("designCandidate")` 切换不同候选布局、管径与绕梁路由；
  - 工况层通过 `scenarios/<scenario_id>.usda` 非破坏性 `SubLayer` 覆写 `TimeSamples` 场量属性与违例构件的 `visualPurpose = "callout"` 变体选择。
- **建议落点与接口**：
  - 代码：`src/texsys/usd_brep.py`、`packages/datacenter-reference/src/texsys_datacenter_reference/simready_delivery.py`
  - CLI：`uv run --locked texsys simready export-space --trace <in.pyrtrace.json> -o <space.usda>`
- **验收标准**：
  - **正例**：通过 `pxr.Usd` API 切换 `designCandidate` 变体与工况 `SubLayer` 时，构件 `texsys:identity` 零漂移，碰撞违例构件在故障时刻准确切入 `callout` 态；
  - **反例**：非法变体引用或混入未隔离 `promo_mesh` 到 `engineering_brep` 层时阻断导出。

---

### Epic 2：L2↔L3 真实空间结构博弈与全域 PEX 闭环

彻底击穿“无梁真空排布”的行业假象，将真实结构梁/隔墙博弈与跨专业寄生参数反注锻造为核心工程壁垒。

#### `PB-04` 带真梁柱、防火隔墙与净高博弈的三维空间路由器（Beam-Aware 3D P&R）

- **优先级 / 波次**：`P0` · Wave 1（关联 [GAP-03](gaps.md)、[GAP-04](gaps.md)）
- **工程问题与边界**：升级 [pnr.py](../packages/datacenter/src/texsys_datacenter/pnr.py)，直接消费 `texsys_structure.shell` 的三维主次钢梁/混凝土梁下翼缘标高、延伸至板底的耐火隔墙、管道保温/防火涂覆实厚（`LayerThicknessSpec`）与支吊架/法兰检修扳手净空包络；在三维寻路中显式支持三类真实工程妥协动作及代价函数：
  1. **绕梁下翻（Under-Beam U-Bend）**：检查梁下剩余净高是否跌破通行/机柜下限，并计入排气阀/排污阀构造需求；
  2. **受控梁腹板预留套管穿梁（Web Sleeve Penetration）**：仅允许在剪力/弯矩许可窗口开洞，并强制调用 [openings.py](../packages/structure/src/texsys_structure/openings.py) 与 `Pynite` 复核梁截面削弱与防火封堵；
  3. **风管受限变径压扁（Aspect-Ratio Morphing）**：在限制宽高比（如 `≤ 4:1`）与风速噪声上限内压低截面高度穿行梁底；
  4. **专业避让铁律**：强制编码“有压管让无压重力排水管（保持最小坡度）、小管/桥架让大截面风管与高造价密集母线槽”。
- **建议落点与接口**：
  - 代码：`packages/datacenter/src/texsys_datacenter/pnr.py`、`packages/structure/src/texsys_structure/shell.py`、`packages/structure/src/texsys_structure/openings.py`
  - CLI：`uv run --locked texsys pnr route -p <project> --beam-aware --json`
- **验收标准**：
  - **正例**：在 9 m 跨度主次梁 + 防火隔墙标准层算例中，输出 OCCT 实体碰撞为 `0`（含保温层与支吊架包络）且满足梁下最小净高与梁腹板开洞承载力的三维路由；
  - **反例 / 越界**：在主梁跨中受弯禁区强行穿梁报 `SRC-BEAM-SLEEVE-FORBIDDEN`；层高压缩至物理无解时拒绝穿模，诚实输出包含主梁、管径与净高约束的几何-结构 `unsat_core`；
  - **失效重算**：主梁截面高度增加 `150 mm` 后，原直线路径自动失效并触发绕梁或穿梁重路由。

#### `PB-05` `L2 → L3/L4` 多专业全域寄生提取与反注（Full-Loop Multi-Domain PEX）

- **优先级 / 波次**：`P0` · Wave 1（关联 [GAP-03](gaps.md)、[GAP-13](gaps.md)）
- **工程问题与边界**：闭合 L2 空间几何向 L3 网表与 L4 物理求解器的自动因果链，消除手工填写等效管长与阻抗的脱节：
  - **流体与热学 PEX**：从 L2 真实三维中心线精确提取各支路直管长、90°/45° 弯头数量、绕梁 U 弯局部阻力系数、变径管渐缩损失与高程静压差，自动写回 `pandapipes` 水力热力网表与 1D MOC 水锤波速/反射边界；
  - **强电与电磁 PEX**：从 L2 密集母线槽与电缆桥架三维路径提取实际导体长度、折弯转角接头接触电阻与多回路并行邻近间距，自动反注回 `pandapower` 电压降/IEC 60909 短路阻抗及 `NGSolve` 母线涡流损耗边界。
- **建议落点与接口**：
  - 代码：`packages/datacenter/src/texsys_datacenter/pex.py`、`packages/hvac-equipment/src/texsys_hvac/thermal_domain.py`、`packages/electrical/src/texsys_electrical/power_domain.py`
  - CLI：`uv run --locked texsys pex extract -p <project> --back-annotate --json`
- **验收标准**：
  - **正例 & 守恒校核**：直管与单组绕梁 U 弯（4 个 90° 弯头）的水力局部压损增量与 Crane TP-410 / Idelchik 经验公式误差在 `±2%` 以内，回路总流量与能量守恒闭合；
  - **反例**：L2 路由存在未闭合断头管段时阻断 PEX 并报 `LVS-OPEN-ROUTE`；
  - **失效重算**：在 L2 新增 2 处绕梁 U 弯后，无需手改水力输入即可自动触发远端机柜支路流量下降与 L5 `TRC-CHF-MARGIN` 裕度更新。

---

### Epic 3：L3/L1 高密度工程视觉母体与单向细节具象化

在不牺牲任何物理严谨性的前提下，补齐人类视觉一秒建立信任所需的“白底标准施工图框”与“单层数千级受控细部构件密度”。

#### `PB-06` 标准白底工程图框与综合平面/原理图同源编译器（CAD Sheet Projector）

- **优先级 / 波次**：`P1` · Wave 2（关联 [GAP-19](gaps.md)）
- **工程问题与边界**：直接从 `.sdl` + L2 三维路由 + L5 诊断结果单向编译生成**高锐度白底工程蓝图（SVG / PDF）**：
  - 内置标准工程图框（Title Block：项目信息、比例尺、指北针、专业分色图例表、符号索引表、证据状态与快照摘要水印）；
  - 平面综合图自动绘制轴网尺寸标注、柱截面填充、**主次梁投影虚线与梁底标高注记**、穿梁套管标记、防火隔墙与穿墙防火阀符号；
  - 违例模式自动在故障坐标叠加工程修订云线（Revision Cloud）、红圈编号与右侧诊断统计徽标。
- **建议落点与接口**：
  - 代码：`src/texsys/cad_sheet_projector.py`
  - CLI：`uv run --locked texsys export cad-sheet -p <project> --kind mep-plan|sld|pid -o <sheet.svg>`
- **验收标准**：
  - **正例**：导出的 SVG 图元 100% 携带 `data-texsys-id`（对齐 `PB-01`），主次梁虚线与管线穿梁/绕梁位置同 L2 3D 坐标严格一致；
  - **反例**：存在未标定证据或 `indeterminate` 项时，图框右下角签核栏强制印出醒目 `NOT FOR CONSTRUCTION / INDETERMINATE` 警示章，禁止输出洁净签核章。

#### `PB-07` SSOT 驱动的高密度末端构造细节单向展开器（Procedural Detail Dresser）

- **优先级 / 波次**：`P1` · Wave 2（关联 [GAP-04](gaps.md)、[GAP-18](gaps.md)）
- **工程问题与边界**：消除系统级模型“只有粗方块”的视觉廉价感——基于已求解的机柜列、干管路由与风液容量，按工程构造间距规范在 L1 SimReady / 渲染派生层确定性实例化全量细部构件：
  - 按管径与规范跨距自动排布 `shell-mep-hanger` C 型槽钢横担、45° 抗震斜撑与 `shell-suspension-rod` 全牙吊杆（自动吸附至上方钢梁下翼缘或楼板锚栓）；
  - 在每一处管段转角、变径与阀门处自动实例化配对法兰、螺栓环、软接与 UQD 快换歧管支管；
  - 所有展开实例强制继承父对象 `texsys:parentIdentity` 并标记 `texsys:representation = "promo_mesh"` 与 `texsys:engineeringValid = false`。
- **建议落点与接口**：
  - 代码：`src/texsys/detail_dresser.py`、`packages/datacenter-reference/src/texsys_datacenter_reference/simready_delivery.py`
  - CLI：`uv run --locked texsys simready dress -p <project> -o <dressed.usda>`
- **验收标准**：
  - **正例**：单层标准 AIDC 机房派生后有效视觉构件实例数达 `3,000+`，支吊架吊杆顶部 100% 落在真实梁/板底面而非悬空穿模；
  - **反例（隔离门禁）**：将展开后的 `dressed.usda` 喂入 L2 工程碰撞检查器时，必须触发 `BREP-PROVENANCE-MISMATCH` 拒斥，确保视觉装饰绝不污染工程判定。

---

### Epic 4：L4/L5 物理失效场显影与可能性空间对比检视

把 TexSys 独有的“动态失效模式与多物理场机理”转化为外行震撼、内行信服的视觉戏剧张力。

#### `PB-08` 多物理场危机显影与 `.vtu` / 水锤激波三维场映射管线

- **优先级 / 波次**：`P0` · Wave 2（关联 [GAP-11](gaps.md)、[GAP-15](gaps.md)）
- **工程问题与边界**：构建从 L4/L5 数值求解器输出到三维场景时域视觉层的无损场映射器（`FieldOverlayCompiler`）：
  1. **1D MOC 水锤激波显影**：将特征线法求得的管网沿程瞬态压力包络 $P(x, t)$ 映射为沿三维管道高速传播的赤红超压波前与法兰节点脉冲告警环；
  2. **冷板热失控与 FMI 断电骑乘显影**：将 10 s 市电闪断期间的冷却液流量塌陷与 `NGSolve` 冷板 `.vtu` 温度场/CHF 裕度映射为机柜内部与冷板表面从安全蓝绿飙升至干烧亮黄/刺红的热力纹理及等温包络面；
  3. **强电短路涡流与气流 CFD 显影**：将三相铜排 `NGSolve` 涡流温升/洛伦兹应力 `.vtu` 场与 `OpenFOAM` 机房冷热通道浮力流线（Streamlines）带物理量纲色标（Colorbar + 单位 + 极限红线刻度）导出为轻量化时域帧缓冲。
- **建议落点与接口**：
  - 代码：`src/texsys/field_overlay.py`、`showcase/src/texsys_showcase/trace_animation.py`
  - CLI：`uv run --locked texsys trace compile-fields --trace <in.pyrtrace.json> -o <fields.bin>`
- **验收标准**：
  - **正例 & 数值保真**：渲染帧色标极值与底层 `.vtu` / MOC / FMI 原始数值数组的最大相对量化误差 `< 0.5%`，色标强制标注物理单位与违例阈值；
  - **反例**：当某子域未运行 L3 求解（状态为 `indeterminate`）时，对应构件必须渲染为斜纹灰网（Hatching Unverified）而非伪造绿色安全色。

#### `PB-09` `2D→3D` 升维、纵向剥洋葱与反事实分屏无头渲染器

- **优先级 / 波次**：`P1` · Wave 3（关联 [GAP-11](gaps.md)、[GAP-22](gaps.md)）
- **工程问题与边界**：在不修改已冻结 `studio/` 的前提下，扩展 [render_trace_headless.mjs](../tools/render_trace_headless.mjs) 与 Cycles 宣传管线，实现消费 `PyramidSpaceTrace` 的四大镜头原语：
  1. **`lift_2d_to_3d`（图纸原地升维）**：从 `PB-06` 白底标准 CAD 平面图平滑倾斜视角，所有二维线型与构件符号沿真实安装标高拔起生长为带钢梁、支吊架与法兰弯头的三维实体；
  2. **`agent_cursors_and_drilldown`（并发游标与跨层下钻）**：回放多专业求解游标轨迹，违例爆发时镜头沿 `PB-01` 身份链从 L5 告警徽标平滑切开建筑外壳直抵 L2/L4 故障点；
  3. **`pyramid_layer_peel`（纵向剥洋葱剖切）**：支持滑动剖切面在同一机位连续过渡 `L1 写实 PBR → L2 梁柱公差线框 → L3 拓扑流向高亮 → L4 连续体热流/应力云图`；
  4. **`counterfactual_split`（横向可能性空间分屏对比）**：左右分屏同步播放同一 10 s 市电闪断 Scenario 下“仅几何零碰撞的 Candidate A（水锤超压 + 冷板 CHF 飙红阵亡）”与“帕累托幸存 Candidate B（蓄冷缓冲与管径/TCC 协同整定后平稳穿越）”。
- **建议落点与接口**：
  - 代码：`tools/render_trace_headless.mjs`、`showcase/src/texsys_showcase/pyramid_director.py`
  - CLI：`uv run --locked texsys-showcase render-pyramid --trace <in.pyrtrace.json> --preset flagship-35s -o <out.mp4>`
- **验收标准**：
  - **正例**：无头 Chromium / WebGL 离线确定性输出 1080p/2K MP4，无黑帧、无 HUD 文本截断、帧率稳定且完整覆盖四大镜头原语；
  - **反例**：传入快照校验失败的轨迹包时拒绝渲染并返回非零退出码。

---

### Epic 5：Agent / RL 可能性空间评测闭环与跨宿主协议预留

将金字塔与可能性空间底座反哺至智能体训练评测飞轮，并锁定未来工作台解冻时的只读接入协议。

#### `PB-10` Harbor L4 与 `TexSysGymEnv` 可能性空间轨迹诊断器

- **优先级 / 波次**：`P1` · Wave 3（关联 [GAP-08](gaps.md)—[GAP-11](gaps.md)）
- **工程问题与边界**：在 [rl_env.py](../src/texsys/rl_env.py) 与 Harbor `run_eval.py` 中原生挂载 `PB-02` 轨迹记录器，输出结构化 **智能体可能性空间探索诊断报告**：
  - 统计每一步修改消除的旧违例 vs 跨专业连带诱发的新违例（如“放大管径消除了水力压损，却撞上次梁触发 `GRC-BEAM-CLASH`”）；
  - 量化候选序列向帕累托前沿的收敛效率、无效打转率与隐藏二阶段 ECO 存活率，直接支撑本地小模型 Harness 策略提炼与 RL Reward Shaping 调参。
- **建议落点与接口**：
  - 代码：`src/texsys/rl_env.py`、`src/texsys/harbor_grader.py`
  - CLI：`uv run --locked texsys harbor analyze-trace <episode.pyrtrace.json> --report <summary.md>`
- **验收标准**：
  - **正例**：对多步 L4 Episode 自动生成跨步违例转移矩阵与帕累托轨迹摘要，准确识别跨专业耦合回归步；
  - **反例**：空轨迹或步序号断链时显式报错（退出码 `2`）。

#### `PB-11` AIDC 五层全贯通标杆算例与 35 秒“反杀级”真物理样片工程

- **优先级 / 波次**：`P1` · Wave 3（关联 [GAP-15](gaps.md)、[GAP-18](gaps.md)）
- **工程问题与边界**：整合 `aidc-shell-core`（真梁柱围护）、`aidc-thermal-cooling`（变物性水力 + MOC 水锤 + 冷板 CHF + 气流 CFD）与 `aidc-power-substation`（潮流短路 + TCC + 铜排涡流 FEM），固化一个一键可重跑的**五层金字塔 × 三候选 × 四工况标杆工程**及 35 秒三幕样片脚本：
  - **第 1 幕（`0–11s`）**：白底标准施工图框下多专业智能体并发完成带 9 m 跨主次钢梁与防火隔墙的液冷机房排布，`2D → 3D` 原地拔起展示穿梁/绕梁与抗震支吊架细部，OCCT 实体碰撞归零（`Geometric Clashes: 0`）；
  - **第 2 幕（`11–23s`）**：注入 `10 s 市电闪断 + 水泵掉电水锤 + 母线短路` 复合工况——管网亮起 MOC 红色超压激波、GB300 冷板浮现 `.vtu` 热场逼近 CHF 红区、铜排浮现涡流热应力峰值，直观揭示“仅几何零碰撞在真实物理下瞬间阵亡”；
  - **第 3 幕（`23–35s`）**：智能体沿 `unsat_core` 与灵敏度梯度跃迁至帕累托幸存候选（扩容缓冲罐、重调绕梁管径与 TCC 保护级差），分屏重放同一故障全绿穿越，落版生成绑定快照摘要的 `.txdeck` 签核卷宗卡片。
- **建议落点与接口**：
  - 代码：`examples/aidc-pyramid-space-showcase/`、`showcase/src/texsys_showcase/`
  - CLI：`uv run --locked texsys build -p examples/aidc-pyramid-space-showcase`
- **验收标准**：
  - **正例**：全链路从源 `.sdl` 求解、PEX 反注、导出 `.pyrtrace.json` / `.usda` / `.txdeck` 到渲染成片一键确定性跑通，零手工拼贴数据；
  - **失效重算**：修改源 `.sdl` 中缓冲罐容积或主梁高度，成片 HUD 数值、物理场色标与签核结论同步改变。

#### `PB-12` 跨宿主协议预留：五层检视与可能性空间 `ViewBridge` 只读规范

- **优先级 / 波次**：`P2` · Wave 3（关联 [GAP-22](gaps.md)、[ADR-0038](adr/0038-protocol-decoupling-and-headless-interoperability.md)）
- **工程问题与边界**：遵循 `Tex Studio` 冻结策略，**不改动任何 `studio/`、`desktop/` 或 `integrations/vscode/` 代码**；仅在 `spec/studio/03-host-adapters.md` 中定义无状态只读消息契约 `view.pyramidTrace`（`selectLayer: L1..L5`、`selectCandidate`、`scrubScenarioFrame`、`revealIdentityInSource`），确保未来工作台解冻或接入外部 Web/Omniverse 检视器时可直接消费 `PB-01`—`PB-08` 产物。
- **建议落点**：`spec/studio/03-host-adapters.md`

---

## 3. 波次推进顺序与依赖关系（Delivery DAG）

```mermaid
flowchart LR
  subgraph W1["Wave 1：跨层身份、轨迹契约与真梁空间 PEX 底座（P0）"]
    PB01["PB-01 五层统一身份图谱"]
    PB02["PB-02 PyramidSpaceTrace 契约"]
    PB04["PB-04 真梁柱/隔墙三维博弈 P&R"]
    PB05["PB-05 L2→L3/L4 全域 PEX 反注"]
    PB04 --> PB05
  end

  subgraph W2["Wave 2：物理场显影与高密度图纸/构造派生（P0 / P1）"]
    PB03["PB-03 OpenUSD VariantSet 多候选组装"]
    PB06["PB-06 白底标准工程图框编译器"]
    PB07["PB-07 高密度末端构造单向展开器"]
    PB08["PB-08 水锤/CHF/电磁/CFD 三维场映射"]
  end

  subgraph W3["Wave 3：平行宇宙叙事渲染、RL 复盘与标杆样片（P1 / P2）"]
    PB09["PB-09 2D→3D + 剥洋葱 + 分屏无头渲染器"]
    PB10["PB-10 Harbor / RL 可能性空间轨迹诊断器"]
    PB11["PB-11 AIDC 五层贯通标杆算例与 35s 样片"]
    PB12["PB-12 跨宿主 ViewBridge 只读协议规范"]
  end

  PB01 --> PB03
  PB01 --> PB06
  PB01 --> PB07
  PB01 --> PB08
  PB02 --> PB03
  PB02 --> PB08
  PB02 --> PB10
  PB05 --> PB02
  PB04 --> PB06
  PB04 --> PB07
  PB06 --> PB09
  PB07 --> PB09
  PB08 --> PB09
  PB09 --> PB11
  PB03 --> PB11
  PB01 --> PB12
  PB02 --> PB12
```

### 执行节奏建议

1. **Wave 1（立住真工程骨架，打通跨层因果）**：并行启动 `PB-01` 与 `PB-04`，紧接打通 `PB-05`（让绕梁/穿梁几何真实改变水力与电气物理结果）并收敛至 `PB-02`（`*.pyrtrace.json` 统一轨迹包）。此波次完成后，内核即具备完整的“五层同源 + 多候选跨工况淘汰”机读闭环。
2. **Wave 2（补齐高共识图纸母体、构造细节密度与物理危机显影）**：基于 Wave 1 的统一身份与轨迹包，四路并行推进 `PB-08`（物理场与水锤波显影，最高优先级）、`PB-06`（白底标准 CAD 图框）、`PB-07`（支吊架/法兰/支管数千级受控实例派生）与 `PB-03`（OpenUSD 多候选单包组装）。
3. **Wave 3（引爆视觉叙事与 RL 飞轮复盘）**：合成 `PB-09` 四大镜头原语并在 `PB-11` 一键产出 35 秒 AIDC 真物理标杆样片，同步落地 `PB-10` 反哺 Harbor L4 / `TexSysGymEnv` 轨迹诊断，最后以 `PB-12` 冻结跨宿主只读检视协议。
