# DDR-0036：Tex Studio 运行与验证（Run and Verify）Activity 与 launch.json 兼容

- 状态：已接受
- 日期：2026-11-21
- 关联决策：[ADR-0026](../adr/0026-git-build-workflow-and-devops-boundary.md)、[ADR-0028](../adr/0026-git-build-workflow-and-devops-boundary.md)、[DDR-0008](0008-studio-integrated-terminal-and-panel-system.md)

## 背景

随着 `texsys` 落地多层次的静态签核与动态求解能力——包括形式检查与领域 DRC、跨专业联邦 LVS、领域 RC 校核、三维路由 PEX 寄生提取与 Pre/Post-Layout 后仿、AIDC 快/慢双循环综合以及 SciPy / OpenModelica / FMI 2.0 `.fmu` 高精度仿真——工程师需要一个统一的侧栏入口组织、触发并复查这些验证与仿真任务，而不必在终端反复手敲长参数命令。

## 设计决策

1. **Activity Bar 顺序与快捷键**
   - 在核心 Activity Bar 中新增 `run`（「运行与验证」 / `Run and Verify`），图标对标 VS Code Run and Debug（播放与检错轮廓），位置严格位于 **源代码管理（`scm`）之后、扩展（`extensions`）之前**。
   - 绑定标准快捷键 `Cmd+Shift+D` / `Ctrl+Shift+D`（`workspace.run`）。
2. **界面与 VS Code Run and Debug 对标，并兼容标准 `launch.json`**
   - 顶部提供标准 Launch Bar（开始运行 ▶ 按钮 + 配置下拉选择器 + 打开/创建 `launch.json` 齿轮按钮）。
   - 自动读取 `.vscode/launch.json` 或 `.texsys/launch.json`（支持 JSONC 注释、尾逗号与 `${workspaceFolder}` / `${file}` 变量展开），一键创建时生成带注释的 `.vscode/launch.json` 并按普通文件在编辑器打开。
   - 支持原生工程类型（`texsys-verify`、`texsys-pex`、`texsys-sysda`、`texsys-sim`、`texsys-cli`）及通用 `python` / `debugpy` / `node` / `shell` 配置。
3. **四层 EDA 签核折叠分区（复用于 `SidePaneContainer`）**
   - **物理验证 (DRC / LVS / RC)**：自动发现 `texsys check`、`texsys build`、`texsys diagnostics` 与 `texsys.toml` 声明的 LVS / DRC / RC 目标。
   - **寄生提取与后仿 (PEX)**：`texsys pex extract --scene`、`texsys pex status` 及各工况的 Post-Layout 后仿。
   - **综合与高精度仿真**：自动发现 `*.intent.json`（双循环综合）、`assets/scenarios/*.json`（SciPy 与 OpenModelica DAE）及 `*.fmu`（FMI 2.0/3.0 灰盒检视）。
   - **运行记录与证据**：按项目修订版本区分「当前」与「已过期（Stale）」，并列出签核报告、SVG 帕累托图与 OpenUSD 场景，点击严格按 ADR-0028 作为普通文件打开。
4. **同源执行边界**
   - 所有配置均编译为确定性 `texsys` CLI 命令，经由底部集成终端与 `Texsys CLI` 输出通道执行，保证与 CI 及 Agent 行为字节级一致，不新增专用工程变更审批页。
