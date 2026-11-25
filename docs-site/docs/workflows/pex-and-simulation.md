---
title: LVS 对账与三维 PEX 寄生提取
description: 在完成逻辑网表与三维路由后，使用 texsys pex extract 执行 LVS 一致性核对、提取真实管线长度与弯头局部阻力，并对比 Pre-Layout 与 Post-Layout 仿真偏移。
related:
  - title: 动态仿真与 FMU / OpenModelica 联仿
    desc: 深入了解 texsys test 的 SciPy / OpenModelica 双后端与 .fmu 灰盒验证。
    cta: 学习动态仿真 →
    href: /docs/workflows/dynamic-simulation
  - title: 快/慢双循环工程综合
    desc: 了解 PEX 真实参数如何自动注入慢循环以淘汰脆弱陷阱方案。
    cta: 学习双循环综合 →
    href: /docs/workflows/dual-loop-synthesis
---

# LVS 对账与三维 PEX 寄生提取

芯片设计中的铁律同样适用于高密液冷智算中心与精密暖通系统：**仅靠理想原理图算出“账面通过”是不够的——三维空间里绕柱折返的管长、弯头局部阻力、母排阻抗和超距铜缆损耗，都会反过来击穿原理图阶段的假设。**

TexSys 将这一验证闭环以 `texsys pex` 为枢纽串成三步：**LVS 物理与原理对账 → 三维 PEX 寄生参数提取 → 寄生反注后仿与 CAE 场叠加**（下游还可继续对接[动态与 FMU 联仿](/docs/workflows/dynamic-simulation)或[快/慢双循环综合](/docs/workflows/dual-loop-synthesis)）。

<DocCallout
  eyebrow="在实战算例中直接体验"
  title="想先看一次完整的双循环综合输出？"
  desc="GB300 AI Factory 示例已经配好了 12 族厂商 PDK、4 根混凝土立柱场地与综合意图，两条命令即可生成帕累托报告与三维路由场景。"
  ctaLabel="查看 AIDC 实战命令 →"
  ctaHref="/docs/domains/aidc"
/>

## 前置输入文件一览

运行空间提取、动态仿真与自动综合前，先了解各类源文件在项目中的分工：

| 文件模式                  | 承担什么角色                                          | 典型使用阶段                      |
| :------------------------ | :---------------------------------------------------- | :-------------------------------- |
| `src/*.sdl.json`          | 逻辑拓扑、设备实例与端口连接网表                      | 检查、出图与 LVS 对账基准         |
| `src/*.routing.json`      | 管路、母排与线缆的三维空间航点路由                    | PEX 寄生提取与 LVS 物理对账       |
| `assets/scenarios/*.json` | 负荷阶跃、泵调速、市电闪断或机组退出工况激励          | Pre-Layout / Post-Layout 动态评估 |
| `src/*.intent.json`       | 机柜规模、场地障碍、冷源约束与优化目标声明            | 快/慢双循环多目标综合             |
| `assets/*.fmu`            | 厂商提供的标准 FMI 2.0/3.0 二进制控制灰盒归档（可选） | 保护控制算法保密同时参与精确联仿  |

## 步骤 1：对账与提取真实三维寄生参数（LVS + PEX）

当管线或母排从原理连接展开为三维路由（`*.routing.json`）后，使用 `texsys pex` 把三维几何现实带回物理计算：

1. **提取真实寄生参数并执行 LVS 对账**：

   ```bash
   # 从三维路由提取真实管长、弯头压降、储液容积，执行 LVS 对账并生成 3D CAE 叠加场景
   texsys pex extract -p <项目目录> --scene
   ```

   `LVS` 会核对每一条三维路由端点和端口身份是否与 `*.sdl.json` 原理网表一一吻合，防止施工空间里多接、漏接或供回水接反。提取完成后，`src/` 在编辑器中悬停或行内提示也会同步展示实际提取管长与裕量。

2. **查询当前 PEX 状态与裕量汇总**：

   ```bash
   texsys pex status -p <项目目录>
   ```

3. **对比理想预设（Pre-Layout）与真实空间反注（Post-Layout）的动态表现**：

   ```bash
   texsys pex eval -p <项目目录> --scenario assets/scenarios/load-step.json --mode pre-layout
   texsys pex eval -p <项目目录> --scenario assets/scenarios/load-step.json --mode post-layout
   ```

   重点对比两种模式下末端供水温度峰值、水泵工作扬程裕量及铜缆是否超出直连红线——如果 `pre-layout` 通过而 `post-layout` 失败，说明原理图本身没问题，但三维绕柱路径太长或弯头过多需要调整布局。

## 步骤 2：挂载厂家灰盒模型协同仿真（FMI 2.0）

核心设备（冷机、CDU、UPS、柴发）自带厂家专有闭环控制逻辑与非线性工况特性，设备商通常不愿公开源码。为此，TexSys 支持直接挂载工业标准的 **`.fmu`** 归档进行灰盒联仿：

1. **在不运行外部二进制的前提下静态检视端口与清单**：

   ```bash
   texsys sysda fmu-inspect <path-to-model.fmu>
   ```

2. **核对控制振荡风险**：内置离散 PID 控制器、群控状态机与振荡审计器会在固定步长和严格量纲校验下耦合连续水力热力求解器，专门捕获“静态单机选型合格、并联共管网下却互相抢水打架”的群控振荡反例。

## 步骤 3：运行快/慢双循环多目标综合

当面对机房选址、多台冷却设备配置、CAPEX 与 PUE 多目标权衡时，使用 `texsys sysda synthesize` 自动串联快循环与慢循环：

```text
[顶层意图 aidc.intent.json]
        │
        ▼  快循环（Fast Loop）
   ├─ 带立柱障碍正交切片排布 + 0 碰撞 AABB 检查门禁
   ├─ 避障正交 A* 三维路由 + 铜缆超距自动换光模块核算
   ├─ 12 族厂商 PDK 性能曲线查表（越界严格拒答）
   └─ 输出三维帕累托前沿 Top-K 候选布局与路由
        │
        ▼  慢循环（Slow Loop）
   ├─ 自动注入 PEX 真实管长/储液热容与并联管网耦合模型
   ├─ 执行阶跃负载、10 s 市电闪断穿越、单台 CDU 退出测试
   ├─ 识别静态帕累托陷阱（如蓄冷不足导致 149 s 超温或 6x CDU PID 振荡）
   └─ 签核推荐方案：dual-loop-report.{json,md} + pareto-and-signoff.svg + recommended-layout.usda
```

运行综合命令示例：

```bash
texsys sysda synthesize examples/nvidia-gb300-ai-factory/src/aidc.intent.json --top-k 8
# 如需在慢循环中挂载真实厂家 CDU 控制模型：
texsys sysda synthesize examples/nvidia-gb300-ai-factory/src/aidc.intent.json --top-k 8 --fmu <path-to-cdu.fmu>
```

运行完成后，打开 `build/sysda/` 查看以下生成产物：

| 生成文件                        | 用途说明                                                                    |
| :------------------------------ | :-------------------------------------------------------------------------- |
| `dual-loop-report.md` / `.json` | 完整候选评分、快/慢循环拦截明细、被淘汰的脆弱陷阱原因以及推荐签核方案摘要   |
| `pareto-and-signoff.svg`        | 成本与 PUE 帕累托前沿散点图，直观标注哪些“账面最省钱方案”在慢循环中失守     |
| `recommended-layout.usda`       | 推荐方案的三维白模场景（可直接用 Tex Studio 或 VS Code 预览，检查避柱净空） |
| `recommended-routing.json`      | 推荐方案对应的正交三维管线与高速线缆路由结果                                |

## 当前物理求解适用边界

- 当前内置热流体求解采用**定物性单相水、准稳态水力与集总热容模型**；两相沸腾、水锤效应、电磁暂态波形与完整有限体积 CFD 仍需对接专用高保真求解器。
- 场地 P&R 当前支持矩形房型与任意矩形障碍柱体；L/U 型斜向多边形轮廓与跨楼层竖井自动路由尚在演进规划中。

## 常见问题排查

- **PEX 提取报 `LVS` 不匹配**：检查 `*.routing.json` 中的设备实例名和端口名称是否与 `*.sdl.json` 完全一致，或修改拓扑后忘记同步更新路由连接清单。
- **综合结果没有出现预期候选或报 `indeterminate`**：多半是意向配置里的温度、负荷或流量落出了厂商 PDK `.lib` 的有效包络范围；查看报告中的 `indeterminate` 明细调整输入包络边界。
- **慢循环耗时较长**：可以通过 `--top-k` 适当收窄送入慢循环精细仿真的帕累托候选数量（例如 `--top-k 4` 或 `--top-k 8`），先做快速方案筛选。

## 下一步

- 深入时间域求解与厂商 `.fmu` 灰盒联仿：[动态仿真与 FMU / OpenModelica 联仿](/docs/workflows/dynamic-simulation)
- 独立检查设备三维安装碰撞与结构净空：[几何事件与三维碰撞检查](/docs/workflows/geometry-collision)
- 用快/慢双循环自动剔除瞬态脆弱陷阱：[快/慢双循环工程综合](/docs/workflows/dual-loop-synthesis)
- 在真实智算机房场景中跑通全流程：[AIDC 智算中心实战](/docs/domains/aidc)
