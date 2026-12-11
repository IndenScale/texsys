# 仓库约定

## 使命与定位

**让复杂物理系统像软件一样被持续开发、验证和演化。**

- **当前主线**：聚焦 **AIDC（智算中心）跨专业工程闭环**（PDK 标准库、布局布线／寄生提取、快慢双循环签核、Harbor 离线评测与 RL Gym Env）；核心引擎保持大型工业综合体领域中立（[ADR-0039](docs/adr/0039-industrial-complex-sysda-paradigm-and-short-term-aidc-focus.md)）。暖通冷站保留为物理求解与出图回归基线。
- **一致开发入口**：工程师与 AI 智能体共用同一源文件、Git、CLI 与 MCP 工具链；Tex Studio（Electron + Python Sidecar）复用通用编辑器、Source Control、终端与文件预览器，不建设专用工程变更 GUI 或本地审批流程（[ADR-0026](docs/adr/0026-git-build-workflow-and-devops-boundary.md)、[ADR-0038](docs/adr/0038-protocol-decoupling-and-headless-interoperability.md)）。

## 不可让渡的工程红线

1. **严格四态语义**：`pass` / `fail` / `error` / `indeterminate` 必须清晰分离；未知、缺失、越界、执行失败或反例检出成功绝不得当作设计通过。
2. **方案与证据同生，严禁自报**：结论必须绑定输入快照、模型版本、适用条件与误差口径；严格派生模式下禁止用设计输入冒充 PDK 锁定值或求解器输出（[ADR-0042](docs/adr/0042-strict-ssot-derivation-and-anti-self-report-verification.md)）。
3. **自动化不转移责任**：测试通过、`.txdeck` 封存或工具返回成功均不替代正式工程责任签核（[ADR-0041](docs/adr/0041-declarative-signoff-decks-and-immutable-attestation-bundles.md)）。
4. **单一事实源（SSOT）投影**：BOM、系统图、原理图、计算书与 3D 场景均为源模型投影，预览交互不得反向写回；仅权威 `.placement.json` 通过 Studio 布局编辑器经具名 IPC `domain.design` 写回同一源文件。
5. **项目依赖与 IDE 插件严格隔离**：项目检查、构建、裁判与仿真**只消费项目锁定依赖闭包（`texsys.lock`）**，严禁回退宿主环境或把 IDE 插件注入项目（[ADR-0025](docs/adr/0025-package-component-ide-boundaries.md)）。
6. **变更靠 Git，DevOps 归外部平台**：文本冲突由 Git 处理，工程约束失败返回非零退出码；分支保护、合并队列与消息通知不在内核范围。

## 每轮工作与验收标准

1. **基线先行**：每轮改动前先确认当前工作区与 `git status`，保留其他会话成果；不制造空提交。
2. **新增或扩展工程能力必须齐备**：明确工程问题与边界、可执行**正例 / 反例 / 缺失或越界输入**回归测试、参考校核或守恒依据、输入变更后的失效重算验证、可重跑 CLI 入口。
3. **文档分流（严禁重复造事实源）**：
   - **ADR**（[docs/adr/README.md](docs/adr/README.md)）：仅记录对无界面内核、领域模型、跨宿主协议、几何底座、安全与评测契约有长期约束的核心架构决策（最小必要集）。
   - **`spec/`**：维护内核、SDL、构建、签核与 Tex Studio（`spec/studio/`）的**现行唯一规范**；常规实现与 UI/UX 演进直接更新 `spec/`，不再另建微补丁决策流水账。
   - **[缺口清单](docs/gaps.md) / [开放问题](docs/open-questions.md)**：分别跟踪战略能力缺口与未定规范语义。

## 工具链与验证命令

- **Python**：统一使用 `uv run --locked ...`（禁止直接调用 `python` / `pip`）。
- **JS / TS**：统一使用 `bun` / `bunx`（禁止直接调用 `node` / `npm` / `npx`）。
- **核心验证**（本地多核并行编排优先使用 `tools/ci.py`）：

```bash
uv run --locked tools/ci.py --tier fast
uv run --locked tools/ci.py --tier pr
uv run --locked tools/sync_locks.py --include-harbor --check
uv run --locked pytest -n 16 --dist=worksteal
uv run --locked python benchmarks/harbor/validate_tasks.py
bun node_modules/prettier/bin/prettier.cjs --check .
bun node_modules/markdownlint-cli2/markdownlint-cli2.mjs "**/*.md"
```

- **锁同步**：修改 `packages/` 或 Harbor 任务引用文件后，执行 `uv run --locked tools/sync_locks.py --include-harbor --write` 同步项目与 Harbor 任务 `texsys.lock`。
- **文档语言**：各级 `README.md`、`AGENTS.md` 与常规中文文档统一使用中文（命令、路径、代码标识及 `benchmarks/harbor/tasks/*/instruction.md` 除外，规则见 `tools/doc-language.toml`）。
- **Tex Studio（已冻结隔离）**：`studio/`、`desktop/`、`integrations/vscode/` 与 `tests/test_studio*.py` 已标记为 `@pytest.mark.studio` 并默认从回归与 CI 中排除，常规开发不改动代码也不运行其测试。

## 权威文档入口

- [范围契约](docs/scope.md) · [缺口清单](docs/gaps.md) · [开放问题](docs/open-questions.md) · [进度与能力矩阵](docs/progress.md)
- [工程 POC 仪表盘](docs/engineering-poc.md) · [核心 ADR 索引](docs/adr/README.md) · [Harbor 评测环境](benchmarks/harbor/README.md)
- [SDL 规范](spec/sdl/00-overview.md) · [构建规范](spec/build/00-overview.md) · [Studio 工作台规范](spec/studio/01-workbench.md) · [宿主接口清单](spec/studio/03-host-adapters.md)
