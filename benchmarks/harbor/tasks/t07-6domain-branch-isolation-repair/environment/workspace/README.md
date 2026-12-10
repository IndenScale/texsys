# AIDC 六域全套校核与签核卷宗示例

本示例将六大基础检查域（`GRC`、`EEO-RC`、`SRC`、`FRC`、`TRC`、`TSRC`）、跨专业调试与消防就绪检查（`signoff-readiness-study`）以及 `ocp-standards` 合规报告串联为单一可锁定的 `texsys` 工程，并通过 [signoff.deck.json](src/signoff.deck.json) 封存为可离线验签的 `.txdeck` 签核卷宗。

## 运行命令

```bash
uv run --locked texsys lock -p examples/aidc-6domain-signoff
uv run --locked texsys check -p examples/aidc-6domain-signoff
uv run --locked texsys build -p examples/aidc-6domain-signoff
uv run --locked texsys signoff pack -p examples/aidc-6domain-signoff --archive
```

## 18 到 17 支路隔离热赤字对比工况

[frc-18to17-branch-deficit.json](src/frc-18to17-branch-deficit.json) 将 `120 kW`（其中 `108 kW` 为液冷热负荷）机柜从 `18` 条支路在线隔离至 `17` 条支路，使 `ORv3 BMQC` 单支路流量超过 `9.0 L/min` 上限并导出精确的 `3.96 kW` 热赤字：

```bash
uv run --locked texsys build --target frc-branch-isolation-case -p examples/aidc-6domain-signoff
```
