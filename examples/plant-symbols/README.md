# 工程图符与端口样册

[图例清单](assets/book.json) 将水路、液冷、电气、仪表和控制图形分成两页。在工作区根目录构建后，`build/plant/plant.dxf` 可作为图块源，`symbols.json` 记录矢量图元，`ports.csv` 列出局部坐标、方向、类别、可选性和参照页码。坐标原点为图块基点，纵坐标向下，写入 CAD 时变号。

```sh
uv run --locked texsys build -p examples/plant-symbols
uv run --locked --no-sync --with pymupdf==1.26.5 python tools/drafting/print_book.py examples/plant-symbols/build/plant
```

参照代码对应[来源索引](../../docs/plant-references.md)的样本图种和表达习惯。`project` 表示独立研究约定。全库独立绘制，无逐项标准符合性声明。测试会对照每个图块的接口和实际可见图形，并验证 CAD 属性读回。
