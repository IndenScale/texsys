# 工程图符与端口样册

[图例清单](assets/book.json) 分成四页。前两页为工艺水路、阀组、电气和测控，后两页为供回水分界、服务关系、液冷、消防及备用电源接口。符号版本 1.3 共 100 项、227 个端口，线样 27 种。在工作区根目录构建后，`build/plant/plant.dxf` 可作为图块源，`symbols.json` 记录矢量图元，`ports.csv` 列出局部坐标、方向、类别、可选性和参照页码。坐标原点为图块基点，纵坐标向下，写入 CAD 时变号。

```sh
uv run --locked texsys build -p examples/plant-symbols
uv run --locked --no-sync --with pymupdf==1.26.5 python tools/drafting/print_book.py examples/plant-symbols/build/plant
```

参照代码对应[来源索引](../../docs/plant-references.md)的样本图种和表达习惯。`project` 表示独立研究约定。全库独立绘制，无逐项标准符合性声明。测试会对照每个图块的接口和实际可见图形，并验证 CAD 属性读回。

## 本地图符对照册

从 [局部取景与版本指纹](../../docs/evidence/symbol-windows.json) 回查原 PDF。先构建并排印本例，再在具有对应本地原件的工作区运行以下命令。

```sh
uv run --locked --no-sync --with pymupdf==1.26.5 python -m tools.drafting.symbol_proof
uv run --locked --no-sync --with pymupdf==1.26.5 python -m tools.drafting.symbol_proof --check
```

输出 `refs/drawings/symbol-proof.pdf` 与同名 JSON，包含对照页、未取证清单、当前图例和原件整页。每行左侧为原件局部，中间为本例 PDF 的真实出图，右侧说明采用范围与端口。点击局部回查整图，点击目录回到索引。缺原件、摘要或旋转方向不符、图符错页、图层及链接变动会中止复核。原件和含原图的图册留本地，不进入版本库。

`reference_scope` 为 `geometry` 时只借鉴注记中列出的形状要素，`function` 时只对照功能或接管关系，`project` 标记仍缺参照的独立画法。三者均不证明安装状态，不能沿用样本的规格、编号、变送原理或控制参数。
