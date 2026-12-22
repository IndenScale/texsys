# 从原件追到设计和裁决

打开[离线评审页](../viewer/README.md)，进入「横向评估 → 原件追溯」。按批次查找原件，先看旧入口、现有工程事实与未决原因，再看题目要求和方案。名称、分区和原判都附在导出记录内。未签发的来源只能返回未决。

## 复评一个来源

保留下载的 JSON 不动。在 Studio 仓库根目录执行。可用随仓库保存的[实际下载样本](../../../benchmarks/transfer/evidence/delivery/room-45/sample)直接复核，或把命令末尾的文件换成新的浏览器下载。要测试其他方案，追加 `--candidate proposal.json`，只提交同题的设计结构，不能改记录中的需求和角色。

```bash
review_source() {
  uv run --locked --project tools/environment_factory/collection python -B -I tools/assessment_lab/lineage/replay.py "$@"
}
sample=benchmarks/transfer/evidence/delivery/room-45/sample
review_source "$sample/cabinet-reference.json"
```

| 文件                                                                                                           | 预期退出码 | 工程判断                       |
| -------------------------------------------------------------------------------------------------------------- | ---------: | ------------------------------ |
| [cabinet-reference.json](../../../benchmarks/transfer/evidence/delivery/room-45/sample/cabinet-reference.json) |          0 | 在预设失柜条件下仍满足两类负荷 |
| [cabinet-nominal.json](../../../benchmarks/transfer/evidence/delivery/room-45/sample/cabinet-nominal.json)     |          1 | 正常状态能容纳，失柜后不足     |
| [declared-alias.json](../../../benchmarks/transfer/evidence/delivery/room-45/sample/declared-alias.json)       |          1 | 按键接点不能全部区分           |
| [missing.json](../../../benchmarks/transfer/evidence/delivery/room-45/sample/missing.json)                     |          3 | 原件缺失，不能评分             |

改写来源、调换试题、冒用角色或使用错误版本会报错，退出码 2。原始下载不带第三方原文件。复评先核对[登记册](../../../benchmarks/transfer/evidence/delivery/lineage/manifest.json)、历史输入摘要和本地计算实现，再重算原判，最后评价新增方案。不能用导出的摘要推断原始资料已经独立复读，也不能从单个任务推断整件产品合格。

## 重建和查错

仅在检查跨产品可追溯性或重发时需要历史素材。工作目录 `work` 下保留原登记的 `planes43`、`dispatch44`、`scopes45` 输入、任务及证据。为重建选择空的输出目录。单次复核无需恢复这些工作目录。

```bash
build_trace() {
  uv run --locked --project tools/environment_factory/collection python -B -I "tools/assessment_lab/lineage/$1.py" "${@:2}"
}
build_trace binder "$work/planes43" "$work/dispatch44" "$work/scopes45" "$out" --jobs 9
build_trace audit "$out" "$out/checks.json"
```

[原件分区](../../../benchmarks/transfer/evidence/delivery/lineage/audit.json)含 26,473 个来源记录，其中 4,367 个有题，4,387 条来源关联对应 4,072 份合同。同一原件在不同实验中可重复。12,224 个方案有 8,144 个通过、4,080 个失败。独立挑取 159 份导出，含 106 份未决，1,219 次篡改均被拦截。[Chrome 导出](../../../benchmarks/transfer/evidence/delivery/room-45/imported.json)另含 22 份文件和 227 次篡改，避免只检查后台构造的对象。
