# 分块表格与复式设备铭牌的迁移试验

## 样本

[备用机组试验](../standby/protocol.md)首测已经揭盲，原来的全部 41 项合并作为开发池。主要问题是表格内更换栏义、跨段计数、额定值和上限混用。原有口径继续适用，不把多份公文或多组设备当作新增设施。同类题对照还能通过多少、是否达到最优也要保留。

新留出来自[英国环境署同一索引加入说明字段](https://www.gov.uk/api/search.json?filter_organisations=environment-agency&count=1000&fields=title,link,description,public_timestamp&q=%22environmental%20permit%20issued%22&order=-public_timestamp&start=0)。在标题、摘要中按冻结的[筛选代码](screen.py)扩大检索，剔除已登记入口、相同登记码、显式变更文书。保留早期标题缺失编号的备案。检索时已知标题、描述及少数搜索片段，例如 [Croydon 条目](https://www.gov.uk/government/publications/ec2y-5au-cl-international-management-uk-limited-environmental-permit-issued-eprnp3735jxa001)。未用新组原件调参。相同运营商、场地或未能排重的项目不得据此宣称是新的独立建筑。两组共享英国机构的排版，所测为同机构未见备案的迁移。加州公开清单按[全部项目类型](https://www.energy.ca.gov/proceedings/power-plant-listing?field_project_status_value=All&field_project_type_value=All&field_technology_value=Backup+Generating+System)和[全部 SPPE 技术类型](https://www.energy.ca.gov/proceedings/power-plant-listing?field_project_status_value=All&field_project_type_value=SPPE&field_technology_value=All)复查，未获新增备用发电页面。加州结果只作回归。

## 顺序

1. 在读取原件前登记分组。两组先运行保留的 V16，逐项保留判定、任务和遗漏，暂不查看留出运行结果。
2. 仅按开发池的共性障碍优化。保留编译版本和失败记录。正例、单缺陷、多缺陷、未决、等价对照共用同一批设备数据。清单、数量、计量边界和域内合计交叉核对，未决不得用于发题。
3. 封存同一评估器、候选生成策略、攻击和模型预算后一次打开新增组，对比全体。只在明确的理想稳态下校核双接入设计，硬约束与可证最优分别计。校验首次留出与开发集的题面同构、对照策略、脚本复用和逐项增量成本。场地、行政许可、站点计算类型、实际部署均不在评估范围内。
