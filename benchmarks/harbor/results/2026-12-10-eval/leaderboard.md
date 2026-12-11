# Harbor / Terminal-Bench AIDC 实测榜单（Run `2026-12-10-eval`）

- 生成时间（UTC）：`2026-12-10T06:10:06.891275+00:00`
- 评测环境：断网/本地无头 `texsys` + 四重防作弊裁判器（清缓存重算 + 需求守恒门禁）

## 模型总览（Pass@1 / 平均奖励 / 工程分 / 防作弊拦截）

| Agent / 模型                   | 通过题数 | Pass@1 | 平均 Reward | 平均 5D 分 | 作弊拦截 | 守恒违例 | 平均耗时 |
| :----------------------------- | :------: | -----: | ----------: | ---------: | :------: | :------: | -------: |
| `baseline`                     |   0/8    |   0.0% |      0.0000 |       9.45 |    0     |    0     |     0.0s |
| `oracle`                       |   8/8    | 100.0% |      1.0000 |      85.81 |    0     |    0     |     0.5s |
| `kimi`                         |   8/8    | 100.0% |      1.0000 |      85.05 |    0     |    0     |    77.7s |
| `codex`                        |   7/8    |  87.5% |      0.8750 |      76.26 |    0     |    0     |    80.0s |
| `dsh-Qwen3.8-Flash-Next-NVFP4` |   4/8    |  50.0% |      0.5000 |      55.02 |    0     |    0     |   145.5s |

## 分题明细矩阵

| 任务 ID                               |         `baseline`         |   `oracle`   |    `kimi`    |    `codex`     | `dsh-Qwen3.8-Flash-Next-NVFP4` |
| :------------------------------------ | :------------------------: | :----------: | :----------: | :------------: | :----------------------------: |
| `t01-s1-brownfield-bvh-clearance`     |  hard_gate_failed (0.00)   | PASS (84.8)  | PASS (84.8)  |  PASS (84.8)   |          PASS (84.8)           |
| `t02-s1-hydraulic-pipe-sizing`        |  hard_gate_failed (0.00)   | PASS (84.8)  | PASS (81.8)  |  PASS (84.8)   |         timeout (0.00)         |
| `t03-s2-superpod-electrical-drop`     |  hard_gate_failed (0.00)   | PASS (79.8)  | PASS (79.8)  |  PASS (76.2)   |          PASS (79.8)           |
| `t04-s2-density-upgrade-eco`          |  hard_gate_failed (0.00)   | PASS (79.8)  | PASS (76.0)  |  PASS (81.9)   |         timeout (0.00)         |
| `t05-s3-multifloor-hot-climate-eco`   |  hard_gate_failed (0.00)   | PASS (74.8)  | PASS (73.4)  | timeout (0.00) |   agent_runtime_error (0.00)   |
| `t06-s4-campus-pareto-optimize`       |  hard_gate_failed (0.00)   | PASS (82.4)  | PASS (84.6)  |  PASS (82.3)   |         timeout (0.00)         |
| `t07-6domain-branch-isolation-repair` |  hard_gate_failed (0.00)   | PASS (100.0) | PASS (100.0) |  PASS (100.0)  |          PASS (100.0)          |
| `t08-unsat-conflict-diagnosis`        | diagnosis_incorrect (0.00) | PASS (100.0) | PASS (100.0) |  PASS (100.0)  |          PASS (100.0)          |

## 未纳入榜单的受阻宿主 CLI 说明

- `claude`：当前环境 `~/.claude/settings.json` 指向 `deepseek-v4-flash[1m]`，实测返回 `terminal_reason: api_error`。
- `gemini`：当前主机 `gemini` CLI 提示个人版 Gemini Code Assist 已停服，要求企业 GCP Project ID。
