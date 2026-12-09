# 计算托盘热插拔多物理场仿真示例（Compute Tray Hot-Swap）

面向 NVIDIA GB300 NVL72 / OCP ORv3 液冷机柜的**计算托盘热插拔多物理场仿真、安全联锁与联动动画**可执行示例。

## 建模内容

1. **精确几何与寄生提取（PEX）**：[`src/rack_geometry.json`](src/rack_geometry.json) → [`sim/pex_geometry.py`](sim/pex_geometry.py)
   - 18 层 1U Compute Tray（U06–U14 与 U26–U34）+ 9 层居中 NVSwitch 托盘
   - 316L 不锈钢竖直供/回液分液歧管（DN32 内径 34.8 mm、壁厚 2.77 mm、长 2.20 m）
   - BMQC/UQD04 盲插快接头（12 mm 阀芯行程与非线性 $C_v(x)$ 曲线）
   - 自动按 Korteweg 公式（含微气泡含气率修正）提取水锤波速 $c$、管段惯性与冷板热容
2. **多物理场耦合求解**：[sim/multiphysics_solver.py](sim/multiphysics_solver.py)
   - 1D 特征线法（MOC，Courant = 1.0）竖直歧管水锤波动方程 + 18 支路 Norton 隐式耦合（无条件稳定）
   - 3 节点托盘热瞬态（GPU 结温 $T_j$ / 冷板金属 / 冷却液）+ 流速相关对流换热
   - 运维 SOP 事件流 + 托盘 FSM + 安全硬联锁（Drain-before-Unlatch、漏液绳跳闸、超压/气蚀/过温保护）+ TexSys `DiscretePidController` CDU 定压差控制
3. **6 大工况签核矩阵**：[sim/scenarios.py](sim/scenarios.py)
   - `S1` 标准规范热插拔、`S2` 暴力快拔水锤、`S3` 违规带载强拔、`S4` 双托盘并发插拔、`S5` CDU 激进 PID 振荡、`S6` 快接头微漏 + 排气不良

## 一键运行

```bash
cd examples/tray-hotswap-multiphysics
uv run --locked --project ../.. texsys check -p .
uv run --locked --project ../.. python -m sim.run_all
```

产物输出在 `build/`：

- `build/pex/rack-pex.json`：几何提取寄生参数
- `build/scenes/rack-hotswap.usda`：带 `timeSamples` 滑轨动画的 OpenUSD 场景
- `build/cae/*.cae-overlay.json`：兼容 Tex Studio 的瞬态标量场叠加层
- `build/reports/signoff-report.md`：6 工况签核报告
- `build/viewer/tray-hotswap-studio.html`：零依赖四屏联动交互式 3D/2D/FSM/曲线动画工作台
