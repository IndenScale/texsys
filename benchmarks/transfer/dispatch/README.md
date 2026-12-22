# 未标注目录的工程任务签发

[结果与冻结说明更正](results.md) · [输入分组和对照](protocol.md) · [冻结的投影策略](selection.md) · [审计清册](../evidence/transfer-44/register.json)

本入口只回答两个问题。能够从各层键盘声明确定键位和地址时，设计一套共用的双挡位测试头和逐布局按压程序。能够从设备、模块或交换机配置确定端口时，选择两组能承受规定单个物理组退出的服务接口。混合资料仍须能证明唯一适用范围。目录名和产品型号不参与选题。

## 使用新原件

从仓库根运行。使用锁定的 collection 与 environment_factory 项目环境，以及[原始 QMK 归档](protocol.md)和[SONiC 读取代码](../fabrics/protocol.md)。前者的可信框架与数据单独提取。不会加载产品目录中的 Python、C 或构建脚本。

原件按 `分片/组/文件` 存放，组内不嵌套。显式层级使用文件名数组，从上层排到末端，例如 `{"raw/member":["f00","f01"]}`。同级附件不在层级表中。缺件清册是组名数组，例如 `["raw/missing"]`。命令中路径为调用方的输入、空输出路径和独立保存的收据。资料库中的具体构建目录不随仓库提交。

```bash
dispatch_study() {
  uv run --locked --project tools/environment_factory/collection python -B -I tools/environment_factory/dispatch/intake_studies.py "$@"
}
engine=$(dispatch_study freeze)
receipt=$(dispatch_study build build/mixed-run --raw raw --relations relations.json --missing missing.json --framework qmk_firmware.tgz --reader upstream.py.txt --engine "$engine")
dispatch_study verify build/mixed-run --raw raw --relations relations.json --missing missing.json --expect "$receipt"
dispatch_study score build/mixed-run raw/member design.json --raw raw --relations relations.json --missing missing.json --expect "$receipt"
dispatch_study pack build/mixed-run build/mixed-delivery --raw raw --relations relations.json --missing missing.json --expect "$receipt"
```

新构建可指定 `--reuse build/mixed-run --prior "$receipt"`。变更层级、缺件、附件或内容会重算对应的组。输入和产物都需要保留，验证同时绑定组名、原件及顺序、评估器、判据、评分任务和文件树。未知关系、混合领域、键数冲突或越界不会由另一套较宽的入口代签。

在 `data/links.json` 查找任务及未决原因。键盘交付包含单位刻度、安装量、每次触点和地址、切换代价与断路及交换故障核对，位置相对于布局自身原点。端口交付保留模板接口名称、同一物理组、正常及失效后带宽。通过只对应输入声明下的这个子问题。

## 重放与复验

- 无产品档案时运行 `uv run --locked --project tools/environment_factory/collection python -B -I -m pytest -q benchmarks/transfer/dispatch/test_dispatch.py` 检查最小路由和几何变换。将 `TEXSYS_DISPATCH_BASE` 指向包含 `corpus/qmk_firmware.tgz` 和 `planes43/upstream.py.txt` 的资料根后，同一命令还会重放签发、提交、交付、失效与缓存。
- 运行 `uv run --locked python -I -B -m pytest -q benchmarks/transfer/reporting/test_dispatches.py` 核查记录、更正和排重。无须模型。跨产品统计由[离线核对程序](../reporting/dispatches.py)重建。
- 重建实验需同版第 21、31、40、43 轮原件及已登记的固件分支。先执行 [pool.py](pool.py)，由 [both.py](both.py) 保留两条旧路径的盲跑。再执行 [isolation.py](isolation.py) 重放冲突，[admit.py](admit.py) 依次冻结方法、运行最小对照、构建和封存三个分区。下一分区的 `--permit` 必须是上一分区实际产生的收据。原样本分配见[清单](../evidence/transfer-44/population.json)，各分片的新旧判据均保留。
- [增量对照](margins.py)与[名称核对](entities.py)与签发分离。[交付程序](publication.py)复用已校验任务，按决策类剔除[登记过的历史](../evidence/transfer-44/register.json)和更早分区。历史运行的摘要包含时间，交换运行需使用新收据分别复核。各包下的 `primary/dataset.toml` 可供 Harbor 读取，`qa.json` 及受保护的题解、证书保留在评测端。
