# 梅诺卡 ME-1 照明配电复核

研究对象为西班牙梅诺卡岛 Maó 至 Alaior 公路改造招标合并设计的六座照明控制柜、十二条配电回路。资料由 Consell Insular de Menorca 公布。采用设计阶段文件，不能据此认定现场已按图施工。

## 原始证据

- [附件 13 电气计算](https://www.cime.es/documents/documents/860docpub.pdf#page=80) 的 PDF 第 46–48 页为公式，第 80–91 页为逐段结果。每页对应一条回路。计算书作为复算基准，相互冲突时不赋予其施工优先权。
- [图 11.3](https://www.cime.es/documents/documents/868docpub.pdf#page=21) 的 PDF 第 21–22 页为配电柜单线图，第 23–25 页为线路单线图。逐路径人工读图记录在 `research/drawings.csv`。起点后的每一项依次给出终点和米数，线号从首段顺增，同号分支分别记录。C51 的无标号方框用本地标识 Junction，C32 的 13 按图保留。按回路隔离重复节点名。
- [合并工程量表](https://www.cime.es/documents/documents/879docpub.pdf#page=80) 的 PDF 第 80–88 页中，按路口分组顺序和柜号核对照明部分的 GG31450V 和 MEJ.EL.0060 两个分项，排除控制回路同名电缆。`research/schedules.csv` 单独记录两项页码、柜表、灯具铭牌及图例系数。米数可能包含预留和施工口径差异。GG31450V 为 RZ1，计算书指定 RV-K，比较只用于发现差异。
- 本次边界从各柜照明出线至各受电节点。柜内控制、道路土建、地理坐标、接地施工和现场变更签证不在此样本内。线路长度按电气段计，不能把同沟电缆长度相加当成沟长。

将三份 PDF 按原文件名置于同一目录。下列命令核对文件摘要，并以 Poppler 重新抽取输入和独立观测量。图形图纸与工程量表的人工读数需对照原页复核，摘要仅确认版本。原件无需入库。

```sh
uv run --locked python examples/menorca-me1/research/extract.py /path/to/pdfs
uv run --locked python examples/menorca-me1/research/probe.py
```

## 原版对照

`research/baseline.json` 在 TexSys `529d1acc106362ea9256ac855dd272f91e838b94` 实测。以同一回路为单位，分别测纯拓扑、直接带长度的连接、独立电缆实例，均经历文本往返和正式结构、语义检查。后两项只考察长度。再交换不同父节点的两个叶节点，另移除一个网成员。测量语义差异工具的报告能力，原始文件仍保留变化。这些探针不构成整个语言的覆盖率。
