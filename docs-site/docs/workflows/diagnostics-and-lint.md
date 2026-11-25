---
title: 三级双锚定诊断、Lint 与格式化
description: 深入理解 TexSys 的 Tier 1/2/3 三层统一诊断模型、源码行列与模型实体双锚定结构，以及 check、lint、format 与 SARIF 2.1.0 导出工作流。
related:
  - title: 诊断规则码与排障参考
    desc: 逐条查阅 S001 / F001 / P001~P003 / L001~L015 / PEX / SIM 规则说明与修复方法。
    cta: 查阅规则码参考 →
    href: /docs/reference/diagnostic-codes
  - title: 声明式建模与 SDL 语法
    desc: 从最小双泵示例学起，写好组件端口、实例覆盖与网络拓扑。
    cta: 回到建模基础 →
    href: /docs/workflows/modeling-and-diagnostics
---

# 三级双锚定诊断、Lint 与格式化

工程审查最耗精力的动作往往发生在报错之后：**“日志里报了一个设备代号不合规，它到底写在哪个文件的哪一行？”**

TexSys 把格式校验、形式化拓扑检查、行业规范审查以及三维 PEX/仿真断言统一收纳到同一套**三级双锚定诊断引擎（`texsys diagnostics`）**中：无论你在 **Tex Studio**、**VS Code** 还是 **CI 流水线**运行检查，每条报错都会同时钉死在**源码行列位置**和**工程模型对象路径**两端。

<DocCallout
  eyebrow="查规则详情"
  title="想查具体规则码（如 L005、PEX201、SIM301）为什么触发？"
  desc="规则码字典完整收录了全部 Tier 1~3 报错条件与一一对应的快速修复建议。"
  ctaLabel="查看诊断规则码参考 →"
  ctaHref="/docs/reference/diagnostic-codes"
/>

## 三层诊断架构分工

| 诊断层级                    | 覆盖引擎来源                          | 捕捉哪类工程问题                                                                                                |
| :-------------------------- | :------------------------------------ | :-------------------------------------------------------------------------------------------------------------- |
| **Tier 1（formal）**        | `texsys:formal` 形式化内核            | 项目清单缺失（`P001~P003`）、JSON 语法错误（`S001`）、SDL 端口错连与环路（`L001~L015`）、布局校验               |
| **Tier 2（rules）**         | `texsys:rules` 已锁定能力包规则       | 代码规范风格（`F001`/`F000`）、专业静态检查（如 HVAC / GB 50174 静态校核规则）                                  |
| **Tier 3（build/pex/sim）** | `texsys:pex` / `texsys:sim` / `build` | LVS 对账孤立/断路（`PEX101~103`）、寄生压降超预算（`PEX201`）、仿真断言失败（`SIM301`）、交付构建错误（`B001`） |

## 什么是“双锚定”结构？

运行 `texsys diagnostics --json` 时，每条诊断条目同时携带有助于人与程序联动定位的两组坐标：

- **源码锚点（`span`）**：精确记录问题所在 `file` 的 `line`、`column`、`end_line`、`end_column` 与 `json_pointer`（例如 `/components/TwoPumpLoop/connections/0`），供编辑器画波浪线和终端 `$texsys` 匹配跳转；
- **工程实体锚点（`anchor`）**：精确记录 `entity_id`、`object_path`（例如 `TwoPumpLoop.pump-02`），三维物理类问题还会附加 OpenUSD 的 `prim_path`，供 3D 视口高亮与 AI 智能体按工程名精确检索；
- **证据与关联位置（`evidence_ref` / `related`）**：跨文件问题（如原理图预算被三维布线超出）还会附带 `related` 关联路由文件和实测数值明细。

## 核心命令日常协同节奏

### 1. 风格规范查验与无损格式化：`lint` & `format`

团队协同修改纯文本 JSON 最怕“改了 1 处数字却因缩进或键序不同在 Git 里飙红 50 行”。

```bash
# 只检查源码JSON格式风格，不改写磁盘（不规范时报告 F001）
texsys lint -p .

# 预览将产生的格式 Diff（不写入）
texsys format --diff -p .

# 仅检查不改盘（常用于 CI 门禁，发现需整理文件返回非零状态）
texsys format --check -p .

# 原地按统一 2 空格缩进与确定键序重写源文件
texsys format -p .
```

> **安全性保证**：`texsys format` 严格按同值重排（`ensure_ascii=False, indent=2, sort_keys=True`），不改动任何数值、字符串或参数状态语义，并通过原子临时文件替换写入。

### 2. 基础拓扑与领域校验：`check`

日常改图后随手跑一遍 `texsys check -p .`：它会依次校验 `texsys.toml` 与目录完整度、所有 `*.sdl.json` 跨文件 `imports` 解析和端口约束、`*.placement.json` 合法性以及已锁定能力包的静态检查规则；加上 `--json` 可输出机读结果。

### 3. 按需汇聚全量诊断与导出报告：`diagnostics`

当需要同时汇集 Tier 1~3、按层过滤或导出标准化审查清单时，使用 `texsys diagnostics`：

```bash
# 全量打印人类可读双锚定文本报告
texsys diagnostics -p .

# 只采集第 1 层形式校验与第 2 层规范规则（跳过耗时的第 3 层仿真读取）
texsys diagnostics --tier 1,2 -p .

# 导出结构化 JSON 快照
texsys diagnostics --json -o build/diagnostics.json -p .

# 导出通用 SARIF 2.1.0 报告（可直接上传 GitHub Code Scanning 等平台）
texsys diagnostics --format sarif -o build/texsys.sarif -p .
```

## 常见问题排查

- **跑完 `texsys test` 后在 `diagnostics` 没看到新失败项**：Tier 3 会扫描项目 `build/` 下的构建清单、`build/pex/` 及 `build/tests/scenarios/**/results.json` 等既有产出，再将其投影为双锚定诊断；请先确认对应任务（如 `texsys build`、`texsys pex extract` 或 `texsys test`）已执行完毕，并核对这些结果是否标注为 `Current`（当前有效）。
- **只修改了 `src/` 一个字母就出现大量规则报错**：先用 `texsys diagnostics --tier 1` 检查是否存在 `S001`（JSON 语法错误，如多了一个尾逗号或漏了双引号）。单处语法失败会阻断后续节点解析，优先修通 Tier 1 即可恢复清晰报错列表。

## 下一步

- 对照全部规则码定位具体报错：[诊断规则码与排障参考](/docs/reference/diagnostic-codes)
- 将诊断流水线和 SARIF 接入 PR 门禁：[无界面 CI/CD、SARIF 与质量门禁](/docs/workflows/ci-devops)
- 掌握所有同源图纸和清册构建方式：[同源出图与多专业交付构建](/docs/workflows/build-and-deliverables)
