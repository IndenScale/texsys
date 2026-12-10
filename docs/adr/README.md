# 架构决策记录

架构决策记录（ADR）用于记录对**无界面工程内核、领域模型（SDL／IR／SysDA）、数据与文件格式、跨宿主协议（CLI／LSP／MCP／SARIF／`tasks.json`）、安全与进程边界、以及包与仓库治理**有长期影响的架构决策，以及作出决策时的背景、取舍和后果。

## 与 DDR、规范文档的分工

| 文档目录                    | 职责边界                                                                                     | 判定标准                                                                                 |
| --------------------------- | -------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------- |
| **ADR**（本目录）           | 系统与工程架构决策：内核语义、文件格式、跨宿主协议、安全边界、依赖与构建架构。               | **“关掉 Tex Studio，仅使用 CLI、VS Code 或 CI 时，这条约束是否仍生效？”** 生效即归 ADR。 |
| **[DDR](../ddr/README.md)** | 产品界面与人机交互设计决策（UI／UX）：工作台信息架构、空间布局、交互心智模型与视觉系统取舍。 | 仅在人机界面层面有意义、不改变底层事实模型与外部协议，且存在真实方案权衡。               |
| **`spec/`**（现行规范）     | 描述系统、协议与工作台的**当前唯一事实**（精确模式、接口、尺寸与行为）。                     | 常规实现细则、增量参数或现行约束直接更新 `spec/`，不新开决策记录。                       |

## 原则

- 一项重要架构决策对应一份 ADR，避免把多个无关决策捆在一起。
- ADR 记录“为什么这样决定”；`spec/` 规范文档描述“当前如何工作”。
- 凡涉及内核语义、文件格式、安全边界或跨宿主协议的变更，即使由界面需求触发，也应归入 ADR。
- 跨界改动（同时涉及架构协议与界面交互）允许 ADR 与 DDR 成对出现并互相链接，但遵循**主次单写**：ADR 定契约与语义，不写 UI 排版；DDR 引用 ADR，不重复定义底层协议。
- 已接受的决策需要改变时，新增 ADR 取代或修订旧决策，不悄悄改写历史。
- ADR 应简洁、具体，并记录负面影响、风险和验证要求。

## 状态

- `提议`：仍在讨论，尚未形成约束。
- `已接受`：当前有效，后续设计和实现应遵守。
- `已弃用`：不再适用，但没有被特定 ADR 直接取代。
- `已取代`：由另一份 ADR 取代，必须链接到后继决策。

## 编号与命名

```text
adr/NNNN-short-title.md
```

编号递增且不复用。新文档可从 [模板](TEMPLATE.md) 开始。

## 决策索引

| 编号                                                                        | 决策                                                                  | 状态                                                  |
| --------------------------------------------------------------------------- | --------------------------------------------------------------------- | ----------------------------------------------------- |
| [0001](0001-openusd-native-scene-geometry.md)                               | 采用 OpenUSD 与 USD BRep 作为原生场景和几何技术栈                     | 提议（待探索性验证）                                  |
| [0002](0002-design-time-vs-operation-time.md)                               | 调度属于运行期，不进入 SDL 设计模型                                   | 已接受（0040 补充设计期设备状态机与控制架构边界）     |
| [0003](0003-python-and-typer-toolchain.md)                                  | 采用 Python 与 Typer 作为参考实现和命令行技术栈                       | 已接受（0004 补充）                                   |
| [0004](0004-uv-only-python-workflow.md)                                     | 统一使用 uv 管理 Python 环境与命令入口                                | 已接受                                                |
| [0005](0005-executable-examples.md)                                         | 以可执行示例统一参考用例与端到端桩数据                                | 已接受                                                |
| [0006](0006-design-dependency-management.md)                                | 分离设计依赖的声明、锁定与同步                                        | 已接受                                                |
| [0007](0007-formal-checking-and-formatting.md)                              | 以 JSON 交换子集启动形式检查与格式化                                  | 已接受（0022 修订命令职责）                           |
| [0008](0008-six-stage-sysda-model.md)                                       | 采用六阶段 SysDA 模型并区分三类仿真                                   | 已接受（0023 修订容量归属及活动映射）                 |
| [0009](0009-equipment-and-topology-refinement.md)                           | 建立设备与拓扑的分层映射规则                                          | 已接受                                                |
| [0010](0010-build-test-sim-and-package-boundaries.md)                       | 划分 `build`、`test`、`sim` 与领域包边界                              | 已接受（0011 补充）                                   |
| [0011](0011-stage-scoped-build-targets.md)                                  | 采用按阶段解析目标的分阶段构建                                        | 已接受（0013 补充）                                   |
| [0012](0012-multidisciplinary-interface-contracts.md)                       | 采用接口契约支持多专业协同构建                                        | 已接受                                                |
| [0013](0013-target-specific-build-derivations.md)                           | 采用目标特定的构建推导与交付视图                                      | 已接受（0014、0015、0016、0017 补充）                 |
| [0014](0014-target-bom-and-configuration-baselines.md)                      | 采用目标 BOM 与配置事实快照                                           | 已接受（0016 补充）                                   |
| [0015](0015-contract-bound-hook-runner.md)                                  | 采用受构建契约约束的钩子执行器                                        | 已接受                                                |
| [0016](0016-compose-bom-from-neutral-kernel-and-discipline-contracts.md)    | 以通用 BOM 内核和专业契约组合替代继承                                 | 已接受                                                |
| [0017](0017-schematic-projection-symbol-resolution-and-rendering.md)        | 采用契约组合的系统原理图投影、图元解析与渲染                          | 已接受（正文状态；0018 补充）                         |
| [0018](0018-deliverable-semantics-and-baseline-gates.md)                    | 以组成、拓扑、行为与空间界定工程交付物并采用基线准出门禁              | 已接受                                                |
| [0019](0019-first-executable-hvac-schematic-slice.md)                       | 以单页根网络启动暖通原理图可执行切片                                  | 已接受；0017／0018 的首个实现子集；0044 收敛包边界    |
| [0020](0020-python-physics-and-typescript-engineering-graphics.md)          | Python 物理行为与 TypeScript/React 工程图元；清除旧草稿实现           | 已接受（0044 收敛包拓扑）                             |
| [0021](0021-tex-studio-plugin-based-disciplinary-workbenches.md)            | Tex Studio 采用插件式多专业工作台架构                                 | 已接受                                                |
| [0022](0022-separate-project-check-and-style-lint.md)                       | 区分项目检查与源文件风格检查                                          | 已接受                                                |
| [0023](0023-design-commitments-and-professional-activities.md)              | 区分设计承诺层级与专业活动并统一容量归属                              | 已接受                                                |
| [0024](0024-portable-capability-packages.md)                                | 可移动工程能力包与项目锁定执行                                        | 已接受；修订 0006 来源范围与 0010 执行发现            |
| [0025](0025-package-component-ide-boundaries.md)                            | 明确 CLI 项目依赖、部件包与 IDE 插件独立边界                          | 已接受；修订 0024 与 0021                             |
| [0026](0026-git-build-workflow-and-devops-boundary.md)                      | 工程变更使用 Git 与构建，DevOps 集成不纳入 POC                        | 已接受                                                |
| [0027](0027-incremental-build-and-project-preview.md)                       | 增量构建、独立分支失败隔离与只读项目预览                              | 已接受；补充 0011、0013、0021、0026                   |
| [0028](0028-file-based-artifact-preview.md)                                 | 独立文件文档与预览渲染契约，预览不依赖 Activity                       | 已接受；修订 0027 的文档入口；0036 修订布局源编辑边界 |
| [0029](0029-named-build-targets-and-file-refresh.md)                        | 命名构建目标、自动重建与文件视口                                      | 已接受；补充 0027 与 0028                             |
| [0030](0030-independent-sheet-components-and-content.md)                    | 独立维护图页设计组件与项目内容，通过构建链组合                        | 已接受；补充 0017、0025 与 0029；0044 并入 `diagram`  |
| [0031](0031-read-only-http-package-registry.md)                             | 只读 HTTP 工程包源，官方包 CI 可复现拉取                              | 已接受；修订 0024 与 0025 的分发边界                  |
| [0032](0032-independent-local-tpm-registry.md)                              | 由独立 TPM 仓库部署本机只读工程包源                                   | 已接受；本机部署已验收                                |
| [0033](0033-calibrated-sheet-views.md)                                      | 按显式工程比例组合已校准的图纸视图                                    | 已接受，补充 0030                                     |
| [0034](0034-acp-agent-client.md)                                            | Studio 作为 ACP 客户端接入外部智能体，不内置智能体循环                | 已接受；补充 0021 与 0026；部分由 0035 取代           |
| [0035](0035-deepseek-harness-as-agent-kernel.md)                            | 以 DeepSeek Harness 作为唯一智能体内核，Studio 持有会话历史           | 已接受；部分取代 0034                                 |
| [0036](0036-manual-first-design-sources-and-generated-layouts.md)           | 手工优先的设计源、布局文件与生成器写回归属                            | 已接受；修订 0028 的布局源编辑边界                    |
| [0037](0037-electron-studio-host-and-python-sidecar.md)                     | Electron 桌面窗口、具名 IPC 与 Python 工程 Sidecar                    | 已接受，落实 0021 的桌面宿主与 0035 的 DSH 接线       |
| [0038](0038-protocol-decoupling-and-headless-interoperability.md)           | 协议解耦与无界面互操作架构（LSP、Tasks、CI/SARIF、MCP 与 ViewBridge） | 已接受；补充 0021、0025、0026 与 0037                 |
| [0039](0039-industrial-complex-sysda-paradigm-and-short-term-aidc-focus.md) | 面向所有大型工业综合体的通用 SysDA 范式与近期 AIDC 聚焦边界           | 已接受；补充 0008、0010、0024 与 0025                 |
| [0040](0040-declarative-fsm-and-hierarchical-control-contracts.md)          | 声明式设备状态机、分层控制策略契约与多速率混合联仿                    | 已接受；补充 0002、0020 与 0039                       |
| [0041](0041-declarative-signoff-decks-and-immutable-attestation-bundles.md) | 声明式签核规约与不可变签核卷宗契约                                    | 已接受；修订 OQ-9，补充 0011、0012、0014、0018、0026  |
| [0042](0042-strict-ssot-derivation-and-anti-self-report-verification.md)    | 严格单一事实来源派生与防自报输入校验契约                              | 已接受；补充 0039 与 0041                             |
| [0043](0043-canonical-runtime-contracts.md)                                 | 统一 SDL、输入快照、诊断、状态、摘要与工程结果运行时契约              | 已接受；落实 0025、0027 与 0042 的跨入口一致性        |
| [0044](0044-package-topology-consolidation.md)                              | 工程能力包拓扑收敛（`diagram` 三合一、`hvac` 七合一）与标准单元归位   | 已接受；补充 0017、0020、0025、0030 与 0039           |
| [0045](0045-harbor-terminal-bench-eval-environment.md)                      | Harbor / Terminal-Bench 无界面评测环境与防作弊裁判契约                | 已接受；补充 0038、0041、0042、0043 与 0044           |
