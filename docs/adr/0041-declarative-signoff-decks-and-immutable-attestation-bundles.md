# ADR-0041：声明式签核规约与不可变签核卷宗契约

- 状态：已接受
- 日期：2026-11-26
- 取代：无
- 被取代：无
- 补充：ADR-0011、ADR-0012、ADR-0014、ADR-0018、ADR-0023、ADR-0026、ADR-0038
- 修订：开放问题 OQ-9 的结论
- 受影响规范：`spec/engineering/03-signoff-deck.md`、`spec/engineering/02-requirements-traceability.md`

## 背景

`texsys` 已经提供设计依赖锁（`texsys.lock`）、单次构建记录（`build/build.json` v3）、独立工程适配器运行记录（`build/engineering/runs/*.json`）以及需求与性能预算追踪矩阵（`requirements-trace.json`）。但面向工程里程碑放行、长期归档与责任存证时，仍存在四项结构性缺口：

1. **构建缓存目录易失**：`build/` 按约定被 `.gitignore` 忽略且随时可删，不能直接充当跨年期的工程归档与法定存证载体；
2. **多验证机制未统一收口**：按 ADR-0010 与 ADR-0026，`build`、`check`、`engineering run`、`test`、`sim` 与 `requirements verify` 职责分离，单一 `build.json` 的 `pass` 不代表多工况物理校核、跨专业接口或受控豁免全部闭环；
3. **自指哈希死锁风险**：`build_records` 对 `src/` 与 `assets/` 下全部文件计算 `input_digest`。若将检查结果、时间戳或签核人签字直接写回 `src/`，签核动作本身会改变 `input_digest`，立即使刚通过验证的证据降级为过期（`stale`）；
4. **项目各自重复封装**：参考算例被迫在业务包内各自编写私有的审查或验收汇总文件，且本机绝对路径或构建暂存路径容易混入交付报告。

需要在不违背单一事实来源（SSOT）和 ADR-0026（不在工作台内自建重型审批流与通知系统）的前提下，明确 `Sign-Off Deck` 的架构边界，统一记录设计基线、范围、专业、主体、规则集与检查求解工具版本及检查报告，支撑打包、归档与防篡改存证。

## 决策

### 签核拆分为入仓规约与出仓卷宗两层

`Sign-Off Deck` 严格拆分为读写隔离的两个阶段对象：

1. **声明式签核规约（Sign-Off Deck Spec，`src/signoff.deck.json` 或 `src/**/*.deck.json`）**：作为受 Git 版本控制的权威源输入，仅声明特定里程碑或专项审查要求闭合的范围、参检专业、责任角色槽位、必跑构建目标、工程适配器、需求预算剖面、场景与接口契约。规约文件不含任何运行输出、构建时间戳或人工签名。借助多 `.deck.json` 规约机制，**消防、防雷接地**等跨领域合规专项无需在底层单设物理 PV 域，只需将规则融入六大基础检查域（`GRC / EEO-RC / SRC / FRC / TRC / TSRC`）、`LVS/PEX` 与静态属性断言，并在签核层按需汇总生成专项卷宗。
2. **不可变签核卷宗（Sealed Sign-Off Deck，`.txdeck/` 目录或确定性 `.txdeck.tar.gz` 归档包）**：由 CLI 在固定输入修订上执行或核验全部声明检查后导出。卷宗以规范化 `deck.json` 为根清单，按 `canonical_digest` 计算唯一内容寻址根摘要 `deck_digest`，绝不反向写回 `src/`。

### 六大强制记录维度

每份封存的 `deck.json` 必须完整且可核验地记录以下六个维度：

1. **设计基线（Baseline）**：项目标识、Git 提交／标签与工作区洁净状态、可选上一版签核卷宗摘要（`previous_deck_digest`）、`texsys.toml` 与 `texsys.lock` 摘要、全量源输入逐文件 `sha256`、`input_digest`，以及源模型参数的六态认识论分布统计（`known`、`calibrated-reference`、`assumed`、`unknown`、`missing`、`failed`）。
2. **范围（Scope）**：交付里程碑与承诺层级（对齐 ADR-0023 与 ADR-0014）、空间／系统／设备包边界、已验证的工况角与工艺／寿命角清单、显式排除项（`exclusions`）及获准保留的开放项（`open_items`）。
3. **专业（Disciplines）**：参检专业及其独立 `current_stage`（对齐 ADR-0012）、各专业交付物哈希、专业内待核项，以及跨专业接口契约摘要对账状态。
4. **主体（Principals）**：区分起草主体、自动化与同行技术审查主体、以及权责签核主体（专业负责人、注册工程师、项目总工、豁免批准人、业主或审图代表）的角色槽位声明与预期公钥指纹约束。
5. **规则集与检查求解工具（Tooling & Rules）**：锁定的规范规则包与能力包版本及归档摘要、多视图 PDK／FMU 资产摘要、`texsys` 内核版本、脱敏为模块相对路径的算子源码与字节码摘要、工程适配器版本及 Python 科学计算／几何运行库版本。严禁在工具链存证中写入宿主机私有绝对路径。
6. **检查结果、报告与交付物封条（Verification & Deliverables）**：四态总判定（`pass`、`fail`、`indeterminate`、`error`）、形式检查、构建目标、工程适配器、需求预算裕量、保留 `raw_status` 的受控豁免（`waiver`）、结构化规则判据明细、双锚定诊断与 SARIF 2.1.0 报告摘要，以及全部公开交付物（规范化相对路径、字节数与 `sha256`，剔除内部暂存路径）。

### 门禁纪律与双模式打包

- **硬门禁防橡皮图章**：当总体状态为 `fail`、`error` 或 `indeterminate`（或违反 `require_clean_git`、`allow_assumed_parameters` 策略）时，默认拒绝生成正式封存卷宗（`release_state = "sealed"`）并返回对应四态非零退出码；仅在显式传入诊断草稿开关时允许生成标记为 `"diagnostic-draft"` 的诊断包。
- **双模式归档**：支持包含源码快照、检查报告与全套交付实体的 `full` 全量离线归档模式，以及仅包含哈希树、结论统计与签章的 `manifest-only` 轻量摘要存证模式。压缩归档统一归一化文件顺序、时间戳与属主权限，保证相同卷宗内容的归档产物确定性可复现。

### 分离式数字签章与离线验真

- 人类责任人与自动化流水线针对 `deck_digest` 出具外置签章文件 `attestations/<role>-<principal>.sig.json`，不在 `deck.json` 或 `src/` 内原地追加签名，确保多专业负责人、总工与业主异地异步签章时 `deck_digest` 恒定不变。
- 签章记录显式区分验证强度等级：基于非对称公私钥（如 Ed25519／ECDSA／RSA）可离线验签的 `"cryptographic-signature"`、基于共享密钥的 `"hmac-signature"`，以及仅具结构化身份声明的 `"declared-statement"`，并支持挂载外部可信时间戳令牌摘要，不做越界背书。
- `texsys signoff verify` 支持在脱离原项目仓库与网络的环境下独立校验 `deck_digest`、包内文件完整性、门禁一致性、分离式密码学签名有效性，以及外部单张图纸或表格相对卷宗封条的反向哈希溯源。

### 维持无界面内核与外部治理平台边界

遵循 ADR-0026 与 ADR-0038，`texsys` 仅提供确定性的 CLI（`texsys signoff init/list/pack/verify/attest/diff/keygen`）、Python API、JSON Schema 与 MCP 工具原语；审批流转、催办通知、组织权限树及法定审图系统对接保留在外部 Git 平台、制品库或通用数据环境（CDE）中。

## 备选方案

### 将检查结论与签核人签字直接写入 `src/`

不采用。运行结果与签字进入 `src/` 会污染声明式单一事实源，并直接改变 `input_digest` 造成所有验证记录立即过期失效。

### 直接将整个 `build/` 目录压缩作为存证包

不采用。`build/` 包含缓存碎片、历史运行快照与未纳入当前签核范围的副产物，缺少显式范围、专业边界、开放项声明与分离式签章结构，且无法支持轻量哈希存证模式。

### 在 Tex Studio 中内建专用多级会签审批流界面与数据库

不采用。违反 ADR-0026 的职责边界，会将确定性工程工具链耦合到特定企业的组织流程中。

## 后果

### 收益

- 闭合 OQ-9：证据、审批与运行记录保留在绑定源快照哈希的外部不可变卷宗与分离式签章中，不污染 SDL 语言核心。
- 将分散的形式检查、构建目标、工程求解、需求预算、受控豁免与多态交付物统一收口到单一内容寻址根摘要。
- 消除工具链记录中的本机绝对路径与报告中的构建暂存路径，实现跨机器离线验真与单张交付物哈希反查。
- 支持里程碑卷宗之间的结构化差异比对（`signoff diff`），直接服务于 ECN／ECO 变更发布。

### 代价与风险

- 项目需要维护 `.deck.json` 签核规约，声明范围过窄可能制造局部形式闭环，需在审查中核对 `scope` 与 `exclusions`。
- 密码学签名仅证明卷宗未被篡改且由持有对应私钥的主体签署，不自动证明外部勘察资料真伪、现场施工质量或替代法定注册执业审查。

## 验证与复审

- 干净基线上执行 `texsys signoff pack` 生成 `full` 与 `manifest-only` 卷宗，离线运行 `texsys signoff verify` 通过；篡改任一交付图纸、报告或 `deck.json` 字段后验真必须失败。
- 存在未豁免强制违例或过期证据时默认拒绝封存并返回对应四态退出码（`1` 或 `3`）；添加有效受控豁免后可闭环且保留 `raw_status`。
- 多主体依次执行 Ed25519 非对称签章（`attest`）不改变 `deck_digest`；篡改签名或公钥不匹配时验真失败。
- 工具链存证与交付物清单不包含宿主机绝对路径或 `.stage-*` 暂存路径。
- 对两个版本卷宗执行 `texsys signoff diff` 能准确列出基线、参数状态、规则工具版本、预算裕量与重发交付物差异。
- 接入企业硬件加密机（HSM）、国密 SM2／SM3 CA 或线上审图平台时，复审分离式签章信封的算法扩展契约。

## 参考资料

- [ADR-0011：采用按阶段解析目标的分阶段构建](0018-deliverable-semantics-and-baseline-gates.md)
- [ADR-0012：采用接口契约支持多专业协同构建](0023-design-commitments-and-professional-activities.md)
- [ADR-0014：采用目标 BOM 与配置事实快照](0018-deliverable-semantics-and-baseline-gates.md)
- [ADR-0018：以组成、拓扑、行为与空间界定工程交付物并采用基线准出门禁](0018-deliverable-semantics-and-baseline-gates.md)
- [ADR-0023：区分设计承诺层级与专业活动并统一容量归属](0023-design-commitments-and-professional-activities.md)
- [ADR-0026：工程变更使用 Git 与构建，DevOps 集成在 POC 之外](0026-git-build-workflow-and-devops-boundary.md)
- [签核卷宗与存证契约](../../spec/engineering/03-signoff-deck.md)
