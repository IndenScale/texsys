# 公用工程专项试排

[输入](assets/book.json) 包含独立的给水增压、消防水分段、台架自控、输出因果矩阵和双电源转换示例。I-01 的点表决定 C-01 的输入输出角色。E-01 图中的转换开关有两路输入和一条母线输出。图册不表示实际联锁、供电可靠性或消防设计。

```sh
uv run --locked texsys build -p examples/plant-interfaces
uv run --locked --no-sync --with pymupdf==1.26.5 python tools/drafting/print_book.py examples/plant-interfaces/build/plant
```

在工作区根目录执行，图纸及预审记录位于本例 `build/plant`。修改点号、删除供水隔离件或将两电源直接接到同一母线均会触发专项拒绝。
