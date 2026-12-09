---
title: 诊断规则码与排障参考
description: 完整查阅 TexSys 三级双锚定诊断（Tier 1 formal、Tier 2 rules、Tier 3 build/pex/sim）的全部内建规则码、触发原因与对应修复办法。
related:
  - title: 三级双锚定诊断、Lint 与格式化
    desc: 学习如何用 texsys diagnostics / check / lint / format 与 SARIF 导出协同使用这些规则码。
    cta: 查看诊断工作流 →
    href: /docs/workflows/diagnostics-and-lint
  - title: 故障排查手册
    desc: 解决命令安装 PATH、macOS 隔离标记、并发写锁与求解器环境报错。
    cta: 打开环境排障 →
    href: /docs/setup/troubleshooting
---

# 诊断规则码与排障参考

运行 `texsys check`、`texsys lint` 或 `texsys diagnostics` 时，每一条诊断都会携带一个稳定的 **规则码（`rule_id`）**，方便你在问题面板快速筛选、在 CI 门禁或 SARIF 报告里追踪同类问题回归。下面按三个层级梳理全部内核规则码（依据 `src/texsys/formal.py` 与 `src/texsys/diagnostics.py` 实测汇总）。

<DocCallout
  eyebrow="快速导出一份完整 JSON"
  title="在终端用 texsys diagnostics --json 查看含行号与实体的完整报错"
  desc="除了终端一行文字摘要外，--json 还会同时附上 json_pointer、span 行列以及建议修复指令 suggested_fix。"
  ctaLabel="查看诊断筛选命令 →"
  ctaHref="/docs/workflows/diagnostics-and-lint"
/>

## 一、项目清单、语法与代码风格规则码

| 规则码     | 层级     | 典型触发原因                                                                                         | 推荐修复方式                                                                                         |
| :--------- | :------- | :--------------------------------------------------------------------------------------------------- | :--------------------------------------------------------------------------------------------------- |
| **`P001`** | Tier 1   | 根目录找不到 `texsys.toml`、TOML 语法解析失败、`schema_version` 非 `1` 或缺失 `[project]`/`[layout]` | 运行 `texsys init` 初始化项目，或对照[清单参考](/docs/reference/manifest)补全字段并核对项目路径 `-p` |
| **`P002`** | Tier 1   | `[layout]` 声明的 `source` 或 `assets` 目录在磁盘上缺失                                              | 补建缺失目录或修正 `texsys.toml` 中 `[layout]` 指向真实存在文件夹                                    |
| **`P003`** | Tier 1/2 | `[dependencies]` 与 `texsys.lock` 不一致、包未同步或能力包检查阶段加载失败                           | 按顺序运行 `texsys lock` 与 `texsys sync` 对齐并还原锁定能力包                                       |
| **`S001`** | Tier 1   | JSON 解析错误（多尾逗号、引号不匹配、UTF-8 编码问题或存在非法重复键）                                | 跳转到报错 `line`/`column` 修复 JSON 语法                                                            |
| **`S002`** | Tier 1   | 通过基础 JSON 解析但未满足对应 JSON Schema 约束（缺少必填键、类型错、值非法）                        | 对照编辑区 Schema 提示或 [JSON Schema 契约](/docs/reference/schemas) 修正类型与键名                  |
| **`F000`** | Tier 2   | 因语法先导失败（如 `S001`）导致规范格式校验无法判定（状态为 `indeterminate`）                        | 先修正 Tier 1 语法错误后重试 `texsys lint`                                                           |
| **`F001`** | Tier 2   | 源文件 JSON 缩进或键序未采用官方规范格式（通常随 `texsys lint` 报出）                                | 运行 `texsys format` 一键规范格式化（或在支持 LSP 的编辑器应用一键修复）                             |

## 二、SDL 语义与拓扑连接规则码（`L001` ~ `L015`）

| 规则码     | 触发条件（Exact Kernel Rule）                                                                 | 修复思路                                                                |
| :--------- | :-------------------------------------------------------------------------------------------- | :---------------------------------------------------------------------- |
| **`L001`** | `root` 字段指定的根组件不存在于当前文件 `components` 中                                       | 确保 `root` 值与某个已声明顶层组件名完全一致                            |
| **`L002`** | 某个设备实例的 `"component"` 字段引用了当前或已导入作用域内未定义的组件                       | 检查组件名称拼写或确认已在 `imports` 中正确引入该库模块                 |
| **`L003`** | `connections[*]` 的 `from` 或 `to` 端点引用了不存在的实例名称                                 | 核对连接字符串 `<instance>.<port>` 中的实例 ID 是否存在                 |
| **`L004`** | 实例虽存在，但其组件定义下未声明所引用的端口名（`<port>`）                                    | 对照母版组件 `ports` 声明检查端口拼写（如 `inlet` vs `in`）             |
| **`L005`** | 连接两端端口的介质类别 `kind` 不一致（例如 `water` 错接到 `power`）                           | 核查原理连接关系，切勿将强电、弱电信号或冷水接口混连                    |
| **`L006`** | 端口流向 `direction` 不兼容（例如两个纯 `in` 口硬连，或 `out -> out` 顶流）                   | 检查方向配对（标准要求上游 `out`/`inout` 流向下游 `in`/`inout`）        |
| **`L007`** | 单端口实际接入连接数超过了其 `max_connections` 上限（默认限制为 `1`）                         | 引入分歧三通/分配器组件中转，或在多路端口组件显式放宽 `max_connections` |
| **`L008`** | 同一连接企图把设备实例上的某个端口自连回自己                                                  | 删掉自环连接并核对真实上下游实例端口名称                                |
| **`L009`** | 实例覆盖参数 `"parameters"` 中包含了母版组件 `behavior.parameters` 未声明的键                 | 检查参数键名拼写，或在母版组件 `behavior.parameters` 中先行声明         |
| **`L010`** | 同一组件内声明了重复的 `connections[*].id` 连接标识符                                         | 修改重复的连接 ID 以保证连接标识全局唯一                                |
| **`L011`** | `nets`（具名网络）引用的某个成员在 `connections` 列表里不存在                                 | 补齐对应 `connection.id` 或从网络成员清单移除失效 ID                    |
| **`L012`** | 同一连接成员在单个 Net 中重复出现，或被同时分派给了两个不同的 Net                             | 保持每个连接仅归属于一个清晰的具名网络                                  |
| **`L013`** | 加入某 Net 的连接介质 `kind` 与该 Net 声明的 `kind` 不匹配                                    | 统一网络成员介质属性或将该异类连接分入对应专业网络                      |
| **`L014`** | `imports` 别名指向的库文档不存在、缺少根组件，或者引用了包内私有非导出模块                    | 检查导入相对路径或 `@package/...` 名称，确认包已配置公开导出            |
| **`L015`** | 组件实例组合之间形成递归循环包含（Recursive instance composition，例如 A 包含 B、B 又包含 A） | 打断循环引用链条，检查出错路径中提示的环形链路节点                      |

## 三、LVS、PEX 寄生、仿真与交付构建（Tier 3）

| 规则码                 | 来源引擎              | 判定结果 / 状态           | 含义与针对性修正方式                                                                                                                              |
| :--------------------- | :-------------------- | :------------------------ | :------------------------------------------------------------------------------------------------------------------------------------------------ |
| **`PEX101`**           | `texsys:pex`          | `warning`/`indeterminate` | 原理图中的某个实例尚未在 `*.routing.json` 中完成三维布线，当前仿真仍暂用原理图预算占位                                                            |
| **`PEX102`**           | `texsys:pex`          | `fail`                    | 三维空间路由存在几何断路（未连续衔接至允许容差范围内），需连接相邻航点后重跑 `texsys pex extract`                                                 |
| **`PEX103`**           | `texsys:pex`          | `fail`                    | LVS 孤立路由：空间路由引用的目标实例或端口在原理网表中找不到对应声明，清理废路由或补全原理定义                                                    |
| **`PEX201`**           | `texsys:pex`          | `fail`                    | 三维提取出的真实管长/压降/阻力已**超过原理图预设预算上限**（同时附带关联路由位置，需优化绕柱或调宽选型）                                          |
| **`SIM301`**           | `texsys:sim`          | `fail`                    | 动态/后仿工况中某个监测通道实算极值击穿约束（会联动附带至多 3 条相关 PEX 反注条目帮助定因）                                                       |
| **`B001`**             | `texsys:build`        | `fail`/`error`            | 构建产物生成、依赖 DAG 或交付步骤报错                                                                                                             |
| **`DRC` / 自定义包码** | `texsys:drc` / 规范包 | `fail` / `warning`        | 由几何规则检查（GRC）、专业物理检查（EEO-RC/SRC/FRC/TRC）或国标能力包（例如 GB 50174）报告的广义 DRC 违规与超限实体明细（附带 `standard_clause`） |

## 常用过滤与定位命令示例

```bash
# 按层级单独排查：先确保 Tier 1（P/S/L 规则）全部清零，再处理 Tier 2/3
texsys diagnostics --tier 1 -p .

# 生成完整双锚定 JSON 报告并用 jq 按 rule_id 检索详情
texsys diagnostics --json -o build/diagnostics.json -p .

# 生成可供 GitHub Security / Code Scanning 展示的 SARIF 2.1.0 报告
texsys diagnostics --format sarif -o build/texsys.sarif -p .
```

## 下一步

- 了解 `0/1/2/3` 四态退出码与完整状态词典：[退出码、参数状态与证据速查](/docs/reference/exit-codes)
- 看一个从零到有亲手触发 `L005` 并修好的完整实战：[10 分钟交互式实操教程](/docs/get-started/tutorial)
