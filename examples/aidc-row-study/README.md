# 单排液冷机柜扩容复核

两柜从各 135 kW 升至持续 180 kW，所有阶段保留同一场地、3600 kW 馈线、2N 供电及 N+1 制冷要求。当前联合修复的工程结论是 **fail**。它能通过限定范围的网络筛查，现有设备、单一供电和单一 CDU 路径无法满足整排验收。

从仓库根目录运行。输出目录须未占用，第二条命令和第三条命令在此版本都应返回 1。

```bash
uv run --locked tools/sync_locks.py --include-harbor --check
uv run --locked tools/verify_aidc_row.py --output build/row-review
uv run --locked tools/verify_aidc_row.py --verify build/row-review
```

先看 `report.json` 的 `cases.joint`，再看 `joint/` 下的文件。复算输出 `replay=identical` 表示所有文件的相对路径和字节都与重算结果一致。它保留原工程结论，不会签字。若输入或已有证据发生变化，回放给出变化文件并返回 3。

| 要复核的问题                                 | 证据文件                                          |
| -------------------------------------------- | ------------------------------------------------- |
| 负荷、线路、额定值、场地和对象身份           | `design.json`、`screen.json`、`strict.json`       |
| 两节点恒功率解析根、支路供液、热平衡与残差   | `reference.json`                                  |
| 机柜型号、试配路径、控制和结构缺口、参数出处 | `assembly.json`、`substitutions.json`、`bom.json` |
| 管路几何、阻损、支承、净距、交流试配与变更   | `geometry.json`                                   |
| 一次和二次水路的接液声明、仿真值与缺项       | `wetted.json`、`bom.json`                         |
| 单点退出、联络管反流、剩余流量               | `outages.json`                                    |
| 故障时序、逐柜量值和独立解析复核             | `faults.json`、`event-reference.json`             |
| 单次测量脉冲、两种控制增益与其他 26 组一致性 | `gain-control.json`                               |
| 两支阀隔离、压力波、端面轴力与楼面荷载       | `surge.json`、`floor.json`                        |
| 本排所需有限元和 CFD 的载荷、适用域与缺项    | `specialties.json`                                |
| 计算示意与单向观察模型                       | `schematic.svg`、`row.usda`、`visual.json`        |

[失效与恢复试验](../../spec/engineering/06-row-faults.md)给出控制律、流向、功率和能量复核方法。基线、联合修复和恢复工况各自重算 27 组。其余工况因上游校核未过而保留空轨迹。控制参数及测试设备均为合成条件。

[压力波与荷载边界](../../spec/engineering/08-row-transients-and-loads.md)说明单独的托盘标定回归和整排支阀试验。重跑范围、门禁和补证步骤见[单排工程规范](../../spec/engineering/04-aidc-row.md)。原始 T04 反例按独立入口重跑，不能把这里新增的试验阀位套回原始算例。

每个工况的 `air-input.json` 给出逐柜分热、放置及局部空气域。[空气侧启动试算](../../spec/engineering/10-row-air-trial.md)提供独立的三档网格、三档时间步、反流温度及压力校正对照。用 `uv run --locked tools/review_row_air.py --row build/row-review --output build/air-startup` 重算，改用 `--verify build/air-startup` 回读原始场。当前缺现场风量与回风边界，试算返回 3。
