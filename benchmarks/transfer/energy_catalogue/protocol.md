# 设备功耗目录能否提供可裁决的运行边界

[旧目录研究](../compatibility/results.md)发现，很多设备有供电口，但同一目录中没有足够的跨主机选型关系。本轮以[不间断电源](https://data.energystar.gov/Active-Specifications/ENERGY-STAR-Certified-Uninterruptible-Power-Suppli/ifxy-2uty)和[企业服务器](https://data.energystar.gov/Active-Specifications/ENERGY-STAR-Certified-Enterprise-Servers/qifb-fcj2)两种不同架构的整份公开目录检验供电和实测字段。关联范围限于目录明示的产品、配置、工况与物理单位。

## 先登记再读取工程值

2026-12-19 从 data.energystar.gov 的 `/api/views/{id}` 读取结构，按[公开导出接口](https://dev.socrata.com/docs/queries/)取 `/api/v3/views/{id}/export.csv` 全表。按表头、列数、记录数、编号唯一性核完原料，目录有 875 和 446 个编号。旧地址返回 410，查询接口要求身份凭据，实际取证采用公开导出。下列规则在逐条读取工程数据前固定。

1. 原件和字段字典均锁定 SHA-256。用标准 CSV 阅读器和 Arrow 逐单元格对账，强制按文本保留精度及缺项。以目录登记号追溯，报告规范化品牌加型号的数量和重叠，型号可以代表系列。遇到重复型号、缺项、单位不明和异常值不补题。另按条件的去重指纹报告任务多样性，禁止把行数相加视为整站、独立测量或已交付设计数。
2. 跨两表按合作方与品牌规范化文本的等价闭包分组，同组禁止跨批。固定按组规模降序、同规模按摘要排序，按两表合计归一化平方误差最小增量分到开发、首次留出和二次留出，目标比例 60%、20%、20%。分组不用工程值，不以事后成功率挑样。留出只检验未见署名和相关产品，无法排除代工或异名重叠。
3. [原件工作流](../directory/results.md)和[混合目录](../dispatch/results.md)先分别跑两份完整原件，再跑只含原表头和对应行原始字节的匿名目录组，保留行内换行，记录各组获题、未决和错误。只看开发批次的失败后定义新判据，冻结后再打开两批留出。新判须能处理全表，不能把人工选列或手写题当作自动化。每次改动用最低充分验证层级。
4. 首先核对[UPS 规范](https://www.energystar.gov/sites/default/files/ENERGY%20STAR%20Uninterruptible%20Power%20Supplies%20Final%20Version%202.0%20Specification_2.pdf)与[加权规则](https://www.energystar.gov/products/uninterruptible_power_supplies/key_product_criteria)覆盖的实测点、配置和物理量。然后对照[服务器规范](https://www.energystar.gov/sites/default/files/2025-04/ENERGY%20STAR%20Version%204.0%20Computer%20Servers%20Final%20Specification.pdf)区分冗余台数、电源输出额定值、空闲输入功率和基准测试分值。不能从空闲点外推负载上限，不能把加权效率当作单一工况效率。独立读取或标准公式仅用于核查，不授予合格。先量化缺口再确定可签发的问题，缺乏适用工况或决策不同解质量相同者停在相应阶段。
5. 按类别和批次核对原件、提取、可编译、可解、可区分、独立复评、转交 Harbor 的实际数量。测首批与单份追加的机器成本，分开统计人工介入与未知投入。只用评估器裁决子问题，产品认证、供电可用性、线路安全、备用时长和实际部署结论均需其各自证据。
