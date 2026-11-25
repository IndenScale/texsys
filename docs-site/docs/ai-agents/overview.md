---
title: AI 协作概览与工程红线
description: 全面了解 TexSys 的三大 AI 协作方式（Tex Studio 内置智能体、MCP Server 与计划式安全改图），以及为什么工程师必须用确定性内核管住大模型幻觉。
related:
  - title: Tex Studio 内置智能体与权限配置
    desc: 在桌面端配置 ACP / DSH 运行时、沙盒权限预设与 BYOK / BYOA 连接。
    cta: 配置桌面智能体 →
    href: /docs/ai-agents/studio-agent
  - title: MCP Server 接入与 11 项工具
    desc: 将 texsys mcp 接给 Antigravity IDE、VS Code 或 Claude Code。
    cta: 接入 MCP 工具 →
    href: /docs/ai-agents/mcp
---

# AI 协作概览与工程红线

工程系统设计有一条天然的紧箍咒：**一个 30 万行的工程 JSON 只要错了一个端口类型或少算一个弯头，就会引发整套图和清册的自相矛盾**。直接让通用大模型“靠记忆手改整个文件”，结果往往是删掉了隐含约束、编造了不存在的厂家型号。

TexSys 把 AI 在工程流程中的角色重新定义为“**读同一套真实诊断与索引、通过受控计划提议改图、改动立刻交回确定性引擎重算**”的协作者，并提供三条互相补位的接入方式：

<CapabilityGrid
  :columns="3"
  :items="[
    {
      tag: '桌面工作台',
      title: '内置智能体与权限配置',
      desc: '通过 ACP 接入 DeepSeek Harness 或 BYOK/BYOA 模型，按沙盒等级控制写盘权限。',
      href: '/docs/ai-agents/studio-agent',
    },
    {
      tag: '外部宿主通用',
      title: 'MCP Server 与 11 项工具',
      desc: '用标准 stdio 协议让 Antigravity IDE、VS Code 等调用检查、Diff 与场景读取工具。',
      href: '/docs/ai-agents/mcp',
    },
    {
      tag: '防漂移护栏',
      title: '计划式安全改图指南',
      desc: '掌握先 inspect、再 plan 预览摘要、确认后带修订锁 apply 落盘的四步闭环。',
      href: '/docs/ai-agents/plan-and-apply',
    },
  ]"
/>

## 按当前工作环境挑选 AI 接入方式

| 使用场景                                    | 推荐接入路径                           | 为什么选这一条                                                          |
| :------------------------------------------ | :------------------------------------- | :---------------------------------------------------------------------- |
| **在 Tex Studio 桌面端边看 3D/Git 边协作**  | **内置智能体面板（ACP / DSH / BYOK）** | 按 `Option+Cmd+B` 即可对话；支持按会话设定 `read-only` / `ask` 权限预设 |
| **在 Antigravity IDE / VS Code / CLI 协同** | **标准 MCP 服务（`texsys mcp`）**      | 直接暴露 11 个只读/计划工具与 4 项工程资源上下文，不依赖特定界面皮肤    |
| **编写自动化辅助脚本批量生成建议方案**      | **`texsys design plan` / `apply` CLI** | 命令行原生支持修订摘要锁定校验与非破坏预演，适合并入批量工程助手脚本    |

## 为什么工程场景不能让 AI 直接“全量盲写文件”？

1. **避免幻觉参数静默混进定型方案**：通过 `texsys_design_plan` 和内核状态检查，任何未经厂家确认而让智能体拟定的参数必须保留 `assumed` 等明确状态标记，不能被当成 `known` 暗中放行。
2. **避免大段改图盖掉人工微调与并发编辑**：所有通过工具的写盘请求都绑定输入文件哈希摘要；如果在你审阅计划期间文件刚被人工改过，`apply` 会当场拒绝覆盖。
3. **每次 AI 修改都留在普通源文件与 Git Diff 中**：智能体没有私有暗箱数据库——它的每一次调整都和工程师本人手改一样呈现在 `git diff` 与 `texsys diff` 语义对比报告里，一目了然可撤销。

## 全平台通用三条工程红线

无论通过内置智能体还是外部 MCP 客户端调用，均必须坚守三条底线：

1. **先查实再动图**：修改前优先让智能体调用诊断与索引工具读取现实状态，不允许凭猜测删改关键实例和保护约束；
2. **先 `plan` 预览再 `apply` 落盘**：所有模型修改建议均应先展示计划摘要与影响边界，经过确认后再写入工作区源文件；
3. **AI 与工具通过不替代人工签核**：即便 AI 连跑十次综合选出了貌似最优的配置、所有自动断言都返回退出码 `0`，多目标权衡、超边界风险评估与最终项目签核权责依然明确归属于工程师个人。

## 下一步

- 立即配置桌面内置智能体、DSH 运行时与隐私安全存储：[Tex Studio 内置智能体与权限配置](/docs/ai-agents/studio-agent)
- 把同样的工具组接进你现有的 Antigravity / VS Code / Claude Code：[MCP Server 接入与 11 项工具](/docs/ai-agents/mcp)
- 演练一次 `inspect → plan → apply` 防漂移操作闭环：[计划式安全改图指南](/docs/ai-agents/plan-and-apply)
