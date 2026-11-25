---
title: CLI 设置与实用技巧
description: 掌握 texsys 命令行的跨目录定位、监听构建、任务预演、结构化 JSON/SARIF 导出与脚本退出码编排技巧。
related:
  - title: CLI 命令参考手册
    desc: 查看全部 26 组顶层子命令与完整选项列表。
    cta: 查阅 CLI 手册 →
    href: /docs/reference/cli
  - title: 退出码、参数状态与证据速查
    desc: 掌握脚本自动化分流所需的 0/1/2/3 四态退出码规范。
    cta: 查阅退出码字典 →
    href: /docs/reference/exit-codes
---

# CLI 设置与实用技巧

无论你主力使用哪一款桌面端或编辑器，无界面命令行 `texsys` 都是全工具链的唯一真相源头。掌握下面这几组高频选项与脚本习惯，日常核图、出图和批量检查可以省掉大量重复敲击。

<DocCallout
  eyebrow="全命令通用"
  title="随时从任意目录遥控指定工程"
  desc="绝大多数工程子命令都提供 --path / -p 参数（默认当前目录 . ），让你无需频繁 cd 切换即可检查多个平级或嵌套项目。"
  ctaLabel="查看完整命令参考 →"
  ctaHref="/docs/reference/cli"
/>

## 1. 先检查环境与工程就绪度

进入陌生目录时，花 3 秒跑两条只读命令就能摸清全貌：

```bash
# 查看工具链版本与基础可用性
texsys --version

# 输出当前项目的清单元数据、依赖声明、锁一致性及目录布局健康度
texsys info -p examples/hvac-dynamic-station
```

若需要确认依赖锁是否仍与 `texsys.toml` 匹配，可追加不改写磁盘的校验命令：

```bash
texsys lock --check -p examples/nvidia-gb300-ai-factory
```

## 2. 改图时配合 `--watch` 自动增量重建

编辑原理图或板面清单时，在分屏终端开启监听模式，文件保存静默防抖后会自动刷新所有默认或指定构建目标：

```bash
# 使用默认 2.0 秒防抖监听
texsys build --watch

# 缩短防抖等待时间，并仅监听特定图纸构建目标
texsys build --watch --debounce 1.0 --target drawing-system
```

如果你只想局部调整某一目标的参数文件或配置档，可同时结合 `--profile` 与 `--scope`：

```bash
texsys build --target drawing-system --profile draft --scope '{"highlight": "pump-01"}'
```

## 3. 用 `--list` 与 `--dry-run` 摸清可用任务

每个项目与工作区会自动发现校验、构建、PEX 和综合等标准化任务。执行前可以先“只看动作不执行”：

```bash
# 列出当前项目发现的所有标准任务 ID 与说明（加 --json 便于脚本解析）
texsys run --list -p examples/nvidia-gb300-ai-factory

# 预演将要执行的底层命令，确认无误再实际执行
texsys run check --dry-run -p examples/nvidia-gb300-ai-factory
```

## 4. 按层级过滤诊断并导出 JSON / SARIF

`texsys diagnostics` 将形式化、领域规则与构建仿真三层结果汇聚到统一快照，支持按层级过滤与重定向输出文件：

```bash
# 只检查 Tier 1（语法/SDL）和 Tier 2（规范/Lint），不运行耗时仿真
texsys diagnostics --tier 1,2

# 导出机器可读的双锚定 JSON（等价于 --format json）
texsys diagnostics --json -o build/diagnostics.json

# 导出供 GitHub Code Scanning / IDE 插件消费的 SARIF 2.1.0 文件
texsys diagnostics --format sarif -o build/texsys.sarif
```

## 5. 发评审前跑一次工程语义 Diff

Git 原生 `git diff` 擅长抓文本行改动，却不擅长直接总结“多了几千瓦功率、改了哪条连接、消除了哪条违规”。发起 Pull Request 前运行：

```bash
# 对比当前工作区与 HEAD
texsys diff --base HEAD

# 对比与远程主分支的差异并输出 Markdown 摘要文件，直接贴入评审说明
texsys diff --base origin/main -o build/review-summary.md

# 若需对比两个非 Git 文件夹
texsys diff --base-dir ../project-v1 -p ../project-v2
```

## 6. 在 Shell 脚本里正确分支处理四态退出码

编写批处理或门禁脚本时，千万不要把退出码 `1`、`2`、`3` 混为一谈——尤其当 `set -e` 开启时，非零退出会立刻中止脚本从而掩盖语义差异。推荐用法：

```bash
set +e
texsys check -p .
rc=$?
set -e

case "$rc" in
  0) echo "PASS：工程检查通过，继续构建出图" ;;
  1) echo "FAIL：存在工程规则违例或断言超限（需修改设计）" ; exit 1 ;;
  2) echo "ERROR：输入语法或运行环境错误（需先排查配置/环境）" ; exit 2 ;;
  3) echo "INDETERMINATE：缺少输入或超出模型包络，不能静默放行" ; exit 3 ;;
  *) echo "未知退出码：$rc" ; exit "$rc" ;;
esac
```

## 7. 环境路径与日常效率习惯

- **验证全局可调用路径**：运行 `command -v texsys`（macOS / Linux）或 `where.exe texsys`（Windows）。若单行安装后提示找不到，确保用户目录下 `~/.local/bin` 已加入 `$PATH`（参考[故障排查手册](/docs/setup/troubleshooting)）。
- **源码贡献者别名**：如果长期在 `texsys` 仓库内调试最新代码，可以在个人 `~/.zshrc` 中临时设置别名 `alias tx='uv run --locked texsys'`，兼顾锁定环境与短命令输入。
- **一键拉起桌面端**：`texsys studio -p <项目目录>` 支持在任意终端直接让 **Tex Studio** 打开指定文件夹。

## 下一步

- 如果需要把既有 CAD 图纸与 Excel 表格迁入这套目录：[从传统 CAD 与 Excel 迁移](/docs/get-started/migration)
- 深入理解三层诊断输出与排查技巧：[三级双锚定诊断、Lint 与格式化](/docs/workflows/diagnostics-and-lint)
- 详细了解 `build` 与 `run` 的任务自动化：[无界面 CI/CD、SARIF 与质量门禁](/docs/workflows/ci-devops)
