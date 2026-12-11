# 架构决策记录

架构决策记录（ADR）仅保留对**无界面工程内核、领域模型（SDL／SysDA）、数据与几何底座、跨宿主协议、评测与防作弊契约、安全与包治理边界**具有长期、不可替代约束的核心决策。

> 本目录已收敛至最小必要集合（14 项核心 ADR）。历史过渡切片、工具链细节与已被后继决策吸收的微补丁 ADR 已统一收口至 `spec/` 现行规范，历史原文可从 Git 提交记录查阅。

## 与 DDR、规范文档的分工

| 文档目录                    | 职责边界                                                                     | 判定标准                                                                   |
| --------------------------- | ---------------------------------------------------------------------------- | -------------------------------------------------------------------------- |
| **ADR**（本目录）           | 系统与工程架构决策：内核语义、几何底座、跨宿主协议、安全边界、依赖与评测契约 | **“关掉 Tex Studio，仅使用 CLI、其他 IDE 或 CI 时，这条约束是否仍生效？”** |
| **[DDR](../ddr/README.md)** | 产品界面与人机交互设计决策（UI／UX）                                         | 仅在界面层面有意义、不改变底层事实模型与外部协议                           |
| **`spec/`**（现行规范）     | 描述系统、协议与工作台的**当前唯一事实**                                     | 常规实现细则、增量参数与现行契约直接更新 `spec/`，不单开 ADR               |

## 核心决策索引

| 编号                                                                        | 决策                                                                  | 状态           |
| --------------------------------------------------------------------------- | --------------------------------------------------------------------- | -------------- |
| [0001](0001-openusd-native-scene-geometry.md)                               | 采用 OpenUSD 与 USD BRep 作为原生场景和几何技术栈                     | 提议（待验证） |
| [0002](0002-design-time-vs-operation-time.md)                               | 调度属于运行期，不进入 SDL 设计模型                                   | 已接受         |
| [0008](0008-six-stage-sysda-model.md)                                       | 采用六阶段 SysDA 模型并区分三类仿真                                   | 已接受         |
| [0018](0018-deliverable-semantics-and-baseline-gates.md)                    | 以组成、拓扑、行为与空间界定工程交付物并采用基线准出门禁              | 已接受         |
| [0021](0021-tex-studio-plugin-based-disciplinary-workbenches.md)            | Tex Studio 采用插件式多专业工作台架构                                 | 已接受         |
| [0023](0023-design-commitments-and-professional-activities.md)              | 区分设计承诺层级与专业活动并统一容量归属                              | 已接受         |
| [0025](0025-package-component-ide-boundaries.md)                            | 明确 CLI 项目依赖、部件包与 IDE 插件独立边界                          | 已接受         |
| [0026](0026-git-build-workflow-and-devops-boundary.md)                      | 工程变更使用 Git 与构建，DevOps 集成不纳入 POC                        | 已接受         |
| [0038](0038-protocol-decoupling-and-headless-interoperability.md)           | 协议解耦与无界面互操作架构（LSP、Tasks、CI/SARIF、MCP 与 ViewBridge） | 已接受         |
| [0039](0039-industrial-complex-sysda-paradigm-and-short-term-aidc-focus.md) | 面向所有大型工业综合体的通用 SysDA 范式与近期 AIDC 聚焦边界           | 已接受         |
| [0040](0040-declarative-fsm-and-hierarchical-control-contracts.md)          | 声明式设备状态机、分层控制策略契约与多速率混合联仿                    | 已接受         |
| [0041](0041-declarative-signoff-decks-and-immutable-attestation-bundles.md) | 声明式签核规约与不可变签核卷宗契约                                    | 已接受         |
| [0042](0042-strict-ssot-derivation-and-anti-self-report-verification.md)    | 严格单一事实来源派生与防自报输入校验契约                              | 已接受         |
| [0045](0045-harbor-terminal-bench-eval-environment.md)                      | Harbor / Terminal-Bench 无界面评测环境与防作弊裁判契约                | 已接受         |

新决策从 [模板](TEMPLATE.md) 开始，编号递增且不复用旧号。
