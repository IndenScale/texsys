# 项目进度审查

> 本页仅保留**当前能力矩阵**与**核心里程碑摘要**；逐日过程日志与早期历史记录请查阅 Git 提交历史。
>
> 当前边界见 [范围契约](scope.md)，G01—G14 验收仪表盘见 [工程 POC 仪表盘](engineering-poc.md)，系统级能力缺口见 [缺口清单](gaps.md)。

## 当前能力矩阵

| 模块                        | 当前状态                    | 核心实现与证据边界                                                                                                                                                                                                                                                                                  |
| :-------------------------- | :-------------------------- | :-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **工作区与包治理**          | 已收敛                      | 19 个工作区包（17 个工程能力／组件包 + 2 个 Studio 插件），`tests/test_package_topology.py` 守护全仓清单与锁文件一致；`judge` 仅消费项目锁定依赖闭包                                                                                                                                                |
| **Harbor 评测与防作弊裁判** | L1–L3 已落地                | 离线镜像 `texsys-harbor-base:0.1.0`、四重防作弊 `harbor_grader`、8 项 L1–L5 种子任务（含 2 项 ECO、1 项帕累托、1 项 UNSAT）及多模型榜单（`kimi` 8/8、`codex` 7/8、本地 DSH 4/8）；尚缺 L4 绿地从零设计、全量 `strict-derived`、慢循环门禁与高吞吐 RL Gym Env（[GAP-08](gaps.md)–[GAP-10](gaps.md)） |
| **多视图 PDK 标准库**       | 公开标定已扩充              | `aidc-vendor-pdk`（26 个标准单元，含 11 个 Colossus 级硬件单元）与 `ocp-pdk`（16 族单元）提供多视图与公开参考标定 `.lib`；越界返回 `indeterminate`，尚缺实测校准（[GAP-17](gaps.md)）                                                                                                               |
| **快／慢双循环综合与 P&R**  | 概念闭环已跑通              | 支持带矩形柱网障碍的切片排布、0 碰撞 AABB DRC、正交 A\* 路由、`recommended-layout.usda` 导出、铜光互连悬崖与 PEX；慢循环执行 FMI 2.0 联仿与 PID 振荡签核；尚未支持开放拓扑综合与异形／跨层场地（[GAP-03](gaps.md)、[GAP-05](gaps.md)）                                                              |
| **SDL 与运行时契约**        | 子集已实现                  | JSON 交换子集 v1/v2、形式检查、格式化、输入快照、统一诊断／状态／退出码、防自报严格派生；一等 `.sdl` 文本语法与跨层级匿名 Net 仍待补齐（[GAP-12](gaps.md)、[GAP-13](gaps.md)）                                                                                                                      |
| **几何、OpenUSD 与可视化**  | 诊断／宣传强，工程 B-rep 弱 | 已落地 Headless 3D 诊断视图、Studio X-Ray、卫星孪生 3 幕动画与 OpenSCAD + Cycles PBR 宣传渲染；但工程几何层仍以 `unit_brep_cube.usda` 缩放盒子占位，真实 `usd-brep`（SMLib）Spike 与 SDL↔USD 映射未闭环（[GAP-01](gaps.md)、[GAP-02](gaps.md)）                                                     |
| **暖通回归与出图**          | 历史基线可用                | 同源 BOM、系统图、原理图、SVG/draw.io 投影与集总动态求解（SciPy + OpenModelica 三工况一致验证）；单页根网络子集，跨页与跨主机字体未锁定（[GAP-19](gaps.md)）                                                                                                                                        |
| **Tex Studio 与 AI 集成**   | 本地 v1 已落地              | Electron 桌面宿主 + Python stdio Sidecar、通用编辑器／预览器、HVAC 与机柜规划插件、24 项 MCP 工具与 6 项只读资源；远程执行与跨专业提资未实现（[GAP-21](gaps.md)、[GAP-22](gaps.md)）                                                                                                                |

## 关键里程碑摘要

| 日期           | 里程碑                                       | 核心交付                                                                                                                                                                                       |
| :------------- | :------------------------------------------- | :--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **2026-12-10** | Harbor 1.0 评测环境、Colossus PDK 与 3D 诊断 | 落地 [ADR-0045](adr/0045-harbor-terminal-bench-eval-environment.md)、8 题 Harbor 评测与多模型榜单、11 个 Colossus 级 PDK、卫星孪生 3 幕动画、Headless 3D 诊断与 OpenSCAD + Cycles PBR 宣传管线 |
| **2026-12-09** | 工作区包拓扑收敛                             | 27 个子包按复用与信任边界收敛为 19 包；通用冷机／UPS 归位；MCP 工具扩至 24 项                                                                                                                  |
| **2026-11-29** | 公共运行时契约收敛                           | 统一 SDL Schema、输入快照、诊断、状态优先级、退出码与严格派生边界                                                                                                                              |
| **2026-11-27** | AIDC 六域联合签核                            | `nvidia-gb300-ai-factory` 与 `aidc-6domain-signoff` 贯通六域 RC 与 `.txdeck` 签核封存                                                                                                          |
| **2026-11-21** | PDK 建族与双循环综合                         | 落地厂商公开资料 PDK、FMI 2.0 灰盒联仿、PID 振荡签核、避柱 P&R 及双项目实测                                                                                                                    |
| **2026-11-05** | 同源暖通链路基线                             | 跑通 SDL → BOM / 原理图 / 集总动态仿真 / OpenModelica 交叉验证同源链路                                                                                                                         |

## 可重跑验证入口

```bash
uv sync --locked
uv run --locked texsys check -p examples/minimal
uv run --locked python benchmarks/harbor/validate_tasks.py
uv run --locked texsys sysda synthesize examples/aidc-sysda-synthesis/src/aidc.intent.json
uv run --locked pytest
```
