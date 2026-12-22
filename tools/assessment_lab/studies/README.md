# 目录设计、反例与导出复算

打开本机 `build/engineering/index.html`，在「实验」中的来源卡片选择设备、机架或键盘。按源文件、型号、原因、声明序号或决策类定位。选择「固定方案失败」可看到无条件套用同一方案的失效位置。先在右侧看每一条硬约束，切到「最低成本」或「较高成本」核对可行设计的差别。左侧机架图按半个 U 排布，三架共用高度比例。输入通道图给出十进制地址、传输字节与时钟窗口。原件精确版本和求解证明在「资料与评估器版本」里。

## 独立判定一份设计

页面只显示 [V31 评估器](../../../benchmarks/transfer/interchange/method.md)的既有输出。选择「导出裁决」后，携带导出的 JSON 和同版本仓库即可重新运行，不依赖本机采集目录、模型服务或页面。可从 `build/engineering/choices/` 取实际下载件试跑。在 Studio 仓库根执行以下命令。

```bash
uv run --locked --project tools/environment_factory/time_series python -B -I tools/assessment_lab/studies/review_export.py build/engineering/choices/case-keyboard-reference.json
uv run --locked --project tools/environment_factory/time_series python -B -I tools/assessment_lab/studies/review_export.py build/engineering/choices/case-rack-blocked.json
```

输入 `--candidate 新方案.json` 另判一份设计，保留原结论。方案是仅含 `plan` 的 JSON 对象，六项都须为整数。上架前三项分别是 A、B、C 柜首期台数，后三项对应扩容新增台数。输入端口按 A 总线的 8、16、24 位器件数和 B 总线的同序三项排列。可用 `{"plan":[0,0,0,0,0,0]}` 检查初态失败。每份合同中的设备、限制、单位、参考部件和研究条件固定。不能为未决原件提交替代设计。

- 退出码为 0 合格、1 不合格、2 资料损坏或错误、3 无法判定。提供新设计时按新提交的状态退出。合格后才核算目标。机架的重量以克计，高度按半个 U 计。原件只有出处时只接受「导出出处」生成的未决记录。
- 校验以仓库内预先冻结的[目录摘要](../../../benchmarks/transfer/evidence/delivery/catalogue.json)、[导出集合](../../../benchmarks/transfer/evidence/delivery/exports.json)、规则代码和锁定依赖为依据。每次重算方案、硬判、成本、奖励、布置和总线分配。名称、源位置、评估器、方案角色和原有裁决都不能自行指定。JSON 重复键和非有限值直接拒绝。完整文件的摘要比对以可信仓库及其回执为前提。
- [评估器回放](../../../benchmarks/transfer/evidence/delivery/replayed.json)覆盖全部 41,510 份可导出对象，含 15,048 份未决出处、10,273 份合格和 16,189 份失败的方案。方案数含同一合同的多种设计，不增加产品数。额外的[浏览器下载复算](../../../benchmarks/transfer/evidence/delivery/room-31/downloads.json)覆盖 28 件、429 个损坏或伪造输入及 178 次另行递交。三个未决原件都无法据此获判。
- [界面核验](../../../benchmarks/transfer/evidence/delivery/room-31/exploration.json)在 Google Chrome 中检查 11 种宽度、触控模拟、键盘路径和 42 个决策类代表。逐项比较 5,587 个值、单位、方向和状态。另对[四个数据区损坏](../../../benchmarks/transfer/evidence/delivery/room-31/integrity.json)做阻断与重开测试。触控模拟没有实际移动硬件证据。界面可用性与物理判定分开，显示结果不计入工程奖励。

## 从已封存批次再生

以下命令中 `panel31` 为按[分组协议](../../../benchmarks/transfer/interchange/protocol.md)生成的工作目录，`visual31` 为同级输出。原件由采集方保存。只复算一次导出无需这些原件。使用全批再生产时保留原始输入、阶段回执、对抗结果和策略摘要。

```bash
uv run --locked --project tools/environment_factory/time_series python -B -I tools/assessment_lab/studies/review_sources.py ../panel31 ../visual31
uv run --locked --project tools/environment_factory/time_series python -B -I tools/assessment_lab/studies/export_index.py ../visual31/designs.json benchmarks/transfer/evidence/delivery/exports.json
uv run --locked --project tools/environment_factory/time_series python -B -I tools/assessment_lab/studies/review_batch.py ../visual31/designs.json benchmarks/transfer/evidence/delivery/replayed.json --all
```

附带的早期浏览器工程包由原始任务目录重建。打包器对登记的原件、程序、模型和整批回执逐项比对。后三项用全新结果目录保存浏览器读到的数据，复核下载件及文件损坏后的行为。

```bash
bun tools/assessment_lab/viewer/bundle.ts .. ../packets2 ../review/index.html
bun tools/assessment_lab/viewer/audit_studies.ts ../review/index.html ../visual31 ../review/audit
uv run --locked --project tools/environment_factory/time_series python -B -I tools/assessment_lab/studies/review_batch.py ../review/audit ../review/downloads.json
bun tools/assessment_lab/viewer/audit_integrity.ts ../review/index.html ../review/integrity
```
