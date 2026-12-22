# 单条功率声明能增加多少工程覆盖

同一组 52 个参考设计出版系列，旧冷源及混合资料入口合计能给 32 个系列出题。读功率表格后到 41 个，增读连续文字后到 44 个。新增的是有来源的供电或换热器设计问题。原册未提供的设备、气液比例、负荷曲线和现场状态仍是未决。第二组未见运营商资料只有 2/28 个入口成功。

[登记与范围](protocol.md) · [引文和约束](transfer.md) · [资料恢复](recovery.md) · [第一次留出后的修订](supplement.md)

## 入口、证据与可执行性

| 资料组       | 登记 | 取得 | 组内不同原件 | 表格版可出供电题的原件 | 连续文本版新增有题原件 | 供电任务数量，表格＋增量 |
| ------------ | ---: | ---: | -----------: | ---------------------: | ---------------------: | -----------------------: |
| 参考设计开发 |   67 |   65 |           53 |                     34 |                      3 |                    55＋4 |
| 设备目录开发 |  186 |   62 |           62 |                      8 |                      0 |                    49＋0 |
| 首组旧站点   |   33 |    0 |            0 |                      0 |                      0 |                        0 |
| 首组恢复目录 |   51 |   50 |           50 |                      0 |                     23 |                    0＋76 |
| 首组设备     |  116 |   75 |           73 |                      0 |                     13 |                    0＋43 |
| 复验站点     |   28 |   22 |           20 |                      0 |                      2 |                     0＋2 |
| 复验设备     |   69 |   29 |           29 |                      0 |                      0 |                        0 |
| 合计         |  550 |  303 |          287 |                     42 |                     41 |                 104＋125 |

[表格开发](../evidence/transfer-34/release/dualfeed/dev.json)先在 45 个参考设计入口识别出数据，去重后 34 份原件对应 32 个系列。原 31 个系列能从第 33 轮取得题，旧混合入口另补 1 个。表格的 32 个系列与这 32 个原有系列交叠 23 个。4 条新增参考负荷来自另 3 个系列。设备列的 49 条和后续 43 条只证成标称功率义务。开发组严格同文关联目录记录 1/105，合并再开发的新增关联 11/23。设备组未见文件不能按相似字符串套用参数。

[首次留出](../evidence/transfer-34/release/dualfeed/first.json)表格法为 0/200。对整组重新开发后，[修订版](../evidence/transfer-34/supplement/release/dualfeed/dev.json)的首次留出部分增加 36 份。已用作开发的改进不能计作留出收益。现行 NTT 目录从 71 个站点页面取得 70 个，54 页给出 51 个不同资料链接，50 件取得，23 件能出题。历史版本和多个页面可能覆盖同一园区。

[第二次表格结果](../evidence/transfer-34/release/dualfeed/second.json)为 0/97，[事前冻结的增量](../evidence/transfer-34/supplement/release/dualfeed/second.json)为 2/97。来源为 [Kolkata 2](https://assets.sttelemediagdc.com/sttgdc/global_en/public/2026-02/STT-GDC-India-Kolkata-2-factsheet.pdf) 和 [Singapore 6](https://assets.sttelemediagdc.com/sttgdc/global_en/public/2025-05/stt_singapore_6_factsheet-vmay2025.pdf)，目录声明分别为 6 和 40 MW，按末位半格敏感性形成 6.5 和 40.5 MW 两项压力情景。复验共 46 个入口未得到材料。另有 47 份未出现完整的支持句式，2 份未能确认光学证据。两站各产生一条供电和一条冷源任务。各方向只有 1 个决策类在之前两组中未见。

冷源沿用既有评估器，表格组 [54/55](../evidence/transfer-34/release/central/dev.json) 项、增量组 [80/80](../evidence/transfer-34/supplement/release/central/dev.json) 项和[复验 2/2](../evidence/transfer-34/supplement/release/central/second.json) 项可执行。表格版有一项没有可用稳态冗余组合。两方向供电 229 条、冷源 136 条共 365 条任务，按方向去重为 63 与 66 个决策类。83 份不同原件有至少一道题，自动接入 83/550。365/365 使用各自通用专业裁判，其中供电为本轮新增通用裁判，冷源为已有裁判。逐产品实现 0/550。未成功的资料能否通过通用化解决还不清楚。输入单位为资料入口，不能把这些分母换成独立 AIDC 工程数。

## 误放、保守拒绝与可区分性

| 试验                                                                                                                                                              | 供电最大流复算 | 拒绝 | 只在故障后拒绝 | 冷源合格候选 | 固定扬程额外可行 |
| ----------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------: | ---: | -------------: | -----------: | ---------------: |
| [表格供电](../evidence/transfer-34/release/dualfeed/dev-review.json)与[冷源](../evidence/transfer-34/release/central/dev-review.json)                             |           3937 | 1634 |           1321 |         8906 |              138 |
| [增量供电](../evidence/transfer-34/supplement/release/dualfeed/dev-review.json)与[冷源](../evidence/transfer-34/supplement/release/central/dev-review.json)       |           2917 | 1288 |           1115 |         8488 |              132 |
| [复验供电](../evidence/transfer-34/supplement/release/dualfeed/second-review.json)与[冷源](../evidence/transfer-34/supplement/release/central/second-review.json) |            103 |   60 |             44 |          617 |                8 |

供电最大流与割判据相符。复验组 44 个反例说明只校正常时总容量会漏放。冷源固定泵耗和固定扬程分别用 HEOS、IF97 复算，均无评估器通过且参考约束不满足的反例。固定泵耗参考额外可行 2、0、0 个，固定扬程额外可行见表。最大相对差依次不超过 0.00105% 与 0.24877%，参考最优目标损失均为 0。对本轮样本观察到的保守拒绝不能外推现场误差。

[可见范围复读](../evidence/transfer-34/visible/second.json)对同一份原件在两个地址出现的越界裁图，从执行异常改为证据未决。[开发](../evidence/transfer-34/visible/dev.json)、[首次](../evidence/transfer-34/visible/first.json)和复验两种路径共 1100 次记录，2 次状态改变，0 条已采纳事实变化。第 34.2 版未增加站点。

## 先测模型再做盲交

下表为合格数（达到质量最优数）。每一排按本批不同决策类计一次。模型为 Qwen4-35B-A3B-oQ8e，温度 0，每轮至多 3072 token，每题同一接口至多三次。供电启发式按相等冗余布置，冷源按峰值优先。两个三次固定提交分别在开发期以合格覆盖和最优覆盖为目标，投放时不读取题目。表中分别列出这两个策略各自的目标命中数。

| 验证范围                                                                                       | 分母 |    直接 |   程序 |   启发式 | 三次盲交合格 | 三次盲交最优 |
| ---------------------------------------------------------------------------------------------- | ---: | ------: | -----: | -------: | -----------: | -----------: |
| [表格供电](../evidence/transfer-34/release/dualfeed/trial-dev/audit/review.json)               |   43 | 15（0） | 8（3） | 43（20） |           43 |            6 |
| [表格冷源](../evidence/transfer-34/release/central/trial-dev/audit/review.json)                |   43 |  0（0） | 3（0） | 43（17） |           40 |           15 |
| [增量供电](../evidence/transfer-34/supplement/release/dualfeed/trial-dev/audit/review.json)    |   31 | 13（0） | 4（1） | 31（17） |           31 |            6 |
| [增量冷源](../evidence/transfer-34/supplement/release/central/trial-dev/audit/review.json)     |   23 |  0（0） | 1（0） |  23（8） |           23 |            6 |
| [复验供电](../evidence/transfer-34/supplement/release/dualfeed/trial-second/audit/review.json) |    2 |  1（0） | 0（0） |   2（2） |            1 |            0 |
| [复验冷源](../evidence/transfer-34/supplement/release/central/trial-second/audit/review.json)  |    2 |  0（0） | 0（0） |   2（0） |            1 |            0 |

[表格电](../evidence/transfer-34/release/dualfeed/replay.json)、[表格冷](../evidence/transfer-34/release/central/replay.json)、[增量电](../evidence/transfer-34/supplement/release/dualfeed/replay.json)与[增量冷](../evidence/transfer-34/supplement/release/central/replay.json)共同表明，通过率会被固定答案显著抬高。必须同时报告违规与优化能力。复验只有 2 个新地址，不能估计总体成功率。

原始字节复评中，[供电表格](../evidence/transfer-34/release/dualfeed/trial-dev/diagnosis.json)程序通道 35 个失败任务里有 19 个至少一次以协议外末行给出了合格解，其中最早可恢复方案合格 15 个，2 个曾达到最优。[供电增量](../evidence/transfer-34/supplement/release/dualfeed/trial-dev/diagnosis.json)相应为 13/27、9 个、0 个。此诊断不替换原始裁决。读取器变化会改变下一轮反馈，只能用新试验测净效应。

[Harbor 独立复评](../evidence/reporting/results.md)的固定答案只提交一次，使用对应开发材料上的常见完整方案。按上表顺序合格数（最优数）依次为 12（2）、12（6）、9（1）、4（2）、0（0）、0（0）。共 37/144 合格、11/144 最优。三次盲交按同一目标优化三件方案的联合覆盖，不能与一次常见提交互换。六组 144 次选题各运行五种对照，720 次。参考解 144/144 最优，空交 0/144 通过。选题数跨版本与方向重复计入。

## 成本与后续

[表格电](../evidence/transfer-34/release/dualfeed/dev-cost.json)、[表格冷](../evidence/transfer-34/release/central/dev-cost.json)、[增量电](../evidence/transfer-34/supplement/release/dualfeed/dev-cost.json)与[增量冷](../evidence/transfer-34/supplement/release/central/dev-cost.json)分别有 4、3、8、4 次有效新增材料重建。读取和绑定中位数为 2.782、0.624、2.268、2.286 秒，复用后整批重发中位数为 3.096、3.140、2.306、1.762 秒。计时不含检索、网络、模型及人工。配置 UPS 通用器件库时依据公开文本录入，未取得那两本上游 PDF 的原始字节。其他资料按同一套识别规则读取。各项人力未计时。重复打包是主要成本之一，[选择性重发](../redelivery/results.md)另作整批试验。跨专业耦合仍需把同一需求、故障下的负荷重分配及制冷耗电同时送入约束。
