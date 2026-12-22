# 加宽预制模块化数据中心方舱 (`aidc-container-wide`)

本示例展示 **12.2 m × 3.2 m × 3.4 m 加宽预制方舱**（含 300 mm 架空地板静压箱、双侧宽裕检修通道、A1 级岩棉防火衬板与重载顶部管廊）复用给液冷智算（`liquid_cooling_it`）、巴拿马电源（`panama_power`）与风冷机房（`air_cooling_it`）的完整 SimReady OpenUSD（含外壳/内构双 Payload 与 `cutaway_internal` 剖切变体）、IFC4X3 与实件 BOM 闭环。

## 常用命令

```bash
uv run --locked texsys shell check-container examples/aidc-container-wide
uv run --locked texsys shell build-container examples/aidc-container-wide --output build/container-wide
uv run --locked texsys shell build-container examples/aidc-container-wide --spec src/container-panama.spec.json --output build/container-panama
```
