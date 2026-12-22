# 三层资产体系与 Shell 结构围护规范

> 状态：有效。本文定义 TexSys 标准模块（PDK）与工程项目在**美术、几何与公差链、分层性能仿真**三个正交维度上的资产契约，以及数据中心 **Shell（建筑结构、围护、辅材填料、耐火与机电前置支撑壳体）** 10 类标准构件的范围与诚实边界。

## 一、三层资产分离原则

工程对象通过 `module.toml` 声明三层独立资产，共享同一 SDL 模块身份与端口锚点，但按消费用途严格隔离，禁止跨层冒充：

1. **美术资产（`kind = "visual"`，如 `assets/visual.usda`）**
   - **用途**：预览、背景弱化、诊断高亮、实时走查与效果图渲染。
   - **OpenUSD 契约**：根 Prim 必须定义 `VariantSet("visualPurpose")`，包含全部 4 种表现变体：
     - `context`：背景低饱和灰模（用于衬托主体或非当前专业弱化）；
     - `callout`：诊断与高亮态（用于突出超限、碰撞、未闭合公差或耐火短板）；
     - `walkthrough`：轻量实时漫游态；
     - `hero_render`：细部与材质效果图态。
   - **强制隔离**：根 Prim 必须声明 `texsys:representation = "promo_mesh"` 与 `texsys:engineeringValid = false`，严禁进入工程碰撞或力学判定。

2. **工程几何与公差链资产（`kind = "engineering-geometry"` + `kind = "geometry"`）**
   - **用途**：高精度 3D 实体碰撞、建筑净空链校核、加工接口定位与 1D 公差链闭合检验。
   - **强制 provenance**：必须显式声明 `representation = "engineering_brep"`，由 `ReferenceBrepBackend` 验证 `topology_valid == true`；若传入 `promo_mesh` 则直接返回错误 `BREP-PROVENANCE-MISMATCH`。
   - **附加实厚层（`layers`）**：防火涂料干膜厚度、保温岩棉厚度、二次灌浆层、找平层与保护层、密封胶等辅材填料必须显式计入几何外包络与净空链，杜绝“裸构件零碰撞、附加层现场打架”。
   - **公差链（`ToleranceChainSpec`）**：以工程基准面（`datum_ref`）为锚点，记录土建施工偏差、预埋件偏差与构件加工偏差，同步计算极值法（Worst-Case）与均方根法（RSS）累积偏差，并与补偿机制（长圆调节孔、支腿调平丝杆、二次灌浆厚度窗口）比对是否闭合。

3. **性能与仿真资产（`kind = "simulation"`，可辅以 `kind = "liberty"`）**
   - **四级保真度分层**：
     - `L0_planning`：指标级概算（用钢量、混凝土方量、围护面积、耐火等级达标）；
     - `L1_layout_code`：单体规范校核与 PDK `.lib` 查表；
     - `L2_coupled_system`：跨构件荷载传递守恒、3D 实体净空碰撞、公差链闭合与 ISO 834 火灾温升热-力耦合；
     - `L3_continuum_fem`：连续体有限元与火灾 CFD 交接契约（未执行外部求解器时**必须诚实报告 `status = "indeterminate"`**，仅产出 `fem-handoff.json`，禁止伪造 `pass`）。
   - **辅材填料与耐火契约**：必须在 `simulation.json` 中显式声明 `ancillaries`（砂浆、灌浆料、密封胶、导电胶条、岩棉、管托、高强螺栓、植筋胶、防火涂料等物理参数）与 `fire_resistance`（耐火极限小时数、燃烧性能等级与依据标准）。

## 二、10 类数据中心 Shell 标准构件

`packages/structure` 在保留原有 9 个结构模块的基础上，新增 10 类覆盖完整 Shell 范围的三层标准构件：

| 模块标识                      | 工程对象       | 核心主材与构造                                      | 显式纳入的辅材 / 填料 / 耐火项                               |
| :---------------------------- | :------------- | :-------------------------------------------------- | :----------------------------------------------------------- |
| `shell-steel-frame`           | 钢结构         | Q355B 钢柱与主次梁、端板角贴、10.9S 高强螺栓        | 厚涂型防火涂料（ISO 834 温升折减）、环氧防腐底面漆           |
| `shell-rc-structure`          | 混凝土         | C40 柱/梁/楼板、HRB400 双层双向钢筋网/箍筋          | 无收缩高强二次灌浆填料、混凝土保护层耐火                     |
| `shell-masonry-wall`          | 墙体砌块       | 200 mm 蒸压加气混凝土（ALC）/ 砌块墙、构造柱        | M7.5 砌筑砂浆灰缝、顶部柔性防火密封填料（EI 3.0 h）          |
| `shell-waterproofing-coating` | 防水涂层       | 非固化/聚氨酯 + JS 复合防水涂膜                     | 水泥砂浆找平层、泛水聚硫密封胶、C20 细石混凝土 A 级保护层    |
| `shell-dry-hung-aluminum`     | 干挂铝板       | 3.0 mm 氟碳铝单板、镀锌方钢主副龙骨、L 型角码       | 三向长圆调节孔、80 mm A 级憎水岩棉、硅酮耐候胶、层间防火封堵 |
| `shell-suspension-rod`        | 吊杆           | M12/M16 全牙 8.8 级热镀锌/不锈钢吊杆                | 双螺母防松垫片、抗震防屈曲套管、高温承载折减                 |
| `shell-mep-hanger`            | 支吊架         | 41×41×2.5 mm C 型槽钢横担、L 型角贴、45° 抗震斜撑   | 高密度聚氨酯隔热防冷桥管托、螺栓锁附副                       |
| `shell-concrete-anchor`       | 锚固           | M16 抗震认证机械后扩底/化学锚栓、垫板               | 环氧植筋胶、ACI 318 边距/群锚/开裂混凝土与高温退化折减       |
| `shell-elevated-steel-grid`   | 架空钢架       | 60×40×3.0 mm 方通主次梁、可调支腿丝杆、斜撑         | 丝杆调平行程（±30 mm）、底座 M12 锚栓、防松锁母              |
| `shell-antistatic-floor`      | 防静电强化地板 | 600×600×40 mm 硫酸钙/水泥填充全钢面板、HPL/陶瓷贴面 | 导电嵌缝胶条、系统电阻包络、A 级不燃                         |

## 三、OpenUSD SimReady（AIF）与 IFC4 工业标准复用

为避免重复手搓私有格式，Shell 模块与项目构建同时复用两大行业开源标准：

1. **NVIDIA SimReady / `aif-pipeline-samples` OpenUSD 约定**
   - `assets/payloads/external.usda`（美术外壳 Payload）与 `assets/payloads/internal.usda`（精确分件与涂覆/填料实厚 Payload）；
   - `assets/<slug>_Properties.usda`：以非破坏性 Sublayer 承载标准 `aif:core:*`（厂商、型号、类别、版本、整体尺寸、重量）与 `aif:spec:*`（`ifcClass`、耐火极限、燃烧等级、辅材数量）；
   - `assets/<slug>_ConnectionPoints.usda`：以 `/Module/ConnectionPoints/*` 下 `purpose = "guide"` 图元声明标准化物理接口，由 `src/texsys/simready_adapter.py`（`inspect_simready_usd`）统一读取与校验（兼容外部 `Vertiv/simready-assets`、`LGElectronics/simready-dsx` 资产）。
2. **IFC4X3 + OpenCASCADE（`IfcOpenShell`）+ PyNite 3D P-Delta 工程计算与几何验真**
   - `texsys shell check` 与 `texsys shell build` 直接基于 **`schema = "IFC4X3"`** 构造多专业构件与多层辅材构造（`IfcMaterialLayerSet`）及 `Pset_*Common.FireRating`，调用 **`ifcopenshell.geom.tree().clash_intersection_many`**（OCCT）完成三维实体碰撞检测与体积提取，并由 **`Pynite.FEModel3D` (`analyze_PDelta`)** 执行 3D 钢结构框架（`ULS`/`SLS`/`FIRE` 组合）、支吊架横担与架空钢架的真实有限元分析；
   - `build` 产物 `shell.ifc`（IFC4X3）通过 `ifcopenshell.validate(..., express_rules=True)` 零报错检验，并支持通过 `mounted_simready_equipment` 直接挂载外部 `Vertiv/simready-assets` 等 OpenUSD 设备资产参与地板荷载校核与 OCCT 碰撞检查。

## 四、CLI 与 MCP 核验入口

```bash
uv run --locked texsys shell inspect packages/structure/src/library/modules/shell-steel-frame --json
uv run --locked texsys shell inspect-simready packages/structure/src/library/modules/shell-steel-frame/assets/geometry.usda --json
uv run --locked texsys shell check examples/aidc-shell-core --json
uv run --locked texsys shell build examples/aidc-shell-core --json
```

智能体可通过 MCP 工具 `texsys_shell_evaluate` 与 `texsys_simready_inspect` 直接触发完整校核、外部 SimReady 资产检查与交付物构建。

## 五、SimReady 双向互操作与权威事实源边界

TexSys 将 **OpenUSD** 作为可组合三维场景底座，将 **SimReady / AIF** 定位为严格受控的“外设接口协议（吃入外部 3D 外壳、输出完整数字孪生场景）”，同时牢牢保留**工程权威事实源**（`*.sdl.json`、`module.toml`、`specification.json`、`behavior.json`、`liberty.json`、`simulation.json`、`engineering_brep` 与 `texsys.lock`）：

1. **权威事实源单向投影（零双份漂移）**：
   - `packages/aidc-vendor-pdk`（26 个单元）与 `packages/structure` Shell（10 类构件）共用同一 OpenUSD 派生表层约定：`assets/payloads/external.usda` 与 `assets/visual.usda` 强制标定 `texsys:representation = "promo_mesh"` 与 `texsys:engineeringValid = false`，接口同时导出 `/Module/ConnectionPoints/*`（`purpose = "guide"`）与 `texsys:normal`。
   - 所有 `*_Properties.usda`（`aif:core:*` / `aif:spec:*`）与 `*_ConnectionPoints.usda` 严禁手写维护，必须由 `render_pdk_simready_surface` 从 `module.toml` + SDL + `specification.json` 确定性单向派生，并写入 `texsys:projectionSource = "ssot-derived"` 与 `texsys:sourceDigest`；通过 `uv run --locked tools/sync_simready_pdk.py --check` 或 `texsys simready project-pdk --check` 执行零漂移门禁。
2. **受控导入与信任降级保护**：
   - `texsys simready import <usd_path> --project <dir>` 将外部 SimReady USD 外壳严格锁入 `kind = "visual"`（`promo_mesh` + `engineeringValid = false`），自动生成 `module.toml`、SDL `ports` 与 `specification.json` 脚手架，并强制打上 `state = "uncalibrated-reference"` 与 `source_trust = "external-simready-uncalibrated"`。
   - `extract_usd_primitives` 遇 `promo_mesh` 或 `engineeringValid = false` 直接报 `BREP-PROVENANCE-MISMATCH`，禁止可视化外壳混入 3D BVH/B-rep 碰撞；`compile_and_verify_derived_design(..., strict_derived=True)` 对未完成 `engineering_brep` 与 `.lib` 标定的导入模块一律以 `TRUST-SIMREADY-UNCALIBRATED-001` 拒绝签核。
3. **整站 SimReady OpenUSD 场景导出（与 IFC4 平级）**：
   - `texsys simready export <source_path> --output <dir>` 及 `datacenter-reference` 构建目标 `dcr:simready-coordination`（与 `dcr:ifc-coordination` 平级）将编译后的设备、Shell 结构、P&R 路由管道与总线，以及自动派生的弯头、法兰、支吊架整合导出为合规 SimReady OpenUSD 场景包（含 `<stem>.usda`、`payloads/external.usda`、`payloads/internal.usda`、`*_Properties.usda`、`*_ConnectionPoints.usda` 与 `<stem>.manifest.json`），每项图元均锚定 `texsys:identity` 供下游渲染与数字孪生消费（`engineering_acceptance = "not-assessed"`）。
   - 配套 CLI：`texsys simready inspect | project-pdk | import | export`；配套 MCP 工具：`texsys_simready_inspect`、`texsys_simready_project_pdk`、`texsys_simready_import`、`texsys_simready_export`。
