# 单条反例离线复评

选择正在修复的一个行为。一个命令只读该反例、同题正例和既有下界证书，直接调用对应的工程评估器和独立算法。无需调用模型、构建镜像、重新读取厂商信息或遍历数据集。

```bash
uv run --locked --project tools/environment_factory/collection python -B -I benchmarks/transfer/counterexamples/replay.py --case normal_only
```

| 参数                                                                  | 如果省掉判据                 | 保留判据后的结果                           | 证据类型                                                 |
| --------------------------------------------------------------------- | ---------------------------- | ------------------------------------------ | -------------------------------------------------------- |
| [normal_only](../evidence/counterexamples/normal_only.json)           | 常态供电无缺口               | 三个单区退出工况都缺电                     | [第 39 轮](../coupling/results.md)直接回答第 3 次提交    |
| [ignore_auxiliary](../evidence/counterexamples/ignore_auxiliary.json) | 忽略水泵可通过全部切换       | 每个退出工况都差 33,114 W                  | 同轮策略对照                                             |
| [time_only](../evidence/counterexamples/time_only.json)               | 74 个周期在 78 个周期以内    | 第 16、34 号键互换不能识别，按零起始编号   | [第 37 轮](../registration/response_faults.py)单动作删除 |
| [no_change_cost](../evidence/counterexamples/no_change_cost.json)     | 73 次检测未超限              | 另有 27 次换挡，总计 100 个周期            | 同轮顺序扰动                                             |
| [single_end](../evidence/counterexamples/single_end.json)             | 只扣一个逻辑端口可达下界 800 | 平面 B 同组退出后剩余 0 Gb/s，要求至少 100 | [第 43 轮](../fabrics/results.md)约束削弱对照            |

每对记录分别运行硬判据、下界和独立计算。正例必须合格且达到已证下界，反例必须触发工程判据且无品质分。两个硬裁决摘要都须与历史一致。弱对照只用来证明反例能区分判据。已知模型原始答复的请求、响应摘要、动作、反馈和原程序归档标识保存在对应文件里。其余四对没有模型行为。这是按已知失败有意选取的集合，无法估计总体错误率。

- 单个判据修复先用局部反例。例如共享端口只需[两种库存、两张表](../fabrics/test_faults.py)就能暴露误放。需要检查任务绑定与历史反馈时再选用上表。只有在修改共用封装时才建议用 `--all`。
- 换评估器版本后可加 `--rebind`。使用同一事实、要求、动作、证明内容，重新绑定本地评估器和证明方法，重新核下界。新旧合同、证书及裁决摘要并列，原记录不改写。输入不兼容、证明失效或失去预期区分时命令失败。该选项只能检验已存动作，不推断模型会如何适应新反馈。
- 复建来源时运行同一命令，将末尾的 `replay.py --case normal_only` 换为 `rebuild.py`，核对 [原始回执](rebuild.py)及 `build/engineering` 中四个开发档案。按档案内精确路径读取普通数据成员，不执行包内代码。指定 `--out` 只写全新目录。五组输入连同[摘要清单](../evidence/counterexamples/manifest.json)共 24,916 字节。包含两组使用同一键盘任务的反例。合计 4 个不同任务，没有新增产品。
