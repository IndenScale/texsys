# S2-Hall 高密度双柜改造研究

这个算例回答一个问题。两柜各需 180 kW，任一供电列和任一台 CDU 独立带两柜时，哪些假设允许稳态运行，哪些支路会先失去余量？

[原案](../aidc-row-study/README.md)继续失败。改造案保留柜号、功率目标、场地参数、12 K 温差和 1,600 W 封装挑战，另设 480 V 交流供电、指定型号与上接管布局。原 800 VDC 馈线的容量归属、两种计量边界间的换算与现场改造条件均待核。两套工程各用自己的锁，结果不得相加。

## 运行

在仓库根目录分别执行。生成目录必须尚不存在。复算直接读取同一版项目源、原件与程序。换一套输入时使用另一输出目录，保留旧证据。

```bash
uv run --locked tools/verify_aidc_unit.py --output build/dc05-unit
uv run --locked tools/verify_aidc_unit.py --verify build/dc05-unit
uv run --locked pytest tests/test_aidc_unit.py
```

当前研究预期前两条都返回 `3`。第二条同时应有 `replay=identical`。任何缺件、增件或字节变化都应调查。签发始终关闭。详见[计算与证据契约](../../spec/engineering/16-density-unit.md)。

- 先读 `calculations.md` 与 `report.json`，再用 `trial.json` 复核逐柜、逐段、逐回路和挑战场景。
- 用 `M-01.svg` 看 A3 平面及供液侧纵向投影。用 `unit.ifc` 查几何、阀件、管网和端口。与 `materials.csv`、`points.csv` 和 `feeds.csv` 按位号核对。
- 从 `mdr.json` 看当前欠交与未来义务，从 `change.json` 反查改径后的失效路径，从 `observations.json` 找到每一条候选失效模式的支路和测点。

## 输入与原件

[设计假设](src/design.json)、[厂商摘录](src/catalog.json)、[应交契约](mdr/unit.json)分开维护。原件按摘录中的文件名置于仓库根目录下的 `refs/aidc/2026-12-14/`，不随工程再分发。缺原件时对应项未决，原件摘要不符时判失败。网址可能指向新版，不能据此刷新已复核版本。

厂家样本和通用族不能互相替代。每个参数组在摘录中绑定原文件版本、摘要、页码及表图位置。缺少配套半体、保证曲线、实测或签认时保持空值。[实验记录](../../docs/engineering-poc.md#双柜改造的配流反例)列有首轮结果与限制。
