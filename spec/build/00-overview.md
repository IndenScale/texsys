# 构建 target 契约

> 状态：有效。本文定义当前可执行的 target 选择、结果和证据子集。架构依据见 ADR-0011、ADR-0012、ADR-0013 和 [ADR-0027](../../docs/adr/0027-incremental-build-and-project-preview.md)。

特定交付物契约见 [Target BOM](01-target-bom.md)、[Hook Runner](02-hooks.md)、[HVAC 系统图／原理图](03-system-schematic.md) 和 [IFC 协调模型](05-ifc-coordination.md)。

## 选择构建目标

`texsys build` 支持重复的 `--target`、单个 `--profile` 和 JSON 对象形式的 `--scope`：

```bash
uv run texsys build -p examples/hvac-cold-station --target hvac:equipment-bom --profile feasibility --scope '{"include":"all"}'
```

未指定 `--target` 时，依次使用：

1. `build.default_targets`；
2. `disciplines.<name>.current_stage` 对应的 `build.stage_targets`；
3. 仍无法确定时拒绝构建。

```toml
[build]
default_targets = ["hvac:equipment-bom"]

[build.profiles]
"hvac:equipment-bom" = "feasibility"

[build.scopes]
"hvac:equipment-bom" = { include = "all" }

[build.stage_targets]
"hvac:concept" = ["hvac:equipment-bom"]
```

CLI 的 profile 和 scope 覆盖清单值。target 声明自己的 profile 集合、默认 profile、默认 scope 和直接依赖。解析器按依赖拓扑顺序执行，同一 target 每次构建只执行一次，未知 target、缺失 profile、非法 profile 和依赖环均显式失败。当前尚未执行 ADR-0012 的跨专业 `interface_bindings`，不得把直接 target 依赖当作跨专业接口契约。

## 清单中的命名目标

支持命名输出的包生成器可以在同一个项目中配置多次。清单中的目标名可用于 `default_targets`、`stage_targets` 或 CLI `--target`。每个命名目标使用独立的执行与缓存身份，并记录实际生成器及其配置。

```toml
[build]
default_targets = ["plan-level-01"]

[build.targets.plan-level-01]
using = "datacenter:floor-plan"
scope = { level = "L01" }
output = "build/drawings/plans/L01.svg"
```

`output` 是项目相对路径，位于项目配置的公开构建目录内。每个输出路径只由一个目标拥有。命名目标即使本轮未被选中，仍保留其输出路径。清单和实际产物按相同规则忽略大小写并逐级检查文件与目录冲突。例如 `plan` 与 `Plan/L01.svg` 冲突，`plan` 与 `plans/L01.svg` 可以共存。命名目标可以配置 `profile`，目标范围及输出格式由生成器校验。

包通过 `TargetDefinition.named_output` 声明支持命名目标。`BuildContext.target` 保留生成器 ID，`instance_id` 是项目目标名，`output` 是相对于 `BuildContext.build_path` 的主输出路径。生成器在暂存目录内写出主文件与配套文件。计算对项目资产的相对链接时，使用项目配置的公开构建路径作为最终位置。数据中心示例按房间、楼层和标段出图，标段的房间成员来自建筑研究源文件，跨楼层标段在同一 SVG 内按楼层分图。

公开二维图纸宜集中在构建目录下的 `drawings/`。示例使用 `schematics/`、`topology/`、`plans/`、`rooms/`、`zones/` 和 `packages/`，便于从资源管理器按图纸类型定位。目标仍从清单解析，目录和文件名用于定位产物。图纸的 JSON、SVG、HTML 等配套格式可以归属同一个目标。

数据中心平面图的范围接受 `{ level = "L01" }`、`{ room = "L01/Cooling" }`、`{ level = "L01", zone = "Unit-01-01" }` 或 `{ work_package = "MEP-01" }`。楼层、房间和标段图投影概念建筑房间轮廓。分区图使用楼层标高和布局模型声明的分区平面包络，分区编号在指定楼层内解析。

## 监听落盘修改

```bash
uv run texsys build -p examples/hvac-dynamic-station --watch
```

`--watch` 在首次启动及后续输入变更后执行选定构建。监听范围为项目清单、锁文件、源目录和资产目录。默认静默期为 2 秒，可用 `--debounce` 调整。JSON 或 TOML 语法无效时在终端报告并等待下一次保存。构建输出不会触发新构建。手动构建占用项目构建锁时，监听任务等待同一项目的锁，使用当前已稳定的输入继续。按 Ctrl+C 退出，返回最近一次构建或输入诊断对应的退出码。

## TargetResult 与产物

领域包通过 `TargetDefinition` 注册 target，builder 返回 `TargetResult`：

- `status`：`pass`、`fail`、`indeterminate` 或 `error`；
- `artifacts`：稳定 artifact ID、项目相对路径、`authoritative`／`diagnostic` 类型、完整性及可选预览描述；
- `diagnostics`：结构化诊断；
- `open_items`：开放项及影响；
- `details`：target 特定的确定性摘要。

`status` 表达所选目标契约的判定。模型编译、图纸投影或预期反例回归的 `pass` 不能提升为工程满足；只有实际工程检查目标才可据其声明范围解释工程结论。Studio 通用构建预览显示“目标判定／通过”，具体物理判据由对应报告表达。

产物必须位于项目 build 目录并实际存在。artifact ID 在同一 target 内唯一，路径本身不能代替稳定 ID。`complete` 表达产物完整性；工程判定为 `fail` 时，图纸、场景或检查报告仍可能完整。生产者对未解析对象、缺失几何等结构缺口显式标注不完整及诊断，不能通过成功序列化掩盖缺失。

## 增量执行与失败分支

目标按依赖图执行，前置目标未满足契约时记录 `blocked` 和阻断原因，不执行该目标；其他独立目标继续执行。目标的 `execution` 区分 `executed`、`cached` 和 `blocked`，`status` 仍表示契约判定。项目检查结果纳入总体状态，可判定的工程不满足不自动阻断所有无关产物的生成。无法读取的项目清单、失效锁和不安全路径仍拒绝构建。

`TEXSYS_BUILD_JOBS` 限制同一依赖层并行执行的目标数，设为 `1` 可串行复核。带钩子的目标在本层的并行任务结束后逐个执行。同一层按解析顺序确认产物归属，报告和发布始终按目标解析顺序处理。缓存未命中时，生成器从本次运行中已校验的上游快照读取依赖产物，多条路径到达同一上游时只复制一次。

每个目标的缓存依据实现身份、运行环境、profile、scope、声明输入及上游产物摘要。没有声明输入范围时保守使用完整输入集；声明范围需要包含该目标真实读取的源与资产，不得省略隐式依赖。目标实现或输入变化使缓存失效。缓存命中校验内容，并恢复缺失的原始输出。完整且可重现的失败判定可以复用；异常、输入漂移或无法固定外部依赖的钩子不能作为成功缓存。

`TargetDefinition.input_patterns` 可以是项目相对路径模式元组，或根据 `BuildContext` 返回模式的函数；未声明时为 `None`。`cache` 可以显式关闭复用，或按上下文返回是否可缓存。`cache_environment` 声明影响结果的环境变量名，缓存记录其值的摘要，不存储原始值。工具链记录 Python、平台、发行包版本及实际实现文件身份；依赖外部求解器或其他未固定状态的目标须补齐输入契约或关闭缓存，不能仅因命令相同便认为可复用。

## 复测构建性能

```bash
TEXSYS_BUILD_JOBS=4 uv run --locked tools/benchmark_build.py --repeat 5 --named 500
```

脚本在同级临时目录复制 `examples/datacenter-hybrid-unit`，保留锁文件相对路径。它记录一次首次构建、同进程重复构建和独立锁校验耗时。每次重复构建都须全部命中缓存，且输入摘要、目标顺序和状态、产物路径和摘要、完整性与发布标记与首次一致。比较两个版本时先核对 `input_digest` 和 `result_digest`，再比较各项中位数。另一个独立测项用 `--named` 指定数量的合成目标测量清单解析时间，不执行出图。

## build.json v3

构建证据至少包含：

- 请求 target 和解析后的 target、profile、scope、解析来源及依赖；
- 实际执行的包名称和版本；
- 源输入路径与 SHA-256 摘要；
- 每个 target 的执行状态、工程判定、缓存身份、阻断原因、诊断、开放项、详情和 hook 证据；
- 每个产物的 target、artifact ID、类型、原始路径、快照路径、摘要、完整性及预览描述；
- 本次 `run_id`、输入与工具身份摘要、输入一致性。

每次构建在 `build/runs/<run_id>/` 保存独立运行清单与输入、产物快照，`build/build.json` 是最新运行入口。运行身份与缓存命中情况允许不同；相同输入和工具下的产物内容应保持可重复。构建 `pass` 只表示所选 target 及 profile、scope 闭环，不表示整个项目、采购、现场验收或现实运维已经完成。

`build/` 可以从空目录或缺失状态重建。构建前后核对清单、锁文件、源文件、资产及锁定依赖的内容。若执行期间检测到输入变化，构建报告 `E_INPUT_CHANGED`，本次结果不作为当前输入的成功缓存。CLI 构建读取工作目录，需保持输入稳定。后台 Studio 任务使用固定输入副本。

公开产物由暂存内容发布，文件替换使用原子操作。执行错误或输入漂移保留相应原路径上的上次发布内容。生成器正常返回的可读草稿可以首次发布，也可替换仍与历史摘要一致的已发布草稿。目标通过且生成器设置 `Artifact.publish_partial` 时，可用降级产物替换与历史摘要一致的完整产物，例如原理图因缺少行为数据降级为可审阅的系统图。产物仍标为不完整。`published` 记录当前运行的内容是否发布到公开路径，工程判定单独记录。详见 [ADR-0029](../../docs/adr/0029-named-build-targets-and-file-refresh.md)。

## 文件预览

产物可声明 `preview` 元数据，标明可用的渲染格式和源对象映射。执行状态、工程判定、完整性、输入适用性和历史来源继续保存在构建记录中；文件编辑器不为这些信息创建专用结果页面或状态栏。

按 [ADR-0028](../../docs/adr/0028-file-based-artifact-preview.md)，产物使用实际文件路径打开独立文档，和普通文件共用编辑、保存、重命名与“预览 / 源代码”布局。Markdown、图纸和场景只替换预览内容的渲染实现；普通 JSON 使用通用代码编辑器。预览读取所选文件的实际内容，不能用另一产物或历史快照替代。生成文件手工修改不会反向写回设计声明，后续 build 可以依据源文件重建覆盖；不可变历史快照仍保留在内部运行目录。

## 项目测试与构建的版本核对

普通 `texsys test` 的 `build/tests/results.json` 在版本 1 中增加 `inputs` 和 `input_digest`，与 `build.json` 采用同一清单、锁文件、源及资产摘要口径。测试独立运行，无需预先构建。执行前后输入记录不一致或复核依赖锁失败时，命令报错并停止发放本次报告。旧文件可能保留，消费方须检查本次退出码和摘要。旧报告缺摘要时无法证明同版。

输入摘要相同仅表明项目输入相同。外部工具、环境与模型适用性需另行核对。前后采样无法排除两次采样之间改动后又恢复的情况。本约定不覆盖带 `--scenario` 的专用仿真报告。

## 部分求解与断言汇总

通用 `run_test` 接受 `solved`（求解完成）和工程四态。求解器返回 `indeterminate` 时，只可保留独立有效的已知测量，未取得或不可信的量须省略。确定违反的断言优先于未决，其余缺失断言仍单列。求解器明确给出的 `fail` 不能被通过的断言抵消。`error` 中止断言计算。JUnit 输出保留每个断言，若总体未通过且断言均未表现该状态，则另列该测试的总体结论，避免重复统计同一失败。

## 存在性判定与冲突复核

领域求解器可随 `Solution.feasibility` 交付一份 `texsys.feasibility.Diagnosis`。它针对具名约束集合回答存在性问题，原有求解器可省略此字段。普通测试在 `results[].solution.feasibility` 保留约束顺序、结论、证据及可选的冲突解释。可行、不可行、未决分别按 `pass`、`fail`、`indeterminate` 参与本测试汇总。局部可行只覆盖该集合，其他断言、缺证据和求解错误仍须参与汇总。

- `diagnose` 要求领域包提供判定和证据核验两个函数。每次判定的 `Decision` 保留可往返 JSON 的证据。正解须能代回约束，反证须排除声明范围内的全部选择。预算耗尽、证据不足时返回未决。
- 对约束取子集时，背景条件和变量范围固定，删除约束只允许扩大可行集合。已证不可行时可逐条删除并复核。只有最终冲突组中每条约束单独删除后都有可行解，才能标记 `irreducible`。这仅保证该组按包含关系不可再缩减。其他冲突组可能更短，移除组内约束也未必让原项目整体通过。
- `replay` 对照原始约束标识和顺序，核验完整判定、缩减后的证明和每个删除结果，无须重跑搜索。领域包负责依据相同快照和边界重建核验条件。验算失败属于证据错误。未决记录只能复核所给原因，不能据此排除解。
- `finite_choices` 适用于有限备选集。调用方给出全部选择及各规则已排除的选择。无解证据为每个选择标出阻断规则，有解证据给出一个幸存选择。遗漏未确定的约束时，幸存选择仅通过这些已知规则。
