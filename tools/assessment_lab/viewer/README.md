# 离线工程评审页

在 Google Chrome 打开 `build/engineering/index.html`。单文件内含封存的投影、候选方案与下载资料，浏览时无需网络。权威的工作区收据见[发行记录](../../../benchmarks/transfer/evidence/delivery/room-45/room.json)，可用 `shasum -a 256 build/engineering/index.html` 核对。随文件保存的副本不能单独证明发行来源。

## 按问题选择入口

- 了解新增覆盖时，先看「横向评估 → 能力覆盖」的两批留出，再从「首次有题」或「未出题」进入[原件追溯](../lineage/README.md)。原件与决策类按来源和分区计数，点进具体记录可看工程义务和判据。
- 审查设计时，用[方案与故障](../scenarios/README.md)核查泵负荷、切换、接点互换与板材用量。查看「设计与反例」中的硬约束和品质差异。三个视图导出的 JSON 各有对应的[复评入口](../studies/review_export.py)。
- 阅读工程交付时，从「资料目录」选对象，再核对图、表、计算和证据。装配与旧工程文件保留作回归。页面中的局部通过不能解除其他科目的未决。浏览和导出不会更新源模型。

## 发布和验证

仅重建完整页面需要历史工作目录。保留已登记版本的 `packets2`、`visual31`、`vision/fixed`、`lineage45a`、`kd4`、`ad1` 和对应负例，以及 `kinative3`、`plate-final`、`bim2`。仓库保留摘要、计算实现和选取的实际下载，全部第三方原件与中间产物需从保留的本地归档恢复。若只复核单一设计，直接使用子页对应的复评入口。

在 Studio 的仓库根目录设置 `work` 为上述目录的父目录，`out` 为新输出目录。以下命令用锁定版本生成离线页并单独检查其数据完整性。

```bash
viewer=tools/assessment_lab/viewer
(cd "$viewer" && bun install --frozen-lockfile)
bun "$viewer/bundle.ts" "$work" "$work/packets2" "$out/index.html"
bun "$viewer/audit_integrity.ts" "$out/index.html" "$out/integrity"
```

按受影响视图选择验证。以下两项分别核对原件追溯、方案与故障。切换面板、分组、方案和下载时检查真实 DOM 与独立收据，下载文件交给 Python 重新评价。

```bash
bun "$viewer/audit_lineage.ts" "$out/index.html" "$work/lineage45a" "$out/linked"
bun "$viewer/audit_scenarios.ts" "$out/index.html" "$work/vision/fixed/scenarios.json" "$out/scenes"
envdir=tools/environment_factory/collection
uv run --locked --project "$envdir" python -B -I tools/assessment_lab/lineage/audit.py "$out/linked/exports" "$out/linked.json" --downloads
uv run --locked --project "$envdir" python -B -I tools/assessment_lab/scenarios/validate_scene.py "$out/scenes/designs" "$out/scenes.json"
```

第 45 轮的 [7 处数据损坏](../../../benchmarks/transfer/evidence/delivery/room-45/integrity.json)都触发阻断，回到原文件均恢复。另有[追溯交互](../../../benchmarks/transfer/evidence/delivery/room-45/lineage.json)、[方案切换](../../../benchmarks/transfer/evidence/delivery/room-45/scenes.json)、[跨视图对照](../../../benchmarks/transfer/evidence/delivery/room-45/exploration.json)、[工程包](../../../benchmarks/transfer/evidence/delivery/room-45/projection.json)、[图纸](../../../benchmarks/transfer/evidence/delivery/room-45/drawings.json)和[操作流程](../../../benchmarks/transfer/evidence/delivery/room-45/flow.json)的独立记录。覆盖面板在 1,440 × 900 的视口底部，自动化点击会先滚动 25 像素。复核时先把结果滚到视口中部，再比较切换前后的页面滚动量和面板四个尺寸，避免把工具自动滚动计作排版偏移。
