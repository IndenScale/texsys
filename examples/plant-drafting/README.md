# 并联泵站拓扑排图

三台泵共用进出总管和一段母线。改动 [SDL 实例与接线](src/system.sdl.json) 后，[投影规则](assets/book.json) 按实例展开泵组、阀件、取压点、电机和回路。[人工排版](assets/placement.json) 按位号保存，独立于求解和连线。所有参数均为结构试排，流量与载流量待核。

在工作区根目录执行以下命令。前两行生成三泵站，第三行更改 SDL 台数和连接，在隔离目录验证八泵站。最后两行分别校核泵升压与过滤器压降。输出目录为 `build/plant`、`build/station-8`、`build/station-3-pump` 和 `build/station-3-filter`。

```sh
uv run --locked texsys build -p examples/plant-drafting
uv run --locked --no-sync --with pymupdf==1.26.5 python tools/drafting/print_book.py examples/plant-drafting/build/plant
uv run --locked --no-sync --with pymupdf==1.26.5 python tools/drafting/parallel.py --pumps 8
uv run --locked --no-sync --with pymupdf==1.26.5 python tools/drafting/parallel.py --pumps 3 --differential pump
uv run --locked --no-sync --with pymupdf==1.26.5 python tools/drafting/parallel.py --pumps 3 --differential filter
```

每册含可检索 PDF、SVG、DXF、源模型、设备表与预审记录。八台泵的水路、管仪和配电各两页，同一总管、母线与进线不重复统计。跨页复核应合并所有分段后再计算源连接覆盖。

[规则及输入说明](../../packages/plant-drafting/README.md) · [真实参考页](../../docs/plant-references.md) · [符号与端口](../plant-symbols/README.md) · [液冷接口](../plant-liquid/README.md) · [专项图](../plant-interfaces/README.md)

图册已启用分区引用。`build/plant/locations.csv` 记录每个图上对象的图号、分区和定位点。设备表按标注分栏点击，可追查阀组、工艺支路和对应电机。分幅时，续页分区随新落点重算。

## 分册联查

在仓库根目录执行以下命令，分别生成四个示例，再按[目录声明](../plant-library.toml)编成带书签的矢量联册。产物在 `examples/plant-library.pdf` 和同名 JSON。

```sh
for folder in examples/plant-{drafting,liquid,interfaces,symbols}; do
  uv run --locked texsys build -p "$folder"
  uv run --locked --no-sync --with pymupdf==1.26.5 python tools/drafting/print_book.py "$folder/build/plant"
done
uv run --locked --no-sync --with pymupdf==1.26.5 python -m tools.drafting.issue examples/plant-library.toml
uv run --locked --no-sync --with pymupdf==1.26.5 python -m tools.drafting.issue examples/plant-library.toml --check
uv run --locked --no-sync --with pymupdf==1.26.5 python -m pytest tests/test_drawing_issue.py
```

[组册工具](../../tools/drafting/issue.py)消费成品，不改设计。每一册有独立键，`folder` 指向相对目录，`revision` 必须与图签相同。默认同时验证外部预审 `audit.json` 的输入、检查数和待核项。上面四个演示册只有构建记录，明确设置 `external_audit = false`。每册仍须核对图纸、源模型和附表摘要，重新打印并逐字节核查源 PDF。合册后逐页比较提取文字、渲染像素与全部链接的目标位置。图纸原图左上角图号返回目录。

同一项目的多工况可赋相同的 `family`。此时按图号、图种、对象类型、图上端口、名义连接方向与介质比对。位置、流量和实际反向流动可以不同。点击右下图签可轮换同组同号图。不同组同号图中的同名对象若有反向直连，须在 `[[cases]]` 声明可回查的两侧，保留两种假设。该检查不推断异名对应关系，也不消除未决项。

每组对照含 `title`、`note`，以及 `[cases.left]` 和 `[cases.right]` 两侧。每侧用 `sheet = "册键/图号"`、`focus` 位号、左上原点毫米矩形 `clip` 和短说明 `text`。按 `links = ["起点.端口>终点.端口/介质"]` 校核整页，抽取局部只作定位。可用 `absent` 列出本册图块和连接端点里未出现的位号。若更改端口、局部切断符号或文字、将原未覆盖对象纳入图纸，需更新判读。图中缺项不足以判定现场没有该设备。
