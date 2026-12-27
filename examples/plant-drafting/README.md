# 并联泵站拓扑排图

三台泵共用进出总管和一段母线。改动 [SDL 实例与接线](src/system.sdl.json) 后，[投影规则](assets/book.json) 按实例展开泵组、阀件、取压点、电机和回路。[人工排版](assets/placement.json) 按位号保存，独立于求解和连线。所有参数均为结构试排，流量与载流量待核。

在工作区根目录执行以下命令。前两行生成三泵站，最后一行仅更改 SDL 台数和连接，在隔离目录验证八泵站。目录分别为本例的 `build/plant` 和 `build/station-8`。

```sh
uv run --locked texsys build -p examples/plant-drafting
uv run --locked --no-sync --with pymupdf==1.26.5 python tools/drafting/print_book.py examples/plant-drafting/build/plant
uv run --locked --no-sync --with pymupdf==1.26.5 python tools/drafting/parallel.py --pumps 8
```

每册含可检索 PDF、SVG、DXF、源模型、设备表与预审记录。八台泵的水路、管仪和配电各两页，同一总管、母线与进线不重复统计。跨页复核应合并所有分段后再计算源连接覆盖。

[规则及输入说明](../../packages/plant-drafting/README.md) · [真实参考页](../../docs/plant-references.md) · [符号与端口](../plant-symbols/README.md) · [液冷接口](../plant-liquid/README.md) · [专项图](../plant-interfaces/README.md)

图册已启用分区引用。`build/plant/locations.csv` 记录每个图上对象的图号、分区和定位点。设备表按标注分栏点击，可追查阀组、工艺支路和对应电机。分幅时，续页分区随新落点重算。
