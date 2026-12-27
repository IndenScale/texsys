# 双回路液冷端口核对

[SDL 模型](src/system.sdl.json) 投影两台机柜、四台 CDU 与四对独立的设施接口。仅取设备原型的流体端口。测试逐项核对 [CDU 模块](../../packages/hvac-equipment/src/library/modules/coolant-distribution-unit/module.toml) 和 [机柜模块](../../packages/hvac-equipment/src/library/modules/liquid-cooled-rack/module.toml) 中的端口名、方向及类型。这里未引入模块行为、容量、功耗、空气侧或现场配管。

```sh
uv run --locked texsys build -p examples/plant-liquid
uv run --locked --no-sync --with pymupdf==1.26.5 python tools/drafting/print_book.py examples/plant-liquid/build/plant
```

在工作区根目录执行，查看本例 `build/plant/plant.pdf` 及 `plant.dxf`。设施侧止于换热面，技术侧按机柜的 A、B 端口回到各自 CDU。保持所有接口连通但交换 A、B 回液端时，`LIQUID.PORT` 必须拒绝出图。
