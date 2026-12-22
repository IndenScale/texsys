# 先确定要回答的工程问题，再选择需要深读的资料

**声明工装在开发组保留 282 道任务，读取从 2,859 次降到 466 次。** 两组前瞻另有 15 道同范围任务，累计 104 次深读中只需 75 次。原件清点与类型检查仍然遍历目录。未请求的专业始终没有合格结论。

[预案](protocol.md) · [依赖关系](../../../tools/environment_factory/targets/requires.toml) · [完整原判](../directory/results.md) · [目标核对](../reporting/requests_report.py) · [冻结方案](../evidence/transfer-40/method.json)

## 有哪些差异

全量对照只取原目录中的六种专业，不包含单独保留的旧题。开发组全部 19 片和两批前瞻 3 片，每片跑 6 个单目标和 1 个多目标。154/154 次同源比较中，原料归属、合同、先行条件、决策及控制一致。冷读另跑 22 次声明和 13 次联动，35/35 次一致。签发任务均继续使用原评估器。新增可执行型号与工程 0 个，按产品新增代码 0/1,117，人工录题 0/1,117。资料选择与通用开发人时未测。

| 开发组 997 组  | 深读请求 | 省略 | 有题组 | 分片任务 | 决策类 |
| -------------- | -------: | ---: | -----: | -------: | -----: |
| 六专业一起     |     2859 |    0 |    439 |     1669 |    764 |
| 声明工装       |      466 | 2393 |    269 |      282 |    262 |
| 硬件配准       |     1505 | 1354 |     14 |       14 |     14 |
| 轮廓排料       |     1053 | 1806 |    227 |      779 |    305 |
| 双路供电       |      301 | 2558 |     95 |      260 |     63 |
| 冷源           |      301 | 2558 |     73 |      167 |     66 |
| 泵组与供电联动 |      301 | 2558 |     73 |      167 |     66 |

[首批](../evidence/transfer-40/same/first.json) 34 组中 7 组有专业题，共 9 题。声明读 15 次，联动读 16 次。[二批](../evidence/transfer-40/same/second.json) 86 组中 11 组有专业题，共 15 题。声明读 60 次，联动读 13 次。配准和轮廓两批均无题。单项目标的读数不能相加当作多目标读取量。联动包含双路和冷源两项先验计算，原件只读一遍。

## 成本

[开发冷读](../evidence/transfer-40/cold/dev.json)按分片执行秒数求和，声明 115.00 秒，联动 422.54 秒。前者覆盖 997 组，后者在含出版物的 10 个分片上执行，覆盖 550 组。前瞻首批声明和联动分别为 5.29、7.12 秒，二批为 9.03、15.00 秒。未计命令初始化，也未根据这些不同产出计算加速比。

七个固定增量对，追加和损坏后重建均与冷读一致。每次追加两项请求复用一项。[开发组](../evidence/transfer-40/cost/dev.json)按既有键盘说明、同名复核、公告设备顺序，追加分别为 1.494、1.027、2.029 秒。[首批](../evidence/transfer-40/cost/first.json)键盘、运营商分别为 0.716 和 0.885 秒，[二批](../evidence/transfer-40/cost/second.json)分别为 0.802 和 1.542 秒。每类只测一个追加事件。

## 复跑

在仓库根目录指定分组原件目录 `RAW`、新输出位置 `OUT`、包外记录的构建回执 `RECEIPT`。只需联合问题时，改用 `--target joint`。同时请求多项时重复指定 `--target`。

```sh
envdir=tools/environment_factory/collection
entry=tools/environment_factory/targets/focus.py
uv run --locked --project "$envdir" python -B -I "$entry" plan "$RAW" --target declared
uv run --locked --project "$envdir" python -B -I "$entry" build "$RAW" "$OUT" --target declared
uv run --locked --project "$envdir" python -B -I "$entry" verify "$RAW" "$OUT" --expect "$RECEIPT" --rebuild
uv run --locked --project "$envdir" python -B -I "$entry" score "$RAW" "$OUT" "$TASK" "$DESIGN" --expect "$RECEIPT"
```
