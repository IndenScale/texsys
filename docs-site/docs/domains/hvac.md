---
title: 暖通冷站与同源出图实战
description: 从同源冷站示例 hvac-dynamic-station 出发，完成 SDL 建模、BOM 与双视图图纸编译、SciPy/OpenModelica 双后端校验及冷机容量变更实验。
related:
  - title: 读懂结果、证据与人工签核
    desc: 学习如何区分“反例预期检出失败”与“正常方案通过”两种完全不同的状态组合。
    cta: 查看证据解读 →
    href: /docs/workflows/evidence-and-signoff
  - title: Tex Studio 工作台与 3D
    desc: 在工作台内直接预览冷站生成的系统图 SVG 并跟踪源码位置。
    cta: 打开工作台指南 →
    href: /docs/studio/workbench
---

# 暖通冷站与同源出图实战

暖通冷站是 TexSys 物理求解、同源图纸投影与工程变更闭环的基础算例库。同一份 `src/system.sdl.json` 系统模型可以直接编译出设备表（BOM）、系统图、原理图与三种动态工况响应曲线——修改一处参数，所有交付物同步重算。

## 暖通与机房示例地图

五个公开示例按复杂度从简到繁排列，推荐从 **`examples/hvac-dynamic-station`** 起步：

| 示例路径                            | 覆盖能力与适用说明                                                                                            |
| :---------------------------------- | :------------------------------------------------------------------------------------------------------------ |
| `examples/minimal`                  | 两个水泵串联的最小有效 SDL 项目，适合确认基础工具链环境                                                       |
| `examples/hvac-system-schematic`    | 5 个叶子设备与 12 个端口构成的双水环路，专注原理图/系统图与 draw.io 导出                                      |
| **`examples/hvac-dynamic-station`** | **推荐首试**：同源 SDL 驱动设备清册、双视图图纸、集总热物理模型与三种动态工况（负荷阶跃 / 泵调速 / 停泵故障） |
| `examples/hvac-cold-station`        | 设备布置、安装碰撞事件、环境通风/露点规则校核及来源快照审查                                                   |
| `examples/hvac-air-cooled-room`     | 结合轴网、钢构、架空地板与机柜布置的风冷机房风量与显冷量预算                                                  |

## 前置条件

- 已克隆 `texsys` 主仓库并在根目录运行 `uv sync --locked`；
- 如需运行双后端残差对比（`verify_hvac_backends.py`），本机需预先配置好隔离版 OpenModelica 环境（普通动态测试默认使用内置 SciPy 后端即可，无需安装 OpenModelica）。

## 实战 1：同源编译系统图、原理图与设备清册

1. **检查锁文件并编译出图目标**：在仓库根目录运行：

   ```bash
   uv run --locked texsys lock --check -p examples/hvac-dynamic-station
   uv run --locked texsys build -p examples/hvac-dynamic-station \
     --target drawing-system --target drawing-notes
   ```

2. **核对生成的交付物与构建摘要**：

   - `examples/hvac-dynamic-station/build/drawings/sheets/system.svg`：同源系统原理图页；
   - `examples/hvac-dynamic-station/build/drawings/sheets/general-notes.svg`：同源工程总说明图页；
   - `examples/hvac-dynamic-station/build/build.json`：完整记录输入哈希、使用包版本与全部产物校验摘要。

3. **理解系统图与原理图的投影规则**：
   由通用绘图内核（`diagram`，含 ELK 布局后端与图框编译）与暖通专业能力包（`hvac` 内置 TypeScript 工程图元库）组合生成的图纸严格遵循“不伪造未定义数据”的原则：
   - **系统图**突出设备组成与拓扑连接关系；
   - **原理图**在此基础上叠加关键物理参数与行为语义，缺行为或缺空间数据时自动降级并显式标注（如 `connectivity-only`），绝不在图面伪造未定义坐标。

## 实战 2：运行三种时变工况与故障反例

`hvac-dynamic-station` 内置了 900 s 时长的三个典型工况：

- **负荷阶跃（`load-step`）**：正常通过；
- **泵调速（`pump-speed`）**：正常通过；
- **停泵反例（`pump-trip`）**：刻意模拟 300 s 时冷冻水泵退出，导致末端供冷出口升温至约 `25.065 °C`，超出 `12 °C` 限值约束并报告 `fail`。

执行以下命令跑完动态测试与报告导出：

```bash
# 使用默认 SciPy 后端执行动态测试
uv run --locked texsys test -p examples/hvac-dynamic-station

# 导出标准 JUnit XML 测试报告供 CI 消费
uv run --locked texsys test -p examples/hvac-dynamic-station --junit build/junit.xml

# 若本机已安装隔离版 OpenModelica，可运行双后端一致性残差对比
uv run --locked tools/verify_hvac_backends.py
```

在隔离验证环境中，内置 SciPy 集总方程与真实 OpenModelica（DASSL 求解器）编译结果在三工况下的温度最大差小于 `1.4e-5 °C`、电功率差小于 `0.05 W`。

## 实战 3：冷机容量变更闭环实验

使用公开独立副本验证脚本，亲眼观察一次“基线通过 → 调小冷机容量至 `60 kW` 触发超温告警 → 恢复 `120 kW` 重新通过”的完整工程更改轨迹：

```bash
uv run --locked tools/verify_hvac_engineering_poc.py
```

脚本会在 `build/hvac-engineering-poc/` 下创建全新带时间戳的隔离副本并打印 `summary.json` 路径，完整保留每次变更前后的输入 SHA-256、退出码与温度极值对比。你也可以直接通过命令查看适配器与运行单次评估：

```bash
uv run --locked texsys engineering inspect --adapter hvac:capacity-change -p examples/hvac-dynamic-station
uv run --locked texsys engineering run hvac:capacity-change -p examples/hvac-dynamic-station
```

## 模型物理近似与边界

- 当前暖通集总动态模型假定**定物性单相水、准稳态水力阻力与等效冷塔 UA**；
- 尚不包含两相流、管道水锤、变物性湿空气完整模型以及跨页递归原理图展开。

## 常见问题排查

- **运行 `texsys test -p examples/hvac-dynamic-station` 为什么返回非零退出码？**
  当测试场景包含故意触发超限的故障工况（如 `pump-trip`）或某些未完整标定的行为场景时，引擎严格按实算结果返回对应状态（例如 `fail` 退出码 `1` 或 `indeterminate` 退出码 `3`），而非强行报绿。若需查看详细每一项检查状态，打开 `examples/hvac-dynamic-station/build/tests/results.json` 或仅单独跑某个正常场景：
  `uv run --locked texsys test --scenario assets/scenarios/load-step.json -p examples/hvac-dynamic-station`。
- **想看图页效果但不在命令行看 SVG 代码**：直接用 Tex Studio 或 VS Code 扩展打开 `build/drawings/sheets/system.svg` 即可交互缩放预览。

## 下一步

- 前往更大规模的高密智算机房场景：[AIDC 智算中心实战](/docs/domains/aidc)
- 学会阅读 `results.json` 与 `engineering/runs/` 里的证据快照：[读懂结果、证据与人工签核](/docs/workflows/evidence-and-signoff)
- 在工作台里体验三维场景与布局微调：[Tex Studio 工作台与 3D](/docs/studio/workbench)
