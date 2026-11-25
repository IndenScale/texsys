---
title: 退出码、参数状态与证据速查
description: 速查 texsys 无界面命令的四态退出码（0/1/2/3）、SDL 六类参数状态、PDK 性能表状态、CI 处理脚本示例与证据 JSON 核心字段。
related:
  - title: 读懂结果、证据与人工签核
    desc: 结合真实状态组合表理解“反例测试通过”与“工程方案合格”的区别。
    cta: 查看签核解读 →
    href: /docs/workflows/evidence-and-signoff
  - title: 无界面 CI/CD 与质量门禁
    desc: 把退出码、SARIF 2.1.0 与 JUnit XML 报告接进 GitHub Actions 与 GitLab CI。
    cta: 配置 CI 门禁 →
    href: /docs/workflows/ci-devops
---

# 退出码、参数状态与证据速查

本页汇总 `texsys` 内核在命令行、CI 门禁、SDL 模型校验、PDK 工况查表与运行证据快照中使用的全部稳定枚举与字段定义，方便在写自动化脚本或审阅报告时随时查阅。

## 1. 无界面 CLI 四态退出码

所有无界面校验、构建、PEX 提取、工程评价与综合命令严格遵守以下四态退出码约定：

| 退出码  | 规范名称        | 语义解释                                                               | CI 门禁处理建议                                      |
| :-----: | :-------------- | :--------------------------------------------------------------------- | :--------------------------------------------------- |
| **`0`** | `pass`          | 声明范围内的形式检查、依赖锁或工程约束均满足                           | 允许进入下一流水线阶段                               |
| **`1`** | `fail`          | 工具正常执行完成，但存在工程指标不满足或规则/DRC/LVS 违规              | 阻断合并，查看诊断与实际值限值差                     |
| **`2`** | `error`         | 输入语法错误、缺失项目清单、锁文件损坏或外部求解器/执行异常            | 阻断合并，先修复环境或文件格式问题                   |
| **`3`** | `indeterminate` | 存在缺失输入、参数状态未知或工况超出 PDK `.lib` 包络，无法作出有效判断 | 阻断合并，补充完整资料或修正工况边界（绝不当作通过） |

### 在 Shell 脚本与 CI 中按退出码分支处理

当你在自有脚本或流水线中调用 `texsys` 时，不要只简单写 `set -e`——按退出码分类提示能让排查效率翻倍：

```bash
texsys check -p .
code=$?

case "$code" in
  0) echo "校验通过，继续后续出图或测试" ;;
  1) echo "检出工程指标超限或连接错误，请运行 texsys diagnostics 定位" ; exit 1 ;;
  2) echo "配置文件语法、目录布局或运行环境报错" ; exit 2 ;;
  3) echo "存在未定参数或工况越界（indeterminate），需补充依据后重试" ; exit 3 ;;
  *) echo "未知退出码: $code" ; exit "$code" ;;
esac
```

## 2. 参数与模型状态枚举

### SDL 形式检查值状态（`VALUE_STATES`）

SDL 源文件中的所有显式参数状态严格限定为以下六个取值：

| 状态值           | 中文含义   | 常见使用场景                               |
| :--------------- | :--------- | :----------------------------------------- |
| `known`          | 已知确定值 | 来自经过核实的设计依据或设备额定文档       |
| `assumed`        | 假设概念值 | 早期方案推演或参考脱敏算例采用的暂定值     |
| `unknown`        | 未知待定   | 明确尚未确定、等待后续选型或上游提资的参数 |
| `missing`        | 缺失输入   | 应当提供但当前缺席的关键输入               |
| `not-applicable` | 不适用     | 在当前构型或分级条件下不适用的项目         |
| `failed`         | 失效       | 先前验证已失败或失效的参数绑定             |

### 多视图 PDK Liberty `.lib` 状态

| 状态值                 | 中文含义     | 适用规则                                                                       |
| :--------------------- | :----------- | :----------------------------------------------------------------------------- |
| `calibrated-reference` | 公开参考标定 | 依据公开厂商参考架构、认证或产品规格书提取的稳态工况曲面，须附带文档出处与版本 |
| `indeterminate`        | 超出包络拒答 | 当查询输入超出 `operating_envelope` 时强制返回，禁止静默线性外推               |

## 3. 工程运行与构建证据字段

打开 `build/build.json` 或 `build/engineering/runs/<run_id>.json` 时，重点核对以下六个字段：

| 字段                    | 典型取值                                                                    | 阅读要点                                                      |
| :---------------------- | :-------------------------------------------------------------------------- | :------------------------------------------------------------ |
| `execution`             | `completed` / `error`                                                       | 仅说明命令是否运行完毕，不表达方案好坏                        |
| `solver_execution`      | `completed` / `not-run`                                                     | 标明是否实际执行了物理求解器，防止拿纯算术估算冒充仿真        |
| `result.assessment`     | `pass` / `fail` / `indeterminate`                                           | 针对声明工况与输入得出的真实工程结论                          |
| `result.verification`   | `pass` / `fail`                                                             | 回归测试断言是否符合预期（预期反例被正确检出时此项为 `pass`） |
| `freshness` / `current` | `current=true` 或 `inputs-changed` / `dependency-invalid` / `tools-changed` | 判定历史证据是否因设计修改或工具升级而转为待复核              |
| `evidence_digest`       | SHA-256 摘要                                                                | 校验运行证据与输入版本快照完整性                              |

一份典型运行快照的核心结构示意：

```json
{
  "run_id": "20261122T060000Z-a1b2c3",
  "execution": "completed",
  "current": true,
  "freshness": "current",
  "evidence_digest": "sha256:...",
  "result": {
    "assessment": "pass",
    "solver_execution": "completed",
    "verification": "pass"
  }
}
```

> 一旦后续改动了源文件或能力包版本，`current` 会自动翻为 `false`，且 `freshness` 标出失效原因（例如 `inputs-changed`），提示必须重新验证后才能签核。

## 下一步

- 了解完整的五个独立事实与签核核对清单：[读懂结果、证据与人工签核](/docs/workflows/evidence-and-signoff)
- 查看每条 CLI 子命令的完整参数与默认值：[CLI 命令参考手册](/docs/reference/cli)
- 查看全部 JSON 输入文件的标准结构定义：[JSON Schema 数据契约](/docs/reference/schemas)
