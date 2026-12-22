---
title: MCP Server 与智能体协作
description: 在 Antigravity IDE、VS Code、Claude Code 与 Tex Studio 中启用标准 stdio MCP 服务，让 AI 通过 25 项确定性工程工具安全协作改图。
related:
  - title: 快速入门：AI 智能体（MCP）
    desc: 几步完成配置，并直接复制 3 条安全有效的工程问答指令上手试用。
    cta: 前往快速入门 →
    href: /docs/?tab=mcp
  - title: 跨宿主互操作协议总览
    desc: 查看 LSP、Tasks、SARIF、MCP 与 ViewBridge 五组开放协议边界与自检命令。
    cta: 查看协议总览 →
    href: /docs/ai-agents/protocols
---

# MCP Server 与智能体协作

让大模型直接手写一大段工程 JSON 很容易出现“幻觉编造管径、漏掉端口或者悄悄删掉约束”。TexSys 内置标准的 **Model Context Protocol（MCP）** 服务端（`texsys mcp`），把底层确定性内核的**检查、对比、场景读取与计划式改图**封装为标准工具，让外部 AI 智能体与桌面工作台智能体调用同一套规则引擎。

<DocCallout
  eyebrow="立刻试用"
  title="在对话框里直接让 AI 帮你核查工程"
  desc="配置好 MCP 后，无需自己翻几十个文件——直接让智能体查诊断、算语义 Diff，甚至先预览改参影响再决定是否写入。"
  ctaLabel="打开 AI 智能体快速入门 →"
  ctaHref="/docs/?tab=mcp"
/>

## 前置条件与安全边界

在启用 MCP 服务前，先确认以下两点：

- 本机已安装 `texsys` 命令行内核（独立单行安装或源码环境均可），且运行 `texsys --version` 正常；
- 待操作目录是一个包含 `texsys.toml` 的有效工程根目录。

> **安全边界提示**：本地 `texsys mcp` 进程以你当前系统用户权限运行。工程路径默认限制在启动参数 `-p <项目目录>` 指定的根目录内，结构化设计修改提供计划／应用或 `dry_run` 预览能力；`texsys_design_apply_and_check` 在 `dry_run=false`（默认）时会原子写入，因此应先预览再执行。工具成功不代表工程通过，最终修改仍须通过 Git diff 和工程检查审查。

## 三种宿主接入方式

### 方式 1：一条命令自动生成标准工作区配置（推荐）

在工程根目录执行以下命令，自动写入 `.vscode/mcp.json`（不会覆盖已有文件）：

```bash
# 独立安装的全局 CLI 环境：
texsys ide sync --vscode --mcp -p <项目目录>

# 或在源码仓库中使用 uv：
uv run --locked texsys ide sync --vscode --mcp -p <项目目录>
```

自动生成的配置文件结构如下（独立 CLI 安装时可将 `command` 直接设为 `"texsys"`）：

```json
{
  "servers": {
    "texsys": {
      "type": "stdio",
      "command": "uv",
      "args": ["run", "--locked", "texsys", "mcp", "-p", "${workspaceFolder}"]
    }
  }
}
```

### 方式 2：手动配置到 Antigravity / VS Code / Claude Code

在 **Antigravity IDE**、**VS Code** 或 **Claude Code** 中，将标准 `stdio` MCP 客户端指向上述启动命令即可（如果使用独立单行安装的 CLI，直接配置 `"command": "texsys"`, `"args": ["mcp", "-p", "${workspaceFolder}"]` 更简洁）。如果你已经在 VS Code 或 Antigravity 安装了 `texsys-vscode` 扩展，扩展会自动向支持的宿主注册该服务，通常无需手写配置文件。

### 方式 3：在 Tex Studio 桌面端直接使用

**Tex Studio** 桌面端侧栏自带智能体面板，通过 ACP 对接 DeepSeek Harness（DSH）与本机模型配置文件（`~/.config/texsys/studio-agents.json`），所有改图操作同样落盘到普通源文件并在 Git Diff 中留痕。

## 一次完整的安全协作工作流示例

与智能体协作改图时，推荐遵循「先读后改、先预览再写入、写完必重检」的四步节奏：

1. **先摸清现状**：向智能体发送 _“检查当前工程有没有未通过的规则或参数问题，列出涉及的文件和设备。”_ 智能体会自动调用 `texsys_project_info` 与 `texsys_diagnostics` 汇总真实问题，不会凭空猜测。
2. **再生成修改计划预览**：发送 _“把冷机额定容量先预览调整为 150 kW，展示修改计划与影响摘要，暂时不要写入文件。”_ 智能体调用 `texsys_design_plan`，返回绑定当前文件版本的 `plan` 摘要给你审阅。
3. **确认无误后落盘写入**：在对话框回复确认应用。智能体调用 `texsys_design_apply` 时，内核会自动校验目标文件在你审阅期间没有被其他人改过，确认无漂移才写入 `src/` 源文件。
4. **立刻重检并看语义差异**：智能体继续调用 `texsys_run_task` 与 `texsys_semantic_diff`，让你在 `git diff` 之上核对最终指标变化。

## 暴露的 25 个确定性工程工具

以下名称与用途按当前 `src/texsys/mcp_server.py` 的 `_tool_definitions` 与 `_call_tool` 注册实现核对：

| 工具名称                        | 核心职责                | 典型用途                                                                                                   |
| :------------------------------ | :---------------------- | :--------------------------------------------------------------------------------------------------------- |
| `texsys_project_info`           | 读取项目清单与布局      | 检查工程初始化、名称、source／assets／build 目录和锁文件是否存在                                           |
| `texsys_project_init`           | 初始化工程目录结构      | 在 MCP 服务授权根内创建标准 `texsys.toml`、`src/`、`assets/`、`build/` 最小布局                            |
| `texsys_diagnostics`            | 获取双锚定诊断          | 按 Tier 1／2／3 汇总源码行列与工程实体诊断，可输出 JSON、SARIF 2.1.0 或智能体修复反馈                      |
| `texsys_list_tasks`             | 列出可执行工程任务      | 返回 `tasks.json`／`la.json` 或自动发现的项目验证、构建、PEX、SysDA 与工作区任务                           |
| `texsys_run_task`               | 无界面执行工程任务      | 按任务 ID 运行已发现任务，返回实际退出码、状态和输出                                                       |
| `texsys_design_inspect`         | 检视 SDL 或布局文档     | 读取源文件内容及当前输入修订摘要                                                                           |
| `texsys_design_plan`            | 预览结构化设计修改      | 校验 SDL／布局编辑请求并返回绑定修订的 `plan` 摘要，不写磁盘                                               |
| `texsys_design_apply`           | 应用已预览的结构化修改  | 携带原请求和精确 `plan` 摘要，校验未漂移后落盘                                                             |
| `texsys_pex_status`             | 查询 PEX 与 LVS 状态    | 读取寄生提取产物、专业、LVS 对账和网络数量                                                                 |
| `texsys_scene_inspect`          | 无界面检视 OpenUSD 场景 | 读取 `.usda` 的对象摘要、Prim Path、语义引用、类型和 CAE 叠加元数据，最多返回 200 个对象                   |
| `texsys_design_index`           | 读取模块与实例索引      | 获取母版库、模块清单、实例树与布局源                                                                       |
| `texsys_semantic_diff`          | 计算工程语义差异        | 对比 Git 基线或快照目录中的 SDL、IR、布局、依赖和诊断变化                                                  |
| `texsys_design_capabilities`    | 查询语义编辑能力        | 列出可编辑源文件、当前修订及准确的操作 schema                                                              |
| `texsys_design_apply_and_check` | 执行语义修改并复核诊断  | 按操作顺序校验 SDL／布局修改，可原子应用并返回诊断差异；`dry_run=true` 只预览，默认 `dry_run=false` 会写入 |
| `texsys_requirements_verify`    | 追踪或验证需求与预算    | 按 fast／pr／nightly 或自定义 profile 追踪，可执行缺失或过期验证器                                         |
| `texsys_signoff_pack`           | 执行签核门禁并封存卷宗  | 按 `.deck.json` 执行验证，生成不可变 `.txdeck`，可选归档和失败诊断草稿                                     |
| `texsys_signoff_verify`         | 离线验证签核卷宗        | 校验 `.txdeck` 目录或归档的摘要、文件、密码学签名和交付物来源                                              |
| `texsys_judge`                  | 运行约束落地验证与估值  | 执行增量验证、5D 估值和诊断梯度报告                                                                        |
| `texsys_pdk_catalog`            | 检索多视图 PDK 设备族   | 搜索内置包源、已锁定依赖与项目 `pdk-overlays` 中的多视图标准单元目录                                       |
| `texsys_pdk_scaffold`           | 脚手架生成多视图 PDK    | 按结构化规格校验并生成完整五视图 PDK 模块（`module.toml`、SDL、Liberty `.lib`、行为、几何与符号）          |
| `texsys_pdk_inspect`            | 检视并插值评估 PDK 单元 | 按目录路径或 `@package/slug` 读取 PDK 契约，可选传入工况角点计算 `.lib` 查表插值                           |
| `texsys_package_add`            | 声明并锁定能力包依赖    | 向 `texsys.toml` 添加本地或包源依赖并确定性更新 `texsys.lock`                                              |
| `texsys_spec_read`              | 读取受控工程规范 JSON   | 读取 `derived-design`、`cost-quota`、`rule-profile`、`requirements`、`signoff-deck` 及其 SHA-256 摘要      |
| `texsys_spec_write`             | 受摘要与 Schema 保护写  | 校验规范 Schema 与 `expected_digest` 乐观锁后原子写入工程 JSON 规范（支持 `dry_run` 预览）                 |
| `texsys_render_diagnostic_view` | 无头渲染 3D 诊断视图    | 渲染半透明建筑壳 + 分色管综 + 违例高亮与 HUD 审计卡片（PNG/SVG），向多模态智能体返回结构化摘要与图像附件   |

`texsys_design_plan`／`texsys_design_apply` 与 `texsys_design_apply_and_check` 是两类编辑入口：前者要求计划摘要，后者用 `dry_run` 控制预览或写入。实际使用时应先预览，再执行写入，避免把工具调用成功误当作工程通过。

## 暴露的 6 项只读上下文资源

有效工程根目录（存在 `texsys.toml`）下注册 6 项只读资源；非工程目录不注册 `manifest`，其余 5 项仍可列出：

| 资源 URI                             | 内容                                                    |
| :----------------------------------- | :------------------------------------------------------ |
| `texsys://project/manifest`          | 权威项目配置与依赖清单 `texsys.toml`（TOML）            |
| `texsys://project/diagnostics`       | 当前 Tier 1／2／3 双锚定诊断快照（JSON）                |
| `texsys://project/tasks`             | 已发现的验证、构建、PEX、SysDA 与工作区任务目录（JSON） |
| `texsys://project/design-index`      | SDL 定义、母版库、实例与布局索引（JSON）                |
| `texsys://project/edit-capabilities` | 可编辑源文件、修订与语义操作 schema（JSON）             |
| `texsys://project/requirements`      | 当前需求追踪矩阵与性能预算裕量（JSON）                  |

## 智能体协作工程红线

1. **所有改图先预览再落盘**：智能体应通过 `texsys_design_plan` 生成计划摘要，再经 `texsys_design_apply` 写入；或对 `texsys_design_apply_and_check` 先设 `dry_run=true`，核对后再写入。所有变更最终落在 `git diff` 中接受审查。
2. **禁止绕过项目锁与授权路径**：工程读写和路径参数应限制在显式声明且已授权的工程根目录内；验证器、PDK overlay、规则、成本或天气文件等显式外部输入只按调用目的读取，不因工具成功而扩大授权范围。
3. **工具调用成功不等于工程签核**：智能体批量搜索、改参并跑通 `texsys_run_task` 后，仍须由承担工程责任的工程师审阅证据适用性与签核边界。

## 常见问题排查

- **宿主提示启动 MCP 失败或找不到 `uv` / `texsys`**：图形化客户端有时不会读取 shell 里的用户 `PATH`。把 `.vscode/mcp.json` 中的 `"command"` 改为绝对路径（如 `/Users/yourname/.local/bin/texsys`）是最稳妥的解法。
- **调用 `texsys_design_apply` 提示文件已发生变化被拒绝**：说明在生成预览计划之后、执行落盘之前，你在编辑器或终端改过该文件。让智能体重新读一遍并再生成一次 `texsys_design_plan` 即可。
- **如何单独测试本机 MCP 进程能否正常启动**：在终端运行 `texsys mcp -p <项目目录>`（或 `uv run --locked texsys mcp -p examples/minimal`），若进程静默阻塞等待 stdin JSON-RPC 输入，说明服务已成功就绪（按 `Ctrl+C` 退出）。

## 下一步

- 了解支撑各端一致性的 5 组开放协议边界：[跨宿主互操作协议总览](/docs/ai-agents/protocols)
- 在终端或编辑器里直接查看模型与诊断结构：[声明式建模与双锚定诊断](/docs/workflows/modeling-and-diagnostics)
- 理解工具跑通之后如何进行人工工程签核：[读懂结果、证据与人工签核](/docs/workflows/evidence-and-signoff)
