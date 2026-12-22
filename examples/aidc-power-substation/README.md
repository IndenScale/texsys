# AIDC 10kV 变配电接入与强电辅材协同示例 (`aidc-power-substation`)

本示例展示从 10kV 外电接入、油浸/干式主变压器、防渗隔油槽与卵石防火层、低压总配电柜（含 UFES 主动灭弧与 ACB/MCB 选择性保护）、异形铜排搭接与快插分接、梯级桥架 XLPE 线缆敷设到 800V DC GPU 训练同步脉冲校验的电力域完整工程闭环。

## 常用命令

```bash
uv run --locked texsys check -p examples/aidc-power-substation
uv run --locked texsys power check examples/aidc-power-substation
uv run --locked texsys power build examples/aidc-power-substation --output build/power
```
