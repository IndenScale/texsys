# 机房级架构、冷却与电气联合资料的迁移

上一组[设备目录试验](../interchange/results.md)能批量判定占位与质量，但在两个留出批次中，2,065 道上架题只有 21 道带来新的决策类。固定三套布置在 1,544 份留出合同达到下界。需要检查从上层设计本身读取的硬约束能否排除无条件堆放的策略。以机房级参考方案为单位研究。设备目录未提供的站点规模、冷却和供电不从厂商名称推断。

## 资料边界

- 已知组为[首批 R](../sources.json)、[P](../replication/sources.json)、[H](../facilities/sources.json)中 34 份机房或设施资料入口，包含原先未取得的两份。再加[第 18 轮](../mixed/protocol.md) 12 个参考文件。保留各次入口与原件摘要，不以现行版本替换旧资料。重复原件只计一次。编号、同一编号的版本、控制指南、设备白皮书分开。
- 新开发材料为 [Trane 公开参考目录](https://www.trane.com/commercial/north-america/us/en/markets/data-centers/reference-design.html) 2026 年 12 月 19 日快照中全部 7 个直达 PDF。目录另列的四个设计资料包链接仅做可获得性和介质调查。需要登录或表单时记为缺失，不请求第三方发送文件。一个资料包和一篇简介不算两个独立系统。
- 首次留出为在本次公开搜索中定位到的[同供应商其他编号](additional.tsv)，含 [Schneider Electric 84](https://download.se.com/files?p_Doc_Ref=RD84DSR2_EN&p_File_Name=RD84DSR3.pdf&p_enDocType=Application+Notes)、[99](https://download.se.com/files?p_Doc_Ref=RD99DSR0_EN) 和 Vertiv [007](https://www.vertiv.com/49cbfd/globalassets/documents/ai-hub-reference-design/vertiv-360ai-reference-design-007.pdf)、[018](https://www.vertiv.com/4933d7/globalassets/documents/ai-hub-reference-design/vertiv-360ai-reference-design---rd0018.pdf)、[021](https://www.vertiv.com/4939bf/globalassets/documents/brochures/vertiv-360ai-reference-design-021.pdf)。[公开目录](https://www.vertiv.com/en-us/solutions/ai-hub/)的静态采集两次 403，只用搜索公开列出的 PDF，无法声称完整覆盖。各地区同编号、同类变体和不同站点路径先按一个出版系列归组，分别复读。
- 跨供应商复验取[华为](https://digitalpower.huawei.com/upload-pro/index/index/Huawei-AI-Data-Center-Reference-Design.pdf)、[Chilldyne](https://chilldyne.com/wp-content/uploads/2025/05/Chilldyne-Reference-Design-for-AI-NVIDIA-NVL72-X.4-1.pdf)与[Claros](https://claros.tech/wp-content/uploads/2026/03/Claros-Power-Gateway-2.7MW-Reference-Design.pdf)的参考资料。每家一个系列，重复发布和英文版不增计。检索时可能看见标题、公开摘要和若干数据。跨供应商复验仅限本轮没有直接使用的新资料，不排除原作者引用同一上游规格。

## 顺序与判据

1. 文件名单、网址与来源先封存。只使用公开 HTTPS，不跟随重定向。单文档上限 48 MiB。独立记录传输错误、响应类型、内容一致性和按匿名目录投放后的原件摘要。内容重复的整件沿用最早阶段并明确扣除。同一份资料产生多个工况时保留父项。真实园区数和独立建设项目增量均为零。
2. 用第 18 轮冻结的混合入口逐件运行，同时记录全体出版系列和实际收到材料的分母。先看开发组。根据实际缺失原因选择可验证工程问题。只在有原文证据的边界上提取物理量，区分设计值、推荐值、上下限、运行态和工况相对量，禁止按品牌、机型和题号设例外或填数。
3. 冻结提取、物理校核、对照、误放规则与研究工况以后，再打开首次留出和供应商复验。若首次留出后改变方法，单列旧结果和修订依据。独立记录实际文档、编号、架构属性、决策等价类、未决、成题、旧任务复用和三次盲交收益。若信息只够形成可信约束，则先给出约束覆盖和不能签发的原因。
4. 专业证据定位到原件、页和片段。同源渲染不算独立校准。对比统一的工程评估器与独立计算或约束枚举，保留已知漏检、误拒和无从确认的情形。每项硬约束需要构造有区分性的反例，工程成本与质量仅对合格方案有效。逐件自动时长、批启动、人工补填与未测人力分列。
