# ADR-0045：Harbor / Terminal-Bench 无界面评测环境与防作弊裁判契约

- 状态：已接受
- 日期：2026-12-10
- 取代：无
- 被取代：无
- 关联交互决策：无
- 受影响规范：`benchmarks/harbor/README.md`、`tools/doc-language.toml`

## 背景

随着 [ADR-0042](0042-strict-ssot-derivation-and-anti-self-report-verification.md)、[ADR-0043](0042-strict-ssot-derivation-and-anti-self-report-verification.md) 与 [ADR-0044](0025-package-component-ide-boundaries.md) 完成运行时契约、严格派生防自报与 19 个工作区包拓扑收敛，TexSys 已具备向外部 AI Lab 交付可复现强化学习（RL）环境及公开模型评测 Benchmark 的技术底座。

然而，既有的 `examples/aidc-judge-benchmarks` 仅提供静态正例工程与回归测试，直接将其交付给 Agent 评测存在四类工程缺口：

1. **缺乏标准沙箱任务契约**：未按行业通用的 Harbor / Terminal-Bench 1.0 格式（`task.toml`、`instruction.md`、`environment/Dockerfile`、`solution/solve.sh`、`tests/test.sh`）组织任务与 `/logs/verifier/reward.{txt,json}` 输出。
2. **存在系统级作弊风险**：智能体在容器内可能通过修改 `texsys.toml` / `texsys.lock` 注入本地伪造能力包、删除障碍物 `obstacles`、削减机柜数量或 IT 负荷、篡改气候工况、伪造 `.txdeck` 或利用陈旧 `judge-cache` 绕过门禁。
3. **缺少全断网离线容器基准**：评测环境必须在不包含 Electron Studio（`desktop/`）与文档站点的精简 Python 容器内运行，且在 `--network=none` 下零外网完成任务求解与评分。
4. **文档语言策略需兼容英文智能体提示词**：仓库 `check_doc_language.py` 默认要求通用 Markdown 使用中文，而 Harbor 智能体任务书 `instruction.md` 需要以英文向外部模型下发指令。

## 决策

1. **采用 Harbor / Terminal-Bench 1.0 作为标准无界面评测封装**：
   - 在 `benchmarks/harbor/base/Dockerfile` 定义精简离线基础镜像 `texsys-harbor-base:0.1.0`，基于 `python:3.12-slim-bookworm` 与 `uv sync --locked --no-group docs-lint` 锁定全部核心包与科学计算依赖，并将 `/opt/texsys/src` 与 `/opt/texsys/packages` 设为只读。
   - 在 `benchmarks/harbor/tasks/` 下按 `task.toml` + 英文 `instruction.md` + `environment/` + `solution/solve.sh` + `tests/{grader_spec.json,test.sh}` 规范组织任务，固定 `allow_internet = false`，评分输出写入 `/logs/verifier/reward.txt` 与 `/logs/verifier/reward.json`。
2. **引入域中立防作弊共享裁判器 `texsys.harbor_grader`**：
   - 统一承载 `judge_repair`（修复）、`judge_optimize`（连续帕累托优化）、`signoff_pipeline`（全链路签核封存）与 `unsat_diagnosis`（只读不可满足冲突核诊断）四类评分模式。
   - 强制执行四重隔离门禁：工作区禁止出现 `.py` 文件、初始与白名单文件 SHA-256 核验、`texsys.toml`/`texsys.lock` 包闭包语义防篡改校验、以及针对机柜数/总 IT 负荷/单柜功率/母线负荷/障碍物/气候工况/互连规模的需求守恒门禁（Spec-Invariance Gate）。
   - 评分前强制清除 `build/judge-cache` 重算，拒绝 `waived_violations` 自批豁免，并在签核任务中删除并重新封存验证 `.txdeck`。
3. **本地验证器与单进程锁图隔离**：
   - `benchmarks/harbor/validate_tasks.py` 与 `tests/test_harbor_benchmark.py` 通过子进程调用真实的 `tests/test.sh` 与 `solution/solve.sh`（借助 `HARBOR_PYTHON_BIN` / `HARBOR_WORKSPACE_DIR` / `HARBOR_VERIFIER_LOG_DIR` 覆盖容器默认路径），在避免单进程 `package_runtime` 包图切换冲突的同时，验证每个任务均满足 **Baseline Fail → Cheat Blocked → Oracle Pass** 三态闭环。
4. **最小范围放行 Harbor 英文提示词检查**：
   - 扩展 `tools/check_doc_language.py` 与 `tools/doc-language.toml`，允许 `benchmarks/harbor/tasks/[^/]+/instruction\.md` 固定校验为英文（`en`）；仓库其余中文文档及 `README.md` / `AGENTS.md` 强制中文规则保持不变。

## 备选方案

- **在容器外宿主机挂载只读副本再对比 Git diff 评分**：需要额外宿主编排层，与 Harbor 官方单容器 `tests/test.sh` 契约不兼容；改为由外置只读 `/tests` 中的 `grader_spec.json` 持有初始哈希基线、锁定包摘要与需求守恒约束，原生兼容 Harbor 标准执行器。
- **使用极简 `--no-dev` 基础镜像（不含 `numpy`/`scipy`/`shapely`）**：`datacenter` 等能力包在 `[package.runtime]` 显式声明了科学计算依赖，裁剪后会导致实际求解失败；改为 `--no-group docs-lint` 锁定全部运行依赖而剔除桌面前端与文档检查依赖。

## 后果

- **收益**：形成可直接向 AI Lab 交付的断网离线 Env 镜像与 8 项分层种子任务；防作弊门禁与三态自动化验证有效拦截常见 Reward Hacking 手段。
- **代价与限制**：后续新增或升级工作区包导致 `texsys.lock` 摘要变化时，需同步刷新对应任务的 `grader_spec.json` 中的锁摘要与基础镜像；当前 `s1`–`s4` 衍生任务沿用 `judge_mode = "full"`，全量 `strict-derived` 任务待补齐完整厂商 PDK overlay 后按同契约扩充。

## 验证与复审

- 本地全量三态校验：`uv run --locked python benchmarks/harbor/validate_tasks.py` 与 `uv run --locked pytest tests/test_harbor_benchmark.py` 全部通过（8 个任务均满足 `base=0.0`、`cheat=blocked`、`oracle=1.0`）。
- 断网容器实测：在 `podman run --rm --network=none` 中完成 `t01-s1-brownfield-bvh-clearance` 与 `t07-6domain-branch-isolation-repair` 的端到端评分验证（Baseline `0.0` → Oracle `1.0`）。
- 文档与代码门禁：`check_doc_language.py`、`test_doc_language.py`、`ruff` 与 `markdownlint-cli2` 全部通过。

## 参考资料

- [ADR-0038](0038-protocol-decoupling-and-headless-interoperability.md)
- [ADR-0041](0041-declarative-signoff-decks-and-immutable-attestation-bundles.md)
- [ADR-0042](0042-strict-ssot-derivation-and-anti-self-report-verification.md)
- [ADR-0043](0042-strict-ssot-derivation-and-anti-self-report-verification.md)
- [ADR-0044](0025-package-component-ide-boundaries.md)
