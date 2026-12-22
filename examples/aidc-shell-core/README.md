# AIDC Shell 结构与围护工程闭环算例（`aidc-shell-core`）

本示例面向单模块 `24 m × 18 m × 6.0 m` 智算中心建筑壳体（Shell），落地**美术 / 几何与公差链 / 分层性能仿真**三层资产体系，并复用 **OpenUSD SimReady（`aif:core` / `aif:spec` / `Payloads` / `/ConnectionPoints`）**、**IFC4X3 + OpenCASCADE（`IfcOpenShell` 树碰撞与 EXPRESS 校验）** 与 **`Pynite` 3D P-Delta 框架有限元**行业标准底座，完整覆盖 10 类结构、围护、辅材填料与耐火构造对象：

1. **钢结构**（`shell-steel-frame`）：Q355B 门式刚架（`Pynite.FEModel3D` `analyze_PDelta` 求解 `ULS`/`SLS`/`FIRE` 组合）、端板角贴与 10.9S 高强螺栓、25 mm 厚涂防火涂料 ISO 834 温升与 $k_y(T_s)$ 折减；
2. **混凝土**（`shell-rc-structure`）：C40 楼板与基础、保护层耐火与 CGM-1 无收缩二次灌浆填料局部承压；
3. **墙体砌块**（`shell-masonry-wall`）：200 mm ALC 防火墙、高厚比稳定、EI 3.0 h 耐火极限与墙顶柔性防火填料；
4. **防水涂层**（`shell-waterproofing-coating`）：聚氨酯/JS 涂膜 + 找平层 + 泛水密封胶 + C20 细石混凝土 A 级保护层；
5. **干挂铝板**（`shell-dry-hung-aluminum`）：3.0 mm 铝单板 + 镀锌龙骨 + 三向长圆孔调节角码 + 80 mm A 级岩棉 + 层间防火封堵；
6. **吊杆**（`shell-suspension-rod`）：M16 8.8 级全牙吊杆 + 防屈曲套管与高温承载折减；
7. **支吊架**（`shell-mep-hanger`）：C 型槽钢横担 + L 型角贴 + 高密度 PIR 隔热管托填料 + 抗震斜撑；
8. **锚固**（`shell-concrete-anchor`）：ACI 318 边距折减、开裂混凝土折减、环氧植筋胶高温退化与拉剪 5/3 交互；
9. **架空钢架**（`shell-elevated-steel-grid`）：重载承重钢架方通 + 可调丝杆支腿稳定与地坪传力；
10. **防静电强化地板**（`shell-antistatic-floor`）：集中/均布荷载、导电胶条、$10^6$–$10^9\ \Omega$ 电阻窗与 A 级不燃。

## 可重跑验证命令

```bash
uv run --locked texsys lock --check -p examples/aidc-shell-core
uv run --locked texsys check -p examples/aidc-shell-core
uv run --locked texsys shell check examples/aidc-shell-core --json
uv run --locked texsys shell build examples/aidc-shell-core --json
```
