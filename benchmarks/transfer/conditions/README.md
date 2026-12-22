# 从设施资料到容量设计任务

[试验结果](results.md) · [预登记](protocol.md) · [工程条件和保守取值](use.md) · [输入出处](operators.tsv) · [逐文件提取与复核](../../../tools/environment_factory/capacity_facts)

## 增加新资料

原件放进一个目录，每份文件独立，或者按资料组分一级子目录。保留缺件的空目录。使用本项目锁定的 PDF 解码、渲染、OCR、优化器与评分依赖。外部阅读器指纹见 [readers.lock.json](../../../tools/environment_factory/collection/readers.lock.json)。以下命令在仓库根目录执行。输出路径使用空目录或新路径。每次运行保存标准输出中的实际收据，传给后续步骤。

```bash
capacity_run() {
  uv run --locked --project tools/environment_factory/collection python -B -I tools/environment_factory/capacity_facts/capacity.py "$@"
}
capacity_run freeze
capacity_run build "$inputs" "$output" --engine "$engine"
capacity_run verify "$inputs" "$output" --expect "$receipt" --archive "$packages"
capacity_run score "$inputs" "$output" "$scope_and_task" "$design" --expect "$receipt"
```

读取 `run/index.json` 中的任务键作为 `scope_and_task`，取值形式为专业名、斜杠与任务名。按题面提交含 `plan` 数组的 JSON。退出码 0、1、2、3 分别为通过、失败、错误和未决。输出收据绑定原件、提取、分类、计划、合同和判据。对原件增删，构建时加 `--previous "$previous_output" "$previous_receipt"`。复核时加 `--rebuild` 可重做独立计算。不同专业独立出包。未决组不出题。

## 复核既有研究

- 常规回归按影响选择 [限定语句](../../../tools/environment_factory/capacity_facts/test_limits.py)、[失柜与计分](../../../tools/environment_factory/capacity_facts/test_cabinet.py) 或 [历史对照](../reporting/test_conditions.py)。前两者用 `uv run --locked --project tools/environment_factory/collection python -B -I -m pytest -q` 加对应路径与具体测试，后者用仓库根的 `uv run --locked python -B -I -m pytest -q`。既有回执不需联网和模型。
- 研究顺序为 [gather.py](gather.py)、[before.py](before.py)、[probes.py](probes.py)、[qualifiers.py](qualifiers.py)、[field.py](field.py)、[margins.py](margins.py)。时间、检索状态和文件内容均影响实际收据，新检索不得套用原封存结果。留出复核使用历史登记和原件。查看汇总用[离线核对工具](../reporting/snapshot.py)，可附加 `--artifacts build/engineering` 检查任务包字节。
- 产生下一轮分区时以新登记为准，记录人工挑选、自动提取、撤销和未决。不得根据得分重新分组，不能把当轮已见资料当作新的留出。
