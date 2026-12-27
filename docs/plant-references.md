# 原理图样本与制图依据

对应 DC09、GAP-18 和 GAP-19。观察对象是画法和可读性。实际装机和商汤现场接线另行取证。厂商参考方案、公开招标图、实训图与竣工图不能混用。

[来源与逐页特征](evidence/plant-sources.json) · [测量结果](evidence/plant-observations.json)

## 样本与用途

页码从原 PDF 的第一页起算。原件和本机合册留在忽略目录。校验值锁定原件版本，发布页更新不能自动改变校准数据。无分发权的图形不嵌入符号库。

| 文献与页序 | 类型 | 可复用的观察 |
| --- | --- | --- |
| [施耐德 RD110](https://download.se.com/files?p_Doc_Ref=RD110DSR0&p_File_Name=RD110DSR3-GB300.pdf&p_enDocType=Application+Notes) 2、3 | 数据中心功能与冷源流程 | 供电方块按层级展开，冷量边界与设施侧管道分别表达 |
| [维谛 SL-70618](https://www.vertiv.com/48ef40/globalassets/products/thermal-management/high-density-solutions/liebert-xdu1350-coolant-distribution-unit-application-and-planning-guide-sl-70618.pdf) 41 | CDU 管路、仪表 | 两侧流体隔离，换热器和三支泵组并列，取样点靠近被测管段 |
| [施耐德 Galaxy VL](https://productinfo.se.com/galaxyvl_ul/990-91399-galaxy-vl-technical-specifications-for-ul/English/) 12、13 | 电气一次 | 公共母线与独立旁路分开，重复单元在同侧排列 |
| 本机冷站水系统 06 第 1 页 | 暖通水路 | 总管与支管正交，同功能设备成组，避免以文件名识别图号 |
| [西校区冷冻水施工图](https://www.atu.edu/purchasing/ATU%20West%20Campus%20Chilled%20Water%20Loop.pdf) 19、22、23 | 冷站管路与自控 | 冷却水和冷冻水分区。M501 网络与运行说明相邻，M502 按被控设备归拢信号 |
| [广西车间](https://obs.gcy.zfcg.gxzf.gov.cn/guangxi-gov-open-doc/1024FPA/450206/10011670331/202512/1d37f6e7-8467-4604-abe8-64f305eeb27c.pdf) 80 | 车间配电 | 回路编号对应设备与用电信息，预留回路另列 |
| [泰安工业项目](https://smzj.taian.gov.cn/module/download/downfile.jsp?classid=0&filename=6531f010d47049e2aa0cf4fd94cb4b56.pdf) 69、71 | 工艺流程 | 设备轮廓、分支汇合与来去向 |
| [水厂改造](https://dec.alaska.gov/media/16136/tuntutuliak-wtp-improvements-july-2011-design-drawing.pdf) 26、27 | 动力与仪表 | 分路表与一次图、过程管线与仪表连接各有独立表达 |
| [RD48](https://download.se.com/files?p_Doc_Ref=RD48DSR0_EN&p_File_Name=Modular+Data+Center+AI+Reference+Design+EU+Final.pdf&p_enDocType=Application+Notes) 2、3，[水处理招标图](https://www.waterboards.ca.gov/rwqcb6/water_issues/projects/pge/docs/pge%20012912%20letter%20sec%202b.pdf) 51，[广州](https://www.thnet.gov.cn/thxxw/gcjsxmzbtb/201809/564b38690d5e424e8254a757161f5667/files/cb9db5fc3fe74a6e87614db9c8a7a79d.pdf) 22，[河南受电典设](https://oss.jiaozuo.gov.cn/jiaozuo_wuzhixian/uploads/file/20230726/20230726080523_355.pdf) 48 | 外部对照 | 模块化、扫描、倒置、图文混排。观察过缩略图，不作为未见盲测 |

## 规则边界

- [GB/T 4728.7](https://std.samr.gov.cn/gb/search/gbDetailed?id=EB58F4DA9044B2A2E05397BE0A0A7D33)、[IEC 60617](https://webstore.iec.ch/en/publication/2723) 用于区分电气开关、控制和保护的符号类别。[IEC 61082-1](https://webstore.iec.ch/en/publication/4469) 对应文件表达。一次图上保留回路、连接和设备身份。
- [GB/T 2625](https://std.samr.gov.cn/gb/search/gbDetailed?id=71F772D79B7DD3A7E05397BE0A0AB82A)、[HG/T 20505 的工程引用](https://swj.beijing.gov.cn/zwgk/ztb/zbjg/201912/P020191223715395968955.pdf#page=73)、[ANSI/ISA-5.1](https://www.isa.org/standard/isa-5-1) 和 [IEC 62424](https://webstore.iec.ch/en/publication/25442) 提供仪表标识、测量控制和数据交换的分工依据。建模区分取样、信号和执行接口。
- [ISO 10628-1](https://www.iso.org/standard/51840.html)、[ISO 10628-2](https://www.iso.org/standard/51841.html)、[国家数字标准馆 SH/T 3101 条目](https://www.ndls.org.cn/standard/index?draftman=%E5%BD%AD%E9%A2%96) 分别用于流程图分类、图例和专业符号研究。暖通水系统另参照 [GB/T 50114 的建设标准目录](https://ghzrzyw.beijing.gov.cn/zhengwuxinxi/zcwj/qtwj/202410/P020230526417464982329.pdf#page=159) 与上述设计图。
- 公开范围、目录及工程引用只证明标准主题。没有以目录替代全文或复制受限图库。符号按观察到的工程功能独立重绘，线宽、间距、信息密度及判据均为本项目研究规则，不可宣称逐条标准符合性。签发前须按适用版本及设计院图例复核。

## 离线核验

在有权使用本地原件的环境执行。加 `--local-book` 在 `refs/drawings/atlas.pdf` 组合所选页。每页页眉及书签给出来源与页序。显式加 `--record` 才能改写测量记录。

```sh
uv run --locked --no-sync --with pymupdf==1.26.5 python tools/drafting/samples.py
```

最长边统一缩放到 1200 像素，统计灰度小于 192 的像素比例和 16 × 12 网格的非空格数。另存原生文字段、矢量路径与线宽中位数。整页文字、图签、彩底和扫描噪声也计入，密度仅作极端稀疏或拥挤的筛查。观察样本不用于推导图中设备是否齐备。位图或少量图框文字不能证明主体可机器审查。
