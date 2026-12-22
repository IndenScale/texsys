# 钢结构厂房 SimReady Shell 参数化 POC（`steel-hall-simready-shell`）

本示例面向 `36 m × 24 m × 9 m` 单层双坡门式刚架钢结构工业／智算厂房（6 跨 × 6 m、10 t 桥式吊车牛腿与吊车梁、压型夹芯围护与真实开洞），以单一参数源文件 [steel-hall.spec.json](src/steel-hall.spec.json) 驱动以下同源交付物：

1. **多层次 OpenUSD SimReady 资产包**（`build/simready-shell/aidc-steel-hall-36x24x9/`）：
   - 根场景 `aidc-steel-hall-36x24x9.usda`（含 `shellDisplay` 变体：`assembled` / `cutaway_structure` / `frame_only` / `exterior_envelope`）；
   - 非破坏性 `SubLayers`：`*_Properties.usda`（`aif:core:*` 与 `aif:spec:*`）、`*_ConnectionPoints.usda`（屋面 MEP 吊点阵列、中压进线套管、一次侧冷水管套管、排风百叶、物流大门通道与地面设备区基准）、`*_Materials.usda`（`UsdShade` PBR 材质库）、`*_Physics.usda`（`UsdPhysics` 静态碰撞体）；
   - 双 `Payload` 分离：`payloads/external.usda`（压型金属屋面与墙板、混凝土踢脚墙、采光带、大门与防撞柱、MEP 套管）与 `payloads/internal.usda`（真实 H 型钢门刚柱梁、端板与高强螺栓、山墙抗风柱、吊车梁与钢轨、C 型冷弯檩条与墙梁、刚性系杆与交叉支撑）。
2. **结构与耐火校核**：基于 `Pynite` 3D P-Delta 门式刚架有限元、`EN 1993-1-2` ISO 834 防火涂料温升折减、屋面 C 型檩条与吊车梁验算及水密网格拓扑校验。
3. **IFC4X3 与实件 BOM**：导出经 `ifcopenshell.validate(..., express_rules=True)` 校验的 `*.ifc`，并从真实生成实体直接统计现场组装件数、独立 SKU 数、用钢量与混凝土方量（`*.bom.json`）。

## 可重跑验证命令

```bash
uv run --locked texsys shell check-hall examples/steel-hall-simready-shell
uv run --locked texsys shell build-hall examples/steel-hall-simready-shell
uv run --locked texsys shell inspect-simready examples/steel-hall-simready-shell/build/simready-shell/aidc-steel-hall-36x24x9/aidc-steel-hall-36x24x9.usda
```
