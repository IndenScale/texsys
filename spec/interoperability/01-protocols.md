# Texsys 跨宿主互操作协议规范 v1

> 本规范落实 [ADR-0038](../../docs/adr/0038-protocol-decoupling-and-headless-interoperability.md) 与 [DDR-0037](../../docs/ddr/0037-cross-ide-interoperability-and-run-parity.md)，定义 `texsys` 内核面向 Tex Studio、VS Code、Antigravity IDE、Headless CI 与外部 AI 智能体的五组标准协议边界。

## 1. 语言与诊断平面（LSP 3.17 + JSON Schema）

- **启动入口**：`texsys lsp [-p <root>]`（stdio JSON-RPC，标准 `Content-Length` 帧）。
- **覆盖文件**：`texsys.toml`、`texsys.lock`、`*.sdl.json`、`*.ir.json`、`*.placement.json`、`*.routing.json`、`*.intent.json`。
- **标准能力**：
  - 三级双锚定诊断（`textDocument/publishDiagnostics`）：Tier 1 编辑态、Tier 2 保存态、Tier 3 构建/DRC/LVS/PEX 产物监听；
  - `textDocument/hover`（含 PEX 寄生反注与后仿极值）、`textDocument/definition`、`textDocument/completion`、`textDocument/documentSymbol`、`textDocument/formatting`、`textDocument/codeAction`、`textDocument/inlayHint`、`textDocument/codeLens`；
  - `workspace/executeCommand`：`texsys.refreshDiagnostics`、`texsys.formatDocument`、`texsys.listTasks`。
- **JSON Schema 导出**：`texsys schema export -o <dir>` 输出标准 Draft 2020-12 Schema（`sdl.schema.json`、`placement.schema.json`、`routing.schema.json`、`intent.schema.json`、`ir.schema.json`），零扩展即可在任意支持 JSON Schema 的编辑器中使用。

## 2. 任务目录与配置同步平面（`texsys run` / `tasks.json` / `debugpy`）

- **单一任务事实源**：
  - `texsys run --list --json` 返回统一任务目录（合并 `.vscode/tasks.json`、`.vscode/launch.json` 与内核自动发现任务）；
  - `texsys run <task-id>` 在项目根目录执行对应任务并透传四态退出码。
- **跨 IDE 零锁定配置生成**：
  - `texsys ide sync --vscode` 生成纯标准 `type: "shell"` + `problemMatcher` 的 `.vscode/tasks.json` 与标准 `debugpy`（`module: "texsys"`）`.vscode/launch.json`；
  - 加 `--mcp` 同步生成 `.vscode/mcp.json`；加 `--github-actions` 同步生成 `.github/workflows/texsys-verify.yml`。
- **调试与仿真可观测性边界**：
  - 求解器与规则包 Python 源码调试直接使用标准 `debugpy`，不再提供或维护自研 DAP 适配器；
  - 物理仿真可观测性由结构化轨迹与守恒证据产物、求解进度/残差遥测流、跨宿主 `ViewBridge` 波形与 2D/3D 视图以及双锚定诊断承载。

## 3. CI / DevOps 交换平面（退出码 / SARIF 2.1.0 / JUnit / 语义差异 / OCI）

- **统一退出码**：`0 = pass`、`1 = fail`（工程约束违规）、`2 = error`（执行/配置异常）、`3 = indeterminate`（输入缺失或无法判定）。
- **SARIF 2.1.0**：`texsys diagnostics --format sarif -o build/diagnostics.sarif`，物理位置映射自 `SourceSpan`，逻辑实体位置映射自 `EntityAnchor`（`engineeringEntity` 与 `usdPrim`），跨文件关联映射自 `relatedLocations`。
- **JUnit XML**：`texsys test --junit build/junit.xml`。
- **工程语义差异**：`texsys diff --base <git-ref> [--base-dir <dir>] --format markdown|json`，自动识别 SDL 组件/实例/端口/连接、IR 机柜与总 IT 功耗、布局移动/脱离与依赖变更，并可由 Composite Action 自动写入 `$GITHUB_STEP_SUMMARY`。
- **可复用载体**：Composite Action `.github/actions/texsys-verify/action.yml` 与无界面 OCI 镜像定义 `integrations/ci/Containerfile`。

## 4. 智能体工具平面（MCP Server）

- **启动入口**：`texsys mcp [-p <root>]`（标准 newline-delimited JSON-RPC 2.0 stdio）。
- **标准配置示例（`.vscode/mcp.json` / Antigravity / Claude Code）**：

```json
{
  "servers": {
    "texsys": {
      "type": "stdio",
      "command": "texsys",
      "args": ["mcp", "-p", "${workspaceFolder}"]
    }
  }
}
```

- **工具集**：`texsys_project_info`、`texsys_diagnostics`、`texsys_list_tasks`、`texsys_run_task`、`texsys_design_inspect`、`texsys_design_plan`、`texsys_design_apply`、`texsys_design_index`、`texsys_pex_status`、`texsys_scene_inspect`、`texsys_semantic_diff`。
- **只读资源**：`texsys://project/manifest`、`texsys://project/diagnostics`、`texsys://project/tasks`、`texsys://project/design-index`。

## 5. 宿主无关视图桥（ViewBridge）

- 实现模块：[view-bridge.ts](../../src/texsys/assets/studio/view-bridge.ts)（`VIEW_BRIDGE_PROTOCOL = 1`，JSON-RPC 2.0 over `postMessage`）。
- 视图层仅依赖 `ViewTransport`（`postMessage` / `onMessage`）与具名 RPC 方法（`view.init`、`view.reload`、`view.openSource`、`view.revealEntity`、`layout.init`、`layout.applyEdit`、`workbench.init`、`workbench.api`、`workbench.exportText`），不直接引用 Electron Preload 或 VS Code Extension API。
- 已在同一视图契约下跨宿主复用：3D OpenUSD+CAE `SceneRenderer`、`DrawioPreview`、可编辑 `.placement.json` 布局编辑器与 `Tex Studio Rack Planner` 专业工作台。
