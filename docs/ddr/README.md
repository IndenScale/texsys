# 设计决策记录

设计决策记录（DDR）用于记录对产品人机交互、界面信息架构、视觉系统、体验准则或设计系统有重要影响的决策，以及作出决策时的背景、取舍和后果。

DDR 与 [ADR](../adr/README.md)（架构决策记录）对标并平行管理：

- **ADR** 负责系统架构、契约协议与技术实现路线；
- **DDR** 负责界面与用户体验设计决策、工作台交互心智模型与设计系统规范。

## 原则

- 一项重要设计/交互决策对应一份 DDR，避免把多个无关决策捆在一起。
- DDR 记录“为什么这样设计与取舍”；规范文档/代码实现描述“当前具体尺寸与行为”。
- 已接受的设计决策需要改变时，新增 DDR 取代旧决策，不悄悄改写历史。
- DDR 应简洁、具体，并记录交互负面影响、心智负担、边界情况和走查验收标准。

## 状态

- `提议`：仍在讨论或评审，尚未形成正式约束。
- `已接受`：当前有效，后续界面与交互实现应严格遵守。
- `已弃用`：不再适用，但没有被特定 DDR 直接取代。
- `已取代`：由另一份 DDR 取代，必须链接到后继决策。

## 编号与命名

```text
ddr/NNNN-short-title.md
```

编号递增且不复用（如 `0001-studio-workbench-spatial-and-interaction-principles.md`）。新文档可从 [模板](TEMPLATE.md) 开始。

## 决策索引

| 编号                                                                     | 决策                                                                                        | 状态   |
| :----------------------------------------------------------------------- | :------------------------------------------------------------------------------------------ | :----- |
| [0001](0001-hvac-workbench-interface-round1.md)                          | 落实暖通 EDA 类工作台的分栏布局、信息架构与连续交互                                         | 已接受 |
| [0002](0002-studio-uiux-guidelines.md)                                   | 操作按钮仅显示图标且与标签同排，建立快捷键键帽与面板动作菜单展开方向规范                    | 已接受 |
| [0003](0003-studio-interaction-design.md)                                | 常驻活动栏、连续尺寸过渡、面板拖动折叠与图纸相机隔离                                        | 已接受 |
| [0004](0004-studio-titlebar-and-menu.md)                                 | 统一 40 像素标题栏、工具栏按钮规范与下挂式命令中心                                          | 已接受 |
| [0005](0005-studio-core-editor.md)                                       | 集成 Monaco 源码编辑、资源管理器树对齐与根节点操作、外部修改比对、资源管理器大纲            | 已接受 |
| [0006](0006-studio-code-search.md)                                       | 搜索替换双行组、整词／正则／大小写保持、Unicode 字符定位与行合并折叠                        | 已接受 |
| [0007](0007-studio-source-control.md)                                    | 本地 Git 差异浏览、项目／仓库范围隔离、批量暂存与提交历史图                                 | 已接受 |
| [0008](0008-studio-integrated-terminal-and-panel-system.md)              | 对标 VS Code 的底部终端模块、面板控制与下拉菜单交互系统                                     | 已接受 |
| [0009](0009-studio-visual-identity-and-logo-design.md)                   | Tex Studio 视觉识别（VI）系统、标志语义与正交节点设计演进                                   | 提议   |
| [0010](0010-studio-disabled-action-feedback.md)                          | 在主要操作旁说明禁用原因和可执行的下一步                                                    | 已取代 |
| [0011](0011-studio-disabled-action-tooltip.md)                           | 通过浮层说明禁用原因，保持面板布局稳定                                                      | 已接受 |
| [0012](0012-studio-file-preview-and-source.md)                           | 统一文件组件与「预览 / 源代码」，专业能力只替换预览实现                                     | 已接受 |
| [0013](0013-studio-editor-actions-and-open-with.md)                      | 统一打开方式与文件类型默认值，提供 Markdown 编辑、预览、分栏和共享文档                      | 已接受 |
| [0014](0014-studio-editor-group-actions-and-disk-comparison-removal.md)  | 编辑器更多菜单管理当前组，删除磁盘比较流程和单一打开方式选择器                              | 已接受 |
| [0015](0015-studio-explorer-workspace-section-and-project-root.md)       | 区分资源管理器面板、工作区分区与项目根，明确工具栏归属和折叠职责                            | 已接受 |
| [0016](0016-studio-explorer-and-activity-context-menus.md)               | 按右键命中位置管理资源管理器视图、活动入口和工作台布局                                      | 已接受 |
| [0017](0017-studio-status-bar.md)                                        | 分离工作区与活动编辑器状态，提供问题和任务入口及可配置的状态栏                              | 已接受 |
| [0018](0018-studio-status-bar-editor-and-workbench-actions.md)           | 补齐状态栏的通用 IDE 入口和编辑器操作，工程状态在其后扩展                                   | 已接受 |
| [0019](0019-studio-status-bar-branch-picker-and-connection.md)           | 从状态栏直接创建和签出 Git 分支、标签，连接中断时提供重试                                   | 已接受 |
| [0020](0020-studio-empty-workspace-full-shell-and-bare-entry.md)         | 空白工作区保留完整外壳，默认入口无重定向                                                    | 已接受 |
| [0021](0021-studio-statusbar-flush-and-empty-workbench-parity.md)        | 状态栏贴底、问题计数常显、移除键盘布局入口，空白工作区搜索与大纲／时间线                    | 已接受 |
| [0022](0022-studio-unified-file-visibility-and-welcome-native-picker.md) | 统一文件可见性契约（VS Code files.exclude 默认＋设置覆盖），欢迎页原生选择器对标 vscode.dev | 已接受 |
| [0023](0023-studio-project-explorer-outline-and-timeline.md)             | 项目模式资源管理器大纲与按文件时间线，标题视图菜单对标参照                                  | 已接受 |
| [0024](0024-studio-usd-scene-view.md)                                    | USD 场景的工作区全屏、键盘浏览与构件检查                                                    | 已接受 |
| [0025](0025-file-editor-shell-and-usd-inspection.md)                     | 文件预览器复用工作台外壳，USD 属性随选择在右侧浮出                                          | 已接受 |
| [0026](0026-usd-selection-and-inspection-layout.md)                      | USD 多选、固定属性上置和右侧等高布局                                                        | 已接受 |
| [0027](0027-studio-usd-preview-interaction.md)                           | USD 预览器的资源、属性、导航、构件速览和修饰键多选                                          | 已接受 |
| [0029](0029-studio-view-selector-and-scene-camera.md)                    | 统一编辑／预览区的查看方式选择器，调整场景取景与缩放入口并提供固定机位                      | 已接受 |
| [0030](0030-studio-agent-panel.md)                                       | 右侧面板改为专职智能体面板，空白工作区与项目模式均可对话                                    | 已接受 |
| [0031](0031-studio-agent-panel-vscode-parity.md)                         | 对标 VS Code 开源实现的智能体面板会话栏、双层输入区与模型／Harness／权限选择器              | 已取代 |
| [0032](0032-studio-agent-panel-grid-and-model-sliders.md)                | 智能体面板双层网格对齐、ChatGPT 风格双滑块与按 Provider 堆叠的模型目录                      | 已取代 |
| [0033](0033-studio-agent-panel-qoder-redesign.md)                        | 对标 Qoder 重新设计智能体面板：会话标签、历史快速选择、品牌空态、单层输入区与侧挂模型设置   | 已接受 |
| [0034](0034-studio-agent-composer.md)                                    | 智能体输入区：命令、系统附件、权限与上下文用量                                              | 已接受 |
| [0035](0035-studio-editor-tab-context-menus.md)                          | 标签栏与标签页右键菜单、四向分栏和窗口转移                                                  | 已接受 |
| [0036](0036-studio-run-and-verify-activity.md)                           | 运行与验证活动栏入口及 `launch.json` 兼容                                                   | 已接受 |
| [0037](0037-cross-ide-interoperability-and-run-parity.md)                | 跨 IDE 互操作交互约定与运行配置对等体验（tasks.json / launch.json 双兼容与同源命令）        | 已接受 |
