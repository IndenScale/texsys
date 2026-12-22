# 复算方案与故障

在[评审页](../viewer/README.md)打开「横向评估 → 方案与故障」。按故障位置、检测顺序或相对位移阅读约束，再切换合法替代和违规方案。评审页显示封存的计算投影。下载当前方案后，用 Studio 仓库根目录的命令复算。

```bash
check_scene() {
  uv run --locked --project tools/environment_factory/collection python -B -I tools/assessment_lab/scenarios/replay.py "$@"
}
sample=benchmarks/transfer/evidence/delivery/room-45/sample
check_scene "$sample/texsys-clearance-979845c711c181d72db86170-best.json"
```

把文件名中的 `best` 换成 `defect` 可复核同一板件的反例。附加 `--candidate proposal.json` 时，程序先重建原图所用的物理投影和裁决，再对新设计评分。退出码 0、1、2、3 分别为通过、失败、错误、未决。不能将此页下载交给[原件追溯](../lineage/README.md)或第 31 轮的复评器。三类导出拥有不同的输入和证书。

## 证据与重算边界

| 任务           | 展示量                               | 尚缺证据                       |
| -------------- | ------------------------------------ | ------------------------------ |
| 供电与冷源联动 | 泵耗、供区退出和转供缺额             | 瞬态、控制逻辑及现场负载       |
| 固件与硬件检具 | 触点、安装、挡位、时序及不可观测故障 | 实物接触力、误动作和控制器响应 |
| 板件排料       | 实心外环、相对位姿、间距和板材面积   | 刀路、连接桥、板厂工艺能力     |

[签发清单](../../../benchmarks/transfer/evidence/delivery/scenarios/approval.json)有 905 组任务。[离线整组复算](../../../benchmarks/transfer/evidence/delivery/scenarios/recompute.json)覆盖 4,461 个方案，3,053 个通过、1,408 个失败。[渲染核对](../../../benchmarks/transfer/evidence/delivery/room-45/scenes.json)另对 3,808 个显示状态执行 29,210 项检查。[Chrome 实际下载](../../../benchmarks/transfer/evidence/delivery/room-45/scenario-replay.json)的 24 个方案再次复算，16 个通过、8 个失败，504 次篡改均被拦截。不同最大流分配可能同样可行，投影采用固定算法和次序以使复算稳定，见[复算对照](../../../benchmarks/transfer/evidence/delivery/scenarios/repeatability.json)。

从原始发行工作目录重建时，`work` 包含三批研究的 `stock35`、`align37`、`joint39` 及各自的原件与派生证书。输出用新目录。单项问题使用上面的复评入口。

```bash
envdir=tools/environment_factory/collection
src=tools/assessment_lab/scenarios
uv run --locked --project "$envdir" python -B -I "$src/publish.py" "$work" "$out"
uv run --locked --project "$envdir" python -B -I "$src/validate_scene.py" "$out/scenarios.json" "$out/replay.json"
```
