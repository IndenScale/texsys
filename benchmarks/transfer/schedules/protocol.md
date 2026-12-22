# 从独立的工程量声明到可执行环境

上一组冷源试验用[同一组工具](../plant/dispatch.md)处理 23 份公开参考资料，却未能处理两批留出的任何一份。未能读出空气与液体冷却分配时，哪些可独立证明的负荷声明仍能用于设计？同一方法能否覆盖供应商文件中的多列设备型号和功率？本轮只讨论既有资料可支持的任务，保留原先的拒绝与未决。

## 总体与留出

1. 已见参考资料取第 33 轮全部 67 个入口，不遗漏未取得者。所有这些材料已启封，视为开发组。用原收据核对每个匿名文件。
2. 另按[检索式](queries.tsv)登记运营商公开署名、标题或地址指向站点、园区和地区的技术资料。检索结果取官方站点的 HTTPS PDF 静态原址。排除财报、综合 ESG 报告、非运营商镜像、客户案例和不指向特定地区的产品介绍。保留不同版本和语言。只用公开题名与路径归并同名资料系列，跨园区汇总册与单站可能重叠。[清单](sites.tsv)内同一运营商全体留在同组。以 [NTT](https://services.global.ntt/-/media/ntt/global/insights-and-resources/data-sheets/london-1-data-sheet.pdf?rev=f91601a438c3448f889a8c3f64dc086e) 为首次留出，以 [VIRTUS](https://virtusdatacentres.com/images/datacentre_specsheets_2020/Stockley_Park_Flyer101220.pdf)、[STT GDC](https://assets.sttelemediagdc.com/sttgdc/global_en/public/2023-11/STT-Delhi-DC3.pdf)、[NEXTDC](https://www.nextdc.com/hubfs/2026_NEXTDC_Tech_Specs_Sydney_Data_Centres%20%282%29.pdf)、[Colt](https://www.coltdatacentres.net/-/media/Files/europe-data-sheets/latest/colt-paris-south-west-datasheet.pdf?hash=B073E11A2BB5CCB34B04CE75543CDCA4&rev=-1) 和 [DataBank](https://www.databank.com/wp-content/uploads/2025/11/ATL5-datasheet.pdf) 为复验。公开检索的索引和摘要存在暴露，样本富集功率信息。它们检验机房和设备约束可迁移性。文档只提供宣称值，未证实实际运行负荷、存在 GPU 或为独立建成 AIDC。
3. 设备资料取[第 32 轮全体目录来源](../provenance/protocol.md)，保留厂商、链接连通分量和申报单位原分组。开发阶段只看开发组。目录、PDF、技术表列、订单型号和工程决策类分别计量。仅文档内有型号字符串，不等于列中数值适用该订货变体。
4. 匿名投放，原始传输限 48 MiB，精确公开主机，不跟随重定向，不运行资料附带的代码和交互操作。记录身份、响应、摘要、不同原件、失败与耗时。重复原件仍独立跑，出题时只计最早归属。若与开发材料重复，须从新来源增量中扣除。

## 先测后改

先用冻结的混合资料编译器及冷源读取器测每个新增入口，已有原件交叉核验原收据。依据开发集共同失败制定声明与依赖规则。解析器、任务映射、可用性和对抗审计方法冻结后才开封两批。上下文、单位、显示精度、条件、作用范围、证据冲突和适用范围分别记录。数值取整、分区汇总和冗余配置都要能查到依据。使用相同评估器对能自动签发的材料运行正例、反例和变更复算。研究控制变量与供应商原值在数据中分开。以新增可执行来源、架构特征、决策类增量、独立复算误差和误放风险决定后续，不将刊物、参数扰动或同一机型的不同来源相加成工程项目数。
