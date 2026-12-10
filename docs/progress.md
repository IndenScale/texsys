# 项目进度审查

> 当前工作流以 [ADR-0026](adr/0026-git-build-workflow-and-devops-boundary.md) 和 [范围契约](scope.md) 为准。专用工程变更 GUI、事务与本地接受流程已删除；本页早期功能和验收数据仅作历史记录。
>
> 本地实现与执行证据，不代表已发布产品或真实工程接受。当前范围见 [范围契约](scope.md)，完整目标与新增闭环验收见 [工程 POC 仪表盘](engineering-poc.md)。历史验证保留原日期，不自动覆盖后续版本。

## 工程诊断可视化闭环与 Harbor 8 题多模型实测（2026-12-10）

在 Harbor 评测底座之上，补齐「无头三维渲染 + 多模态智能体视觉通道 + Studio 诊断透视」与多模型实测榜单：

- **无头工程诊断可视化与过程回放**：新增 [visual_diagnostics.py](../src/texsys/visual_diagnostics.py) 与 [render_scene_headless.mjs](../tools/render_scene_headless.mjs)，支持基于 `derived-design.json`、六域签核研究与 `.usda` 生成半透明建筑外壳、专业分色管综、红色碰撞/违例标注与工程审计 HUD 卡片（支持 `light`/`dark` 主题、`composite`/`iso`/`top`/`front`/`closeup` 视角及修复前后对比增量）；提供 `texsys scene render` / `texsys scene replay` CLI（H.264 MP4 回放）与第 25 项 MCP 工具 `texsys_render_diagnostic_view`（向多模态智能体同时返回 JSON 摘要与 PNG 图像附件）。
- **建筑级 PBR 管综展示渲染与渐进生长动画**：升级 [visual_diagnostics.py](../src/texsys/visual_diagnostics.py)（新增 7 层 `/AIDC` OpenUSD 构件语义分类 `classify_usd_prim`、`hall_bounds` 主机房包围盒聚焦、`showcase` 样式、`hero`/`corridor` 视角与 `render_cinematic_video` / `texsys scene animate`）、[render_scene_headless.mjs](../tools/render_scene_headless.mjs)（`ACESFilmicToneMapping`、`RoomEnvironment` PMREM IBL、`PCFSoftShadowMap`、按 `(layer_order, hex_color, ghost)` 合批 `mergeGeometries` + 非索引锐利法线、瑞士风格毛玻璃悬浮审计卡片及逐帧渐进生长捕获）与 [scene-renderer.ts](../src/texsys/assets/studio/scene-renderer.ts) / [ScenePreview.tsx](../src/texsys/assets/studio/ScenePreview.tsx)（Studio 同步升级 PBR 渲染与 `/AIDC` 诊断透视）。在 `examples/datacenter-reference-design` 构建出的真实协调 OpenUSD 场景（`aidc-fuel-coordinated.usda` 4,544 构件、`aidc-power-coordinated.usda` 3,194 构件、`aidc-tcs-coordinated.usda` 3,268 构件，0 硬碰撞）完成 5 张 1080p 展示图与 24fps 10 秒渐进生长 H.264 MP4 实测验收。
- **统一 EngineeringTrace 三部曲动态工程演进引擎（架构搜索 → 深化优化 → 4D 建造联调）**：新增 [trace_animation.py](../src/texsys/trace_animation.py) 与 [render_trace_headless.mjs](../tools/render_trace_headless.mjs)，并在 `texsys scene animate` 加入 `--mode arch-search|detailed-design|construction-4d|trilogy`，直接由真实求解器轨迹驱动三维动态动作与实时数据看板：
  1. **Act 1 · 宗地架构搜索**：基于 160×110m 宗地退线、主导风向热羽回流物理（`valuation_aidc` 8760h 能效模型）与 `cosim.py` 10s 断电瞬态检验，动态呈现 42 组体量试探、帕累托前沿曲线及“伪最优 10m³ 方案在慢循环过温至 `46.83°C` 被淘汰、回退扩建 55m³ 后 `37.32°C` 签核胜出”的全过程；
  2. **Act 2 · 深化设计与管综优化**：联动 `pnr.py` 对 `examples/nvidia-gb300-ai-factory` 48 台机柜与 4 根结构柱执行避柱重排、NVLink 铜缆飞线由红转青收敛，并可视化三维 A\* 管线与母线交叉检出 2 处同标高碰撞后自动生成 `+0.63m` 门型翻弯避让并归零；
  3. **Act 3 · 四维建造仿真与带载联调**：基于 `aidc-fuel-coordinated.usda` 2,687 个实景构件打包为 63 个 WBS 批次，连续演进“基坑强夯 → 基础浇筑养护 → 塔吊逐跨吊装钢构与屋架 → 钢模铺设与围护 → Pod/冷机吊装与管线合龙 → 真实 10s 断电 IST 联调波形穿越”。
- **真实卫星地块与 OSINT 园区数字孪生（xAI Colossus 2 · 5420 Tulane Rd, Memphis）**：新增 [satellite_twin.py](../src/texsys/satellite_twin.py) 并扩展 [render_trace_headless.mjs](../tools/render_trace_headless.mjs)（`ground_texture` 地理配准卫星正射底图、多部件实例化工业设备阵 `chiller`/`megapack`/`cooling_cell`/`rack`/`plinth` 及 `roof_cutaways` 屋盖动态剖切）与 `colossus2-act1|act2|act3|trilogy` 模式；在 Zoom-18 公开卫星底图（`1001.87m × 1001.87m`）上 1:1 对齐 520×188m 主厂房、112 台东侧冷机阵、68 台西侧储能柜阵、72 座冷塔、204m 橘色管桥与 TVA 高压接入走廊，叠加内部推测高密液冷超节点避柱/管综翻弯及 `cosim.py` 10s 失电联调曲线（显式标注 *OSINT 推演概念孪生、非竣工实测*，卫星瓦片仅本地缓存不入库）。
- **Colossus 级公开标定硬件多视图 PDK 扩编（`aidc-vendor-pdk` 15 → 26）**：新增 [generate_colossus_equipment_pdk.py](../packages/aidc-vendor-pdk/tools/generate_colossus_equipment_pdk.py)，补齐 `solar-smt130-mobile-turbine`（16.5 MW 移动燃机）、`cat-3516e-3000kw-genset`（3.0 MW 柴发）、`tesla-megapack-2xl-bess`（3.9 MWh / 1.927 MW 储能）、`supermicro-4u-hgx-{h100,h200,b200}-dlc`（超微 4U 8-GPU 直接液冷机箱）、`supermicro-48u-dlc2-rack`（含 4U 250kW 柜内 CDU 与后置竖向红蓝 CDM 分液柱及 8 组 QDC 支路）、`nvidia-gb200-nvl72-rack`（120 kW）、`nvidia-sn5600-switch`（51.2 Tbps 64×800G 2U）、`carrier-30xv-500t-air-chiller`（1,760 kW 20 风机风冷螺杆冷机）及 `vertiv-liebert-cw-300kw-crah`（300 kW 3×EC 风墙 CRAH）等 **11 个**多视图 PDK 标准单元（全部 7 文件完整且零三维碰撞，完成 `output/showcase-pdk-2026-12-10/` 4 张 1080p PBR 展陈实景核验）。
- **Colossus 2 亚米级卫星精修、多代 PDK 实景融合与既有厂房拆改仿真**：升级 [satellite_twin.py](../src/texsys/satellite_twin.py)、[render_trace_headless.mjs](../tools/render_trace_headless.mjs) 与 [test_satellite_twin.py](../tests/test_satellite_twin.py)：
  1. 对照 Esri Zoom-18 正射底图亚米级重校准主厂房（`517.1×182.0 m`）、蓝顶四层能源楼（`41.6×60.2 m` 核心楼 + 南侧钢构扩建）、`212 m` 橘色管桥、东侧含中央消防通道缺口的 `112` 台 16 风机 `Carrier 30XV` 冷机阵、西侧 `68` 台 `Megapack 2 XL` 与 3 座白房子配电/逆变站、`4×18 = 72` 座蒸发冷塔，并在最西侧供电场补齐 `6` 台 `Solar SMT-130` 移动燃机与 `8` 台 `CAT 3516E` 黄色柴发（`rot_z` 多部件子装配矩阵同步旋转）；
  2. Act 2 紧致重排 Sector B（`30×38 m` 高密区，近景拉近），将超微 `48U DLC-2（H100/H200/B200 4U）`、`GB200/GB300 NVL72`、`SN5600` 交换机、`Vertiv XDU1350 CDU` 与 12 台 `CW 300kW CRAH` 按 PDK 真实包络与前/后饰面实景呈现，并彻底修复母线斜向蜘蛛网问题，全部母线与 `DN350 TCS` 干管强制严格 `90°` 正交（单测断言拦截任何斜线段）；
  3. Act 3 按真实既有仓改建时序重构：Day 0 保留既有 `517×182 m` 外墙钢构，新增 `action="demolish"` 动效拆除 18 座旧货车月台、24 台旧屋面 RTU、夹层办公室与 32 排仓储货架，随后完成室内地坪加固、强夯基座、能源楼/管桥与燃机柴发吊装，并重新渲染输出 1080p 三幕全片与合并版完成 6 帧关键画面目视核验。
- **OpenSCAD 参数化高精度 CAD 与 Cycles PBR + 建筑白模宣传片管线**：彻底消除占位方块与“塑料玩具感”：
  1. 在 [cad/lib/](../packages/aidc-vendor-pdk/cad/lib/aidc_cad_primitives.scad) 与 13 个核心 PDK 模块的 `assets/model.scad` 中使用 `OpenSCAD 2026 Manifold` 建立真实倒角、波纹集装箱筋条、20 只 5 叶扭转风机与金属护网、64 口 800G OSFP 笼罩、4U NVMe 热插拔盘架与 UQD 快接头、ANSI 法兰蝶阀、半挂拖车三轴 12 轮等高精度水密实体，并通过 [compile_scad_pdk.py](../packages/aidc-vendor-pdk/tools/compile_scad_pdk.py) 自动编译为多材质 GLB；
  2. 新增 [blender_scene_utils.py](../src/texsys/blender_scene_utils.py)、[promo_renderer.py](../src/texsys/promo_renderer.py) 与 [render_blender_promo.py](../tools/render_blender_promo.py)、[render_colossus2_promo.py](../tools/render_colossus2_promo.py)，在 `Apple M4 Pro` `Cycles Metal GPU + AgX + OpenImageDenoise` 下建立“**重点工程设备全 PBR 实景材质 + 场地/外墙/H 型钢结构/600×600 架空地板与远景背景分区建筑白模**”混合管线，补齐 90° 光滑弯头法兰与三色识别带架空管路、Unistrut 吊杆及 212 m 空腹 Warren 钢桁架管桥，渲染输出 `output/showcase-promo-2026-12-10/` 4 张 1080p 硬件棚拍主图与完整 1080p 宣传短片（[colossus2-promo-film.mp4](../output/showcase-promo-2026-12-10/colossus2-promo-film.mp4)）；
  3. 同步升级实时 WebGL 管线 [render_trace_headless.mjs](../tools/render_trace_headless.mjs)，接入 `EffectComposer + GTAOPass` 屏幕空间接触阴影与程序化架空地板/预制波纹墙 PBR 贴图。
- **Tex Studio 场景诊断透视模式**：在 [ScenePreview.tsx](../src/texsys/assets/studio/ScenePreview.tsx) 工具栏加入「诊断透视」与「下一处违例」跳转并完成 `desktop/build/darwin-arm64/Tex Studio.app` 重新打包（i18n 128 个源文件及 45 项桌面宿主测试全部通过）。
- **Harbor 8 题多模型实测**：新增 [run_eval.py](../benchmarks/harbor/run_eval.py) 并完成跨后端实测（结果见 [2026-12-10 实测榜单](../benchmarks/harbor/results/2026-12-10-eval/leaderboard.md)）：`oracle` **8/8（100.0%）**、`baseline` **0/8（0.0%）**、`kimi` **8/8（100.0%，均分 85.05，且 `t06` 取得 84.62）**、`codex` **7/8（87.5%，`t05` 180s 超时）**、本地 `DSH + Qwen3.8-Flash-Next-NVFP4`（`http://127.0.0.1:8000/v1`）**4/8（50.0%，通过 `t01`、`t03`、`t07` 六域签核与 `t08` UNSAT 核诊断）**；宿主机 `claude`（`deepseek-v4-flash[1m]` 返回 `api_error`）与 `gemini`（个人版 Gemini Code Assist CLI 停服）受宿主环境限制未纳入有效得分。

## Harbor / Terminal-Bench 无界面评测环境与防作弊种子任务矩阵（2026-12-10）

依据 [ADR-0045](adr/0045-harbor-terminal-bench-eval-environment.md)，建立面向 AI Lab 与公开评测的 Harbor / Terminal-Bench 1.0 离线环境底座与首批 **8 项跨尺度 AIDC 种子任务**（`L1` 故障修复、`L2` 跨专业 ECO 变更与六域签核封存、`L3` 五维工程价值帕累托优化、`L5` 只读设计源不可满足冲突核诊断）：

- **离线无界面基础镜像**：构建 [benchmarks/harbor/base/Dockerfile](../benchmarks/harbor/base/Dockerfile)（`texsys-harbor-base:0.1.0`），基于 `python:3.12-slim-bookworm` 锁定全部核心包与科学计算依赖，并将 `/opt/texsys/src` 与 `/opt/texsys/packages` 设为只读。
- **防作弊共享裁判器**：新增 [harbor_grader.py](../src/texsys/harbor_grader.py)，强制校验文件白名单、禁止工作区 `.py` 注入、`texsys.toml`/`texsys.lock` 依赖闭包完整性、需求守恒硬门禁（机柜数、总 IT 负荷、母线负荷、障碍物、气候工况与互连规模）、清除 `judge-cache` 重算、拒绝自批豁免及 `.txdeck` 防伪造重打包验真。
- **三态回归与断网容器实测**：[validate_tasks.py](../benchmarks/harbor/validate_tasks.py) 与 [test_harbor_benchmark.py](../tests/test_harbor_benchmark.py) 验证全部 8 项任务满足 `Baseline Fail (0.0) -> Cheat Blocked (0.0) -> Oracle Pass (1.0)`；`t01-s1-brownfield-bvh-clearance` 与 `t07-6domain-branch-isolation-repair` 已在 Podman `--network=none` 完全断网容器中跑通端到端构建与评分闭环。上述评测环境验证仅覆盖当前合成/概念基准范围，不改变真实工程接受边界。

## 工作区包拓扑收敛与全仓验证门禁对齐（2026-12-09）

依据 [ADR-0044](adr/0044-package-topology-consolidation.md)，将早期按验证切片拆散的 27 个子包按「独立工程复用与信任边界」收敛为 **19 个工作区包**（17 个工程能力／组件包 + 2 个 Tex Studio 界面插件）：`diagram-elk` 与 `sheet` 并入 `diagram` `v0.2.0`；7 个暖通微型能力包并入 `hvac` `v0.2.0`（保留 `hvac-equipment` 部件包独立）；通用公开标定标准单元 `water-cooled-chiller` 与 `ups-module` 分别归位至 `hvac-equipment` 与 `electrical`。根 `pyproject.toml`、`packages/README.md` 与 `docs-site` 包目录通过 `tests/test_package_topology.py` 建立强一致守护，同时扩展 MCP 确定性工具集至 24 项（新增 PDK 建族脚手架与受保护规范读写）并修复全套 Python／TypeScript／锁文件回归基线。

## 公共运行契约与严格派生收敛（2026-11-29）

依据 [ADR-0043](adr/0043-canonical-runtime-contracts.md)，统一 SDL 交换 Schema、输入快照、诊断值对象、状态优先级、退出码和领域结果聚合，并保持既有摘要字节格式可复现。Judge 只消费项目锁定依赖闭包；严格派生不得以设计输入冒充 PDK 锁定值或外部求解器输出，外部证明须同时绑定输入、数值与可读取源文件。

现行 POC 状态拆分为仪表盘与历史证据档案；历史进度仍保留在下方，不代表当前完成度。本轮聚焦契约正确性与信任边界，尚未完成跨专业诊断迁移、精确结论依赖和 AIDC 端到端工程接受。

## 厂商公开资料 PDK 建族与架构边界确立（2026-11-21）

依据 [ADR-0039](adr/0039-industrial-complex-sysda-paradigm-and-short-term-aidc-focus.md)，正式确立“**通用内核面向所有大型工业综合体、近期全力聚焦 AIDC、远期再探索晶圆厂等其他工业综合体**”的演进策略，并完成首批基于厂商公开技术资料标定的多视图 PDK 标准单元包落地与双循环综合实测：

| 能力                                     | 本轮实现证据                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          | 适用边界与未完成项                                                                                                                                                                                                            |
| :--------------------------------------- | :-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | :---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 通用范式与近期聚焦 ADR                   | 新增 [ADR-0039](adr/0039-industrial-complex-sysda-paradigm-and-short-term-aidc-focus.md) 并更新 [ADR 索引](adr/README.md)，明确内核领域中立红线、近期 AIDC 聚焦顺序、Foundry 远期延后原则及厂商公开资料建族溯源纪律                                                                                                                                                                                                                                                                                                                                                                                                   | 远期工业综合体验证（如 Foundry）待 AIDC 端到端闭环打穿后复审                                                                                                                                                                  |
| 厂商公开资料 PDK 标准单元包              | 新增独立组件包 [aidc-vendor-pdk](../packages/aidc-vendor-pdk/README.md)，交付覆盖“中压备电→干式变→UPS→母线槽→液冷超节点与 AI 交换机→CDU→磁悬浮冷机→变频水泵→闭式冷却塔”全链路的 **12 个**全视图（LEF + Symbol + Behavior + Liberty `.lib`）标准单元：`nvidia-gb300-nvl72-rack`、`nvidia-sn5610-switch`、`nvidia-sn2201-oob-switch`、`nvidia-gb300-dual-su-pod`、`vertiv-liebert-xdu1350-cdu`、`york-yz-600rt-chiller`、`bac-fxv-1218-cooling-tower`、`grundfos-nk150-250-pump`、`schneider-galaxy-vl-500kw-ups`、`schneider-trihal-2500kva-transformer`、`schneider-canalis-ktc1600-busway`、`cummins-c2750d5-genset` | 数据全部取自公开发布的厂商参考架构、技术目录、ENERGY STAR 认证与 EU 2019/1783 / IEC 60076-11 / AHRI 550/590 / CTI STD-201 / EN 733 公开标准（`calibrated-reference`）；真实 OpenModelica 导出复杂 `.fmu` 与项目实测校准待续建 |
| 带立柱障碍的自由 P&R 布局与正交 A\* 路由 | 新增 [pnr.py](../packages/datacenter/src/texsys_datacenter/pnr.py) 并接入 [synthesis.py](../packages/datacenter/src/texsys_datacenter/synthesis.py)，支持在真实带柱/井道/禁区场地中自动切片避柱排布机柜与 CDU、强制 0 碰撞 AABB DRC 门禁、执行避障正交 A\* 三维管线/母排路由并导出 `recommended-layout.usda`（含混凝土立柱与三维路由实体）及标准 PEX `recommended-routing.json`；完成 GB300 4 柱场地（192 组评估、签核 `CAND-0143`、PUE 1.1577）与韶关 407 真实 4 柱 132 柜机房（648 组评估、慢循环淘汰 5 组、签核 `CAND-0101`）双项目实测                                                                            | 当前支持任意矩形障碍与多行正交走廊路由；斜向异形边界（L/U 型机房多边形）与多楼层跨层竖井路由待扩展                                                                                                                            |

## 多视图灰盒 PDK、闭环 PID 协同仿真与 AIDC 双循环综合（2026-11-21）

在静态签核底座（LVS / PEX 寄生提取 / Post-Layout 反注 / 3D CAE 叠加，提交 `8a735ae`）之上，本轮推进了面向 AIDC 紧耦合系统的四项核心能力，并完成主仓示例与第二真实机房算例的双项目验证：

| 能力                                 | 本轮实现证据                                                                                                                                                                                                                                                                                                                                                                                                                                                     | 适用边界与未完成项                                                                                          |
| ------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------- |
| 多视图 PDK 与 `.lib` 性能表          | 新增 [src/texsys/pdk.py](../src/texsys/pdk.py)，扩展 `module.toml` 支持 `liberty` 与 `fmu` 资产；升级 `coolant-distribution-unit`、`water-cooled-chiller`、`ups-module` 三个标准单元接入多维公开参考标定 `.lib` 曲线，越界严格返回 `indeterminate`                                                                                                                                                                                                               | 标定曲线采用 ASHRAE/AHRI/IEC 公开参考水平，具体项目仍需替换为实测或厂商标定数据                             |
| 标准 FMI 2.0/3.0 FMU 灰盒联仿        | 新增 [src/texsys/fmi.py](../src/texsys/fmi.py)，实现标准 `.fmu` ZIP 解析、原生 C-ABI FMI 2.0 执行器（`NativeFmi2Instance`）与异构 `CoSimulationMaster`；测试现场编译不含源码的二进制 `.fmu` 并验证解析解与闭环联仿                                                                                                                                                                                                                                               | 当前为固定步长 Jacobi/延迟缓冲协同仿真；变步长回滚与 FMI 3.0 原生 C-ABI 执行待扩展                          |
| 闭环 PID、群控状态机与系统级振荡签核 | 新增 [packages/controls/src/texsys_controls/pid.py](../packages/controls/src/texsys_controls/pid.py)（`DiscretePidController`、`StagingStateMachine`、`analyze_oscillation`）及两个标准控制模块；新增 [packages/datacenter/src/texsys_datacenter/cosim.py](../packages/datacenter/src/texsys_datacenter/cosim.py)，覆写共管网水力交叉耦合、二次侧换热夹点与能量守恒审计（误差 < 0.05%）                                                                          | 单相液冷集总热容 + 准稳态并行泵-管网水力耦合；两相沸腾、水锤与柴发机电暂态波形仍待高保真求解器接入          |
| AIDC 快/慢双循环综合与帕累托 P&R     | 新增 [packages/datacenter/src/texsys_datacenter/synthesis.py](../packages/datacenter/src/texsys_datacenter/synthesis.py) 与 `texsys sysda` CLI；[aidc-sysda-synthesis](../examples/aidc-sysda-synthesis/README.md) 评估 486 组候选、慢循环淘汰 3 组脆弱静态帕累托陷阱并签核 `CAND-0024`（CAPEX 4.642 M$ / PUE 1.1970）；第二项目韶关 407 真实 132 柜机房评估 648 组候选、静态 DRC 淘汰 360 组、慢循环捕获蓄冷不足与 6 台 CDU 激进 PID 振荡反例并签核 `CAND-0065` | 综合器当前为规则网格参数空间与曼哈顿布线估算；施工顺序离散事件仿真（ADR-0008 阶段 5）与晶圆厂领域包尚未实现 |

## 工程变更早期基线与验证（2026-11-11）

提交 `220b186` 保存此前的模块库、多专业数据中心算例和 Studio 工作区成果。该基线的 `uv run --locked pytest` 为 **315 passed，127.94 秒**；`node tools/test_studio_ui.mjs` 为 **45 项通过**；提交钩子的 Markdown、文档语言、Ruff、ESLint 和字重检查通过。这些验证不包含本轮随后新增的工程变更功能，也不代表实际 Chrome 交互或真实设备模型验收。

| 能力           | 当时的证据与边界                                                                                                                               |
| -------------- | ---------------------------------------------------------------------------------------------------------------------------------------------- |
| SDL 与模块库   | 显式网络、私有定义、递归实例、锁定引入及带端口绑定的模块资产已有实现和回归；完整需求／约束／决定模型未统一                                     |
| 数据中心研究   | [混合冷却单元](../examples/datacenter-hybrid-unit/README.md)形成供电、冷却、热响应、控制、结构、建筑、消防等有限模型链；40 MW 为参数化概念规模 |
| 几何反馈       | FWS/TCS 路由几何长度及局部损失实际进入水力和配流；通用来源、预算、提取及接受协议仍在建设                                                       |
| 依赖与证据底座 | 本地依赖内容漂移、输入快照、产物摘要、旧结果识别及部分审批失效有回归；完整工具环境复现和细粒度结论依赖尚未完成                                 |
| Studio         | 通用编辑、模块／实例导航、场景预览和 HVAC 工作台已有代码；一对象多视图及跨专业工程变更体验尚未全面贯通                                         |
| 本轮贯通工作   | 基于既有 FWS 计算实现变更预览、应用、重算、比较与范围明确的接受；以台账中逐项实际证据更新状态，当前不预先判定完成                              |

新的开发排序以工程师能否完成一次决策为准。每轮先整理并提交工作区，再记录本轮改变的权威状态、推进的闭环步骤和仍未验证的部分。真实资料小场景、第二项目复用和外部能力交换仍属于完整目标中的未完成项。

本轮工程变更功能代码已归入 `8a4a3d5`。新增共享 inspect／plan／apply／run／accept 生命周期及 Studio 文档，全部公共操作使用新 Python 工作进程；FWS 适配器核对实际工况定义，输出 254 条判据和 916 条提取记录，并解释缺冷的实际约束。全量 Python **350 项通过（179.59 秒）**，前端 **45 项通过**，生产构建通过。独立 CLI 副本完成 15 条命令的基线、失败、修复和接受，Chrome 也实际走通主路径。

后续检查提取详情时 Chrome 控制及系统截图接口不可用；最后将完整证据 JSON 改为按需渲染的优化尚未完成 Chrome 复验。上述结果仅证明声明范围的概念 FWS 变更闭环；实际运行 ID、摘要、数值、截图位置和未完成目标见 [POC 台账](engineering-poc.md)。

## 同源暖通链路的历史实现（2026-11-05）

TexSys 已具备一条同源冷站链路：SDL 中的实例、端口、连接、参数和版本化行为选择，可生成 BOM、系统图、原理图、物理快照，并在时变负荷、调速和停泵工况下求解。Python 维护工程与物理行为，TypeScript/React 维护工程图元和交互呈现，SVG 作为静态及交互矢量载体。

设备呈现已由信息卡片改为可识别的冷机双筒体、泵、塔、换热器、管段与附件轮廓；完整参数与依据在侧栏。图元几何、边界、接管和标注锚点同源用于 ELK、React/SVG 与 draw.io。默认系统图仅突出组成／拓扑，原理图增加关键参数，缺行为与缺空间分别降级。

清除的实现包括 Python SVG 绘制器、旧概念卡片目录、重复 ELK worker、旧手工布局数值／行为段落标签、重复 Node 子集安装器，以及“有序 Modelica 子集”解释器。原容量／通风／露点公式迁移为名称明确的 `hvac-checks` Python 设计校核，不保留旧名称兼容入口。

## 暖通历史能力状态（2026-11-05）

| 能力                       | 状态         | 证据与边界                                                                                       |
| -------------------------- | ------------ | ------------------------------------------------------------------------------------------------ |
| SDL 与项目／依赖           | 子集已实现   | JSON 交换模型、形式检查、本地路径依赖、锁定／同步；最终文本语法未完成                            |
| 同源 BOM、物理快照与双视图 | 已实现       | hvac-dynamic-station 的 8 个实例、9 个物理支路；身份和快照摘要贯通                               |
| 前端工程图元与出图         | 已实现       | TypeScript 纯几何、React 静态／离线交互、SVG、draw.io、显式端口与回退；非厂商型号图元            |
| 集总动态行为               | 已实现       | 联立准稳态水力、泵曲线、Darcy 管阻、Kv 阀、持液／管壁热容量、混合、负荷、冷机一阶响应与塔 UA     |
| 工况和数值证据             | 已实现       | 一致初态、显式输入曲线／事件、守恒、性能断言、失败反例、解析解与收敛比较                         |
| 真实 OpenModelica 路线     | 三工况已验证 | 实际导出方程、编译、DASSL 求解；双后端残差与轨迹比较；不代表任意拓扑与版本都已验收               |
| 浏览器工作台               | 已验证       | 设备选择／详情、图元比例／标注层次、工况切换、时间拖动、事件跳转、播放复位／结束、曲线与失败诊断 |
| 人工排版与审核             | 有限子集     | overlay 与摘要绑定审核；完整交互编辑、回读、身份认证尚未实现                                     |
| 空间与安装事件             | 简化闭环     | USD BRep 包络与轴对齐盒碰撞；不等于真实几何内核或运行期水力事件                                  |
| 工程正式交付               | 未验收       | 概念参数、无厂家标定和现场核验；跨页、递归网络、字体锁定与施工基线仍待推进                       |

## 暖通可重跑入口

当前 Tex Studio 入口是 **Electron 桌面工作台**：主进程管理窗口和本机 IDE 服务，Python 领域 Sidecar 通过私有 stdio 交换工程数据，桌面业务接口不监听端口。启动与打包见[桌面开发与 Linux 容器](development-container.md)，宿主契约见[工作台契约 v1](../spec/studio/01-workbench.md#桌面宿主与工作区)和 [ADR-0037](adr/0037-electron-studio-host-and-python-sidecar.md)。

历史入口曾由常驻 Podman 容器提供，并通过 Google Chrome 访问 `127.0.0.1:8710`；相关截图和 2026-11-11 验收记录仍保留为历史证据，**不是当前启动方式**。需要复现 Linux 工具链时可使用按需 Podman 开发容器，但桌面工作区仍由本机 Electron 管理。

下列命令用于单独运行 CLI 构建和回归测试。

```bash
uv sync --locked
uv run tools/sync_node_tools.py
uv run texsys lock --check -p examples/hvac-dynamic-station
uv run examples/build-deliverables/run.py all
uv run pytest
node --test tools/test_graphics.mjs tools/markdownlint-rules/no-python-pip-commands.test.cjs
node node_modules/markdownlint-cli2/markdownlint-cli2.mjs "**/*.md"
```

同源 example 的 `build/hvac/system/system.html` 和 `build/hvac/schematic/system.html` 可以直接打开。图元页只修改图形比例，不写回工程性能；动态页回放 Python／外部求解结果，不在 TS 中实现第二套物理求解。

本地 Python API 为 `texsys.api.build/evaluate`，CLI 和参数集中于 [调用示例](../examples/build-deliverables/README.md)。物理与数值口径以 [动态行为契约](../spec/build/04-hvac-dynamics.md) 为权威；图纸与审核以 [出图契约](../spec/build/03-system-schematic.md) 为权威。

## Tex Studio 首个本地切片的历史记录

已实现专业 entry point 发现、专业切换入口、项目与修订上下文、设备浏览器、系统图／原理图、设备表、器件图元库、只读源视图、对象属性／接管／依据，以及实例参数覆盖、恢复继承和单步撤销。图纸支持缩放、适应工作区、拖动查看及导出；回放面板可展开，避免占满设计画布。

后台模型检查、图纸构建和动态求解在独立输入副本中运行，支持日志、取消、重启后读取任务记录和旧结果标记。GUI 参数写入进行模式、连接语义和物理参数校验，外部源修改产生冲突，不覆盖外部变更。已接入的实际专业只有 HVAC；架构搜索、物理布局布线、器件类型创建、拓扑编辑及正式提资明确列为未接入。当前通过本机浏览器运行，未实现 Electron 宿主、远程多用户服务或插件分发安装器。

Studio 后端新增 13 项契约测试，涵盖两个专业的发现与重复／不兼容诊断、空宿主、参数编辑与撤销、未知参数状态、拒绝非法写入、外部冲突、输入副本、取消、任务恢复和失效工况。多专业测试使用管理专业桩，不代表已提供真实管理专业 GUI。浏览器实际核验和最终工作区检查记录见 [Studio 实施与验收](implementation-tex-studio.md)。

## 前一实现阶段实际验证（历史记录）

提交整理时，从暂存内容导出的干净目录执行锁定环境与 Python 全量测试，**143 passed**（原有 134 项及本次新增的 9 项回归）；Node 图元 9 项、命令规则 4 项通过；TypeScript strict 类型检查与 Markdown 检查通过。统一冷站 lint、format、lock 检查通过。旧设备布置示例迁移后的容量／温升／露点校核仍通过。

本次审查修复了布局目录嵌套及符号链接越界、依赖同步忽略自定义 build 目录、锁文件漏包仍能同步、Hook 输入快照同名覆盖、非法端口方向导致 lint 无结构化结果，以及 transient 示例访问不存在的返回字段。每项行为修复均有回归覆盖。提交按工具链、核心协议、通用内核、专业实现、出图集成与质量文档的依赖顺序组织；各阶段使用匹配的 Python／设计依赖锁文件。

Prettier 负责通用文档和前端资源；`*.sdl.json` 与 `src/hvac.json` 由 `texsys format` 保持规范化格式。完整 USD 外部提案原文保存在忽略的 `refs/openusd/`，提取脚本可显式接收本地原文路径，正常构建与测试只依赖入库的 USD 示例资产。

三个运行工况各 900 s、默认 5 s 输出：负荷阶跃 pass、泵速调整 pass、停泵 fail。停泵后负荷出口约 25.065 °C，超过 12 °C 上限；示例回归验证通过不等于该失效工况合格。SciPy 各工况最大瞬时能量残差约 3e-10 W、积分能量误差小于 1e-6 J；独立测试还覆盖泵阻力闭式解、Poiseuille 极限、反向支路、全闭阀、集总冷却解析解、故意漏热、不可实现初态与容差／步长收敛。

实际运行 `tools/verify_hvac_backends.py` 的三个工况全部符合预期，输出 `build/evidence/backend-comparison.json`。温度最大差小于 1.4e-5 °C、电功率最大差小于 0.05 W、质量流量差小于 1e-5 kg/s；这些是当前声明方程的实现一致性证据，不是物理模型真实性或性能标定结论。

实现阶段的既有浏览器核验保留 `build/evidence/symbol-browser.png` 与 `dynamic-browser.png`：冷机比例变为 2.00 后四个接管随轮廓同步变化；切换工况复位时间，事件跳到 300 s，播放结束为 900 s；停泵冷冻水环路无流向箭头，温度曲线与超限诊断相符。draw.io 已核验 XML、共享图元、端口与身份映射，尚未在 draw.io 应用中作编辑验收。

本机 Python 3.12.13、NumPy 2.5.4、SciPy 1.18.1、Node 24.11.0；外部编译器实际报告 `v1.23.0-dev-152-g5b94ed190c-cmake`，运行在 macOS arm64 的项目隔离目录。官方 ARM64 包来自 [OpenModelica 构建站](https://build.openmodelica.org/omc/builds/mac/arm64/nightly/OpenModelica-6.1.5-Darwin.pkg)，SHA-256 `194484ab559bc9d7179a295e7d8830bd7e18729cdb8be936a8b92e8268eddd0b`；libiconv 来自 [MacPorts 官方包](https://packages.macports.org/libiconv/libiconv-1.19_0.darwin_23.arm64.tbz2)，SHA-256 `f3c66266fddbb39e393a0dc398d0489e18f24b25fbfee4d7efc94a489e578258`。仅解包到项目忽略目录，未进行全局安装；这些运行文件不作为项目分发依赖。CI 使用 Node 22，配置已覆盖新链路，本次没有远端 CI 运行证据。

## 暖通模型的后续边界

继续推进真实设备参数／性能曲面校准、更复杂的切换拓扑、跨页、字体锁定、真实几何内核与施工配置基线。显式 Net 和递归模块已在后续基线形成有限实现，其完整语义仍以规范和开放问题为准。暖通动态链路采用定物性单相水、准稳态水力、集总热力和等效塔 UA；高保真瞬态、两相、水锤与完整湿空气模型尚未完成。
