# 观测范围与交叉核对

首轮开发用 5.1 版 92 份清单，进入网络设计的 49 份多节点配置里有 1 份被初版日志核对拒绝。该版本的结果单独存档。这里说明在打开 6.0 和 6.1 的首次结果前做的唯一范围修订。

[HPE 提交的配置](https://github.com/mlcommons/training_results_v5.1/blob/441d65f4445cd59687466533fd9f55399136e7a4/HPE/systems/HPE-Cray-XD670-H200-SXM5-141GB_n8_25.09.json#L5)声明 8 个节点。[其公开运行脚本](https://github.com/mlcommons/training_results_v5.1/blob/441d65f4445cd59687466533fd9f55399136e7a4/HPE/benchmarks/llama3_8b/implementations/nemo-x86_64/run.sub#L411-L413)相邻输出作业分配和硬件探针。脚本用 `SLURM_JOB_NUM_NODES` 与 `SLURM_JOB_NODELIST` 记录申请到的规模，探针却由限定一个节点、一个任务的 [srun](https://slurm.schedmd.com/srun.html) 启动。[同次日志](https://github.com/mlcommons/training_results_v5.1/blob/441d65f4445cd59687466533fd9f55399136e7a4/HPE/results/HPE-Cray-XD670-H200-SXM5-141GB_n8_25.09/llama31_8b/result_1.txt#L4-L7)里的分配和节点清单均为 8，硬件观测的节点数为 1。直接按字段同名合并会拒绝一份内部可解释的清单。不能据此断定八台设备完全同构。

- 对有相同字段结构的日志，以 [python-hostlist](https://pypi.org/project/python-hostlist/) 展开有限节点清单，核对无重复、分配数与有效节点数。只存储行号、数量、来源摘要和处置。分配头字段有歧义、节点数冲突或多条有效观测相互矛盾时暂停，不根据主机名猜测配置。
- 仅在分配头与硬件行相邻、两者之间可核对实际的单节点调用及输出、分配规模与提交相符时把单节点读数限定为探针局部值。计数不符、混合硬件或明显不同的型号继续隔离，未给出的设备身份保持未核定。对芯片标识、平台型号和别名分开核对。数量相符仍可能属于不同型号。不会把进程数、分布式并行度或作业数当成机器数。
- 第一终点仍为所提交清单上的**研究性**端点配置任务。单独报告声明、可对照的作业数量、型号严格相符、同域冲突及未决。分配头的格式来自开发材料，不能推断其他提交者都用了同一个脚本。公开声明和日志来自同一发布，行政签核、现场证明和设备来源独立性均缺失。
