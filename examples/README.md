# 可执行示例

本目录供用户参考，也用于命令行与持续集成的端到端测试，契约见 [ADR-0005](../docs/adr/README.md)。

## 目录分层索引

仓库示例按工程用途分为三组：

### 1. AIDC 主线与跨专业签核算例

| 路径                           | 用途                                                                                                                                                       |
| ------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `nvidia-gb300-ai-factory/`     | 面向液冷超节点 AI Factory 的 OCP 合规审查、厂商公开资料 PDK 实例化与跨专业交付基准                                                                         |
| `aidc-6domain-signoff/`        | 供电、暖通、空间、控制、瞬态与生命周期六大 PV 域联合校核及 `.txdeck` 不可变签核封存                                                                        |
| `aidc-shell-core/`             | 数据中心 Shell 三层资产（美术 / B-rep+公差链 / L0–L3 仿真）、SimReady AIF、IFC4+OCCT 与 10 类结构围护/辅材/耐火闭环                                        |
| `aidc-power-substation/`       | 10kV 变配电接入、油浸/干式主变、隔油槽/卵石层、UFES 灭弧、异形铜排/线缆桥架与 800V DC GPU 脉冲的电力域全链路闭环                                           |
| `aidc-thermal-cooling/`        | 直接芯片微通道冷板、UQD、18U 歧管、CDU、绝热干冷器与 CRAH 的风液混合闭环（CoolProp + pandapipes + MOC + NGSolve + OpenFOAM）                               |
| `aidc-container-iso40/`        | ISO 40ft 高箱模块化 SimReady Shell（`netgen.occ` 真 B-rep 同步产出 `.step` + 高保真 OpenUSD + 零报错 IFC4X3），可复用给液冷、配电与储能内构                |
| `aidc-container-wide/`         | 12.2m × 3.2m × 3.4m 加宽预制方舱模块化 SimReady Shell（`netgen.occ` 真 B-rep 同步产出 `.step` + 架空静压箱与剖切变体），可复用给液冷、风冷与巴拿马电源内构 |
| `aidc-fire-lightning/`         | AIDC 气体灭火（七氟丙烷/全氟己酮浓度与泄压面积）、SPD 三级浪涌能量配合与 IEEE 80 / GB/T 50065 接地网跨步/接触电压闭环算例                                  |
| `steel-hall-simready-shell/`   | 36 m × 24 m × 9 m 单层双坡门式刚架钢结构厂房 SimReady OpenUSD Shell（真型钢水密网格、PBR、Physics、AIF、IFC4X3 与实件 BOM）                                |
| `aidc-sysda-synthesis/`        | 基于 `aidc.intent.json` 的快循环帕累托 P&R 综合与慢循环多灰盒故障穿越签核                                                                                  |
| `aidc-judge-benchmarks/`       | 多尺度 AIDC 六域约束校验、企业单调阈值覆盖与五维工程估值基准算例集                                                                                         |
| `datacenter-reference-design/` | 模块化数据中心多专业参考设计（109 张 A3 同源工程图页、6 份原生可编辑 DXF、三维场景、IFC 协调与 FWS 水力提取）                                              |
| `datacenter-hybrid-unit/`      | A/B 配电、风液混合冷却工况与 W 型楼承板概念单元                                                                                                            |
| `domain-rc/`                   | 六域规则检查（ERC / FRC / TRC / SRC / CRC / LRC）与派生设备 BOM 独立验证用例                                                                               |
| `tray-hotswap-multiphysics/`   | 液冷计算托盘带电热插拔盲插快换接头的多物理场瞬态耦合算例                                                                                                   |

### 2. 暖通物理与同源出图回归基线

| 路径                     | 用途                                                       |
| ------------------------ | ---------------------------------------------------------- |
| `hvac-dynamic-station/`  | 同源 SDL 的 BOM、双图纸、集总物理模型与三种动态工况        |
| `hvac-cold-station/`     | 设备布置、安装与环境概念校核；真实验收配置的条件性容量审查 |
| `hvac-system-schematic/` | 冷机、两类泵、负荷和冷却塔的双环路出图，含行为定义与参数   |
| `hvac-air-cooled-room/`  | 风冷机房轴网、钢构、架空地板、机柜布置与风量及显冷量预算   |

### 3. 最小项目、测试桩数据与接口调用示例

| 路径                  | 用途                                                      |
| --------------------- | --------------------------------------------------------- |
| `minimal/`            | 两个泵串联的最小有效项目                                  |
| `fixtures/invalid/`   | 未定义引用、介质和方向冲突等失败反例                      |
| `fixtures/large/`     | 120 个泵实例的确定性规模桩数据                            |
| `build-deliverables/` | BOM、系统图、原理图的命令行与 Python 调用示例及可执行脚本 |

需要查命令、参数和函数返回值时，直接阅读 [统一交付物与工况调用示例](build-deliverables/README.md)。该目录是调用示例，不是新的 SDL 项目。

公开示例都可以通过：

```bash
uv run texsys check -p examples/minimal
uv run texsys lint -p examples/minimal
uv run texsys format --check -p examples/hvac-cold-station
```

冷站示例固定暖通部件包 `hvac-equipment`、暖通统一能力包 `hvac` 及其通用 `bom`／`diagram` 内核，并可执行完整最小闭环：

```bash
uv run texsys lock --check -p examples/hvac-cold-station
uv run texsys sync -p examples/hvac-cold-station
uv run texsys build -p examples/hvac-cold-station
uv run texsys test -p examples/hvac-cold-station
uv run texsys sim --kind event -p examples/hvac-cold-station
```

`texsys build` 默认按清单执行 `hvac:equipment-bom`、设备布置、文本投影和设计校核四个目标，可用重复的 `--target` 以及 `--profile`、`--scope` 选择其他闭环。物料清单目标的构建后钩子 `hvac.check-bom` 生成独立检查报告。

构建生成 `build/build.json`、USD BRep 场景、设计校核 JSON、设备与拓扑投影，以及 `build/hvac/bom.json`、`bom.md` 和 `bom-check.json`；测试和事件仿真分别写入 `build/tests/` 与 `build/simulations/`。采购、竣工和维护 BOM 只读取 `assets/` 中显式指定的固定快照。源输入、依赖锁和后端版本不变时，权威生成物和证据必须保持字节一致，且不得修改 `src/`。

失败反例用于验证非零状态和诊断，不应作为建模模板。`expected/` 保存人工审核的检查基线；`build/` 不保存生成物。测试会先把用例复制到临时目录，再运行写入命令。

## 系统图与原理图示例

`hvac-system-schematic` 独立于物理布置示例：由专业投影包、共享前端工程图元与通用绘图包组合，没有虚构设备原点，也不把回水支路伪装成额外的泵。五个叶子设备和十二个端口形成两条闭合水环路。

```bash
bun --bun install --frozen-lockfile --ignore-scripts
uv run texsys lock --check -p examples/hvac-system-schematic
uv run texsys sync -p examples/hvac-system-schematic
uv run texsys build -p examples/hvac-system-schematic
uv run texsys build -p examples/hvac-system-schematic --scope '{"view":"system"}'
```

默认输出 SVG、非压缩 draw.io、绘图文档（`DiagramDocument`）和检查报告。`assets/*.mo` 是局部稳态行为定义引用，SDL 中参数均为标记为假设的概念值；新出图目标不执行这些方程，不能据图中参数声称整个冷站已完成仿真。原有 `hvac-cold-station` 可显式选择同一目标，其缺少行为绑定会得到明确降级的系统图。

运行方式、失败状态和人工审核口径见 [出图构建契约](../spec/build/03-system-schematic.md)。示例没有附带伪造的人工批准，工程配置默认不能闭环。

## 同源物理冷站

默认推荐从 `hvac-dynamic-station` 开始：相同实例、连接和参数贯通 BOM、系统图、原理图、物理快照与动态运行；`build-deliverables/run.py all` 可以一次重跑。Python 权威行为与 TypeScript 图元的决策见 [ADR-0020](../docs/adr/0018-deliverable-semantics-and-baseline-gates.md)。
