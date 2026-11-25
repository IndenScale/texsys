---
title: 无界面 CI/CD 与质量门禁
description: 将 texsys 锁定检查、构建、PEX 提取、SARIF 2.1.0 诊断与工程语义 Diff 接入 GitHub Actions、GitLab CI 与 OCI 容器。
related:
  - title: 退出码、参数状态与证据速查
    desc: 在流水线脚本中精准区分 0、1、2、3 四种退出码并设置阻断策略。
    cta: 查看退出码字典 →
    href: /docs/reference/exit-codes
  - title: 读懂结果、证据与人工签核
    desc: 了解自动化门禁通过之后，哪些边界仍需工程责任人复核。
    cta: 查看签核指南 →
    href: /docs/workflows/evidence-and-signoff
---

# 无界面 CI/CD 与质量门禁

桌面软件能帮个人提高效率，而团队协作的真正安全网是**每次提交代码或模型更改时，流水线自动替所有人跑一遍全套校核**。由于 TexSys 采用无界面优先架构，所有形式检查、出图编译、PEX 提取与规范规则检查都不依赖图形桌面环境，可以直接放进 GitHub Actions、GitLab CI 或私有 Runner 作为合并门禁。

## 选择你的接入方式

- **代码托管在 GitHub**：使用仓库内置的复合工作流 `.github/actions/texsys-verify/action.yml`（下面 1 分钟即可生成配置）；
- **使用 GitLab CI、Jenkins 或内网私有集群**：直接构建无界面 OCI 镜像（Docker / Podman）；
- **个人提交前的本地预检**：本地先跑 `texsys lock --check && texsys check && texsys diff --base HEAD`。

## 分步接入 GitHub Actions

1. **自动生成工作流配置**：在工程根目录执行以下命令，生成现成的 `.github/workflows/texsys-verify.yml`（不会覆盖已有文件）：

   ```bash
   texsys ide sync --github-actions -p <项目目录>
   ```

2. **按项目需求调整校验开关**：生成后的典型工作流如下所示，关键在于拉取完整 Git 历史以便计算语义 Diff：

   ```yaml
   name: Texsys Design Verification

   on:
     pull_request:
     push:
       branches: [main]

   jobs:
     verify:
       runs-on: ubuntu-latest
       steps:
         - uses: actions/checkout@v4
           with:
             # 必须拉取完整提交历史，语义 Diff 才能找到 base_ref 基线
             fetch-depth: 0

         - uses: IndenScale/texsys/.github/actions/texsys-verify@main
           with:
             project-path: "."
             check-lock: "true"
             run-check: "true"
             run-build: "true"
             run-pex: "true"
             diff-base: ${{ github.base_ref && format('origin/{0}', github.base_ref) || '' }}
             sarif-file: "build/diagnostics.sarif"
   ```

3. **了解流水线每一步替你把什么关**：启用上述开关后，工作流会自动依次执行：
   1. `texsys lock --check` — 校验项目工程包锁文件未发生未声明漂移；
   2. `texsys check` — 执行形式校验、接口一致性与领域规则检查；
   3. `texsys build` — 从源模型确定性生成图纸、清册与 3D 场景（防止改参后出图报错）；
   4. `texsys pex extract` — 提取三维空间真实寄生参数并核对 LVS（可选）；
   5. `texsys diagnostics --format sarif` — 导出标准 **SARIF 2.1.0** 上传至代码扫描面板；
   6. `texsys diff --format markdown` — 在 Pull Request 的 Job Summary 自动贴出设备、功耗与布局脱离语义摘要。

## 读懂四类标准 CI 交换产物

| 格式            | 生成命令                                                       | 谁来消费它                                                                              |
| :-------------- | :------------------------------------------------------------- | :-------------------------------------------------------------------------------------- |
| **四态退出码**  | 任意校验 / 构建 / 综合命令                                     | `0` 通过；`1` 工程指标违规、`2` 语法/环境错误、`3` 信息不足无法判定（非零均阻断合并）   |
| **SARIF 2.1.0** | `texsys diagnostics --format sarif -o build/diagnostics.sarif` | GitHub Code Scanning、GitLab Code Quality、VS Code SARIF Viewer（带源码行列与实体锚点） |
| **JUnit XML**   | `texsys test --junit build/junit.xml`                          | Jenkins、GitLab Test Summary、GitHub Test Reporter                                      |
| **语义 Diff**   | `texsys diff --base origin/main --format markdown`             | Pull Request Summary 审阅卡片，一眼看懂负荷增减与手工布局脱离                           |

## 使用无界面 OCI 容器（GitLab CI / 私有集群）

对于内网或无外部访问权限的执行节点，可以基于 `integrations/ci/Containerfile` 构建自包含容器镜像，并把项目根目录挂载进 `/workspace` 执行：

```bash
docker build -f integrations/ci/Containerfile -t texsys-headless:local .
docker run --rm -v "$PWD:/workspace" texsys-headless:local lock --check
docker run --rm -v "$PWD:/workspace" texsys-headless:local check
docker run --rm -v "$PWD:/workspace" texsys-headless:local diagnostics --format sarif -o build/diagnostics.sarif
```

## 与 Git 托管及审批系统的分工边界

`texsys` 只专注于产出自包含、可复核的退出码、结构化诊断、语义 Diff 与构建记录；主干合并队列保护、审批人权限策略、分支保护规则以及飞书 / 钉钉 / Slack 的失败通知，仍由团队既有的 Git 平台与 DevOps 工具链统一承接，避免两套权限体系打架。

## 常见 CI 失败排查

- **语义 Diff 报错找不到对比基线 `origin/main`**：检查 `actions/checkout` 是否遗漏了 `fetch-depth: 0`（默认浅克隆只有单次提交，导致无法比较基线差异）。
- **本地运行通过，一上 CI 就报 `lock` 不一致（退出码 `1` 或 `2`）**：多半是在本地修改了 `texsys.toml` 或本地路径包，却忘了运行 `texsys lock` 并把更新后的 `texsys.lock` 一并提交到分支；对于只向团队内网发布的能力包，确保 CI 能访问对应静态包源或容器内已预置缓存。
- **CI 日志出现退出码 `3` 但没有报错行**：退出码 `3` 代表 `indeterminate`（参数标为 `unknown` / `missing` 或工况越出设备包络）。按纪律，未决项在 CI 门禁中同样阻断合并，查看 `texsys diagnostics` 输出即可定位需要补充依据的参数。

## 下一步

- 查清每个退出码与证据字段的确切含义：[退出码、参数状态与证据速查](/docs/reference/exit-codes)
- 了解 CI 通过之后，工程责任人还需核对哪些签核事项：[读懂结果、证据与人工签核](/docs/workflows/evidence-and-signoff)
- 了解跨平台命令参考与 JSON Schema：[CLI 命令参考手册](/docs/reference/cli)
