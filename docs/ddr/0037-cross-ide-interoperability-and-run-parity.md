# DDR-0037：跨 IDE 互操作交互约定与运行配置对等体验

- 状态：已接受
- 日期：2026-11-21
- 关联决策：[ADR-0038](../adr/0038-protocol-decoupling-and-headless-interoperability.md)、[DDR-0036](0036-studio-run-and-verify-activity.md)、[DDR-0008](0008-studio-integrated-terminal-and-panel-system.md)、[DDR-0022](0022-studio-unified-file-visibility-and-welcome-native-picker.md)

## 背景

[DDR-0036](0036-studio-run-and-verify-activity.md) 在 Tex Studio 中引入了「运行与验证（Run and Verify）」Activity，并支持通过 `.vscode/launch.json` 配置验证、PEX、综合与仿真任务。但当同一个工程仓库同时被工程师在 Tex Studio、VS Code、Antigravity IDE 与 GitHub Actions 中打开时，仅靠 `launch.json` 的私有 `texsys-*` 类型会带来三类交互割裂：

1. 在原生 VS Code 或 Antigravity IDE 中按 `F5` 运行私有类型配置会触发未注册调试器错误；
2. 工程师在 VS Code 中维护的标准 `.vscode/tasks.json` 构建与检查任务无法在 Tex Studio「运行与验证」中直接复用；
3. 前端自行推导的命令参数一旦与 `texsys` CLI 不一致（例如旧实现误将工况仿真映射为 `texsys evaluate` 而非 `texsys test --scenario`），会导致 Studio 与终端/CI 行为不一致。

## 设计决策

### 1. 工作区运行配置零锁定（双文件对等兼容）

- Tex Studio「运行与验证」同时读取并展示工作区的 **`.vscode/tasks.json`**（标准 VS Code shell 任务）与 **`.vscode/launch.json`**（标准 `debugpy`/`python`/`node`/`shell` 及既有 `texsys-*` 兼容配置）。
- 顶部 Launch Bar 与分区列表清晰区分条目来源：`tasks.json`、`launch.json` 或自动发现；当工作区已存在 `.vscode/tasks.json` 时优先识别并并入对应分类（物理验证 / PEX / 综合与仿真 / 自定义），不强制改写用户已有配置。
- 一键初始化或命令行执行 `texsys ide sync --vscode` 时，优先生成对 VS Code、Antigravity IDE 与 Tex Studio **三端零扩展直接可运行** 的 `.vscode/tasks.json`（含 `problemMatcher`）及标准 `debugpy` `.vscode/launch.json`。

### 2. 命令同源与终端透明反馈

- 「运行与验证」中所有任务均映射为真实、可复制的 `texsys` CLI 命令（如 `texsys check`、`texsys build --target ...`、`texsys test --scenario ... --backend ...`、`texsys pex extract --scene`、`texsys sysda synthesize ...`），在卡片/列表悬停与 `Texsys CLI` 输出通道中完整展示实际执行命令。
- 不隐藏私有执行魔法：工程师将任一命令复制到 VS Code 终端、Antigravity 终端或 GitHub Actions YAML 中执行，应得到完全一致的退出码、诊断输出与 `build/` 证据产物。

### 3. 跨宿主诊断与渐进增强体验

- **基准层（所有支持 LSP / SARIF 的编辑器与 CI）**：提供源码行波浪线、Problems 面板列表、规范条款与建议修复文案、跨文件 `relatedInformation` 跳转、Hover 寄生反注数值、InlayHint 预算裕量提示以及文档内 CodeLens 快速入口。
- **增强层（Tex Studio 及未来的 Webview 扩展）**：在基准层之上叠加文本 ↔ 2D 图纸 / 3D OpenUSD 实体的双锚定联动高亮、母版库拖放和布局编辑器，不改变底层源文件格式或校验语义。

### 4. 非侵入式项目目录约定

- 互操作配置统一落在业界标准位置（`.vscode/tasks.json`、`.vscode/launch.json`、`.github/workflows/texsys-verify.yml`），均为可读、可 `git diff` 审查的纯文本 JSON/YAML；Tex Studio 不要求向工程目录写入私有二进制工程文件。

## 心智负担与边界情况

- **同时存在 `tasks.json` 与 `launch.json`**：列表按「项目显式配置（`tasks.json`、`launch.json`）优先，内核自动发现次之」呈现，并通过来源标识区分，避免重复困惑。
- **JSONC 注释与变量展开**：读取 `.vscode/tasks.json` 与 `.vscode/launch.json` 均容忍标准 JSONC 注释、尾逗号以及 `${workspaceFolder}`、`${file}`、`${relativeFile}` 变量替换；语法错误时在顶部给出可读提示并提供直接打开源文件修复的入口，同时保留自动发现任务可用。
- **外部编辑刷新**：在 VS Code、Antigravity 或终端中修改 `tasks.json`、`launch.json` 或 `texsys.toml` 后，Tex Studio 随文件/项目修订刷新自动重载任务列表，无需重启窗口。

## 验收标准

1. 在仅包含标准 `.vscode/tasks.json`（`type: "shell"`）的工程中，Tex Studio「运行与验证」能够解析并执行其中的 `texsys` 与自定义任务，来源正确标注为 `tasks.json`。
2. 在同时包含 `.vscode/tasks.json` 与 `.vscode/launch.json` 的工程中，两类配置共同呈现且不互相覆盖；仿真工况统一编译为有效命令 `texsys test --scenario ... --backend ...`。
3. 通过 `texsys ide sync --vscode` 生成的 `.vscode/tasks.json` 与 `.vscode/launch.json` 在 VS Code / Antigravity IDE 中无私有类型报错，在 Tex Studio 中同样可直接触发执行。
4. 现有「运行与验证」测试、i18n 校验与桌面打包验收全部通过。
