---
title: 源代码管理（Git）与语义 Diff
description: 在 Tex Studio 中使用内置 Git 源代码管理视图查看红绿行级差异、暂存提交与审阅历史时间线，并结合 texsys diff 总结真实工程语义变动。
related:
  - title: 编辑 SDL 与智能辅助
    desc: 查看改图时的实时问题提醒、规范化格式如何配合减少无意义 Git 噪音。
    cta: 了解格式化与编辑 →
    href: /docs/studio/editing-and-lsp
  - title: 无界面 CI/CD、SARIF 与质量门禁
    desc: 了解将本地提交推送至 GitHub / GitLab 后如何自动触发流水线把关。
    cta: 查看 CI 门禁配置 →
    href: /docs/workflows/ci-devops
---

# 源代码管理（Git）与语义 Diff

传统 CAD/BIM 项目最让总工头疼的事之一就是：**“对方发回一个‘新版图纸’，我怎么才能在一分钟内确切知道他到底改了哪几台设备、删了哪根支管，是不是悄悄调低了冗余裕量？”**

因为 TexSys 的全部源输入和配置都是结构化纯文本，Git 这套经过全球数千万软件工程师验证的协作底座可以原原本本地替你管好每一次变更，而 **Tex Studio** 直接内置了原生源代码管理与工程语义对比能力。

<AnnotatedShot
  src="/showcase/studio-scm-real.webp"
  alt="Tex Studio 原生 Git 源代码管理与行级差异审查界面"
  title="Tex Studio · 原生 Git 行级差异审查"
  caption="不必打开额外 Git 客户端，直接在工作台左侧核对文件更改清单、提交时间线并并排查看红绿行级增删。"
  :pins="[
    { num: 1, x: 11, y: 19, title: '变更暂存与提交说明', desc: '单文件或批量暂存修改，核对无误后写明变更说明提交到本地分支。' },
    { num: 2, x: 11, y: 58, title: '提交历史时间线', desc: '直观回看历次设计方案演进节点，随时对比任意历史提交。' },
    { num: 3, x: 42, y: 74, title: '红绿行级差异对比', desc: '精确高亮相较于基线删掉的旧数值与新增的工程参数行。' }
  ]"
/>

## 在工作台使用原生 Git 管理设计分支

按 `Ctrl + Shift + G`（macOS 也支持 `Cmd + Shift + G`）或点击左侧活动栏的源代码管理图标即可打开视图：

1. **辨别父仓库与当前项目目录**：如果你的工程是一个独立大型单体仓库下的某个子项目，界面支持在父 Git 仓库边界与当前打开工程子目录范围之间切换焦点，不至于在几千个无关仓库文件里翻找今天改过的几张 JSON。
2. **红绿行级差异核对**：点击「更改」列表中的任意 `.sdl.json`、`.placement.json` 或 `texsys.toml`，中央编辑区立刻并排或内联打开差异视图——红色标记被改掉或删除的旧口径，绿色标记新增或新调参数。
3. **暂存、放弃与提交**：
   - 核对无误的单文件点击暂存（Stage），若不慎调偏可直接点撤销更改回到上一基线；
   - 在上方输入框写清工程变更目的（如 `feat: 提升 1 号泵扬程至 23 m 并同步锁定`），点击提交写入当前分支；
   - 在底部「提交历史时间线」里，随时点击往期任一节点查看当时完整差异记录，方便追溯某项选型是什么时候由谁调整的。

> **保持 Diff 干净的小窍门**：提交前先跑一次 `texsys format`（或在编辑器里触发规范格式化）。统一两空格缩进与确定键序能彻底消灭“改了一个数字却带出上百行排版位移”的评审噪音。

## 进阶：叠加“工程语义 Diff”，让评审直接读懂业务后果

单纯的文本行差异擅长回答 **“第 42 行从 `22` 改成了 `23`”**，但会审时项目负责人真正关心的是：

- 这一改让总用电量或冷机负载变动了多少 kW？
- 新增、删掉了哪些设备实例和端口连接？
- 是否引入或消除了某几条国标规则或 PEX 超预算诊断？

这时，把 Git Diff 和内置引擎提供的 **工程语义 Diff** 配合起来就是完美搭档：

```bash
# 对比当前未提交工作区与 HEAD
texsys diff --base HEAD

# 对比当前分支与 origin/main，导出可贴进评审单的 Markdown 报告
texsys diff --base origin/main -o build/review-summary.md
```

在 **VS Code / Antigravity** 中也可以直接通过命令面板执行 **`Texsys: Show Engineering Semantic Diff (vs HEAD)`** 一键查看同样一份语义变动汇总。

## 常见推荐协作节奏

1. 从受保护主干拉出一个任务分支（如 `feat/cdu-6x-redundancy`）；
2. 编辑源模型 / 布局坐标 → 在桌面端「运行与验证」跑通 `texsys check`、`texsys build` 与关键仿真工况；
3. 切回「源代码管理」仔细过一遍每条红绿行差，跑一遍 `texsys diff --base HEAD` 核对无意外连带波动；
4. 写明改动依据与当前证据状态后提交并发起 Pull Request，交给团队与 CI 门禁复核。

## 常见问题排查

- **源代码管理面板提示目录未初始化 Git 或看不到修改**：确认工程文件夹或其上层祖先目录中存在 `.git`；若是全新创建的示例目录（如跑过 `texsys init` 的文件夹），打开内置终端运行一次 `git init && git add . && git commit -m "init"` 即可开始版本追踪。

## 下一步

- 学习如何使用工作台下方的交互终端与配置文件：[集成终端与工作区设置](/docs/studio/terminal-and-settings)
- 看看推送到远端仓库后 CI 如何帮你守门：[无界面 CI/CD、SARIF 与质量门禁](/docs/workflows/ci-devops)
