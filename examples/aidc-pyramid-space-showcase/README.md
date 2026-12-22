# AIDC 五层表征金字塔与可能性空间标杆工程（PB-11）

本示例工程基于仓库真实 `36m × 24m × 9m` SimReady 钢结构大厅（`aidc-steel-hall-36x24x9.usda`）、24 台 45 部件 `supermicro-48u-dlc2-rack` 液冷机柜、Vertiv CDU/CRAH、室外冷机/BESS/柴发与真实 NGSolve L3 FEM `.vtu` 网格，贯通纵向 L1—L5 同源表征金字塔与横向多候选 × 多工况设计空间闭环。

## 工程目标与对比场景

- **结构与空间博弈（PB-04）**：大厅内存在 `BEAM-P1` / `BEAM-P2` 两道主钢梁（700 mm 梁高）及 2h 防火隔墙，严禁“无梁真空”穿模。
- **候选 A（`cand_a_geo_only`）**：仅追求 0 几何碰撞，采用 DN100 主干管在主梁下绕弯（U-Bend）、3.5 m³ 蓄冷缓冲罐与 13 mm 窄相距母线槽；虽几何 0 碰撞，但经 Crane TP-410 全域 PEX 反注（PB-05）、1D MOC 水锤求解与 10 s 断电热惯性仿真后，在 `S2` / `S3` / `S4` 触发 4 项硬违例。
- **候选 C\*（`cand_c_pareto_star`）**：启用 AISC DG-2 梁腹板加固套管直穿（0 个下翻 U-Bend）、DN150 主干管、24 m³ 蓄冷罐与 26 mm 宽相距母线槽，在 `S0`–`S4` 全工况下 0 违例通过，成为 Pareto 前沿唯一幸存方案。

## 可复现 CLI 流水线

```bash
# 1. 多候选 x 多工况探索，生成带防伪摘要的 PyramidSpaceTrace（PB-02）
uv run --locked texsys sysda explore examples/aidc-pyramid-space-showcase \
  --out examples/aidc-pyramid-space-showcase/build/aidc_pyramid.pyrtrace.json

# 2. 五层统一身份反查（PB-01）
uv run --locked texsys trace resolve-id AidcPyramidHall.RACK-A09 \
  --project examples/aidc-pyramid-space-showcase --json

# 3. 编译白底标准工程图框 SVG（PB-06）
uv run --locked texsys export cad-sheet examples/aidc-pyramid-space-showcase \
  --kind mep-plan --candidate cand_a_geo_only \
  --out examples/aidc-pyramid-space-showcase/build/mep_plan_cand_a.svg

# 4. 展开 SSOT 受控高密度末端构造（PB-07）与多候选 OpenUSD VariantSet（PB-03）
uv run --locked texsys simready dress examples/aidc-pyramid-space-showcase \
  --candidate cand_c_pareto_star \
  --out examples/aidc-pyramid-space-showcase/build/dressed_cand_c.usda
uv run --locked texsys simready export-space \
  examples/aidc-pyramid-space-showcase/build/aidc_pyramid.pyrtrace.json \
  --out examples/aidc-pyramid-space-showcase/build/space.usda

# 5. 编译物理场叠加与 RL 轨迹复盘报告（PB-08 / PB-10）
uv run --locked texsys trace compile-fields \
  examples/aidc-pyramid-space-showcase/build/aidc_pyramid.pyrtrace.json \
  --out examples/aidc-pyramid-space-showcase/build/fields.bin
uv run --locked texsys harbor analyze-trace \
  examples/aidc-pyramid-space-showcase/build/aidc_pyramid.pyrtrace.json \
  --report examples/aidc-pyramid-space-showcase/build/rl_report.md

# 6. 渲染 2D CAD + Blender 5.3 Cycles Metal GPU 混合标杆样片（PB-09）
uv run --locked texsys-showcase render-pyramid \
  --trace examples/aidc-pyramid-space-showcase/build/aidc_pyramid.pyrtrace.json \
  --out examples/aidc-pyramid-space-showcase/build/aidc_pyramid_benchmark.mp4
```

> 说明：自动校验与 `.pyrtrace.json` 证据摘要不替代正式注册工程师的工程责任签核。
