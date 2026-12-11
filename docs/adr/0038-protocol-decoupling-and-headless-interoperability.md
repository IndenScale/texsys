# ADR-0038：协议解耦与无界面互操作架构（LSP、Tasks、CI/SARIF、MCP 与 ViewBridge）

- 状态：已接受
- 日期：2026-11-21
- 关联决策：补充 [ADR-0021](0021-tex-studio-plugin-based-disciplinary-workbenches.md)、[ADR-0025](0025-package-component-ide-boundaries.md)、[ADR-0026](0026-git-build-workflow-and-devops-boundary.md)、[ADR-0037](0038-protocol-decoupling-and-headless-interoperability.md)
- 关联交互决策：[DDR-0037](../ddr/0037-cross-ide-interoperability-and-run-parity.md)

## 背景

Tex Studio 作为面向复杂物理系统工程师的一体化桌面工作台，已经通过 Electron 主进程与 Python 领域 Sidecar（[ADR-0037](0038-protocol-decoupling-and-headless-interoperability.md)）实现了工程计算与桌面宿主的初步拆分。但从 System Design Automation（SysDA）的长期演进来看，如果核心能力只能在 Tex Studio 内获得，工程团队在接入 VS Code、Antigravity IDE、Cursor 等通用开发环境或无界面 CI/CD 流水线时会面临以下障碍：

1. **任务发现与运行配置耦合在 Studio 前端**：任务自动发现与命令行编译逻辑位于前端模块，且 `.vscode/launch.json` 中的私有类型在无专用调试扩展的 VS Code / Antigravity 中无法直接运行，容易产生前端与 CLI 命令的漂移。
2. **诊断与测试产物缺少 DevOps 标准格式**：双锚定诊断（源码位置 + 模型实体/OpenUSD Prim）目前仅以私有 JSON 和终端文本输出，无法直接接入 GitHub Code Scanning、GitLab Code Quality、Jenkins 测试面板或 VS Code SARIF Viewer。
3. **AI 智能体缺少跨宿主的标准化领域入口**：Tex Studio 经由 ACP 驱动 DSH，但外部 AI IDE（如 Antigravity IDE、VS Code 智能体生态）仍缺少基于标准协议调用确定性工程工具链的接口。
4. **专业可视化视图绑定特定宿主构建流**：3D OpenUSD 预览、布局编辑器与图纸预览依赖 Tex Studio 的宿主接口注入，尚未以宿主无关的协议边界抽象。

## 决策

确立 **`texsys`（无界面工程内核与开放协议栈）** 与 **Tex Studio（对等桌面宿主之一）** 的严格模块化边界：任何 System Design Automation 核心能力必须可以脱离 Tex Studio 独立运行，并通过工业标准协议向 VS Code、Antigravity IDE、Headless CI 与 Tex Studio 提供一致语义。

### 1. Headless-First 内核原则

- 所有工程语义——SDL/IR 解析、依赖锁定与同步、形式检查与领域 DRC、跨专业 LVS、PEX 寄生提取与后仿、FMI/OpenModelica 仿真、双循环 SysDA 综合、任务发现与证据生成——全部归属无界面 Python 内核 `texsys`。
- Tex Studio、VS Code、Antigravity IDE、CI Runner 均为协议的对等消费端；禁止新增只能通过特定 GUI 触发、无法经由 CLI 或标准协议复现的工程能力。

### 2. LSP 3.17 与 JSON Schema（语言与实时语义耦合点）

- `texsys lsp`（标准 stdio JSON-RPC LSP 3.17）作为跨 IDE 统一的语言与工程语义前端，提供 Tier 1（编辑态）、Tier 2（保存态）与 Tier 3（构建/PEX/DRC 产物监听）三级双锚定诊断、Hover（含 PEX 反注与后仿极值）、定义跳转、补全、文档符号、格式化、InlayHint（PEX 预算裕量）、CodeAction 与 `textDocument/codeLens`。
- 冻结 LSP 诊断 `data` 负载契约（`rule_id`、`tier`、`status`、`anchor`、`standard_clause`、`evidence_ref`、`suggested_fix`），并映射到标准 `relatedInformation`；不支持自定义字段的通用 IDE 仍可获得完整的源码定位与诊断消息。
- `workspace/executeCommand` 除诊断刷新外，提供内核任务目录查询（`texsys.listTasks`），使通用 LSP 客户端无需接入私有 Sidecar 即可获取项目可执行验证项。

### 3. 内核任务目录（`texsys run`）与 `tasks.json` / `launch.json` 分层

- **任务发现下沉到内核**：新增 `texsys run --list --json` 与 `texsys run <task-id>`，由 Python 内核权威解析 `texsys.toml`、场景文件、路由文件、综合意图、FMU 以及工作区 `.vscode/tasks.json` / `.vscode/launch.json`，输出统一任务清单并按相同命令执行，消除前端与 CLI 漂移。
- **构建与验证任务以 `.vscode/tasks.json` 为零扩展互操作基准**：通过 `texsys ide sync --vscode` 生成标准 `version: "2.0.0"`、`type: "shell"` 且带 `problemMatcher` 的 `.vscode/tasks.json`。在未安装任何专用扩展的 VS Code 或 Antigravity IDE 中即可直接运行检查、构建、PEX 与综合，并将错误送入原生 Problems 面板。
- **`launch.json` 调试与仿真可观测性边界**：常规 `.vscode/launch.json` 调试配置仅生成标准 `debugpy`（`module: "texsys"`）条目，专门用于调试 Python 求解器、规则包与综合算法源码。**明确不维护自研 DAP 适配器（`texsys dap`）承担物理仿真可观测性**：DAP 原生的命令式代码行断点、调用栈与单点状态快照心智模型，与声明式 ODE/DAE 变步长瞬态求解、稳态代数/PEX 提取及多物理场（CFD/FEA）求解机制严重错位；仿真可观测性统一由结构化轨迹与守恒证据产物、求解进度/残差遥测流、宿主无关 `ViewBridge` 波形/2D/3D 视图及双锚定诊断（LSP/SARIF/MCP）承接。

### 4. CI / DevOps 互操作协议（GitHub Actions、SARIF 2.1.0 与 JUnit）

- **冻结四态退出码**：所有无界面校验与执行命令统一遵守 `0=pass`、`1=fail`（工程不满足）、`2=error`（工具/配置/执行错误）、`3=indeterminate`（输入缺失或无法判定）。
- **标准诊断与测试交换格式**：
  - `texsys diagnostics --format sarif -o <path>` 导出标准 **SARIF 2.1.0**，将 `SourceSpan` 映射为 `physicalLocation`、`EntityAnchor` 映射为 `logicalLocations`，原生兼容 GitHub Code Scanning、GitLab 与 VS Code SARIF Viewer。
  - `texsys test --junit <path>` 导出标准 **JUnit XML**，供各类 CI 平台直接汇总用例与断言结果。
- **可复用 CI 积木**：在仓库内提供标准 Composite GitHub Action（`.github/actions/texsys-verify/action.yml`）及 `texsys ide sync --github-actions` 模板生成能力，使下游工程项目无需依赖桌面环境即可在 GitHub Actions 或兼容 Runner 中完成持续验证与证据归档。

### 5. AI 智能体协议（MCP）与跨宿主视图边界

- 新增标准 stdio **MCP Server**（`texsys mcp`），以标准 JSON-RPC 2.0 `tools/*` 与 `resources/*` 暴露工程元信息、双锚定诊断、任务目录与执行、设计检视/规划/应用以及 PEX 状态，供 Antigravity IDE、VS Code、Claude Code 与 Tex Studio 智能体共享同一确定性内核。
- 面向后续演进，工程可视化组件（OpenUSD 3D 预览、`.placement.json` 布局编辑器、Draw.io/SVG 图纸预览）应通过宿主无关的 `ViewBridge`（JSON-RPC over `postMessage`）与宿主解耦，使同一套前端视图同时服务 Tex Studio、VS Code Custom Editor Webview 与 MCP Apps。

## 负面影响与风险

- **多协议维护面扩大**：LSP、CLI、SARIF、MCP 与 `tasks.json` 均需保持版本兼容与测试覆盖；必须坚持“所有协议适配器只做薄包装、核心语义集中在单一 Python 模块”的纪律，避免逻辑分叉。
- **跨宿主体验差异**：纯通用 IDE 在未安装图形 Webview 扩展前，无法直接获得 Tex Studio 的 3D 双向高亮与母版库拖放体验；这是可接受的渐进增强边界，但工程正确性、诊断与交付物必须在所有宿主上严格等价。
- **安全与权限边界**：`texsys mcp` 与 `texsys run` 均作用于显式声明的工程根目录，不绕过项目依赖锁与路径逃逸校验，不把 AI 工具执行等同于工程签核。

## 验收标准

1. **无界面闭环**：在无 Electron / GUI 环境下，可通过 `texsys run --list --json` 发现任务，通过 `texsys run <id>` 执行并返回规范四态退出码。
2. **标准 CI 格式**：`texsys diagnostics --format sarif` 产出符合 SARIF 2.1.0 结构的诊断文件（含物理位置与逻辑实体锚点）；`texsys test --junit` 产出标准 JUnit XML；`.github/actions/texsys-verify/action.yml` 定义完整可执行步骤。
3. **VS Code / Antigravity 零扩展可用**：`texsys ide sync --vscode` 生成的 `.vscode/tasks.json` 与 `.vscode/launch.json` 仅使用标准 `shell` 与 `debugpy` 类型，并能被 Tex Studio「运行与验证」同等识别与执行。
4. **LSP 与 MCP 互操作**：`texsys lsp` 支持标准 `textDocument/codeLens` 与 `texsys.listTasks`；`texsys mcp` 通过标准 stdio 握手并可调用核心工程工具与只读资源。
5. **回归与双端一致**：Tex Studio 同步兼容 `.vscode/tasks.json` 与 `.vscode/launch.json`，原有 Python 与前端测试全部通过。
