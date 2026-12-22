# 原生工程变更、型号绑定与失效评测证据台账

本页汇总 [产品路线图](../ROADMAP.md) 中任务 A–E 的可执行实算记录、反例校核、展示产物与待验证边界。所有结论均绑定具体输入摘要与依赖锁；**可执行案例已验证**、**仅实现／待 Mac Studio 验证**与**范围外／未知**严格分开陈述。

## 本轮单排复核

[单排工程](../examples/aidc-row-study/README.md)使用统一 3600 kW 馈线负荷。场地、2N 与 N+1 要求保持不变。通过限定网络筛查的联合方案仍有设备越限、单点失效和证据缺口，工程结论为失败。原 T04 五态实验保留 2500 kW 的历史基准与原有网站回放，不能用来证明单排工程的基准或冗余。

## 任务 A–E 历史交付与验证状态总表

| 任务 | 责任范围与核心实现 | 本机可执行案例验证 | 待 Mac Studio 复核与未覆盖范围 |
| :--- | :--- | :--- | :--- |
| **A** | [原生扩容复算脚本](../tools/run_native_eco.py)、[T04 回归测试](../tests/test_native_eco.py) | **已验证**（`build/native-eco/cases.json` 保留原交付结果，当前入口重算 5 个状态，8/8 项预期违例均检出） | **已通过**（`tests/test_native_eco.py` `4 passed`，`t04` `validate_tasks.py` 通过；基准物性与 `orv3-bmqc` 9.0 L/min 流限为模型假设，无现场实测漏报率依据） |
| **B** | [Harbor 型号绑定模块](../src/texsys/harbor_model_binding.py)、[裁判慢循环接线](../src/texsys/harbor_grader.py)、[AIDC 联仿曲线契约](../packages/datacenter/src/texsys_datacenter/cosim.py)、[型号绑定测试](../tests/test_harbor_model_binding.py) | **部分已验证**（`bind_cooling_models` 绑定、插值、越界与 7 项拒绝反例已留证 `build/native-eco/model-binding.json`） | **已通过**（`tests/test_harbor_model_binding.py` `11 passed`、`t09`–`t11` 完整 `_evaluate_slow_loop_gate` 联合仿真留证 `build/native-eco/slow-loop-binding.json`、`validate_tasks.py` `t09`–`t11` 通过） |
| **C** | [故障矩阵模块](../packages/datacenter/src/texsys_datacenter/fault_matrix.py)、[Gym 环境](../packages/datacenter/src/texsys_datacenter/rl_env.py)、[故障矩阵入口](../tools/run_fault_matrix.py)、[故障矩阵测试](../tests/test_aidc_fault_matrix.py) | **已验证**（`build/native-eco/faults*.json` 6 份实算输出与当前 5 项模型/求解器文件摘要一致；覆盖通过、重放、缩蓄冷罐失败、`heldout_test` 失败与两类 `error`） | **已通过**（`tests/test_aidc_fault_matrix.py` `10 passed`、`test_l4_greenfield_gym.py` `8 passed`；采用通用参考曲线与灰箱响应，未验证 UPS 电量或真实设备穿越能力，不代表 T04/T11 或工程签核） |
| **D** | [独立回放生成器](../website/build-native-eco.mjs)、[同源影片渲染器](../website/render-native-eco-film.mjs)、[交互回放页](../website/public/experiments/native-eco/index.html)、[产品页](../website/content/product.mjs)、[发布校验器](../website/check.mjs) | **已验证**（已生成自包含回放页、`cases.json`、`poster.png` 与 25 秒 1280×720 H.264 影片；静态构建、发布校验、Markdown 测试及无头 Chrome 桌面/移动端截图核验通过） | 网站页面仅回放冻结的 T04 实算数据，不执行浏览器实时求解 |
| **E** | [产品路线图](../ROADMAP.md)、本台账与跨文档入口、全仓锁与链接复核 | **已验证**（23 个项目锁与 11 个 Harbor 任务锁校验通过；全仓文档链接、语言规则与 Markdown 格式校验通过） | 在 Mac Studio 独立副本通过 `uv lock --check` 与 `uv sync --locked --offline`；现场实测校准（[GAP-17](gaps.md)）与正式工程责任签核在体系之外 |

---

## 一、T04 135 kW → 180 kW 原生扩容五状态实算对照（任务 A）

算例源自 [T04 任务工作区](../benchmarks/harbor/tasks/t04-s2-density-upgrade-eco/environment/workspace/src/derived-design.json) 与 [2 机柜 Pod 基准](../examples/aidc-judge-benchmarks/s2-10mw-liquid-superpod/src/derived-design.json)（共 2 台 `nvidia-gb300-nvl72-rack` 液冷机柜与 `vertiv-liebert-xdu1350-cdu`）。`tools/run_native_eco.py` 在隔离临时副本内使用锁定依赖闭包复算五种原生输入，`incremental_cache_hits` 均为 `0`，五个输入摘要与派生摘要互不相同。

| 状态 | 关键设计输入变化（相对前序） | T04 `full` 判定 | 违例 / 未决 | 单支路流量 / 上限 (`L/min`) | 液冷热缺口 (`kW`) | 母线压降 / 上限 (`%`) | 馈线电流 / 额定 (`A`) | 主管管径 / 压损 | 输入摘要前缀 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `baseline` | 基准：135 kW/柜，18 支路，`HDR-N` Ø200 mm，R=0.0018 Ω，载流 4000 A，Pod 2500 kW | `pass` | 0 / 0 | 8.4825 / 9.0 | 0.0000 | 1.1060 / 2.5 | 3159.9 / 4000.0 | Ø200 mm / 12.206 kPa | `sha256:ae2d5ef6…` |
| `upgrade` | 双柜升至 180 kW；主管缩至 Ø80 mm；`DC-BUS-1` R=0.004 Ω、载流 3800 A；Pod 升至 3600 kW | `fail` | 6 / 0 | 11.3099 / 9.0 | 33.0869 | 2.8964 / 2.5 | **4634.2 / 3800.0** | Ø80 mm / 42.392 kPa | `sha256:c6f5ce87…` |
| `partial` | 仅将两柜并联支路由 18 条增至 24 条 | `fail` | 2 / 0 | 8.4825 / 9.0 | 0.0000 | 2.8964 / 2.5 | **4634.2 / 3800.0** | Ø80 mm / 42.392 kPa | `sha256:db28424d…` |
| `repaired` | 保留 24 支路，恢复 `HDR-N` Ø200 mm，换用 R=0.0012 Ω、载流 5500 A 馈线 | `pass` | 0 / 0 | 8.4825 / 9.0 | 0.0000 | 1.2532 / 2.5 | 4557.1 / 5500.0 | Ø200 mm / 12.206 kPa | `sha256:204155b2…` |
| `missing` | 在 `repaired` 上将一号柜 `SU1-RK01` 接头型号显式留空 | `indeterminate` | 0 / 2 | `—` / 未知（二号柜 8.4825） | `—`（二号柜 0.0） | 1.2532 / 2.5 | 4557.1 / 5500.0 | Ø200 mm / 12.206 kPa | `sha256:0d864c99…` |

### 关键工程发现与反例校核

- 扩容时有 6 项违例。两柜各触发一次接头流量与热平衡检查，另有馈线压降和载流量超限。直流恒功率解析解为 4634.2 A，超过 3800 A。当前 full 模式按未舍入电流执行 `EEO-BRANCH-AMPACITY-001`。冻结的历史回放单独列出此观察。
- **局部修复反例（`partial`）**：仅把每柜支路从 18 增至 24 后，单支路需求流量降至 `8.4825 L/min`（≤ `9.0`），热平衡缺口归零；但母线压降仍为 `2.8964 % > 2.5 %`（且独立校核电流仍超出 `3800.0 A`），证明单专业局部修复无法消除跨专业耦合冲突。
- **缺失型号阻断（`missing`）**：将 `SU1-RK01.coupler_family` 显式置空后，一号柜分支与热平衡立即输出 `unknown-coupler-family`（`SU1-RK01-MANIFOLD`）与 `missing-frc-heat-export`（`SU1-RK01-BAL`），整案判定转为 `indeterminate`（`hard_gate = false`），而保留型号的二号柜 `SU1-RK02` 仍保持可算（`8.4825 L/min`、热缺口 `0.0 kW`），拒绝静默回退默认型号。
- **覆盖统计与边界**：五例共计预期违例 `8` 项，实际检出 `8` 项，漏检 `0` 项、意外违例 `0` 项；未决算例 `1` 份（`2` 项未决）；无现场实测参照，现场漏报率 `field_false_negative_rate` 记为未知（`null`）。支路计算采用基准物性（`cp = 3.92 kJ/(kg·K)`、`rho = 1.015 kg/L`、`delta_T = 12.0 K`）与 `orv3-bmqc` 9.0 L/min 上限假设。

复跑入口：

```bash
uv run --locked tools/run_native_eco.py --output build/native-eco/cases.json
```

---

## 二、T09–T11 厂商型号绑定与换型失效反例（任务 B）

本轮三个候选显式配置交流馈线与 PID 输出上限 0.94。按 XDU 曲线最热节点 34 °C，泵功率插值为 13.13 kW，计入 3.5% 误差上界后为 13.58955 kW，仍低于 13.7 kW。超限表格原值保留，越过误差带的运行点不能通过。以下标称点为历史曲线记录。

`src/texsys/harbor_model_binding.py` 的 `bind_cooling_models` 在读取设计前强制校验不可变 `specs/prd.json` 摘要、角色引用 `pdk_refs.{cdu,chiller}` 与 `texsys.lock` 精确包闭包，只从锁定的 `aidc-vendor-pdk`（摘要 `sha256:e0b36f0c…`）加载 `liberty.json` 性能曲线。

### T09–T11 锁定绑定实测汇总

| 任务 | 锁定 CDU / 冷机型号 | 实测工况点 (`degC`) | `chw_supply_c` 来源 | 标称点曲线实算输出（`load_fraction=1.0`） | 绑定证据摘要前缀 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `t09-l4-greenfield-hall` | `Liebert-XDU-1350` / `YORK-YZ-600RT` | `fws=22.0`, `wet_bulb=23.0`, `chw=18.0` | `grader_spec.slow_loop.assumptions.chw_supply_c`（研究假设，与 CDU FWS 区分） | CDU 端差 `3.88 K`、上限 `1415.0 kW`；冷机 `capacity_factor=1.08`、`cop=8.25` | `sha256:50eb0eea…` |
| `t10-l4-greenfield-hot-climate` | `Liebert-XDU-1350` / `YORK-YZ-600RT` | `fws=22.0`, `wet_bulb=26.5`, `chw=18.0` | 同上 | CDU 端差 `3.88 K`、上限 `1415.0 kW`；冷机 `capacity_factor=1.045`、`cop=7.375` | `sha256:5b86c179…` |
| `t11-l4-greenfield-dense-eco` | `Liebert-XDU-1350` / `YORK-YZ-600RT` | `fws=22.0`, `wet_bulb=18.5`, `chw=18.0` | 同上 | CDU 端差 `3.88 K`、上限 `1415.0 kW`；冷机 `capacity_factor=1.119375`、`cop=9.46875` | `sha256:32bdd749…` |

注：三题 CDU 均绑定 `src/library/modules/vertiv-liebert-xdu1350-cdu/assets/liberty.json`（曲线摘要 `sha256:e18a8bb2…`，不确定度 `±3.5%`），冷机均绑定 `src/library/modules/york-yz-600rt-chiller/assets/liberty.json`（曲线摘要 `sha256:8f675ebd…`，不确定度 `±4.5%`）。

### 换型与越界失效反例复核（基于 `t11` 隔离副本）

1. **未授权替换冷机型号**：仅把 `pdk_refs.chiller` 改为 `@aidc-vendor-pdk/carrier-30xv-500t-air-chiller` → 阻断为 `fail`（`COOLING-REF-MISMATCH`）。
2. **私自篡改 PRD**：同时修改 `specs/prd.json` 但未更新受信任 `grader_spec` 摘要 → 阻断为 `fail`（`COOLING-PRD-DIGEST-MISMATCH`）。
3. **新 PRD 换型但缺少物理轴条件**：以新受信任 `grader_spec` 授权替换 Carrier 30XV-500 后，原 `wet_bulb_c` 条件不再适用且缺 `ambient_dry_bulb_c` → 返回 `indeterminate`（`MISSING-COOLING-CONDITION: ambient_dry_bulb_c`）。
4. **工况轴与固定冷水条件不匹配**：补齐 `ambient_dry_bulb_c=35.0 °C` 但保留 `chw_supply_c=18.0 °C`（Carrier 曲线仅适用于 `12.0 °C` 固定条件）→ 返回 `indeterminate`（`CHILLER-FIXED-CHW-OUT-OF-ENVELOPE: 18.0 != 12.0 degC`）。
5. **合规换型并使旧证据失效**：补齐 `chw_supply_c=12.0 °C` 后绑定成功，切换至 `carrier-30xv-500t-air-chiller`（摘要 `sha256:845f2f72…`），`35.0 °C` 满载实算 `cooling_capacity_kw=1760.0 kW`、`cop=2.613`、`electric_input_kw=673.56 kW`；绑定证据摘要由 `sha256:32bdd749…` 变更为 `sha256:e36276b6…`，证明旧 YORK 绑定结论已失效。
6. **越界不夹紧与缺失拒绝**：直接在曲线表输入 `fws_supply_c=34.1`、`wet_bulb_c=28.1`、`chw_supply_c=18.1` 均返回 `indeterminate`（`clamped_axes=[]`、`extrapolated=false`、`outputs={}`）；移除 `pdk_refs.cdu`、删除 `slow_loop.assumptions` 或破坏 `locked_packages` 摘要均显式拒绝（`indeterminate` / `error`），无静默通用曲线回退。

**Mac Studio 完整慢循环与端到端实测**：在 `songdifeideMac-Studio.local` 独立临时副本通过 `_evaluate_slow_loop_gate` 跑通完整联仿（结果留证 `build/native-eco/slow-loop-binding.json`）：

- `t09`（`3/3 pass`，可用单台冷机能力 `1944.0 kW`，`COP=8.25`，报告摘要 `sha256:92101201…`）、`t10`（`3/3 pass`，`1881.0 kW`，`COP=7.375`，摘要 `sha256:6d37214a…`）、`t11`（`3/3 pass`，`2014.875 kW`，`COP=9.46875`，摘要 `sha256:f3ab0b89…`），三题全部场景能量守恒相对误差 `0.0%`；
- `t11` 授权换用 Carrier 30XV-500 完整慢循环同样 `3/3 pass`（可用能力 `1760.0 kW`、`COP=2.613`，慢循环摘要变为 `sha256:2b8a7fa5…`，绑定摘要变为 `sha256:e36276b6…`）；
- `t11` 三项越界输入（`fws_supply_c=34.1`、`wet_bulb_c=28.1`、`chw_supply_c=18.1`）经完整 `_evaluate_slow_loop_gate` 均返回 `indeterminate`（`0/3` 通过）。
- 专项回归 `tests/test_harbor_model_binding.py` `11 passed`，`benchmarks/harbor/validate_tasks.py` 全量 `t01`–`t11` 通过（11/11 均满足 `base=0.0 -> cheat=1blk -> oracle=1.0`）。

---

## 三、设备清单派生故障矩阵与程序化 Gym 评测（任务 C）

`fault_matrix.py` 根据真实设备清单中每台 CDU ID 派生单台退出场景，结合 `outages_s`（至少 2 个去重整秒停电时长）与 GPU 阶跃工况组成扩展评测矩阵，同时保留 `cosim.default_slow_loop_scenarios()` 的 3 工况历史默认序列不被改写。以下 6 份 `build/native-eco/faults*.json` 均在本机通过 `tools/run_fault_matrix.py` 实跑生成，且 5 项模型与求解器摘要（`rl_env.py`、`synthesis.py`、`cosim.py`、`fault_matrix.py`、`pid.py`）与当前工作区一致：

| 输出文件 | 场景与动作差异 | 状态 / `reward` | 通过 / 总场景 | 最差热裕量（最不利场景） | 备注与边界 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `faults.json` | `train` split, `seed=42`, 默认动作（`buffer_tank_m3=10.0`, 3 CDU） | `pass` / `1.102571` | `9 / 9` | `rack=13.339 K`, `tcs=5.847 K`（`utility_outage_300s`） | 基线重置矩阵 5 个停电场景曾触及 CDU 曲线 30 °C 上限，候选方案 `0` 次超限 |
| `faults-replay.json` | `--replay build/native-eco/faults.json` | `pass` / `1.102571` | `9 / 9` | `rack=13.339 K`, `tcs=5.847 K`（`utility_outage_300s`） | `input_digest` 与 `digest`（`sha256:75a8c489…`）与原报告完全一致 |
| `faults-small.json` | 同上，仅修改 `--buffer-tank-m3 1.0` | `fail` / `0.727571` | `8 / 9` | `rack=7.611 K`, `tcs=-0.525 K`（`utility_outage_300s`） | 蓄冷罐缩容后 120 s / 300 s 断电峰值缓冲温升至 `31.356` / `35.650 °C`（超 30 °C 表限），`300 s` 触发 TCS 违规 |
| `faults-heldout.json` | `heldout_test` split, `seed=3`（40 柜×155.01 kW, 湿球 27.71 °C, 6 CDU）, 默认动作 | `fail` / `0.616528` | `9 / 12` | `rack=-5.918 K`, `tcs=-13.175 K`（`utility_outage_300s`） | 湿热留出测试集下 `60 s` / `120 s` / `300 s` 三档断电全部失败，5 个候选停电场景均超出 30 °C 表限 |
| `faults-invalid.json` | 非法停电时长参数 | `error` / `—` | `—` | `—` | 返回 `Outage durations must be whole seconds in [1, 3600].` |
| `faults-missing.json` | 缺失必需 Gym 动作字段 | `error` / `-2.0` | `—` | `—` | 返回 `ACTION-MISSING-KEYS: aisle_width_m, cdu_topology, ...` |

适用边界：该程序化 Gym 评测采用通用参考曲线与灰箱响应，曲线额定值与合成设备额定值可不同，沿用参考求解器的查表限幅，仅比较单点扰动，未验证 UPS 电量或真实设备穿越能力，**不代表 T04、T11 或工程签核**。

复跑入口：

```bash
uv run --locked tools/run_fault_matrix.py --output build/native-eco/faults.json
uv run --locked tools/run_fault_matrix.py --replay build/native-eco/faults.json --output build/native-eco/faults-replay.json
```

---

## 四、对外展示、独立回放与同源影片（任务 D）

- **独立可打开回放页**：[website/public/experiments/native-eco/index.html](../website/public/experiments/native-eco/index.html)（同步打包至站点 `/experiments/native-eco/`），内联 [样式表](../website/lib/eco-screen.css)、[同源图元库](../website/lib/eco-figure.mjs) 与清理后的 [公开实算数据](../website/public/experiments/native-eco/cases.json)，支持五阶段切换、流动动画、浅/深色切换、完整证据展开及独立载流量观察说明，未计算量以 `—` 与“上限未知”留白。
- **同源 25 秒演示影片**：[native-eco.mp4](../website/public/experiments/native-eco/native-eco.mp4) 与封面图 [poster.png](../website/public/experiments/native-eco/poster.png) 由 [影片渲染器](../website/render-native-eco-film.mjs) 通过无头 Chrome CDP + `ffmpeg` 逐帧渲染 600 帧（1280×720、24 fps、H.264、`duration=25.0 s`）生成，与交互页共享同一套绘图与数字来源。
- **网站整合与校验**：[产品页与快速开始](../website/content/product.mjs) 与 [站点构建器](../website/build.mjs) 已接入该实算案例并保留历史设施水基线；[发布校验器](../website/check.mjs) 逐项核验 `cases.json`、`index.html`、`native-eco.mp4`、`poster.png` 与全部 37 个页面及 2903 个本地资源一致无误。

---

## 五、依赖锁、链接复核与待 Mac Studio 验证清单（任务 E）

1. **依赖锁与跨文档链接**：`tools/sync_locks.py --include-harbor --check` 通过（23 个项目锁 + 11 个 Harbor 任务锁）；[README](../README.md)、[ROADMAP](../ROADMAP.md)、[MEMO](../MEMO.md)、[工程 POC 仪表盘](../docs/engineering-poc.md)、[缺口清单](../docs/gaps.md)、[范围契约](../docs/scope.md)、[进度矩阵](../docs/progress.md) 与 [Harbor 说明](../benchmarks/harbor/README.md) 之间的互链均已核实有效。
2. **Mac Studio（`songdifeideMac-Studio.local`）独立副本实测结果**：
   - `uv lock --check` 与 `uv sync --locked --offline` 通过（`No lockfile changes detected`）；
   - 专项回归 `tests/test_native_eco.py`、`tests/test_harbor_model_binding.py`、`tests/test_aidc_fault_matrix.py`、`tests/test_l4_greenfield_gym.py`、`tests/test_harbor_benchmark.py` 全部通过（`47 passed in 108.16s`）；
   - `uv run --locked python benchmarks/harbor/validate_tasks.py` 全量 11 题通过（`t01`–`t11` 均通过三态验证）；
   - 无 `node_modules` 同步的独立副本上执行 `uv run --locked pytest -n 16 --dist=worksteal -q`：`1117 passed, 15 skipped, 33 failed, 4 errors`（33 项失败与 4 项错误集中在依赖 `node_modules` 的出图/WebGL 渲染测试及工作区另一并行模块 `therm-cdu-plate-hx-2mw` 的 `fws_in` 锚点报错，待带完整 `node_modules` 与并行模块收口后另行复跑）。
3. **不可声明事项**：本台账任何条目均不代表真实项目实测校准（[GAP-17](gaps.md)）、现场漏报率测量、施工可行性确认或正式工程责任签核。
