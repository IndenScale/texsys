---
title: AIDC 智算中心实战
description: 面向高密液冷智算中心的四组梯度实战案例：GB300 NVL72 全链路避障布置、48 柜双循环综合、韶关 407 机房与独立项目包源复现。
related:
  - title: PEX 提取、联仿与双循环综合
    desc: 深入了解底层 P&R 避障布线、PEX 寄生反注与快/慢双循环综合算法链路。
    cta: 查看核心原理 →
    href: /docs/workflows/pex-and-simulation
  - title: GB 50174-2017 规范规则包
    desc: 查看数据中心设计规范 242 条正文与附录 A 可执行规则如何配合项目锁定检查。
    cta: 查看国标规则包 →
    href: /docs/packages/gb50174
---

# AIDC 智算中心实战

**AIDC（智算中心）** 是 TexSys 当前全力深耕的核心工程场景。主仓库与同级工作区提供了从单机房静态数据固化到全链路厂商 PDK 双循环综合的四组梯度案例，所有算例均可在本地完整重跑与拆解对照。

<DocCallout
  eyebrow="准备重跑示例"
  title="在开始之前准备好官方示例仓库"
  desc="以下实战需要访问主仓库 examples/ 目录（或在独立目录中通过静态包源拉取依赖）。如果尚未获取源码，运行 git clone --depth 1 --branch v0.1.1 https://github.com/IndenScale/texsys.git 并执行 uv sync --locked 即可。"
  ctaLabel="查看进阶准备 →"
  ctaHref="/docs/setup/installation"
/>

## 按目标挑选起步案例

| 示例项目                                                             | 场景规模与数据源                                                                                      | 验证重点与关键指标                                                                                                                                       |
| :------------------------------------------------------------------- | :---------------------------------------------------------------------------------------------------- | :------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **`examples/nvidia-gb300-ai-factory`**                               | 12 族厂商公开 PDK + 32 台 142 kW GB300 NVL72（2,304 GPUs），32×26 m 含 4 立柱场地                     | 全链路 SDL 拓扑（60 条连接）+ 带障碍正交 P&R：评估 **192 组**候选，签核 **`CAND-0143`（PUE 1.1577）**                                                    |
| **`examples/aidc-sysda-synthesis`**                                  | 48 台 100 kW 液冷超节点、8 柜拓扑、4.8 m 铜缆直连红线                                                 | 快/慢双循环综合：评估 **486 组**候选，慢循环剔除 3 组脆弱陷阱并签核 **`CAND-0024`（CAPEX 4.642 M$ / PUE 1.1970）**                                       |
| **`shaoguan-407-demo`**（设计智慧化工作区）                          | 真实韶关 407（4FZ7）机房 Excel 固化 IR：132 机柜、916 柜内设备、4,085.5 kW、6,355 跳线、6 台 CDU 补配 | 同源生成 1 份全场 `.usda` + 4 张 A3 SVG + 5 份 CSV + 10 项广义 DRC（GRC / EEO-RC / FRC / TRC）；双循环评估 **648 组**，捕获蓄冷不足与 6×CDU PID 振荡反例 |
| **`examples/datacenter-reference-design`** / `aidc-reference-design` | 1,920 kW A 级概念设计（引用 GB 50174-2017，经 HTTP Registry 锁定拉包）                                | 跨建筑、结构、暖通、电气、弱电、消防与给排水 108 张 A3 图、6 份原生 DXF 与多份协调 OpenUSD 场景                                                          |
| **`examples/datacenter-hybrid-unit`**                                | 40 MW / 400 机柜参数化风液混冷概念单元                                                                | 跨专业联合计算与 `datacenter:fws-change` 设施水变更闭环验证                                                                                              |

## 前置条件

- 已克隆 `texsys` 仓库并在根目录完成 `uv sync --locked`（或在外部独立项目如 `aidc-reference-design` 中已安装 `texsys` CLI）；
- 若要查看生成的三维 `.usda` 场景与交互矢量图表，建议同时安装 **Tex Studio** 或 **VS Code `texsys-vscode` 扩展**。

## 实战 1：NVIDIA GB300 NVL72 全链路避障布置与综合

该示例绑定了 `rack`、`cdu`、`chiller`、`ups` 等 12 族厂商公开参考标准单元，在 32×26 m 含 4 根结构立柱的真实场地中自动完成排布、正交布线与双循环动态签核。

1. **在仓库根目录依次执行锁定、同步、静态检查与综合**：

   ```bash
   # 1. 解析并锁定示例所需的能力包与 PDK 依赖
   uv run --locked texsys lock -p examples/nvidia-gb300-ai-factory

   # 2. 按锁文件将依赖还原到本地缓存与项目工程目录
   uv run --locked texsys sync -p examples/nvidia-gb300-ai-factory

   # 3. 执行结构、SDL 接口与静态规则检查（预期返回 pass）
   uv run --locked texsys check -p examples/nvidia-gb300-ai-factory

   # 4. 运行带障碍正交 P&R 与快/慢双循环综合，保留 Top-8 进慢循环精细仿真
   uv run --locked texsys sysda synthesize examples/nvidia-gb300-ai-factory/src/aidc.intent.json --top-k 8
   ```

2. **对照查阅 `examples/nvidia-gb300-ai-factory/build/sysda/` 下的生成物**：

   | 产物文件                        | 内容与审查重点                                                                   |
   | :------------------------------ | :------------------------------------------------------------------------------- |
   | `recommended-layout.usda`       | 避开 `COL-A1..B2` 立柱的零碰撞三维场景，可在 Tex Studio 中剖切或点选机柜回溯参数 |
   | `recommended-routing.json`      | 满足弯曲半径与净空要求的三维正交冷管与母排航点路由数据                           |
   | `dual-loop-report.md` / `.json` | `192` 组候选的评估明细与签核方案 `CAND-0143`（PUE `1.1577`）完整依据             |
   | `pareto-and-signoff.svg`        | CAPEX vs PUE 帕累托分布与推荐方案签核对比图                                      |

<AnnotatedShot
  src="/showcase/aidc-hall-cabling.webp"
  alt="AIDC 智算机房综合布线与液冷母线三维避障路由白模渲染"
  title="AIDC 智算中心 · 三维正交布线与避柱白模渲染"
  caption="在机房三维空间内直观检查高密桥架、结构立柱净空与末端液冷管排布。"
  :pins="[
    { num: 1, x: 49, y: 40, title: '机柜顶部正交桥架与母排', desc: '沿冷热通道走线的顶部强弱电桥架，避开立柱与安全净空冲突。' },
    { num: 2, x: 47, y: 66, title: '建筑结构立柱避让区', desc: '布线算法在立柱四周强制留出检修与安装净空。' },
    { num: 3, x: 68, y: 74, title: '末端 CDU 与供回总管路由', desc: '从末端冷却单元延伸向机柜列阵的白色供回水管线。' }
  ]"
/>

<AnnotatedShot
  src="/showcase/aidc-hall-thermal.webp"
  alt="AIDC 智算机房热流与设备负载三维视图"
  title="AIDC 智算中心 · 机柜热流状态叠加视图"
  caption="结合仿真与物理场叠加，快速识别高密区域机柜冷热通道与负载热分布。"
  :pins="[
    { num: 1, x: 52, y: 42, title: '高密液冷机柜阵列面板', desc: '叠加展示机柜热负载与对应热通道面温分布状态。' },
    { num: 2, x: 47, y: 58, title: '场地结构立柱障碍', desc: '校验列间气流与管路绕行对局部温升的真实影响。' },
    { num: 3, x: 68, y: 74, title: '末端冷却单元群组', desc: '对照各 CDU 承担负荷、台数冗余与动态切换响应。' }
  ]"
/>

## 实战 2：48 柜双循环拦截“账面陷阱”

当高速铜缆直连距离存在 `4.8 m` 物理红线且机房面临 10 秒市电闪断或单台 CDU 退出的扰动时，静态算得最省钱的方案在动态里往往撑不住：

```bash
uv run --locked texsys sysda synthesize examples/aidc-sysda-synthesis/src/aidc.intent.json
```

打开 `examples/aidc-sysda-synthesis/build/sysda/` 下的 **`dual-loop-report.md`** 与 **`pareto-and-signoff.svg`**，你会看到：

- 快循环先对 **486 组**候选完成布局路由与帕累托筛选；
- 慢循环将真实寄生管长与热容注入动态模型，当场淘汰 **3 组“静态可行、市电闪断或机组切换时温度越限失守”的脆弱候选**，最终签核稳健方案 **`CAND-0024`（CAPEX `4.642 M$` / PUE `1.1970`）**。

## 实战 3：外部独立项目复现 TPM 锁定交付（`aidc-reference-design`）

与主仓库平级的 `aidc-reference-design` 演示了消费项目如何在**完全不依赖主仓内部源码**的情况下，只凭 `texsys.toml` 与 `texsys.lock` 复现全套 `108` 张 A3 图纸、原生 DXF 与协调审查材料：

1. 使用同级 `texsys-package-manager` 启动本地只读包源（监听 `127.0.0.1:8711`），或直接指向公开托管的静态包源 URL；
2. 在 `aidc-reference-design` 目录运行 `texsys sync` 与 `texsys build`，按锁定版本原样重建全套多专业交付物。

## 数据可信度与工程边界声明

- **`aidc-vendor-pdk` 数据边界**：12 族设备曲线均显式标注 `calibrated-reference` 与公开规格书出处版本，查表超出声明包络时返回 `indeterminate`。
- **韶关 407 算例边界**：机柜与布线数据取自参考图纸固化表格，液冷 CDU 与 A/B 二次侧管网因原表不含暖通管网而采用了参数化补配。
- **概念参考算例边界**：`datacenter-reference-design` 与 `datacenter-hybrid-unit` 使用概念脱敏（`assumed`）与合成宗地数据，回归通过仅证明声明范围内的模型闭环，不替代现实项目的深化设计与现场核证。

## 常见问题排查

- **运行 `lock` 或 `sync` 时提示找不到本地能力包路径**：在主仓库示例内请从仓库根目录使用 `-p examples/...` 执行；若将示例复制到外部目录运行，请把 `texsys.toml` 中的相对包路径改为指向静态包源地址或对应绝对路径。
- **想单独调大或调小送入慢循环的候选数量**：给 `texsys sysda synthesize` 传入 `--top-k <数量>` 即可快速调整评估规模。

## 下一步

- 看看如何把暖通冷站与同源出图也跑通一遍：[暖通冷站与同源出图实战](/docs/domains/hvac)
- 查看 12 族厂商 PDK 的完整模块与端口目录：[官方能力包与 PDK 目录](/docs/packages/catalog)
- 查看规范规则如何与智算机房模型联动校验：[GB 50174-2017 规范规则包](/docs/packages/gb50174)
