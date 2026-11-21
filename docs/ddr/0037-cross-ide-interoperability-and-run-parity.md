# DDR-0037：运行与验证面板的多来源呈现与跨宿主渐进增强体验

- 状态：已接受
- 日期：2026-11-21
- 关联架构决策：[ADR-0038](../adr/0038-protocol-decoupling-and-headless-interoperability.md)（无界面任务目录、`.vscode/tasks.json` 与 `launch.json` 互操作契约及目录约定均以该 ADR 为准）
- 关联交互决策：修订 [DDR-0036](0036-studio-run-and-verify-activity.md) 的配置入口呈现；关联 [DDR-0008](0008-studio-integrated-terminal-and-panel-system.md)、[DDR-0022](0022-studio-unified-file-visibility-and-welcome-native-picker.md)

## 用户体验与交互背景

[DDR-0036](0036-studio-run-and-verify-activity.md) 在 Tex Studio 中引入了「运行与验证」侧栏活动，但在工程师同时使用 Tex Studio、VS Code 与 Antigravity IDE 时，早期界面存在三类体验割裂：

1. 侧栏只呈现 `.vscode/launch.json` 与自动发现项，用户在其他 IDE 中维护的 `.vscode/tasks.json` 任务在 Tex Studio 中不可见；
2. 多来源配置并存时缺少来源标注与优先级规则，工程师难以分辨某一条目来自显式配置还是内核自动发现；
3. 点击运行按钮后界面不直接展示真实执行的 CLI 命令，用户无法放心复制到外部终端或 CI 中复现。

底层协议、任务发现内核、四态退出码与零扩展文件生成契约由 [ADR-0038](../adr/0038-protocol-decoupling-and-headless-interoperability.md) 规定；本文仅约束界面呈现、操作反馈与跨宿主体验分层。

## 设计决策与规范约束

### 1. 多来源任务呈现与来源标注

- 「运行与验证」顶部的 Launch Bar 与折叠分区列表统一呈现三类来源：`tasks.json`、`launch.json` 与内核自动发现，并在条目上以清晰来源标识区分，不互相覆盖或静默改写用户已有配置。
- 列表遵循**显式配置优先、自动发现次之**的排序与归类规则，按物理验证、PEX、综合与仿真、自定义分区折叠展示。
- 一键初始化操作生成标准配置后以普通文件在编辑器中打开，遵循 [ADR-0038](../adr/0038-protocol-decoupling-and-headless-interoperability.md) 的零扩展互操作约定。

### 2. 命令透明反馈与可复制性

- 卡片／列表悬停提示与底部 `Texsys CLI` 输出通道完整展示实际执行的确定性 `texsys` CLI 命令，不隐藏私有执行参数。
- 工程师在界面中看到并复制的命令，可直接粘贴到任意外部终端或 CI 中获得一致反馈。

### 3. 跨宿主体验的基准层与渐进增强分层

- **基准层（任意支持 LSP／SARIF 的编辑器）**：源码波浪线、问题面板列表、规范条款与建议修复文案、跨文件 `relatedInformation` 跳转、悬停寄生反注数值、内联预算裕量提示与文档内 CodeLens 入口。
- **增强层（Tex Studio 及后续 Webview 扩展）**：在基准层之上叠加文本与 2D 图纸／3D OpenUSD 实体的双向高亮联动、母版库拖放与布局编辑器；增强层只提升空间理解与操作效率，不改变底层校验结论。

## 心智负担与边界情况

- **配置并存不困惑**：当工作区同时存在 `tasks.json` 与 `launch.json` 时，通过来源标识与显式优先顺序消除重复感，避免用户误以为两份文件互相冲突。
- **JSONC 语法错误降级**：解析 `.vscode/tasks.json` 或 `.vscode/launch.json` 失败时，在面板顶部给出可读错误提示与「打开源文件修复」入口，同时保持内核自动发现的任务仍可正常展示和执行。
- **外部编辑实时同步**：用户在 VS Code、Antigravity 或终端中修改 `tasks.json`、`launch.json` 或 `texsys.toml` 后，Tex Studio 随文件与项目修订刷新自动重载任务列表，无需重启窗口。

## 可用性走查与验收标准

1. 在仅含标准 `.vscode/tasks.json` 的工程中，「运行与验证」清晰标注来源为 `tasks.json` 并可触发执行；在同时含 `tasks.json` 与 `launch.json` 的工程中两类条目共存且来源可辨。
2. 悬停任一任务条目并在 `Texsys CLI` 输出通道中核对，均可看到完整可复制的真实命令行；仿真工况显示标准 `texsys test --scenario ...` 命令。
3. 故意向 `.vscode/tasks.json` 引入语法错误时，顶部出现可读提示与打开文件入口，且自动发现分区仍可点击运行。
4. 现有「运行与验证」测试、i18n 校验与桌面打包验收全部通过。
