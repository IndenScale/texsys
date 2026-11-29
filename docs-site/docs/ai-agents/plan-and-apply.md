---
title: 计划式安全改图指南
description: 使用 texsys design inspect / plan / apply（及 MCP 同名工具）建立“先读后改、先预览计划摘要、防漂移落盘、立刻重检与语义对比”的工程安全更改闭环。
related:
  - title: MCP Server 接入与 17 项工具
    desc: 查看暴露给外部大模型的 texsys_design_inspect / plan / apply 具体工具参数。
    cta: 查看 MCP 工具集 →
    href: /docs/ai-agents/mcp
  - title: 读懂结果、证据与人工签核
    desc: 了解改完模型重新运行检查后，如何区分机器放行与工程师人工签核职责。
    cta: 阅读结果与签核 →
    href: /docs/workflows/evidence-and-signoff
---

# 计划式安全改图指南

让大模型或者批量自动化脚本直接打开几十 KB 的 JSON 源文件整段重写，最常发生两个灾祸：第一是“顺带删了另一处参数或搞乱结构”，第二是“你刚在编辑器里手调好某台冷机坐标，后台脚本又按旧文件内容一巴掌覆盖回来”。

TexSys 为命令行与 AI MCP 客户端统一内置了一套**防盲写、防并发覆盖的计划式变更引擎**：`inspect → plan → 审阅 → apply → verify`。

<DocCallout
  eyebrow="两阶段提交语义"
  title="没有经过 plan 的 digest 摘要，内核拒绝 apply 写盘"
  desc="texsys design plan 只算影响不碰磁盘，同时返回一个与当前源文件输入修订强绑定的摘要签名；只有目标文件未被第三方修改，apply 才会原子写回。"
  ctaLabel="查看完整设计命令帮助 →"
  ctaHref="/docs/reference/cli"
/>

## 四步安全改图闭环总览

```text
[1. Inspect 摸底] ──▶ [2. Plan 生成计划摘要] ──▶ [3. 工程师审阅] ──▶ [4. Apply 原子落盘 + Re-check]
  读取文档及输入       纯内存校验请求、产出         确认拟改动字段       校验文件未漂移才写入；
  修订标识（revision）  plan digest（不改磁盘）       与影响预期           写后立即 check + diff
```

## 在命令行亲自演练一次安全编辑

无论是自写自动化脚本还是排查智能体调工具的行为，你都可以用完全同源的 `texsys design` 命令执行：

### 第 1 步：读取文档与当前输入修订

```bash
texsys design inspect -p examples/minimal --source system.sdl.json
```

输出会完整返回 `system.sdl.json` 的当前内容以及一份唯一标识本次文件版本的**输入修订摘要**。

### 第 2 步：预演修改计划（`design plan`，不改任何磁盘文件）

把结构化修改请求保存为 JSON（或者直接通过标准输入 `-` 传入）。预览阶段内核会严格验证目标对象是否存在、修改类型是否合法，并算出具体的变更预览与 **`plan` 摘要令牌**：

```bash
texsys design plan path/to/edit-request.json -p examples/minimal
```

此时用 `git status` 检查工程目录，磁盘保持 100% 干净未修改。

### 第 3 步：核对计划摘要后带令牌原子写盘（`design apply`）

只有传入上一步返回的 `--plan <digest>` 摘要，写入请求才被允许继续执行：

```bash
texsys design apply path/to/edit-request.json \
  --plan <上一步返回的plan_digest> \
  -p examples/minimal
```

如果从运行 `plan` 到敲下 `apply` 期间，你在 **Tex Studio**、**VS Code** 或另一个终端里修改过同一个文件，或者另一个进程正持有 `.texsys-write.lock` 并发锁——**`design apply` 会当场拒绝落盘**并提示文件已漂移，要求重新执行 `plan`。

### 第 4 步：写后立刻执行检查与语义 Diff

落盘写入完成只是“改动上盘”，紧接着必须立刻复核拓扑合规性与整体影响：

```bash
texsys check -p examples/minimal
texsys diff --base HEAD -p examples/minimal
```

## 在 MCP 智能体对话中的对应调用节奏

当你在 **Antigravity IDE**、**VS Code** 或 **Claude Code** 中与 AI 协作时，以上四步对应这四个同名确定性工具：

1. 智能体先调 **`texsys_design_inspect`** 与 **`texsys_diagnostics`** 摸清现场；
2. 用户发出改参指示时，要求智能体先调 **`texsys_design_plan`**；
3. 智能体在聊天框贴出计划修改点，等待用户明确答复“确认写入”；
4. 智能体带上该计划的摘要触发 **`texsys_design_apply`**，紧跟着自动调用 **`texsys_run_task`** 与 **`texsys_semantic_diff`** 向工程师汇报最终验证变化。

## 自动生成器输出同样有保护：`texsys design generate`

针对需要写入布局生成结果的场景，CLI 同样提供：

```bash
# 先预览生成器待写入的显式记录与 plan digest，再传入 --apply 写盘
texsys design generate <package>:<generator> -p .
texsys design generate <package>:<generator> --apply <digest> -p .
```

所有生成的布局记录在源文件中具备明确的所有权标记；日后若通过可视化布局编辑器人工拖动其中某条记录，内核会自动补充 `detached_from` 脱离标记保护手工调整。

## 常见问题排查

- **`apply` 总是提示文件或修订已发生变化**：常见原因是编辑器的「自动保存」在你触发 `plan` 后重写了一遍文件格式，或者你在审批前顺手保存了另一处。只需重新让工具再跑一遍 `plan` 基于新版本号算出新 `digest` 即可。

## 下一步

- 查阅全部 17 个 MCP 工具和 6 项只读资源说明：[MCP Server 接入与 17 项工具](/docs/ai-agents/mcp)
- 了解依赖包版本升级也有完全对称的 `package plan` / `package apply` 护栏：[依赖管理与版本锁定](/docs/packages/dependencies)
