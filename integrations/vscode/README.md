# Texsys VS Code / Antigravity 扩展

本目录提供面向 VS Code、Antigravity IDE 及兼容 Open VSX 宿主的极薄协议扩展 `texsys-vscode`，遵循 [ADR-0038](../../docs/adr/0038-protocol-decoupling-and-headless-interoperability.md) 与 [协议规范 v1](../../spec/interoperability/01-protocols.md)，不包含任何工程计算逻辑，全部能力均经由标准协议对接无界面 `texsys` 内核：

1. **LSP 3.17**：拉起 `texsys lsp`，原生提供 Tier 1/2/3 双锚定诊断、Hover（含 PEX 反注）、定义跳转、补全、文档符号大纲、CodeAction 快速修复、格式化、PEX 预算 InlayHint 与 CodeLens。
2. **原生任务（TaskProvider）、源码调试与语义差异**：查询 `texsys run --list --json`，在原生「运行任务」中列出检查、构建、PEX、SysDA 与仿真任务（附带 `$texsys` Problem Matcher）；提供 `Texsys: Show Engineering Semantic Diff` 命令对比工程语义变更。Python 求解器源码调试通过 `texsys ide sync --vscode` 生成的标准 `debugpy` 配置完成，物理仿真可观测性由结构化轨迹/守恒证据产物、双锚定诊断与 ViewBridge 视图承载。
3. **JSON Schema 与 MCP 自动注册**：打包并注册 `texsys schema export` 导出的 5 份标准 Draft 2020-12 Schema；在支持 `mcpServerDefinitionProviders` 的 VS Code / Antigravity 宿主中自动注册 `texsys mcp`。
4. **ViewBridge 跨宿主视图与侧栏**：
   - 原生侧栏 **Template Library** 与 **Project Instances** 树视图（`texsys design index`）；
   - 只读工程预览（`texsys.artifactPreview`）：复用 Tex Studio 同源 Three.js `SceneRenderer`（3D OpenUSD + CAE 色标 + 实体跳源码）、`DrawioPreview` 与 SVG 预览（保存自动热更新）；
   - 可编辑布局器（`texsys.layoutEditor`）：复用 `layout-model.ts` 直接编辑 `.placement.json` 并同步原生 `TextDocument`（支持 Undo/Redo 与 `detached_from`）；
   - 专业工作台（`Texsys: Open Rack Planner Workbench`）：经由 ViewBridge 直接承载未改动的 `Tex Studio Rack Planner`。

## 构建与打包 VSIX

```bash
node integrations/vscode/build.mjs
node integrations/vscode/package-vsix.mjs
```

打包产物输出至 `integrations/vscode/build/texsys-vscode-0.1.1.vsix`，可直接通过 `code --install-extension` 或 Antigravity IDE 安装。
