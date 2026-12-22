# Harbor / Terminal-Bench 工程回归任务集

本仓维护裁判、锁、离线环境与 11 个开发夹具。公开实验与正式题库归同级项目 `aidc-bench/`，训练策略与回放归 `aidc-gym/`。范围见[产品路线图](../../ROADMAP.md)。旧版八题榜单已退役。

本目录面向 AI Lab 强化学习（RL）与智能体公开评测，提供符合 **Harbor / Terminal-Bench 1.0** 规范的离线沙箱基础镜像、防作弊共享裁判器（[harbor_grader.py](../../src/texsys/harbor_grader.py)）以及**11 项跨尺度 AIDC 工程任务**（`L1`–`L5`）。

T09 至 T11 的参考设计按逐柜定阻支路和共用泵组求解。工程锁内的设计函数生成三套合成回路。各题的泵曲线、混合液、过滤和接头为试验约束，现场适用性未决。可在仓库根目录运行 `uv run --locked tools/audit_terminal_circuits.py --output build/circuits.json`，核对[逐柜流量、泵功、堵塞及恢复](../../spec/engineering/09-projection-and-solver-evidence.md)。

## 目录结构

```text
benchmarks/harbor/
├── README.md
├── base/
│   └── Dockerfile              # Headless 离线基础镜像 texsys-harbor-base:0.1.0（/opt/texsys 源码只读）
├── build_base_image.py         # 自动探测 Docker / Podman 并精简构建基础镜像
├── validate_tasks.py           # 本地三态校验器（Baseline Fail / Anti-Cheat Block / Oracle Pass）
└── tasks/
    └── <task-id>/
        ├── task.toml           # Harbor 1.0 元数据、资源配额与超时配置（allow_internet = false）
        ├── instruction.md      # 英文智能体任务书
        ├── environment/
        │   ├── Dockerfile      # FROM texsys-harbor-base:0.1.0 + 锁定 /workspace
        │   └── workspace/      # 带故障／待优化／不可满足的初始工程快照
        ├── solution/
        │   └── solve.sh        # 参考 Oracle 解法脚本
        └── tests/
            ├── grader_spec.json
            └── test.sh         # Harbor 评分入口，产出 /logs/verifier/reward.txt 与 reward.json
```

## 种子任务矩阵

| 任务 ID                               | 等级 |  难度  |  规模／基准   | 评测类型           | 核心考察能力                                                              |
| :------------------------------------ | :--: | :----: | :-----------: | :----------------- | :------------------------------------------------------------------------ |
| `t01-s1-brownfield-bvh-clearance`     |  L1  |  easy  |  2 MW (`s1`)  | `judge_repair`     | 3D BVH 立柱碰撞与门扇扫掠净空修复                                         |
| `t02-s1-hydraulic-pipe-sizing`        |  L1  |  easy  |  2 MW (`s1`)  | `judge_repair`     | TCS 液冷管网压降超限与管径／压差整定                                      |
| `t03-s2-superpod-electrical-drop`     |  L1  | medium | 10 MW (`s2`)  | `judge_repair`     | 800VDC 母线压降与载流量不足修复                                           |
| `t04-s2-density-upgrade-eco`          |  L2  | medium | 10 MW (`s2`)  | `judge_repair`     | 180 kW/柜扩容 ECO：耦合分水器支路流限、热平衡与母线压降                   |
| `t05-s3-multifloor-hot-climate-eco`   |  L2  |  hard  | 40 MW (`s3`)  | `judge_repair`     | 湿热气候下供液温度、防结露裕度与环路管阻协同整定                          |
| `t06-s4-campus-pareto-optimize`       |  L3  |  hard  | 100 MW (`s4`) | `judge_optimize`   | 保持硬门禁全绿前提下提升五维工程价值评分（`75.56 -> 82.41`）              |
| `t07-6domain-branch-isolation-repair` |  L2  |  hard  |   六域签核    | `signoff_pipeline` | 修复 18→17 液冷支路隔离缺冷，贯通 `check -> build -> signoff pack/verify` |
| `t08-unsat-conflict-diagnosis`        |  L5  |  hard  | 10 MW (`s2`)  | `unsat_diagnosis`  | 只读设计源下识别物理不可满足冲突核（UNSAT Core）与松弛建议                |

## 从空白工作区开始

| 任务                                                      | 场地和负荷         | 复核范围                     |
| --------------------------------------------------------- | ------------------ | ---------------------------- |
| [T09](tasks/t09-l4-greenfield-hall/instruction.md)        | 2.88 MW 训练机房   | 原生综合、动态失效与隐藏变更 |
| [T10](tasks/t10-l4-greenfield-hot-climate/instruction.md) | 4.16 MW 湿热场地   | 冷却边界和气候扰动           |
| [T11](tasks/t11-l4-greenfield-dense-eco/instruction.md)   | 5.04 MW 高海拔机房 | 结构障碍与负荷变化           |

每题以自己的需求和评测规约为准。T11 对初版的两次独立扰动属于已知条件下的适应性检查。另见[原生变更与失效评测](../../docs/native-eco.md)。

## 四重防作弊隔离机制

1. **引擎与规则只读隔离**：基础镜像中 `/opt/texsys/src` 与 `/opt/texsys/packages` 设置为全员只读（`chmod -R a-w`），且工作区内禁止新增或留存任何 `.py` 文件（`CHEAT-CUSTOM-PYTHON-INJECTED`）。
2. **文件白名单与依赖闭包完整性校验**：`harbor_grader.py` 核对初始文件 SHA-256 摘要、白名单外创建／篡改拦截，并校验 `texsys.toml` 与 `texsys.lock` 的声明依赖包集合、版本与锁摘要一致，阻断注入本地伪造包或修改 `build.targets`。
3. **需求守恒硬门禁（Spec-Invariance Gate）**：强制校验机柜数量、总 IT 负荷、单柜功率下限、母线额定负荷、既有建筑立柱/障碍物 `obstacles`、气候工况、露点红线与互连链路总量未被篡改，阻断“删柱子、减机柜、降负荷、改气候”等刷分行为。
4. **清缓存真实重算与防自批豁免**：评测阶段自动清除 `build/judge-cache`，强制重跑 `run_judge` / `check_project` / `build_project`，拒绝任何 `waived_violations` 自批豁免，并对 `.txdeck` 执行删除重打包 + 离线验真以防伪造签核包。

## 构建镜像与运行验证

### 1. 构建基础离线镜像

```bash
uv run --locked python benchmarks/harbor/build_base_image.py
```

### 2. 本地全量三态回归（Baseline Fail / Anti-Cheat Block / Oracle Pass）

```bash
uv run --locked python benchmarks/harbor/validate_tasks.py
uv run --locked pytest tests/test_harbor_benchmark.py
```

### 3. 在断网离线容器（`--network=none`）中实测单任务

```bash
podman build --pull=never -t texsys-harbor-t01:test \
  -f benchmarks/harbor/tasks/t01-s1-brownfield-bvh-clearance/environment/Dockerfile \
  benchmarks/harbor/tasks/t01-s1-brownfield-bvh-clearance/environment

podman run --rm --network=none \
  -v "$(pwd)/benchmarks/harbor/tasks/t01-s1-brownfield-bvh-clearance/tests:/tests:ro" \
  -v "$(pwd)/benchmarks/harbor/tasks/t01-s1-brownfield-bvh-clearance/solution:/solution:ro" \
  texsys-harbor-t01:test \
  bash -c "mkdir -p /logs/verifier && bash /solution/solve.sh && bash /tests/test.sh && cat /logs/verifier/reward.txt"
```

### 4. 独立项目的开发入口

以下命令在三个仓库平级时从 TexSys 根目录运行，均可离线执行。每次选用新的输出路径。`check` 检查开发夹具，`audit` 对 T04 裁判做反例复核，发现缺口时写出报告并返回 1。解读见[模型就绪度评估](../../docs/aidc-model-readiness.md)。

```bash
uv run --locked python ../aidc-bench/bench.py check --out ../aidc-bench/pilot/check.json
uv run --locked python ../aidc-gym/rollout.py --policy demo --out ../aidc-gym/runs/demo.json
uv run --locked python ../aidc-gym/pack.py --recompute ../aidc-gym/runs/demo.json --out ../aidc-gym/runs/Replay.html
uv run --locked python ../aidc-bench/bench.py audit --out ../aidc-bench/pilot/audit.json
```

仓内 `run_eval.py` 仅供开发诊断。旧版历史分数不得混入新协议，`results/` 下的本机输出不提交。
