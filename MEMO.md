# 项目备忘录

本文件是仓库顶层**导航索引**，只指向唯一权威文档，不重复正文。

## 名称与定位

- **texsys**（textual system）：**SysDA**（System Design Automation，系统设计自动化）是方法论，**SDL** 是系统描述语言与语义标准，**texsys** 是 SDL 的参考实现、一体化工具链与生态。
- **Tex Studio**：基于 Electron 与 Python Sidecar 的插件式多专业工作台，现行界面与宿主契约统一维护在 [spec/studio/](spec/studio/01-workbench.md) 与 [ADR-0021](docs/adr/0021-tex-studio-plugin-based-disciplinary-workbenches.md)。
- **当前主线**：聚焦 **AIDC（智算中心）跨专业工程闭环**（PDK 建族、布局布线／寄生提取、快慢双循环签核、Harbor 离线评测与 RL Gym Env）；内核保持大型工业综合体领域中立，边界见 [ADR-0039](docs/adr/0039-industrial-complex-sysda-paradigm-and-short-term-aidc-focus.md) 与 [范围契约](docs/scope.md)。暖通（HVAC）冷启动继续作为物理求解与出图回归基线。

## 权威文档入口

| 文档                                                              | 职责                                                   |
| ----------------------------------------------------------------- | ------------------------------------------------------ |
| [战略与工程缺口清单](docs/gaps.md)                                | 8 大维度 24 项系统缺口、优先级与未来里程碑             |
| [开放问题](docs/open-questions.md)                                | 尚未定案的规范语义与设计待决项（含触发条件）           |
| [架构决策记录（ADR）](docs/adr/README.md)                         | 最小必要核心架构决策索引（14 项）                      |
| [现行规范（`spec/`）](spec/sdl/00-overview.md)                    | SDL、构建、签核与 Studio UI/UX 唯一现行规范            |
| [Harbor 评测环境](benchmarks/harbor/README.md)                    | 离线沙箱镜像、防作弊裁判与多模型评测榜单               |
| [当前范围](docs/scope.md)                                         | 本期承诺边界、精度假设与验收口径                       |
| [工程 POC 仪表盘](docs/engineering-poc.md)                        | G01—G14 当前结论与 AIDC 贯通算例状态                   |
| [项目进度审查](docs/progress.md)                                  | 当前能力矩阵与关键里程碑摘要                           |
| [六大 PV 域架构与红线](docs/pv-domains-roadmap.md)                | 六大基础检查域正交分层、红队防误签红线与现状           |
| [五层表征金字塔与可能性空间](docs/representation-pyramid-memo.md) | 纵向五层同源表征 × 横向多候选/多工况本体论与断层诊断   |
| [金字塔与可能性空间 Backlog](docs/pyramid-feature-backlog.md)     | `PB-01`—`PB-12` 五域功能规约、验收门禁与三波次依赖规划 |
| [统一语言词表（UL）](docs/ul/README.md)                           | 跨专业核心术语定义                                     |
| [《设计自动化原理》](设计自动化原理/00-前言与导读.md)             | 方法论参考读物（不构成规范约束）                       |

## 三条不可让渡的纪律

1. **未知与失败不得被当作通过**：已知、假设、待定、缺失、不适用、执行失败必须具有不同语义。
2. **方案与证据同时生成**：检查通过不等于现实成功；结论必须带依据、适用条件与误差口径。
3. **自动化不转移责任**：风险接受与价值权衡保留明确的人工决策位置。
