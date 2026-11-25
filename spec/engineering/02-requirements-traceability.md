# 需求即代码与性能预算追溯契约

> 状态：当前实现。需求与性能预算作为版本化源输入声明在工程仓库中，通过确定性检查、构建、工程适配器、PEX 与仿真证据自动生成双向追踪矩阵；Git Hook、CI 流水线、分支保护与审批流保持在 `texsys` 内核边界之外，分工见 [ADR-0026](../../docs/adr/0026-git-build-workflow-and-devops-boundary.md) 与 [ADR-0038](../../docs/adr/0038-protocol-decoupling-and-headless-interoperability.md)。

## 声明文件与结构

项目在 `src/requirements.json` 或 `src/**/*.requirements.json` 中声明需求与性能预算（对应 JSON Schema 为 `requirements.schema.json`）：

- `schema_version`：当前固定为 `1`。
- `profiles`：可选自定义剖面到验证分层（`fast`、`pr`、`nightly`）的映射；默认提供 `fast`、`pr`（含 `fast` + `pr`）、`nightly`（全量三层）及 `all`。
- `budgets`：命名性能预算数组，包含 `id`、`operator`（`<=`、`<`、`>=`、`>`、`==`）、`limit`、可选 `unit` 与预警裕量阈值 `warn_margin_pct`（默认 `10`）。
- `requirements`：需求条目数组，包含 `id`、`title`、`tier`（`fast` / `pr` / `nightly`）、`priority`（`mandatory` / `advisory`）、`objects`（关联模型实体或路径）、可选 `budget_id` 或内联 `budget`、`verification` 以及可选 `waiver`。

## 验证绑定类型

`verification.kind` 支持七类确定性绑定：

1. `formal-check`：绑定 `texsys check` 静态形式与领域规则检查，可按 `rule_id` 或 `file` 过滤。
2. `build-target`：绑定 `texsys build` 的指定 `target` 产物与判定，校验 `build/build.json` 的 `input_digest` 与 `inputs_consistent`。
3. `engineering-check`：绑定 `texsys engineering run <adapter>`，匹配 `result.checks` 中的 `check_id` 或整体 `assessment`，并继承其 `current` 与 `freshness` 校验。
4. `scenario`：绑定 `assets/scenarios/*.json` 瞬态或行为仿真（`scipy` / `openmodelica`），提取对应 `variable` 断言实算值，并同时校验场景源摘要与当前项目输入摘要。
5. `pex-budget`：绑定 `texsys pex extract` 产出的空间寄生参数预算或 LVS 匹配状态。
6. `package-test`：绑定 `texsys test` 产出的 `build/tests/results.json` 测试与断言结果。
7. `manual-signoff`：绑定人工评审交付物，要求显式声明 `reviewer`、项目内安全相对路径 `artifact` 及 `sha256:...` 固定摘要 `evidence_digest`；文件缺失或未固定摘要判定为 `indeterminate`，摘要失配判定为 `fail`。

## 性能预算裕量与豁免治理

- 当绑定验证返回有限数值 `actual` 且配置了 `budget_id` 或内联 `budget` 时，内核统一核算绝对裕量 `margin`、相对裕量 `margin_pct` 与占用率 `utilization_pct`；若实算结果突破项目预算上限（即使上游算例断言更宽松），该需求仍判定为 `fail`。
- 裕量低于 `warn_margin_pct`（不等式约束）时标记 `budget_status = "warning"`，并投影为 Tier 3 诊断警告。
- **豁免（Waiver）治理**：允许在需求中显式声明 `waiver`（必填 `id`、`reason`、`approved_by`，可选 `expires_at` 与项目内 `alternative_evidence`）。有效豁免仅将 `fail` / `indeterminate` 的有效状态映射为 `waived` 并永久保留 `raw_status`；过期或证据缺失的豁免立即失效并触发诊断错误，绝不掩盖失败。

## 鲜度失效、产物与四态退出码

- 由于需求文件位于 `src/` 下，修改任何需求、预算阈值、豁免声明或模型源文件均会改变 `input_digest`。只读 `texsys requirements trace` 检测到构建、工程校核、PEX 或仿真证据已过期时，自动标记 `freshness = "stale"` 并降级为 `indeterminate`，杜绝旧结果背书新需求。
- `texsys requirements verify` 按去重执行计划仅重跑缺失或过期的验证器，输出确定性追踪报告 `build/reports/requirements-trace.json` 与 `build/reports/requirements-trace.md`，并刷新 Tier 3 双锚定诊断（同步可供 SARIF 2.1.0、LSP 与 MCP 消费）。
- 所有命令行入口严格遵守四态退出码：`0 = pass`、`1 = fail`（存在未豁免 `mandatory` 失败）、`2 = error`（输入/配置/执行错误）、`3 = indeterminate`（证据缺失、过期或无法判定）。

## DevOps 与回归分层边界

`texsys` 仅负责确定性验证、追踪矩阵、JUnit XML 与语义 Diff（包括识别预算放宽 `relaxed` 与收紧 `tightened`）。外部编排通过标准集成接入：

- `texsys ide sync --git-hooks` 生成轻量本地 `.githooks/pre-commit`（仅跑 `fast` 剖面）与 `.githooks/pre-push`（跑 `pr` 剖面），避免把耗时仿真塞入本地提交阻塞开发。
- `texsys ide sync --github-actions --nightly` 与 `.github/actions/texsys-verify/action.yml` 提供 PR 门禁与夜间（Nightly）全量仿真回归模板。
