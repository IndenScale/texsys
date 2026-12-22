# 合并资料能否保持每道工程题的约束和原判

**来自 22 个分片的 1,693 条专业任务记录，按原始义务合并为 1,254 份合同，交付 14 个 Harbor 包。** 同一范围内只送评每类的一个代表，三个阶段一共 800 次。第二批有三类在此前已出现，跨阶段去重后为 797 个范围内代表。部分声明与配准任务使用相同决策空间，工作范围不同，不能据此增加工程覆盖。

[预案](protocol.md) · [开封前的复评修订](replay.md) · [目录来源](../directory/results.md) · [复验程序](../reporting/editions.py) · [最小联动反例](../evidence/transfer-42/composition.json)

## 合同到发行

组数按原始目录计。材料指某个问题的输入。同一资料可支持多个专业。完整列另扣原目录存在其他运行错误的组。旧入口 532 道兼容题仍从原索引读取，单独保留。合并发行没有增加产品或新工程。全部专业任务沿用已有评估器，产品专用脚本与手工填题均为 0/1,117。人工资料选择和通用开发工时未测。

| 阶段                                        |  组 | 有材料组 | 有题组 | 完整 | 专业材料 | 分片题 | 合同 | 范围内代表 | 按评估器与决策再去重 | 编译复核及打包秒数 |
| ------------------------------------------- | --: | -------: | -----: | ---: | -------: | -----: | ---: | ---------: | -------------------: | -----------------: |
| [开发](../evidence/transfer-42/dev.json)    | 997 |      494 |    439 |  411 |     1341 |   1669 | 1230 |        776 |                  764 |             209.96 |
| [首次](../evidence/transfer-42/first.json)  |  34 |       10 |      7 |    7 |       12 |      9 |    9 |          9 |                    9 |               8.05 |
| [二次](../evidence/transfer-42/second.json) |  86 |       15 |     11 |   11 |       19 |     15 |   15 |         15 |                   15 |               9.50 |

| 专业 | 开发合同 | 开发代表 | 首次代表 | 二次代表 | 跨阶段不同代表 | 可重放的历史有效提交次数 |
| ---- | -------: | -------: | -------: | -------: | -------------: | -----------------------: |
| 声明 |      282 |      262 |        6 |        9 |            277 |                      192 |
| 配准 |       14 |       14 |        0 |        0 |             14 |                       24 |
| 轮廓 |      433 |      305 |        0 |        0 |            305 |                      277 |
| 双路 |      229 |       63 |        1 |        2 |             65 |                      146 |
| 冷源 |      136 |       66 |        1 |        2 |             68 |                      225 |
| 联动 |      136 |       66 |        1 |        2 |             68 |                      136 |

## 历史提交能回答什么

按 [15 份历史回执](../evidence/transfer-42/replay/method.json)核验 475 个既有代表及两种动作通道。没有新推理。检查原动作、合同、公开观察、原反馈和可评分字段，先在旧题重现，再由新题绑定的评估器判定。动作无效、无同源任务、没有可比的历史观察分别保留。

- [开发](../evidence/transfer-42/replay/dev.json) 776 道中 225 道有相同主来源和范围，156 道同原件，56 道只在其他原料上有相同可见问题，339 道无历史。共有 419 道含有效提交，另 18 道有历史但没有可评分动作。996 次有效提交，1,492 次协议错误，复评 4.98 秒。
- [首次](../evidence/transfer-42/replay/first.json) 9 道均无匹配历史。[二次](../evidence/transfer-42/replay/second.json) 15 道中冷源、联动各有 1 道匹配其他材料的可见问题，冷源 3 次和联动 1 次有效提交，8 次协议错误，另外 13 道无历史。两批分别用时 0.16 和 0.29 秒。24 道中 22 道没有可以迁移的轨迹，24 道均无本次新推理成绩。
- 1,000 次有效提交的约束裁决、品质与反馈差异 0 次。1,500 次协议错误没有获得分数。相同历史提交的不同用途不能计作新增 Agent 实验。冷源和联动的匹配来自其他材料，不能推断新题上的反馈学习或泛化能力。

## 首个留出联动缺口

[开发原判](../evidence/transfer-42/dev-duties.json)中 137 项冷源义务里 1 项前置证据不足，111 项组合可用，25 项需要增加代价。[首次](../evidence/transfer-42/first-duties.json)一项可保留，[二次](../evidence/transfer-42/second-duties.json)两项中仅一项可保留。分别求得最优再拼接，139 组完整前置中有 26 组在所检切换条件下不能供给全部负荷。

[反例](../evidence/transfer-42/composition.json)用 10,128 字节保留问题、原合同、最优性证书及一对设计。三个失效区原配置为 41、42、42 个供电单元。额外泵功率 494,452 W，三种泵接入方式在常态均可行，失去 B 或 C 区时分别缺 344,452 W。第一区增加一个单元后，原判据、独立最大流和下界复核均通过。这个反例取自独立求解器组合，没有把它算作模型提交。仅适用于[固定容量和切换条件](../coupling/results.md)。

```sh
folder=benchmarks/transfer
uv run --locked --project tools/environment_factory/collection python -B -I "$folder/edition/capacity_replay.py" --pair "$folder/evidence/transfer-42/composition.json" --pin sha256:71c2b568854b09f53e8b9e3f0ee489c118c540dd65df739ee9b9ddb73e076536
```

去掉 `--pair` 和 `--pin` 可以从两批发行包重新提取首个符合条件的反例。命令只读普通数据文件。

## 复建和验证

准备[目录构建](../directory/results.md)的原件、输出和独立回执。每个分片重复传一组 `--source`。先以 `freeze` 获得 `METHOD`，再把 `build` 的返回值在输出树以外保管为 `PIN`。签发和验证分别使用同一组材料。打包仅对有代表题的范围产生文件。实验交付物为 `build/engineering/texsys-harbor-v42-专业-library-阶段.tar.gz`，以[原发行清单](../evidence/transfer-42/bundles)为准。

```sh
envdir=tools/environment_factory/collection
entry=tools/environment_factory/edition/edition.py
uv run --locked --project "$envdir" python -B -I "$entry" freeze
uv run --locked --project "$envdir" python -B -I "$entry" build "$OUT" --method "$METHOD" --source part "$RAW" "$BUILD" "$RECEIPT"
uv run --locked --project "$envdir" python -B -I "$entry" verify "$OUT" --expect "$PIN" --source part "$RAW" "$BUILD" "$RECEIPT"
uv run --locked --project "$envdir" python -B -I "$entry" pack "$OUT" "$PACKS" --expect "$PIN"
```
