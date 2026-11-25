---
title: 运行验证与仿真可观测性
description: 在 Tex Studio 或 VS Code 中使用运行与验证（Run and Verify）中心，发起四层工程任务、识别过期证据，并区分仿真观测与求解器代码调试。
related:
  - title: 集成终端与工作区设置
    desc: 使用内置终端运行构建监听、查看输出日志并管理 tasks.json。
    cta: 查看终端与设置 →
    href: /docs/studio/terminal-and-settings
  - title: 读懂结果、证据与人工签核
    desc: 掌握退出码、四层运行状态与工程变更复核规范。
    cta: 学习读懂结果 →
    href: /docs/workflows/evidence-and-signoff
---

# 运行验证与仿真可观测性

**运行与验证（Run and Verify）** 是 Tex Studio（快捷键 `Cmd+Shift+D` / `Ctrl+Shift+D`）与 VS Code / Antigravity 共享的工程验证控制中心。它底层调用无界面 `texsys run` 来驱动形式检查、三维寄生提取、双循环综合与瞬态仿真，从而保证你在界面点击一次、在终端敲命令和在 GitHub CI 跑流水线得到完全一致的结论。

## 选择你的起点

- **刚打开示例工程，想跑一遍全套检查**：按下方「分步发起一次工程验证」直接运行物理验证分区任务；
- **刚改过参数，不确定之前出的图还算不算数**：查看「读懂当前与已过期证据状态」；
- **想自定义启动项或对接 VS Code**：查看「与 `.vscode/tasks.json` / `launch.json` 双向兼容」；
- **你是规则包或求解器开发者，需要加断点排查 Python 代码**：跳到文末「仿真观测 vs 求解器源码调试」。

## 前置条件

- 当前打开的文件夹根目录必须包含合法的 `texsys.toml` 清单文件；
- 若项目声明了外部能力包依赖，请先完成依赖同步（`texsys lock --check` / `texsys sync`）；
- 本机或桌面端自带环境中可执行 `texsys`（在命令行确认 `texsys run --list -p <项目目录>` 能列出任务）。

## 分步发起一次工程验证

1. 打开你的工程目录后，按 `Cmd + Shift + D`（Windows/Linux 为 `Ctrl + Shift + D`），或点击左侧活动栏的 **「运行与验证」** 图标。
2. 在侧栏中展开你需要运行的签核分区（例如先展开 **「物理验证（DRC / LVS / RC）」**），点击任意任务（如 `texsys check` 或 `texsys build`）旁的运行按钮。
3. 观察底部终端流式日志和 **「问题」** 面板：
   - 若返回 `Status: pass`（退出码 `0`），说明声明范围内的规则均满足；
   - 若检出超限或端口错接，点击问题条目即可直接跳回对应源文件行列。
4. 运行完成后，展开 **「运行记录与证据」** 分区，点击生成的报告（`.json` / `.md` / `.svg`）或三维场景（`.usda`），以普通文件方式直接打开审阅。

## 自动发现的四层签核分区

只要工程配置了有效 `texsys.toml`，「运行与验证」侧栏就会自动扫出项目输入与规则包，并按工程验证阶段组织为四个分区：

| 分区名称                       | 自动发现来源                                        | 典型运行任务                                                         |
| :----------------------------- | :-------------------------------------------------- | :------------------------------------------------------------------- |
| **物理验证（DRC / LVS / RC）** | `texsys.toml`、声明目标与规则包                     | `texsys check`、`texsys build`、`texsys diagnostics`                 |
| **寄生提取与后仿（PEX）**      | `*.routing.json` 与声明工况                         | `texsys pex extract --scene`、`texsys pex status`、`texsys pex eval` |
| **综合与高精度仿真**           | `*.intent.json`、`assets/scenarios/*.json`、`*.fmu` | `texsys sysda synthesize`、`texsys test`、`texsys sysda fmu-inspect` |
| **运行记录与证据**             | `build/` 下的运行清单与报告                         | 区分「当前（Current）」与「已过期（Stale）」结果，点击直达对应产物   |

## 读懂「当前（Current）」与「已过期（Stale）」状态

工程设计经常牵一发而动全身。为防止拿着昨天改图前跑通的旧报告去签字，「运行记录与证据」会对照最新输入文件摘要与工具指纹自动标注每份产物的新鲜度：

- **当前（Current）**：这份报告对应的源模型、`texsys.lock` 依赖包和求解器版本都与现在完全一致，可以直接作为当前版本的复核依据。
- **已过期（Stale）**：自从上次运行之后，你改动了 `src/` 参数、调整了 `texsys.lock` 依赖或升级了工具链，旧报告会自动标灰提醒，必须重跑对应任务刷新。

## 与 `.vscode/tasks.json` / `launch.json` 双向兼容

工作台不锁死专有任务格式，直接兼容团队常用的标准配置：

- 标准 `type: "shell"` 的 `.vscode/tasks.json`（驱动 `texsys check` / `build` / `pex` / `test` / `sysda`）；
- 标准 `debugpy`（`module: "texsys"`）的 `.vscode/launch.json`；
- 顶部 Launch Bar 同时读取项目里的 `.vscode/launch.json`（或 `.texsys/launch.json`），支持 JSONC 注释、尾逗号及 `${workspaceFolder}` / `${file}` 变量展开，并保留对既有工程 `texsys-*` 历史条目的只读兼容（`texsys-verify`、`texsys-pex`、`texsys-sysda`、`texsys-sim`、`texsys-cli`）。

如果当前项目还没有配置过这些文件，在工程根目录执行一行命令即可自动生成：

```bash
texsys ide sync --vscode -p .
```

## 仿真过程怎么看、求解代码怎么调？

物理系统仿真是连续时间与变步长数值求解（例如冷机群控切换或断电后水温瞬态攀升），这和传统软件开发“在某行代码打断点看单一变量”的心智模型完全不同。因此，TexSys 把**工程仿真观测**和**Python 源码调试**分成两条最合适的通道：

- **看物理过程与证据产物**：动态仿真与 FMI 2.0 联仿会完整记录 `time_s` 时间序列、带 `semantic_ref` 与单位的通道轨迹、阶跃/故障事件、越限极值点以及质量/压力/能量守恒残差报告，全部落盘在 `build/` 下方便回溯对比。
- **看图形反注与 3D 场分布**：通过 2D 原理图反注数值、时域波形和 3D OpenUSD + 压降/温升色标直观观察物理状态，而不把仿真步数硬编码成行号。
- **看双锚定报错定位**：断言失败、守恒误差超限或参数越界 `indeterminate` 会同时携带源码行列位置和模型实体路径，第一时间展现在问题面板、CI 报告与 AI 智能体视野里。
- **调 Python 求解器或规则包本身**：当你需要单步调试自研求解器或规则检查算法代码时，直接用 `texsys ide sync --vscode` 生成的 `debugpy` 配置打断点调试 Python 源码即可。

## 同源命令行对照

你在侧栏点击运行的所有任务，都可以随时切到终端用同源命令行重跑或导出自动化 JSON 目录：

```bash
texsys run --list --json -p examples/hvac-dynamic-station
```

## 常见问题排查

- **「运行与验证」侧栏一片空白**：确认打开的是工程根目录（该目录内含 `texsys.toml`），而不是外层父文件夹或单个子目录。
- **点击任务报错找不到 `texsys` 可执行文件**：若使用 VS Code / Antigravity，检查工作区 `.venv/bin/texsys` 是否存在，或在设置 `texsys.executablePath` 填入本机 `which texsys` 返回的绝对路径。
- **刚跑完任务，过了一会儿又显示 Stale**：检查是否有自动格式化或测试脚本顺带修改了 `src/` 或 `texsys.lock` 的内容，重新运行对应检查即可更新证据摘要。

## 下一步

- 详细学习如何阅读四层运行状态与签核清单：[读懂结果、证据与人工签核](/docs/workflows/evidence-and-signoff)
- 探索 PEX 寄生参数提取、FMI 联仿与双循环综合：[PEX 提取、联仿与双循环综合](/docs/workflows/pex-and-simulation)
- 把同样的验证任务直接挂到 Git Pull Request 上：[无界面 CI/CD 与质量门禁](/docs/workflows/ci-devops)
