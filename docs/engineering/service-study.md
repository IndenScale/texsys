# 三维管线、回路参数与局部场复算

本能力对应 DC05、DC06。设备和端口由工程定义，管线形状、等效参数、局部场和图纸分别是可再生的结果。构建成功只证明在给定假设下算完，输出保持 `engineering_acceptance = indeterminate`。空间和物性没有项目依据的算例不能作为签核依据。

## 一次复跑

`datacenter` 包注册了 `datacenter:service-study`。在已锁定该依赖的工程中，将以下目标加入工程描述，把端口和工况放在 `assets/service-input.json`。直接可跑的构建、输入数据和变更反例见[集成回归](../../tests/test_service_study.py)。

```toml
[build.targets.services]
using = "datacenter:service-study"
scope = { source = "assets/service-input.json" }
output = "build/network/services.json"
```

在仓库根目录执行下面两条命令。第二条需要正在运行的 Podman 和[已有本地镜像](../../packages/hvac/src/texsys_hvac/airflow_cfd_openfoam.py)。流场算例只挂载一个暂存目录，容器禁用网络和自动拉取。

```bash
uv run --locked pytest tests/test_service_routes.py tests/test_service_study.py tests/test_branch_fields.py tests/test_elbow_cfd.py -m 'not e2e'
uv run --locked pytest tests/test_elbow_cfd.py -m e2e
```

## 输入与输出

输入顶层含 `schema_version = 1`、`geometry`、`branches`。坐标为米，Z 轴向上。

- `geometry.world` 为有界长方体。`units` 和 `obstacles` 分别列设备与障碍物，各项由唯一名称 `name`、下界 `lo`、上界 `hi` 定义。楼板必须显式分块留洞。设备顶部端口通过 `unit`、`name`、`point` 绑定。
- `geometry.links` 是布设顺序。每项给出 `net`、`start`、`end`、`levels`、`radius`、`turn_cost`，可选 `bend_radius_m`。先占用所有接口的竖向引线，再沿 `x`、`y` 和标高寻路。设备间未找到路线时直接失败。顺序会影响结果，调用方可比较多种顺序。
- `radius` 含保温或预留空间。`clearance_m` 为包络外的最小净距。弯曲半径 R 非零时，每个直角截去两段 R，补入四分之一圆。转角偏离原折线的最大距离为 (1 − 1/√2)R，碰撞检查预留这一距离。零半径只适用于折线研究。代价以折线长度和转弯惩罚计算，最终参数用切点与圆弧的实际长度计算。
- `branches` 是计算顺序。每项有 `id`、`kind`、`legs` 和 `parameters`。每段只能归入一个串联支路，相邻端点须属于同一设备。调用方还须对照 SDL 区分介质、阀门、设备内部通路和并联关系。不同流量、内径或电流的支路分别求解。
- `water` 需要 `inside_m`、`k_equipment`、`k_elbow`。默认闭式回路，校核各段高差代数和。弯头 K 只含超出沿弧摩擦的局部损失，设备损失、原估算余量、阀门 Kv 和几何项分别记账。热脉冲只沿指定段向下游输运，采用守恒迎风格式。实测温度、管壁蓄热与环境散热需另建边界。
- `phase` 用每相单程长度，输入 `area_mm2`、`metal_c`、`rho20_ohm_m`、`alpha_per_k`、`ac_multiplier` 和 `x_ohm_m`。固定 `terminal_r_ohm` 与端子场模型互斥，连续电缆转弯不增加接触电阻。
- `operating` 可选。水路支持 `tube`、`pulse`，电路支持 `terminal`。场模型需可用的 NGSolve。输出 `services.json`，含输入摘要、端口路径、参数分解和 `network` 回填值。场数据写入按支路命名的 VTU。连续量取节点值，应力、电流密度和发热率取单元中心值，二阶几何在交换时线性化。定量校核仍用原有限元积分。

同机重放端子和管壁时，构建目标在求解及取样区间显式设置 NGSolve 单线程并在退出时恢复。重复计算比较结果和 VTU 的全部字节，保留原始求解精度。不同硬件、网格器或库版本之间仍应按物理量和残差核对。

## 接回网络

1. 从同一个设计输入求水力工作点，再将泵功率交给交流网络。对候选路径提取参数，每次都替换原估算项。用分段网络复核泵口压力，避免把等效节点压力直接加载到管壁。
2. 在相同服务流量和边界约束下调用[调速与热输运](../../packages/datacenter/src/texsys_datacenter/series_branch.py)。二分搜索要求被测区间内泵速与流量单调，达不到目标或发生跳变时中止。调用方比较可行候选的实际目标，保留失败行。
3. 将每相电流传给[端子电热有限元](../../packages/electrical/src/texsys_electrical/terminal_fem.py)，按温度更新电阻率，独立检查两端电流与对流散热。由调用方把热态串联电阻替回网络，迭代到电流变化满足约定。模型没有计入接触压力、谐波、辐射或互感。
4. [直管三维弹性](../../packages/hvac/src/texsys_hvac/pipe_wall_fem.py)采用四分之一对称、自由开口端、均匀内外压差，校核外力功、应变能和拉梅解。缺少管夹、端盖、弯头、热应力和冲击载荷时不能判断管系强度。
5. [弯头局部流场](../../packages/hvac/src/texsys_hvac/elbow_cfd.py)独立运行同口径、等长、同流量的光滑直管与单弯管。对入口和出口的总压按流量加权。两次总压损失之差除以参考动压得到附加 K。先核查网格质量、流量守恒、残差、壁面分辨率、末段压差漂移和网格加密变化。短距连续弯、粗糙度、支管、阀门和过渡流不能直接套用此值。
6. 只有源模型投影能更新原理图和设备表。交换几何、网格场及图上手工排版都不提供设备参数。

[NGSolve 三维弹性弱式](https://docu.ngsolve.org/latest/i-tutorials/wta/elasticity3D.html)与[VTK 非结构网格定义](https://docs.vtk.org/en/latest/vtk_file_formats/vtkxml_file_format.html)用于核对离散和交换约定。流场用[稳态不可压缩求解器](https://doc.openfoam.com/2212/tools/processing/solvers/rtm/incompressible/simpleFoam/)、[体积流量入口](https://doc.openfoam.com/2312/tools/processing/boundary-conditions/rtm/derived/inlet/flowRateInletVelocity/)和[壁面函数](https://doc.openfoam.com/2306/tools/processing/models/turbulence/ras/wall-functions/)。文档只说明计算方法，算例中的尺寸和系数另有各自的证据状态。

## 覆盖边界

新增的是串联支路的建模与回归能力。未引入新产品、未验证新架构，未形成独立留出集。新产品的自动化率、验证器复用率、专用代码占比和边际成本均无样本可算。测试次数、泵速和位置组合不计入产品覆盖。

## 闭式水网温度与压功

`datacenter:water-balance` 读取某个稳态水力工况的有符号流量、压力、标高、热边界及泵输入功率。它可以独立运行，也可以接在三维回填后的水力复算之后。[回归算例](../../tests/test_water_balance.py)含完整输入、反向流、无流、超载、基准压力变更和图纸追溯试验。

```toml
[build.targets.thermal]
using = "datacenter:water-balance"
scope = { source = "assets/water-input.json" }
output = "build/network/water-balance.json"
```

- 输入版本为 1，单一不可压缩介质，`density_kg_m3` 与 `cp_kj_kg_k` 恒定。节点给出 `pressure_kpa_g`、`elevation_m`。支路列名义起终点、`kind`、带符号的 `flow_lpm` 与非负的 `dp_kpa`。重力项计入节点势差。取等效全压截面，忽略两端速度头差。各段照实际方向组装。倒流时互换被动段的入口、出口。停流段不报告出口温度。
- 对上游求解器以 0.0001 L/min 输出的泵流量，先检查各节点原始质量残差，再对活动段做最小二乘守恒修正。每项修正与原始节点不平衡均限 0.000005 kg/s。出口方向改变、无定温锚点、无流量而强加热负荷、能量不闭合等均拒绝构建。
- 水力功率为压升与体积流量之积。被动段压损转化的热按实际段加入。泵输入 `input_kw` 扣除水力功率后的余项，按给定 `loss_fraction_to_water` 分入水侧与环境。此系数合并泵和电机损失，需要实测或合理边界。如此可避免将水力功率在泵和管道各加一次。可对照 [EnergyPlus 的泵热量核算](https://bigladdersoftware.com/epx/docs/26-2/engineering-reference/pumps.html)，本实现将摩擦热分配到具体管段，损耗分摊定义也不同。
- 对每个节点联立质量加权混合方程。负荷段 `heat_kw` 为外界入热，冷源段给定 `cooler_out_c` 并反算需移出的热量，不能同时指定两者。可给定 `capacity_kw`，超过则拒绝构建。未给容量时未知余量保持空值。冷源热负荷不能直接当作压缩机电功率。
- 出图时把同一输入、结果、模型摘要与物理属性来源绑定到 `water_balance`，核对 SDL 端口和流量，按实际流向输出 `water-balance.csv`。温度计应按测点读取支路混合前的出口或节点混合后温度。变更定压位置、串联泵顺序或解耦支路方向后重新求解，不沿用原测点。

本目标没有求解相变、制冷剂设备、实时控制或汽蚀。即使串联次序互换后闭式流量相同，泵吸入口绝压仍会变化。按 [KSB 对吸入条件的说明](https://www.ksb.com/en-global/centrifugal-pump-lexicon/article/npsh-1116954)，判定汽蚀余量还需实际吸入几何、温度与汽化压力，以及相应工况下泵的必需汽蚀余量。未知的项目条件须保留待核。
