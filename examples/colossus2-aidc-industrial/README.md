# Colossus 2 工业级万构件多物理智算中心（AIDC）参考设计

> **工程声明**：`OSINT CONCEPT TWIN · 5420 TULANE RD, MEMPHIS, TN (34.9958623°N, 90.0348722°W) · NOT AS-BUILT`  
> 本示例以公开遥感与行业工程参数为基础，在 TexSys 内核上构建**万构件级（13,150 件）**、**六专业协同**、**多物理场第一性原理闭环校核**的超大规模智算中心工业级参考设计，并由单一事实源（SSOT）同步投影生成六分册多专业设计书、BOM、OpenUSD、IFC4X3 与二维 CAD 图纸。

## 快速重跑

```bash
# 1. 校验 SDL 源模型与项目依赖锁
uv run --locked texsys lock --check -p examples/colossus2-aidc-industrial
uv run --locked texsys check -p examples/colossus2-aidc-industrial

# 2. 一键执行万构件装配 + 7 域多物理求解 + BOM/USD/IFC/DXF/SVG + 六专业设计书生成
uv run --locked python examples/colossus2-aidc-industrial/tools/build_colossus2_industrial.py

# 3. 运行正例/反例回归测试
uv run --locked pytest tests/test_colossus2_industrial.py
```

## 六专业设计书索引（SSOT 自动投影）

- [00-总说明与多物理签核总览](docs/design-book/00-总说明与多物理签核总览.md)
- [01-建筑分册-建筑专业设计书](docs/design-book/01-建筑分册-建筑专业设计书.md)
- [02-结构分册-结构专业设计书](docs/design-book/02-结构分册-结构专业设计书.md)
- [03-给排水分册-给排水与消防专业设计书](docs/design-book/03-给排水分册-给排水与消防专业设计书.md)
- [04-暖通动力分册-暖通与液冷专业设计书](docs/design-book/04-暖通动力分册-暖通与液冷专业设计书.md)
- [05-强电分册-变配电与防雷接地专业设计书](docs/design-book/05-强电分册-变配电与防雷接地专业设计书.md)
- [06-弱电分册-智算网络与智能化专业设计书](docs/design-book/06-弱电分册-智算网络与智能化专业设计书.md)
