# 整册多表核对与第二次冻结

## 首次留出暴露的问题

首版研究覆盖开发集 5/8 册。首次 5 册旧入口与首版都为 0/5，其中两册的线缆父标题跨越四个子列。叶、脊两个单词没有足够信息支持交换机数量。若直接把这两列重命名成交换机，不仅会消除告警，还可能把两个不同范围的数量混为一谈。

- [以太网架构表](https://docs.nvidia.com/dgx-superpod/reference-architecture/scalable-infrastructure-b300/latest/dgx-superpod-architecture.html)在 4 SU、256 节点给出两个连接层各 2,048。[同册主要部件](https://docs.nvidia.com/dgx-superpod/reference-architecture/scalable-infrastructure-b300/latest/components.html)给出计算网络对应的两类线缆各 4,096。双端、支路或采购冗余都不能靠猜测转换。保留两份数值并拒绝合并。
- [另一份架构表](https://docs.nvidia.com/dgx-superpod/reference-architecture/scalable-infrastructure-b300-xdr/latest/dgx-superpod-architecture.html)有一行在给定节点数下无法均分 GPU。单独隔离该规模。8 SU、576 节点的两类线缆与[同册部件](https://docs.nvidia.com/dgx-superpod/reference-architecture/scalable-infrastructure-b300-xdr/latest/components.html)对应。两表的同源性限制了核对的结论，只能建立不同章节的一致性。

## 再冻结

本次保持物理约束、目录、成本、单根等效假设、求解器、最优性校核与评分不变。只变动资料绑定。将表题、行列跨度、格中文字、单独章节及节内计量角色绑定到表和原件，Chrome 离线重读标题和单元格。只取计算网络分节中的明确交换机和线缆角色，防止误抓存储及带外网络里的同名物料。光模块数量另存，禁止将它当成线缆数量。

- 先保留首版判定。新关联的两端必须同时匹配扩展单元数、节点数、节点清单、叶和脊两级的数值和两类线缆，交换机角色由物料表提供。无清单支持的歧义行不外推。额外待定物料、同范围多表竞争、视图差异、无法绑定的脚注和原计数冲突都阻止升级。已通过的同范围事实若遭新材料反驳也降级，保留原裁决。
- 新增的物料表读取器适用于带分节和规模标题的 HTML。无歧义的完整网络表仍采用首版读取。保留无结果、只列设备未列线缆和缺少网络表的所有出版物。记录 PDF 和 HTML 适用范围差异。
- 开发、首次、复验三组全部重跑和冷重放，按册、规模、动作等价类分别比较。同一册衍生配置仅增加工况数。复验组选择和证据摘要在开发前固定。首次留出已参与规则设计，独立复验按整册封存的下一组统计。
- 恢复核对后对各组主任务运行首版模型预算和同一组反例。比较盲输入、合格、最优和常量策略，保留证据变更后的新任务身份。重复题不重复计入产品或新类增长。全链成本包含材料复制、重复验证和打包，离线读取和模型耗时单列。人工未计时。
