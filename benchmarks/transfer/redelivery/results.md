# 重发一份新资料，代价由什么决定

[前瞻组](../evidence/transfer-36/unseen.json)的 17 次成对复原均与全量冷建一致。原流程和选择性签发都先验证旧发行及全部输入，再落地完整目录。后者的 639 个代表题实例中，627 个直接沿用，12 个重新生成。复用单位是一次重发中的代表题，不是新增产品。

## 计时结果

| 原料与用途                                                         | 配对数 | 原增量总秒 | 新增量总秒 | 原中位秒 | 新中位秒 | 下降次数 |
| ------------------------------------------------------------------ | -----: | ---------: | ---------: | -------: | -------: | -------: |
| [已见八组](../evidence/transfer-36/groups.json)                    |     62 |    337.064 |    141.161 |   2.6328 |   1.1497 |       62 |
| [第一批新板件](../evidence/transfer-36/cost/board-first-new.json)  |      7 |     34.188 |     14.344 |   4.7806 |   2.0404 |        7 |
| [第二批新板件](../evidence/transfer-36/cost/board-second-new.json) |      6 |      4.237 |      1.672 |   0.7140 |   0.2866 |        6 |
| [新增 IT 热负荷](../evidence/transfer-36/cost/heat-phrase.json)    |      2 |      0.231 |      0.170 |   0.1156 |   0.0852 |        2 |
| [新增供电负荷](../evidence/transfer-36/cost/power-phrase.json)     |      2 |      0.233 |      0.206 |   0.1166 |   0.1028 |        1 |
| 前瞻合计                                                           |     17 |     38.890 |     16.392 |   0.7230 |   0.2889 |       16 |
| [全体](../evidence/transfer-36/cost)                               |     79 |    375.953 |    157.553 |   2.5919 |   1.1305 |       78 |

总计按原始秒数相加。两组设备表格未读得可发题内容，[热侧](../evidence/transfer-36/cost/heat-site.json)及[电侧](../evidence/transfer-36/cost/power-site.json)各保留空记录。已见八组的冷建含键盘板件、冷源与两个 IT 负荷方向，前瞻组的键盘底本用第三十五轮已登记的旧版排料。负荷题取自同批文件，两类丢失来自同一篇时不构成两份独立外部资料。

时间为 Mac Studio 同机有其他计算负荷时的壁钟。42 次先跑新流程，37 次先跑旧流程。唯一次更慢的[供电事件](../evidence/transfer-36/cost/power-phrase.json)从 0.106440 增至 0.116714 秒。没有人工按产品填参或写代码。登记、设备准备和通用开发工时未计。时间不含下载、首次资料识别、模型采样与容器作答。对 79 次中 79 次冷建、标准重发和选择性重发，目录内容、权限、来源、去重、判定与证明承诺一致。新设备或产品覆盖增长为 0。

## 重算与缺陷

初版 36.0 在多义务场景遇到内存元组与反序列化列表直接比较，触发阻断。保留[旧方法](../evidence/transfer-36/pilot/method.json)、[首组结果](../evidence/transfer-36/pilot/board-dev.json)和[版本差异](history/36.0.0.patch)。修订只在规范序列化字节上比较。修改内容、权限、地址、模型依赖、代表题或旧目录均重新核验。检测到错误则拒绝发布。

[登记与分层](protocol.md)固定抽样规则。[原流程](standard.py)、[修改入口](../../../tools/environment_factory/redelivery/selective.py)、[测量程序](measure.py)与[锁定摘要](../evidence/transfer-36/method.json)可核对，完整历史目录包含原始题包时可在新输出根复算。以下命令用本轮目录变量 `ROOT` 指定该试验的工作位置，保留同级的来源和原发行。已存在的计时回执不可覆盖。

```bash
uv run --locked --project tools/environment_factory/time_series python -B -I benchmarks/transfer/redelivery/measure.py "$ROOT" groups --policy sha256:0bef438ee18cdd5883a00d4078f45e61d14e548f85a391d1242b8e942c4f58fb
uv run --locked --project tools/environment_factory/time_series python -B -I benchmarks/transfer/redelivery/measure.py "$ROOT" unseen --policy sha256:0bef438ee18cdd5883a00d4078f45e61d14e548f85a391d1242b8e942c4f58fb --pin sha256:7fb6349461ab1baa2c6c3a63deb1575ccad6404a84448ca8209ce87fa5098f4d
```

## 跨任务复验

按[补充登记](extension.md)从不同阶段各自抽取资料。[冻结明细](../evidence/transfer-36/extension.json)绑定 [53 次操作](reapply.py)与原发行。排料按板件撤回，工装按归一名称成组撤回，一次可能涉及多道题。两种重发结果与冷建、原发行均相同，53/53 次选择性重发墙钟更短。名称间可能共享一块板，两类工装也可能来自同一份声明。

| 对象                                                             | 成对操作 | 原增量总秒 | 选择性总秒 | 原中位秒 | 选择性中位秒 |
| ---------------------------------------------------------------- | -------: | ---------: | ---------: | -------: | -----------: |
| [单板排料](../evidence/transfer-36/extension/clearance-dev.json) |       19 |    155.405 |     65.815 |   5.8218 |       2.3546 |
| [声明工装](../evidence/transfer-36/extension/declared-dev.json)  |       27 |    213.477 |     92.829 |   5.3090 |       2.1670 |
| [配对工装](../evidence/transfer-36/extension/paired-dev.json)    |        7 |      8.394 |      3.391 |   1.2273 |       0.4989 |

这里计入校验、求解和完整发布，复用已绑定的观测。原件获取、原生读取、人工选材与开发工时另计。每一行的链接为开发组，另外两组由冻结明细的同名前缀查找。
