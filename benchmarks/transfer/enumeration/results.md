# 逐工况复核供能方案

[旧的六小时实验](../power_runs/results.md)对每组可行集合、最优值、通过总数做了比较。原收据中 `raw_mismatches=0` 是这些比较通过后写入的常数。单凭该字段不能推出每一个动作和窗口完全相同。保留原始结果。[反例](../evidence/transfer-25/protocol.json)仅交换两个窗口中非共同动作的资格，改变四个判定位，同时保留原交集、计数和最优值。交换后的有序摘要改变。

## 全量对账

按[预登记方法](protocol.md)独立读取原记录，对每个工况枚举 4,032 个动作。分别以跨周期最大缺能区间和原相位递推判断，按同一动作序列逐行打包，与签发时的有序行摘要比较。下表的“通过”按单一工况计数。“同时可行”先对同一份合同的各个工况取交集，再按合同累加。重复基础设施或不同合同中相同的设备动作可重复出现。

| 批次                                              | 完整摘要相同 / 合同 | 工况数 | 动作与工况对 |  单工况通过 | 同时可行 | 机器秒 |
| ------------------------------------------------- | ------------------: | -----: | -----------: | ----------: | -------: | -----: |
| [六小时窗口](../evidence/transfer-25/grid.json)   |               28/28 | 48,598 |  195,947,136 | 119,046,990 |   49,533 |  47.39 |
| [仪表开发](../evidence/transfer-25/dev.json)      |                 2/2 |     11 |       44,352 |      19,284 |    2,935 |   1.99 |
| [仪表首次](../evidence/transfer-25/first.json)    |               84/84 |  1,250 |    5,040,000 |   2,341,553 |  109,134 |  17.71 |
| [仪表第二次](../evidence/transfer-25/second.json) |               65/65 |  1,097 |    4,423,104 |   1,980,851 |   89,768 |  16.11 |
| [三版复验](../evidence/transfer-25/archived.json) |               28/28 |    429 |    1,729,728 |     928,645 |   41,525 |   5.19 |

- 通过[分通道模型](../channels/results.md)的 179/263 组保留 2,787 条组内不同的波形。计算了 11,237,184 对，其中 5,270,333 对满足本波形，243,362 个动作满足各自合同全部工况。84 组保持未决。本轮复用已有合同 207/207，新增产品、任务和专门适配为零，人工时间未采集。
- 对 6,108 件文件的 4,382,811 个样本，原报告值均可用整数毫瓦表达。用原微瓦单位复算没有引入不同决策。没有足够变化来估计毫瓦取整的实际代价。右端采样含义、仪表边界、功率和成本模型仍为共享前提。两种计算均看不到采样间瞬态。
- 独立回读 386 件压缩位图，包括每组设备按原单位再算的一份。回读器仅使用标准库，逐行核对 504 字节、内容摘要、共同可行数和最小成本。可用于检查归档毁损。原件级复核另需实验目录中的原始测量、签发器、旧报告和映射关系。

## 重放

从仓库根目录运行。第二行检查随源码保存的摘要和计数。第三行需要本次输出目录。最后一行是从原件复核的示例，要求 `../reconcile25/protocol.json` 与首次登记匹配，目标子目录不存在。可将 `grid` 改成 `dev`、`first`、`second` 或 `archived`。

```bash
uv run --locked --project tools/environment_factory/time_series python -B -I -m pytest -q tools/environment_factory/enumeration
uv run --locked python -B -I benchmarks/transfer/reporting/bitmaps.py
uv run --locked python -B -I benchmarks/transfer/reporting/bitmaps.py build/engineering/decisions
uv run --locked --project tools/environment_factory/time_series python -B -I benchmarks/transfer/enumeration/reconcile.py ../reconcile25 grid --pin sha256:43b12e15c64c279769c2523e65aa20c3c1eb289d730502a7f1d4de37c311b410
```
