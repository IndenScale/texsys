# ADR-0042：严格单一事实来源派生与防自报输入校验契约

- 状态：已接受
- 日期：2026-11-27
- 取代：无
- 被取代：无
- 关联交互决策：无
- 受影响规范：`spec/engineering/01-change-evidence.md`、`spec/engineering/03-signoff-deck.md`

## 背景

在 Model + Harness 参与生成与迭代设计的工程闭环中，若领域规则检查器（RC）直接信任上游提交 JSON 中的“物理结果字段”（例如器件实测壳温 `case_temp_c`、冷板供液温度 `local_fluid_temp_c`、冷板热阻 `r_jc_k_w`、接液金属材料列表 `wetted_metals`、设备启停耗时 `startup_s`、稀释倍率 `dilution_factor` 等），智能体在优化压力下可能倾向于直接篡改这些观测量数值而非改进实际拓扑、三维布置或设备选型（即 Proxy Gaming / Reward Hacking）。

另一方面，为了保持既有概念算例和渐进明细阶段的可测试性，非严格模式下的静态输入研究仍需兼容历史夹具。因此需要在不破坏既有基线的前提下，于无界面内核层建立“权威设计输入”与“派生/锁定物理观测量”之间的硬信任边界。

## 决策

### 1. 三级数据信任分类

将进入校验流程的数据严格划分为三类信任等级：

1. **`design-input`（设计意图与布置，可写层）**：仅包含选型 ID、SDL 拓扑连接、三维实体位姿与路由路径、控制设定值与场地环境边界。模型或工程师仅允许修改此层。
2. **`derived` / `pdk-locked`（内核强派生层，只读）**：材料兼容性、热阻链参数、设备启停延时与恢复时间窗、管段长度与弯头、支路流量、压降、NPSH、结温与母排压降等物理观测量，必须由 TexSys 从已锁定的 PDK、三维 PEX 提取及物理网络求解器单向派生，并记录为带上游 SHA-256 摘要的 `DerivationRecord`。
3. **`external-solver-attested`（外部权威求解器签章产物）**：经 `input_digest` 与收敛残差门禁校验的外部开源/商用求解器结果（如 OpenFOAM、OpenModelica、OpenDSS、EPANET、CalculiX）。

### 2. `strict-derived` 签核防自报门禁

在内核 `src/texsys/derivation.py` 定义领域中立的 `DerivationManifest` 与 `audit_self_reported_fields` 审计原语：

- 当领域检查器或 `texsys judge` 运行于 `strict_derived=True` 模式时，任何受保护物理观测量若缺少有效 `DerivationRecord`，强制判为 `indeterminate`（`MISSING-DERIVATION-CHAIN`）。
- 若自报数值与派生真值不一致、或上游输入摘要发生漂移、或篡改 `manifest_digest`，强制判为 `fail` 并记录违例 `TRUST-SELF-REPORT-001`。
- 默认非严格模式（`strict_derived=False`）保留对既有独立单元测试夹具的向后兼容。

## 备选方案

### 仅靠提示词或 Harness 约束禁止模型修改结果字段

不采用。提示词纪律无法在无状态沙盒或第三方 Harness 中提供确定性安全边界，裁判内核自身必须具备零信任抗作弊审计能力。

### 立即删除所有独立 JSON 规则研究入口

不采用。独立研究入口仍服务于单元测试、局部敏感性分析与外部实测数据对照；通过显式 `strict_derived` 开关即可兼顾兼容与强防作弊签核。

## 后果

### 收益

- 彻底堵死在闭环优化与 `AIDC-Bench` 类评测中通过改写自报结果字段“刷通过”的后门。
- 为设计院内网工具提供可审计的参数溯源链：任何进入总工校审简报的关键观测量均绑定明确的计算器与上游输入摘要。

### 代价与风险

- 严格模式下，所有受保护字段必须经由单入口派生管线或受信任外部求解器产出，缺失上游 PDK 或路由信息时会直接触发 `indeterminate`。

## 验证与复审

- 构造 6 类典型作弊攻击用例（篡改壳温、伪造接液材料、缩短启动延时、伪造上游摘要、缺失派生链、放宽强条覆盖），验证 `strict_derived=True` 下 100% 拦截（0 False Pass）。
- 验证单入口全自动派生管线 `domain-rc:derived-6domain-verify` 仅接收权威设计输入即可一次通过六域校验。

## 参考资料

- [ADR-0039：面向所有大型工业综合体的通用 SysDA 范式与近期 AIDC 聚焦边界](0039-industrial-complex-sysda-paradigm-and-short-term-aidc-focus.md)
- [ADR-0041：声明式签核规约与不可变签核卷宗契约](0041-declarative-signoff-decks-and-immutable-attestation-bundles.md)
