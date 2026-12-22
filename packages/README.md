# texsys 领域包与工作台扩展

本目录是 uv 工作区，包含 **19 个工程设计／能力包**与 **2 个 Tex Studio 界面插件**，包拓扑收敛边界见 [ADR-0025](../docs/adr/0025-package-component-ide-boundaries.md)。所有工程设计包均提供 `texsys.toml`，供消费项目通过 `texsys lock` 与 `texsys sync` 锁定精确源码摘要与依赖闭包；项目执行只消费声明的锁定依赖，不回退到宿主已安装环境（[ADR-0025](../docs/adr/0025-package-component-ide-boundaries.md)）。

## 工程设计与能力包（19 个）

| 目录                                                    | Python 分发包                 | 设计包                 | 类型         | 主要职责                                                                                                            |
| ------------------------------------------------------- | ----------------------------- | ---------------------- | ------------ | ------------------------------------------------------------------------------------------------------------------- |
| `bom/`                                                  | `texsys-bom`                  | `bom`                  | `capability` | 通用 BOM 投影、外部快照、映射、比较与检查                                                                           |
| [diagram/](diagram/README.md)                           | `texsys-diagram`              | `diagram`              | `capability` | 通用系统图投影契约、锁定 ELK 布局后端校验与 `sheet:compose` 工程图页编译                                            |
| `spatial/`                                              | `texsys-spatial`              | `spatial`              | `capability` | 通用正交轴网、命名水平基准面与轴交点定位                                                                            |
| `architecture/`                                         | `texsys-architecture`         | `architecture`         | `component`  | 房间空间、墙、门洞、竖井和折返楼梯模块                                                                              |
| `structure/`                                            | `texsys-structure`            | `structure`            | `component`  | 钢框架、组合楼盖、独立基础、钢筋混凝土与 10 类三层化 Shell 构件、OCCT 真 B-rep/STEP 与抗震 NVH L3 FEM               |
| `electrical/`                                           | `texsys-electrical`           | `electrical`           | `component`  | 供电路径、备用切换、短路/弧闪保护、接地、通用 `ups-module`、14 类三层强电单元与电磁热 L3 FEM                        |
| `plumbing/`                                             | `texsys-plumbing`             | `plumbing`             | `capability` | 排液、集液、补水处理、储水与共享排放校核                                                                            |
| `fire-protection/`                                      | `texsys-fire-protection`      | `fire-protection`      | `capability` | 防火边界、贯穿封堵、疏散路径与共享通行容量                                                                          |
| `controls/`                                             | `texsys-controls`             | `controls`             | `component`  | 二值传感／执行、确认切换、闭环 PID、群控状态机、分层 FSM 与 MPC 控制单元                                            |
| `hvac-equipment/`                                       | `texsys-hvac-equipment`       | `hvac-equipment`       | `component`  | 暖通与液冷标准设备族（12 类三层化 `therm-*` 风液冷单元、精密空调、CDU、液冷机柜、水冷冷机）与 SimReady OpenUSD 投影 |
| [hvac/](hvac/README.md)                                 | `texsys-hvac`                 | `hvac`                 | `capability` | 暖通与液冷静态规则、目标 BOM、工程图元／原理图、CoolProp/pandapipes/MOC 水力热动态与 L3 FEM/CFD 求解                |
| [ocp-pdk/](ocp-pdk/README.md)                           | `texsys-ocp-pdk`              | `ocp-pdk`              | `component`  | OCP（ORv3 / HPR V2 / Mt. Diablo 800VDC / ACS 液冷 / DCF）16 族多视图 PDK 标准单元库                                 |
| [ocp-standards/](ocp-standards/README.md)               | `texsys-ocp-standards`        | `ocp-standards`        | `capability` | OCP 可执行规范库（26 条规则与 `ocp:compliance-report` 合规报告）                                                    |
| [aidc-vendor-pdk/](aidc-vendor-pdk/README.md)           | `texsys-aidc-vendor-pdk`      | `aidc-vendor-pdk`      | `component`  | 基于厂商公开资料标定的 AIDC 全链路 26 个多视图 PDK 标准单元库（含 11 个 Colossus 级硬件单元）                       |
| [domain-rc/](domain-rc/README.md)                       | `texsys-domain-rc`            | `domain-rc`            | `capability` | 六大物理验证域（GRC / EEO-RC / SRC / FRC / TRC / TSRC）规则检查与派生流水线                                         |
| `aidc-service/`                                         | `texsys-aidc-service`         | `aidc-service`         | `capability` | 核对指定冗余供电和二次侧供液回路的故障工况，生成对象、图表和试验清单                                                |
| `keyboard/`                                             | `texsys-keyboard`             | `keyboard`             | `capability` | 核对键盘装配尺寸、按压裕量和扫描矩阵，生成装配与触点图表                                                            |
| `datacenter/`                                           | `texsys-datacenter`           | `datacenter`           | `capability` | 数据中心跨专业方案计算、带柱 P&R 综合、闭环协同仿真与五维价值评估 Judge 适配                                        |
| [datacenter-reference/](datacenter-reference/README.md) | `texsys-datacenter-reference` | `datacenter-reference` | `component`  | 数据中心参考设计方舱／设备装配库、GB 50174 校核、IFC4 协调、109 张 A3 成套图页与 6 份原生可编辑 `.dxf` 交付         |

## Tex Studio 界面插件（2 个）

Tex Studio 界面插件通过 `texsys.studio` 入口发现，属于 IDE 宿主扩展，**不提供 `texsys.toml`，也不作为项目设计依赖包**（宿主与专业契约见 [工作台契约](../spec/studio/01-workbench.md)）：

| 目录                                                  | Python 分发包                | 插件入口              | 主要职责                                                                                  |
| ----------------------------------------------------- | ---------------------------- | --------------------- | ----------------------------------------------------------------------------------------- |
| `studio-hvac/`                                        | `texsys-studio-hvac`         | `texsys:hvac`         | 暖通专业工作台（复用 `texsys-hvac` 参数化工程图元，项目检查与求解在隔离进程按项目锁运行） |
| [studio-rack-planner/](studio-rack-planner/README.md) | `texsys-studio-rack-planner` | `texsys:rack-planner` | 机柜立面规划、供配电与交换端口容量检查 Activity                                           |

依赖方向保持单向：通用 `bom` 与 `diagram` 只依赖核心协议，专业能力包依赖通用底座和相应专业部件包；核心与通用底座均不反向导入专业规则。新增领域包时，应同时提供独立版本、适用边界、测试和设计包清单，而不是将领域概念加入 SDL 核心。

## OCP 标准底座与自定义模块边界

`ocp-pdk` 与 `ocp-standards` 分别提供 OCP 标准单元族（ORv3 机框/母排/电源框/HPR V2 72 kW/Mt. Diablo 800 VDC/BBU、ACS 液冷歧管/BMQC/UQD04 v2/1OU 托盘/1 MW CDU、DCF 母线槽与 Pod）和 26 条可执行规范校核。存量库按以下边界区分重建与自定义：

| 类别                       | 基于 `@ocp-pdk` 重建                                                                                                    | 保持自定义（未定义/非 OCP 机械土建）                                                                                                                                                                                                    |
| :------------------------- | :---------------------------------------------------------------------------------------------------------------------- | :-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **`hvac-equipment`**       | `liquid-cooled-rack`、`coolant-distribution-unit`                                                                       | `precision-air-unit`（风冷精密空调）、`water-cooled-chiller`（水冷冷水机组）                                                                                                                                                            |
| **`aidc-vendor-pdk`**      | `nvidia-gb300-nvl72-rack`、`nvidia-gb300-dual-su-pod`、`vertiv-liebert-xdu1350-cdu`、`schneider-canalis-ktc1600-busway` | `york-yz-600rt-chiller`、`bac-fxv-1218-cooling-tower`、`grundfos-nk150-250-pump`、`schneider-galaxy-vl-500kw-ups`、`schneider-trihal-2500kva-transformer`、`cummins-c2750d5-genset`、`nvidia-sn5610-switch`、`nvidia-sn2201-oob-switch` |
| **`datacenter-reference`** | `busway`、`rack-pdu`、`it-container`（经由 `hvac-equipment` 继承）                                                      | 变压器/开关柜/ATS/柴发/冷却塔/水泵、配电/冷却/柴发方舱（引用 `@electrical/ups-module` 与 `@hvac-equipment/water-cooled-chiller`）、钢框架/防火墙/活动地板                                                                               |
| **土建/材料/基础控制**     | —                                                                                                                       | `architecture`、`structure`、`electrical`（`ups-module`、接地扁钢与压接件）、`controls`                                                                                                                                                 |

## 空间基础库与结构专业库

`texsys-architecture` 提供五个可从锁定依赖导入的方案级模块包。房间和竖井使用楼层基准与空间范围，墙构造生成带洞口的实体，门洞记录宿主与净尺寸，折返楼梯从梯段参数生成踏步、平台和行走线。数据中心算例将同一批建筑对象用于三维开洞、消防贯穿和疏散。 [墙体模块](architecture/src/library/modules/wall-panel/module.toml) · [楼梯模块](architecture/src/library/modules/switchback-stair/module.toml) · [建筑协调算例](../examples/datacenter-hybrid-unit/README.md)

- `texsys-spatial` 用 `AxisGrid` 表达局部坐标系内的正交命名轴线，通过 `point(x_axis, y_axis, offset_m)` 求交点和偏移。用 `DatumPlane` 表达同一坐标系内的命名水平基准面。轴名、轴距、标高和放置绑定由项目的 `Layout` 提供。 [SDL 空间布置](../spec/sdl/01-core-model.md#layout)
- `texsys-structure` 用 `ISection` 生成参数化梁柱几何，`grid_frame` 根据通用轴网、柱脚基准和梁顶基准生成方案级钢框架。结构包也是 Studio 可添加的库来源，构造目录通过 SDL、符号、适用接口和 USD 几何交付样件。 [钢结构支架清单](structure/src/library/modules/steel-support/module.toml)
- `texsys_structure.beam` 和 `texsys_structure.strips` 计算简支梁与单向条带的弯矩、剪力、挠度和支承反力。材料有效刚度、承载限值和荷载组合由项目明确提供。 [数据中心结构跨示例](../examples/datacenter-hybrid-unit/README.md)
- `texsys_structure.deck.DeckSlab` 生成 W 型永久钢模板和现浇板的分体几何及用量，结构库的模块包提供可替换的截面默认值与样件。`texsys_structure.contacts` 筛查设备支脚承压和完整冲切周边。项目通过设备模块的安装质量及支脚规格建立集中荷载，并声明有效深度与判据。 [W 型永久模板模块](structure/src/library/modules/w-form-concrete-slab/module.toml) · [设备传力算例](../examples/datacenter-hybrid-unit/README.md)
- `texsys_structure.lateral` 根据刚性楼盖、连续交叉支撑及各层水平力和扭矩计算层间位移、支撑拉力及支撑跨的柱轴力增量。风震输入、基础筛查和门洞协调由数据中心算例组合。 [数据中心钢框架示例](../examples/datacenter-hybrid-unit/README.md)
- `texsys_structure.diaphragm` 将混凝土面内板、钢梁轴向构件和连接组滑移组合求解，按矩形洞口扣除刚度积分区域，输出板内力、钢梁轴力和节点传力。数据中心算例负责提取实际梁网、机房洞口和支撑节点荷载。 [数据中心楼盖传力示例](../examples/datacenter-hybrid-unit/README.md)
- `texsys_structure.openings` 提供矩形区域分割与套管净距。楼盖积分和 W 型钢模板开洞几何共用该分割。数据中心算例将实际管线贯穿、主楼板洞口和竖井封闭板登记到统一坐标系。 [数据中心洞口协调示例](../examples/datacenter-hybrid-unit/README.md)
- `texsys_structure.foundation` 计算矩形独立基础的双向偏心、受压接触区和基础截面需求。土体参数、柱脚构造、反力和筛查限值由项目提供。 [数据中心基础示例](../examples/datacenter-hybrid-unit/README.md)
- `texsys_structure.foundation_ties` 计算直线拉梁、刚性基础、单边受压和有摩擦上限的底面传力，输出基础接触与拉梁端部内力。数据中心算例用同一组荷载比较独立基础和拉梁方案。 [数据中心基础方案比较](../examples/datacenter-hybrid-unit/README.md)

结构库的钢筋混凝土梁模块发布纵筋轴线参考。电气库提供热浸镀锌扁钢和扁钢与钢筋的不可逆压接节点，分别交付 SDL、符号、几何及规格。数据中心项目将这些模块在基础处配接，并独立校核导通路径。 [压接节点清单](electrical/src/library/modules/flat-strip-rebar-compression/module.toml) · [钢筋混凝土梁清单](structure/src/library/modules/reinforced-concrete-beam/module.toml)

结构库依赖空间库。暖通项目读取两者，设置本项目的定位、截面尺寸和空间校核条件。结构库的首版输出用于占位和协调，结构承载和连接验算需有独立的专业模型和设计依据。 [风冷机房示例](../examples/hvac-air-cooled-room/README.md)

### 钢筋混凝土典型构造

| 构造               | 共用的配筋几何       | 协调接口               |
| ------------------ | -------------------- | ---------------------- |
| 直条钢筋           | 公称直径和长度       | 供构造复核             |
| 钢筋混凝土墙、楼板 | 单层或双层正交钢筋网 | 墙脚、楼板支承面       |
| 钢筋混凝土梁、柱   | 四角纵筋与矩形箍筋   | 梁端支承点、柱脚及柱顶 |
| 独立基础、设备基座 | 正交钢筋网           | 基底、柱座或设备支承面 |

每份构造的 `specification.json` 记录尺寸、保护层、配筋和局部接口位置。`texsys_structure.concrete` 从规格生成分离的混凝土和钢筋 USD 几何，并检查配筋能否放进给定的保护层。钢筋以直线段和矩形箍筋示意，尺寸与配筋均为方案假设。锚固、弯钩、搭接、承载与抗震应由项目详图和专业验算确定。

```bash
uv run --locked -m texsys_structure.concrete \
  packages/structure/src/library/modules/reinforced-concrete-beam/assets/specification.json --check
```

后续优先补墙板洞口与预留套管、预埋件和设备锚固接口。这些构造能让机电路由和设备安装直接引用结构边界。梁柱节点、基础连接和配筋详图则需要先确定连接和锚固的表达方式。

绘图亦遵守相同方向：`hvac` 包定义暖通投影、TypeScript 参数化图元与介质样式，通用 `diagram` 包承载系统图投影契约、ELK 布局校验与 `sheet:compose` 工程图页编译，不反向依赖暖通专业。协议见 [系统原理图构建契约](../spec/build/03-system-schematic.md)。

`hvac`（`texsys-hvac`）统一维护静态规则、格式化、容量／露点校核、目标 BOM、TypeScript 暖通图元与离线网页渲染、不可变物理快照、工况、SciPy 动态求解，以及 OpenModelica 模型的导出与执行。

`hvac` 的 `dynamics` 设施水模型复用管道压降计算，在成对径向供回水网中按共用设备阻力、并联泵曲线和终端需求校核可交付冷量。 [数据中心设施水示例](../examples/datacenter-hybrid-unit/README.md)

同一模块的 `RoomRideThrough` 根据 IT 热输入、风液冷恢复时序和等效热容，计算机柜固体、冷区空气及 TCS 水体的温度轨迹，并校验能量平衡。 [数据中心热响应示例](../examples/datacenter-hybrid-unit/README.md)

`hvac-equipment` 库发布精密空调、冷却液分配单元（CDU）、双回路液冷机柜与水冷冷水机组的方案级模块包。模块 SDL 提供额定点及端口语义，模块清单绑定符号锚点、USD 接口坐标、工程规格和额定点求解约定。数据中心算例从锁定的库引用模块，并以同一端口定位设备和支管。 [精密空调模块](hvac-equipment/src/library/modules/precision-air-unit/module.toml) · [CDU 模块](hvac-equipment/src/library/modules/coolant-distribution-unit/module.toml) · [双回路液冷机柜模块](hvac-equipment/src/library/modules/liquid-cooled-rack/module.toml) · [水冷冷机模块](hvac-equipment/src/library/modules/water-cooled-chiller/module.toml)

`hvac` 的 `TechnologyCooling` 复用成对径向网络和泵曲线，按 CDU 可移除的热量、机柜流量和温度范围、部件额定阻力及实际管长校核各机柜供液。两侧水网的压力与流量约束可以组合到同一组机柜冷量变量，供数据中心算例在局部故障后重算共用冷源到机柜的分配。 [技术冷却回路示例](../examples/datacenter-hybrid-unit/README.md)

`texsys-controls` 提供专业通用的二值传感器、二位执行器、反馈确认切换控制器，以及离散抗饱和闭环 PID（`pid-controller`）和群控加减载状态机（`staging-controller`）模块。控制器支持信号质量（`good`/`bad`/`stale`）、传感滞后、防短周期滞回死区与振荡定量检测，并可通过 `GreyBoxComponent` 接口接入异构联合仿真主控。[确认切换模块](controls/src/library/modules/confirmed-changeover/module.toml) · [闭环 PID 模块](controls/src/library/modules/pid-controller/module.toml) · [群控加减载模块](controls/src/library/modules/staging-controller/module.toml) · [动环算例](../examples/datacenter-hybrid-unit/README.md)

`hvac-equipment` 的 `coolant-distribution-unit`、`water-cooled-chiller` 与 `electrical` 的 `ups-module` 已升级为多视图 PDK 标准单元，通过 `module.toml` 的 `[assets.liberty]` 绑定多维非线性稳态性能表（`.lib` 等价物，越界严格返回 `indeterminate` 且不静默外推）。`texsys-datacenter` 的 `cosim` 与 `synthesis` 模块在此基础上串联起“快循环帕累托 P&R 综合（铜/光互连超距 + 液冷/母排 PEX + `.lib` PPA）→ 慢循环多灰盒动态协同仿真（GPU 阶跃负载 + 10 s 市电闪断穿越 + 并联 CDU 共管网 PID 振荡检测 + 原生 FMI 2.0 `.fmu` 挂载）”双循环签核链路。[双循环综合示例](../examples/aidc-sysda-synthesis/README.md)

旧有序 Modelica 解释器与 `hvac-modelica` 包已删除；早期拆分的 `diagram-elk`、`sheet` 与七个 `hvac-*` 子能力包已按 [ADR-0044](../docs/adr/0025-package-component-ide-boundaries.md) 分别收敛入 `diagram` 和 `hvac`，不提供旧包名兼容入口。
