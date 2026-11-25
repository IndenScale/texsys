---
title: MCP Server 与智能体协作
description: 在 Antigravity IDE、VS Code、Claude Code 与 Tex Studio 中启用标准 stdio MCP 服务，让 AI 通过 11 项确定性工程工具安全协作改图。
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

> **安全边界提示**：本地 `texsys mcp` 进程以你当前系统用户权限运行，但服务本身严格锁定在启动参数 `-p <项目目录>` 显式指定的工程根目录内，拒绝路径逃逸读写工程外的任意文件，且**所有模型修改必须先预览计划摘要后再落盘**。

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

## 暴露的 11 个确定性工程工具

| 工具名称                | 核心职责                | 典型用途                                                      |
| :---------------------- | :---------------------- | :------------------------------------------------------------ |
| `texsys_project_info`   | 读取项目清单与布局      | 检查 `texsys.toml`、依赖锁与目录健康状态                      |
| `texsys_diagnostics`    | 获取双锚定诊断          | 汇总 Tier 1 / 2 / 3 源码行列与工程实体报错                    |
| `texsys_list_tasks`     | 列出可执行工程任务      | 返回与 `texsys run --list --json` 一致的任务目录              |
| `texsys_run_task`       | 无界面执行工程任务      | 触发校验、构建、PEX 或综合并返回真实退出码与摘要              |
| `texsys_design_inspect` | 检视 SDL 或布局文档     | 读取当前源文件及输入修订标识                                  |
| `texsys_design_plan`    | 预览设计修改计划        | 校验修改请求并返回绑定修订摘要（`plan` digest），**不改磁盘** |
| `texsys_design_apply`   | 应用已预览的修改        | 仅当文件未在预览后发生外部漂移时才允许落盘写入                |
| `texsys_design_index`   | 读取模块与实例索引      | 获取部件库清单与递归实例层级                                  |
| `texsys_pex_status`     | 查询 PEX 与 LVS 状态    | 查看寄生提取产物、LVS 对账与预算裕量                          |
| `texsys_scene_inspect`  | 无界面检视 OpenUSD 场景 | 读取 `.usda` 对象、源码映射与 CAE 后处理场                    |
| `texsys_semantic_diff`  | 计算工程语义差异        | 对比当前工作区与指定 Git 基线的工程变化                       |

## 暴露的 4 项只读上下文资源

支持 MCP Resource 订阅的客户端可直接挂载以下四项只读上下文，省去反复贴文件的麻烦：

- `texsys://project/manifest` — 当前项目的 `texsys.toml` 清单
- `texsys://project/diagnostics` — 最新汇总的双锚定诊断快照
- `texsys://project/tasks` — 项目与工作区发现的验证任务清单
- `texsys://project/design-index` — 母版库定义与项目实例层级树

## 智能体协作工程红线

1. **所有改图先预览再落盘**：智能体应先通过 `texsys_design_plan` 生成计划摘要，再经 `texsys_design_apply` 写入普通源文件，所有变更最终落在 `git diff` 中接受审查。
2. **禁止绕过项目锁与路径边界**：`texsys mcp` 严格限制在显式声明的工程根目录内运行，不越界读写未授权路径。
3. **工具调用成功不等于工程签核**：智能体批量搜索、改参并跑通 `texsys_run_task` 后，仍须由承担工程责任的工程师审阅证据适用性与签核边界。

## 常见问题排查

- **宿主提示启动 MCP 失败或找不到 `uv` / `texsys`**：图形化客户端有时不会读取 shell 里的用户 `PATH`。把 `.vscode/mcp.json` 中的 `"command"` 改为绝对路径（如 `/Users/yourname/.local/bin/texsys`）是最稳妥的解法。
- **调用 `texsys_design_apply` 提示文件已发生变化被拒绝**：说明在生成预览计划之后、执行落盘之前，你在编辑器或终端改过该文件。让智能体重新读一遍并再生成一次 `texsys_design_plan` 即可。
- **如何单独测试本机 MCP 进程能否正常启动**：在终端运行 `texsys mcp -p <项目目录>`（或 `uv run --locked texsys mcp -p examples/minimal`），若进程静默阻塞等待 stdin JSON-RPC 输入，说明服务已成功就绪（按 `Ctrl+C` 退出）。

## 下一步

- 了解支撑各端一致性的 5 组开放协议边界：[跨宿主互操作协议总览](/docs/ai-agents/protocols)
- 在终端或编辑器里直接查看模型与诊断结构：[声明式建模与双锚定诊断](/docs/workflows/modeling-and-diagnostics)
- 理解工具跑通之后如何进行人工工程签核：[读懂结果、证据与人工签核](/docs/workflows/evidence-and-signoff)
