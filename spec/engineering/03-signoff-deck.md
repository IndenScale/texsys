# 签核卷宗（Sign-Off Deck）与存证契约

> 状态：当前实现。项目通过受版本控制的声明式签核规约定义里程碑验收边界，由无界面工具链聚合设计基线、范围、专业、主体、规则集与求解工具版本及检查报告，导出自包含、防篡改且支持分离式多方签章的签核卷宗。架构依据见 [ADR-0041](../../docs/adr/0041-declarative-signoff-decks-and-immutable-attestation-bundles.md)。

## 两层分离模型

1. **签核规约（Sign-Off Deck Spec）**：位于 `src/signoff.deck.json` 或 `src/**/*.deck.json`（JSON Schema 为 `signoff-deck.schema.json`），随工程源模型纳入 Git 管控，只声明验收边界与验证计划，不含运行结果、时间戳或签名，避免改写 `input_digest` 引发自指哈希死锁。
2. **封存签核卷宗（Sealed Sign-Off Deck）**：默认输出至 `build/signoff/<deck_id>.txdeck/` 或导出至外部归档路径（支持 `.txdeck.tar.gz` 确定性归档包）。根清单 `deck.json` 通过 `canonical_digest` 生成唯一 `deck_digest`，多方签章独立存放在 `attestations/*.sig.json` 中，追加签章不改变 `deck_digest`。

> **专项签核 Deck 与基础 PV 域的正交分工**：`texsys` 的物理与时序验证维护六大基础检查域——**GRC**（几何）、**EEO-RC**（电子、电气与光学）、**SRC**（结构静力与动力/振动）、**FRC**（液/气流体与介质厂务）、**TRC**（产热与传热）与 **TSRC**（时序：冷启动、失效恢复与运维操作），辅以 **LVS** 与 **PEX**。**消防、防雷接地**等跨领域法规或安全专项不单设独立基础检查域，而是将其对应检查融入上述六大基础域及静态材料/构造属性断言，再通过独立的声明式 `.deck.json`（例如 `src/fire-safety.deck.json`、`src/lightning-grounding.deck.json`）组合封存为专项签核卷宗。术语定义见 [texsys 共享词表](../../docs/ul/glossary.md#规则检查与检查方法)。

## 规约文件结构（`.deck.json`）

- `schema_version`：固定为 `1`。
- `deck_id`：项目内唯一的稳定标识符（字母、数字、连字符或下划线）。
- `title`、`milestone`、可选 `commitment_level`：卷宗标题、工程里程碑标识及承诺层级或 BOM 配置档说明。
- `scope`：声明 `summary`、空间或系统 `boundaries`、必验工况与寿命角 `operating_corners`、显式排除项 `exclusions` 及获准保留的开放项 `approved_open_items`。
- `disciplines`：参检专业映射表或数组，记录专业标识、`name`、`current_stage`、`lead_role`、`required_artifacts` 与专业开放项 `open_items`。
- `principals`：责任与审查主体槽位数组，记录 `role`、`title`、可选 `organization`、`discipline`、`required`（布尔值）及可选预期公钥指纹 `expected_key_fingerprint`。
- `verification_plan`：
  - `formal_check`：是否执行 `texsys check`（默认 `true`）；
  - `build_targets`：必需闭环的构建目标列表；
  - `engineering_adapters`：必需执行的工程检查适配器列表；
  - `requirements_profile`：可选绑定的需求与性能预算剖面（如 `fast`、`pr`、`nightly`）；
  - `scenarios`：可选行为或瞬态仿真场景列表；
  - `rule_reports`：可选纳入逐条规则统计的结构化校核报告路径列表（如 `build/checks/drc-signoff-report.json`）。
- `interface_bindings`：可选跨专业接口对账声明，核验上游提供方与下游消费方的产物存在性及摘要一致性。
- `policy`：门禁策略，支持 `require_clean_git`（默认 `false`）与 `allow_assumed_parameters`（默认 `true`）。

## 卷宗目录与六维存证清单（`deck.json`）

```text
<deck_id>.txdeck/
├── deck.json                    # 规范化六维存证根清单（含唯一 deck_digest）
├── SUMMARY.md                   # 面向人工审阅与归档封面的可读摘要
├── baseline/                    # texsys.toml、texsys.lock 与可选全量源输入快照
├── provenance/                  # 脱敏工具链、规则能力包与 PDK/FMU 哈希台账
├── checks/                      # 构建记录、工程检查、需求追踪、诊断与 SARIF 2.1.0 报告
├── deliverables/                # 公开交付的图纸、三维场景、BOM 与清册（full 模式内嵌）
└── attestations/                # 分离式多主体签章文件（*.sig.json）
```

`deck.json` 固定包含以下顶层权威字段：

1. `baseline`：项目名称、Git 元数据（`commit`、`branch`、`tags`、`dirty`）、可选 `previous_deck_digest`、`manifest_digest`、`lock_digest`、`input_digest`、逐源输入摘要，以及源模型六态认识论参数普查（`epistemic_census`）。
2. `scope`：范围边界、工况角、排除项与聚合开放项。
3. `disciplines`：各专业独立阶段、产物哈希对齐状态、跨专业接口契约核验结果与专业待核项。
4. `principals`：角色槽位契约与公钥约束。
5. `tooling_and_rules`：`texsys` 与 Python 版本、平台标识、锁定的规范与能力包版本及归档摘要、PDK／FMU 资产摘要、脱敏后的算子模块相对路径摘要及科学计算发行包版本。
6. `verification_and_reports`：总体四态判定 `overall_status`、形式检查、构建目标、工程适配器、需求预算与受控豁免（永久保留 `raw_status`）、规则判据汇总及双锚定诊断统计。
7. `deliverables` 与 `bundled_files`：规范化公开交付物封条（自动剔除 `.stage-*` 暂存路径）与卷宗内部文件完整性清单。

## 分离式签章与验证等级

`texsys signoff attest` 在验真通过的卷宗上写入 `attestations/<role>-<slug>.sig.json`，按实际凭据诚实标记 `verification_level`：

- `cryptographic-signature`：使用 Ed25519、ECDSA 或 RSA 私钥（`--key`）对规范化签章载荷与 `deck_digest` 生成非对称数字签名，内附公钥 PEM 与 SPKI SHA-256 指纹 `key_fingerprint`，支持无私钥离线验签。
- `hmac-signature`：使用环境变量共享密钥（`--secret-env`）生成 HMAC-SHA256 认证码，适用于受控 CI 流水线。
- `declared-statement`：无密钥时生成的结构化责任声明，记录签核人、角色、执业资格标识、决定（`approved`、`approved-with-waivers`、`rejected`）及可选 RFC 3161 时间戳令牌文件摘要。

## 公开入口与四态退出码

| CLI 命令                | Python API                 | 用途                                                              |
| :---------------------- | :------------------------- | :---------------------------------------------------------------- |
| `texsys signoff init`   | `init_signoff_deck_spec`   | 根据项目清单与现有目标初始化声明式 `.deck.json` 模板              |
| `texsys signoff list`   | `load_signoff_decks`       | 列出并校验项目内声明的全部签核规约                                |
| `texsys signoff pack`   | `pack_signoff_deck`        | 执行或核验验证计划，导出 `.txdeck` 目录或 `.txdeck.tar.gz` 归档包 |
| `texsys signoff attest` | `attest_signoff_deck`      | 对已封存卷宗追加分离式非对称签名、HMAC 或结构化签核声明           |
| `texsys signoff verify` | `verify_signoff_deck`      | 离线校验卷宗摘要、文件完整性、密码学签章及外部单文件反向溯源      |
| `texsys signoff diff`   | `diff_signoff_decks`       | 比较两份签核卷宗的基线、参数状态、工具版本、裕量与重发交付物差异  |
| `texsys signoff keygen` | `generate_signoff_keypair` | 生成用于测试或工程签章的 Ed25519 PEM 密钥对与公钥指纹             |

CLI 遵循统一四态退出码：`0 = pass`（门禁闭环或离线验真通过）、`1 = fail`（存在未豁免强制违例、文件篡改、签名伪造或签核驳回）、`2 = error`（配置、参数或执行错误）、`3 = indeterminate`（证据缺失、过期或必需签章尚未齐备）。
