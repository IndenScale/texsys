# AIDC 10kV 变配电接入与强电辅材协同示例 (`aidc-power-substation`)

本示例展示从 10kV 外电接入、油浸/干式主变压器、防渗隔油槽与卵石防火层、低压总配电柜（含 UFES 主动灭弧与 ACB/MCB 选择性保护）、异形铜排搭接与快插分接、梯级桥架 XLPE 线缆敷设到 800V DC GPU 训练同步脉冲校验的电力域完整工程闭环。

## 常用命令

```bash
uv run --locked texsys check -p examples/aidc-power-substation
uv run --locked texsys power check examples/aidc-power-substation
uv run --locked texsys power build examples/aidc-power-substation --output build/power
```

## 供电关系与工程量

`src/system.sdl.json` 是主接线的唯一编辑位置。母线和负荷使用独立实例。变压器、母排及电缆按连接 ID 对应分析条目，`bindings.equipment` 指向设备实例，电缆使用 `bindings.tray` 指向桥架。长度来自 `parameters.length`。分析场景、并联路数、负荷、短路容量、几何等其余输入仍在 `src/power.study.json`。分析与导出共享解析结果的摘要。设备、桥架、端点或长度无法确定时停止投影。

材料表分别给出并联路数与电缆总延米。此处的电缆模块按 1 m 计质量，每路 20 m、4 路对应 80 m。其他模块只在 PDK 明确提供基准长度时按延米缩放，未提供时保留按件计量。空间模型仍以设备包络为准，未据此推断三维敷设走向。
