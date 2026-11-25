---
title: 跨宿主互操作协议总览
description: 面向工具扩展开发者与平台集成者，详解 LSP 3.17、Tasks/debugpy、SARIF/JUnit、MCP 与 ViewBridge v1 五组开放协议边界与自检方式。
related:
  - title: MCP Server 与智能体协作
    desc: 深入查看 AI 工具平面暴露的 11 个工程工具、4 项只读资源与安全预览机制。
    cta: 查看 MCP 指南 →
    href: /docs/ai-agents/mcp
  - title: VS Code / Antigravity 集成指南
    desc: 看这组开放协议如何在现有编辑器里落地为日常报错定位、任务和 3D 预览。
    cta: 查看 IDE 集成 →
    href: /docs/setup/ide-integration
---

# 跨宿主互操作协议总览

无论是 Tex Studio 桌面端、VS Code / Antigravity 扩展、CI 流水线还是外部 AI 智能体，都不需要自己重新实现一套物理求解或模型检查逻辑。`texsys` 无界面内核通过**五组工业开放协议**向所有宿主提供严格等价的工程语义（完整规范见仓库 `spec/interoperability/01-protocols.md`）。

## 按集成场景选协议

| 如果你要对接…                                          | 应该使用哪组协议平面                         | 核心内核入口                           |
| :----------------------------------------------------- | :------------------------------------------- | :------------------------------------- |
| **代码编辑器的报错波浪线、跳转、悬停与自动补全**       | 语言与诊断平面（LSP 3.17 + JSON Schema）     | `texsys lsp` / `texsys schema export`  |
| **编辑器的任务菜单与 Python 源码断点调试**             | 任务与配置同步平面（Tasks + debugpy）        | `texsys run` / `texsys ide sync`       |
| **GitHub / GitLab CI 质量门禁与审查报表**              | DevOps 交换平面（SARIF / JUnit / 语义 Diff） | `texsys diagnostics` / `test` / `diff` |
| **AI 编程助手、自动化 Agent 与工作流编排**             | 智能体工具平面（stdio MCP）                  | `texsys mcp`                           |
| **在自定义 Webview 中嵌入 3D OpenUSD / 图纸 / 布局器** | 宿主无关视图桥（ViewBridge v1）              | `postMessage` 桥接契约                 |

## 五大协议平面总览

| 协议平面                  | 内核入口 / 载体                        | 核心能力与规范标准                                                                  |
| :------------------------ | :------------------------------------- | :---------------------------------------------------------------------------------- |
| **1. 语言与诊断平面**     | `texsys lsp` + `texsys schema export`  | 标准 **LSP 3.17**（stdio `Content-Length` 帧）与 5 份 **JSON Schema Draft 2020-12** |
| **2. 任务与配置同步平面** | `texsys run` + `texsys ide sync`       | `.vscode/tasks.json`（`shell` + `$texsys`）与标准 `debugpy` `launch.json` 双向兼容  |
| **3. DevOps 交换平面**    | `texsys diagnostics` / `test` / `diff` | 四态退出码、**SARIF 2.1.0**、**JUnit XML**、Markdown 语义 Diff 与 OCI 容器          |
| **4. 智能体工具平面**     | `texsys mcp`                           | 标准 **MCP**（newline-delimited JSON-RPC 2.0 stdio），11 工具 + 4 只读资源          |
| **5. 宿主无关视图桥**     | `ViewBridge v1`（`postMessage`）       | 跨宿主复用 3D OpenUSD 预览、图纸预览、`.placement.json` 布局器与专业工作台          |

> **为什么不以 DAP（调试适配器协议）承载物理仿真可观测性？**
> DAP 面向的是命令式代码的“行断点与单点变量快照”，并不匹配声明式变步长瞬态方程、稳态代数及 PEX 场求解的心智模型。因此，Python 求解器或规则代码本身调试直接复用标准 `debugpy`；物理仿真的可观测性则交由结构化时间序列与守恒证据产物、求解进度遥测、`ViewBridge` 2D/3D 场图以及双锚定诊断承载。

## 1. LSP 3.17 与双锚定诊断载荷

运行 `texsys lsp [-p <root>]` 可覆盖 `texsys.toml`、`texsys.lock`、`*.sdl.json`、`*.ir.json`、`*.placement.json`、`*.routing.json` 与 `*.intent.json`，提供完整语言服务能力：

- 三级双锚定诊断发布（`textDocument/publishDiagnostics`）
- `hover`（含 PEX 提取与后仿极值）、`definition`、`completion`、`documentSymbol`、`formatting`、`codeAction`、`inlayHint` 与 `codeLens`
- 自定义命令执行（`workspace/executeCommand`）：`texsys.refreshDiagnostics`、`texsys.formatDocument`、`texsys.listTasks`

每条诊断的 `data` 载荷固定携带 `rule_id`、`tier`、`status`、`anchor`、`standard_clause`、`evidence_ref` 与 `suggested_fix`，并同步映射为标准 LSP `relatedInformation`，确保即使是不识别自定义 `data` 的通用编辑器也能正常跳转定位。

## 2. ViewBridge v1 跨宿主视图桥

工程可视化界面（三维场景渲染 `SceneRenderer`、矢量图纸预览 `DrawioPreview`、可视化布局编辑器与机柜规划工作台）通过协议层（`src/texsys/assets/studio/view-bridge.ts`，`VIEW_BRIDGE_PROTOCOL = 1`）与具体桌面或编辑器宿主完全解耦：

- 视图组件只依赖标准 `postMessage` / `onMessage` 通道与具名 RPC 方法（`view.init`、`view.reload`、`view.openSource`、`view.revealEntity`、`layout.init`、`layout.applyEdit`、`workbench.init`、`workbench.api`、`workbench.exportText`）；
- 因此同一套三维与布局交互组件无需改写核心业务逻辑，即可同时稳定运行在 **Tex Studio** 与 **VS Code / Antigravity Custom Editor Webview** 中。

## 本地协议自检命令

集成或调试第三方宿主时，可以先用下面几条命令快速确认协议输出是否符合预期：

```bash
# 导出全套标准 JSON Schema 供通用编辑器补全与校验
texsys schema export --output build/schemas

# 列出工作区任务目录供自定义任务集成器消费
texsys run --list --json -p examples/hvac-dynamic-station

# 导出全量双锚定 JSON 诊断检查载荷结构
texsys diagnostics --json -p examples/hvac-dynamic-station
```

## 安全与权限边界

所有协议前端只做极薄接入封装，全部校验逻辑、锁核对与文件路径安全检查都收敛在单一 Python 内核中：

- `texsys mcp` 与 `texsys run` 严格限制在显式声明的工程根目录内执行，拒绝路径逃逸与越权绕过 `texsys.lock`；
- 通用编辑器即便尚未安装专用可视化扩展，仍可通过 `texsys ide sync --vscode` 与标准 JSON Schema 完整获得编辑校核、任务运行、调试与 CI 门禁等价性。

## 下一步

- 把智能体协议接入你的日常工作流：[MCP Server 与智能体协作](/docs/ai-agents/mcp)
- 查阅五份标准 JSON Schema 文件定义：[JSON Schema 数据契约](/docs/reference/schemas)
- 了解无界面命令在 CI 中如何被脚本消费：[无界面 CI/CD 与质量门禁](/docs/workflows/ci-devops)
