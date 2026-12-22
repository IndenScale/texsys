# ISO 40ft 高箱模块化 SimReady 方舱 (`aidc-container-iso40`)

本示例展示标准 **ISO 40ft High-Cube（12.192 m × 2.438 m × 2.896 m）** 模块化集装箱 Shell（含 8 枚 ISO 1161 铸钢角件、底盘槽钢纵横梁、Corten-A 波纹外壁、A1 级岩棉防火衬板、顶部 C 型钢吊轨及标准外部水电接口）如何零改动复用给液冷智算（`liquid_cooling_it`）、强电配电（`power_distribution`）与储能电池（`bess_battery`）等不同内构。

## 常用命令

```bash
uv run --locked texsys shell check-container examples/aidc-container-iso40
uv run --locked texsys shell build-container examples/aidc-container-iso40 --output build/container-iso40
uv run --locked texsys shell build-container examples/aidc-container-iso40 --spec src/container-power.spec.json --output build/container-power
```
