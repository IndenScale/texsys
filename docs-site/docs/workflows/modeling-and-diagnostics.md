---
title: 声明式建模与双锚定诊断
description: 使用可读的 SDL JSON 描述系统拓扑与约束，通过规范格式化、三级双锚定诊断与工程语义 Diff 高效管理多人修改。
related:
  - title: PEX 提取、联仿与双循环综合
    desc: 从逻辑模型走向三维空间：提取真实绕柱管长与线缆长度反算系统表现。
    cta: 继续学习 PEX 与综合 →
    href: /docs/workflows/pex-and-simulation
  - title: JSON Schema 数据契约
    desc: 查看 SDL、布局、路由与综合意图文件的完整字段格式定义。
    cta: 查看 Schema 参考 →
    href: /docs/reference/schemas
---

# 声明式建模与双锚定诊断

传统工程改图最耗时的环节，往往是在十几张图纸与表格之间人工核对“接口有没有错接、参数改漏了没有”。TexSys 用结构化的纯文本模型表达系统连接关系，并依靠**三级双锚定诊断**与**工程语义 Diff**，把原本要等到“总图会审”才会暴露的问题提前到你保存文件的那一刻检出。

<DocCallout
  eyebrow="边写边练"
  title="在编辑器里实时体验保存即报错"
  desc="打开快速入门中的最小双泵示例，试着把水泵端口的 kind 改成 power 并保存，即可在本地终端或编辑器问题面板看到精准的双锚定提示。"
  ctaLabel="体验快速入门 →"
  ctaHref="/docs/?tab=cli"
/>

## 前置条件

- 本机已安装 `texsys` CLI（[快速入门](/docs/?tab=cli)），或已在编辑器启用 `texsys-vscode` 扩展（[IDE 集成指南](/docs/setup/ide-integration)）；
- 工作目录为包含 `texsys.toml` 与 `src/` 的标准工程文件夹。

## 认识一份可读的系统模型（SDL）

当前版本通过 `*.sdl.json` 承载系统拓扑、端口契约、设备实例化与行为绑定（完整字段定义见[JSON Schema 数据契约](/docs/reference/schemas)）。下面是一份可直接运行的两泵串联最小模型：

```json
{
  "schema_version": 1,
  "root": "TwoPumpLoop",
  "components": {
    "Pump": {
      "ports": {
        "inlet": { "direction": "in", "kind": "water" },
        "outlet": { "direction": "out", "kind": "water" }
      }
    },
    "TwoPumpLoop": {
      "instances": {
        "pump-01": { "component": "Pump" },
        "pump-02": { "component": "Pump" }
      },
      "connections": [{ "from": "pump-01.outlet", "to": "pump-02.inlet" }]
    }
  }
}
```

拆解这份模型的四个核心积木：

- **端口（`ports`）**：声明端口类别（`kind`，如 `water`、`power`、`signal`）、流向（`direction`：`in` / `out` / `inout`）与介质属性，保证流体、强电与弱电控制信号不会在拓扑上误连。
- **实例（`instances`）**：按名称实例化本地组件或外部能力包模块（支持 `@package/module` 引用），传入覆盖参数并显式标注值状态（`known`、`assumed`、`unknown`、`missing` 等）。
- **连接与具名网络（`connections` / `nets`）**：显式描述实例端口之间的点对点连接或跨设备共享网络。
- **逻辑与几何解耦**：物理/控制行为通过 `behavior` 绑定，而平面坐标与三维空间管路分别交由 `*.placement.json` 与 `*.routing.json` 管理，确保模型既能在只有拓扑时校验接口，又能在空间排布后反算实际阻损。

## 读懂三级双锚定诊断（Tier 1 / 2 / 3）

无论是 Tex Studio 桌面端、VS Code 扩展，还是命令行 `texsys diagnostics`，都消费同一份**双锚定（Dual-Anchored）** 诊断结果。每一条问题同时携带两把坐标尺：

- **文件源码锚点（`span`）**：精确到出错参数或组件所在的 `file`、行列号（`line` / `column`）与 `json_pointer`，点一下直接跳到源文件改参位置；
- **工程实体锚点（`anchor`）**：同时记录关联的逻辑实体（`entity_id` / `object_path`）、三维模型路径、对应规范条款或仿真证据路径（`evidence_ref`）与修复提示（`suggested_fix`）。

例如，当冷站停泵工况仿真发现负载出口温度超过 `12 °C` 限值时，`texsys diagnostics --json` 会给出类似这样的结构化提示：

```json
{
  "rule_id": "SIM301",
  "tier": "tier3",
  "severity": "error",
  "status": "fail",
  "file": "src/system.sdl.json",
  "span": { "line": 322, "column": 9, "json_pointer": "/components/ColdStation/instances/LOAD-01" },
  "anchor": { "entity_id": "ColdStation.LOAD-01", "object_path": "ColdStation.LOAD-01" },
  "evidence_ref": "build/tests/scenarios/pump-trip/openmodelica/results.json",
  "suggested_fix": "检查 PEX 寄生管阻/路径长度或调整设备选型参数后重新运行仿真。"
}
```

按触发时机和检查深度，诊断分为三个层级：

| 诊断层级                     | 触发时机                                   | 典型检查内容                                                                |
| :--------------------------- | :----------------------------------------- | :-------------------------------------------------------------------------- |
| **Tier 1（编辑态）**         | 编辑器输入或实时刷新                       | JSON Schema 格式约束、端口引用合法性、参数状态枚举校验、明显方向或介质冲突  |
| **Tier 2（保存态）**         | 保存文件或运行 `texsys check`              | 递归实例化、依赖锁一致性（`texsys.lock`）、领域静态规则（如暖通规则检查）   |
| **Tier 3（构建与签核产物）** | 运行 `build` / `pex` / `test` / `sysda` 后 | 空间碰撞 DRC、原理与实施对账 LVS、PEX 压降/超距裕量、PDK 越界与仿真断言失效 |

## 日常建模与审阅工作流

把下面四条高频命令串联进日常改图节奏：

1. **规范格式化与风格检查**：在提交前统一排版格式而不改变任何数值与语义，并扫描源文件风格隐患：

   ```bash
   texsys format -p <项目目录>
   texsys lint -p <项目目录>
   ```

2. **按层级收集诊断或导出 SARIF 报告**：

   ```bash
   # 查看文本汇总诊断
   texsys diagnostics -p examples/minimal

   # 只拉取 Tier 1 与 Tier 2 快速诊断并输出 JSON
   texsys diagnostics --tier 1,2 --json -p examples/hvac-dynamic-station

   # 导出标准 SARIF 2.1.0 供 GitHub Code Scanning 或 VS Code SARIF Viewer 阅读
   texsys diagnostics --format sarif -o build/diagnostics.sarif -p examples/hvac-dynamic-station
   ```

3. **用工程语义 Diff 替代“猜着看 `git diff`”**：

   纯文本 `git diff` 擅长显示第几行改了几个数字，但在上百台设备的机房里，评审人更想知道“总 IT 功耗涨了多少 kW、断开了哪根回水连接、谁手工拖动过机器位置”。`texsys diff` 在 Git 历史之上自动汇总工程语义变更：

   ```bash
   # 对比当前工作区与最近一次提交（默认输出 Markdown 报告）
   texsys diff -p shaoguan-407-demo --base HEAD

   # 对比主干分支或另一本地目录，并导出 JSON
   texsys diff --base origin/main --format json -o build/semantic-diff.json
   texsys diff --base-dir ../baseline-project -p .
   ```

   它会自动归类以下四方面变化：
   - **SDL 拓扑变化**：新增、删除或修改的组件、实例参数、端口定义与连接；
   - **IR 机柜与负荷变化**：总 IT 功耗、机柜与冷却单元配置增减；
   - **布局变动与脱离**：`*.placement.json` 中的设备平移/旋转量与新增 `detached_from` 手工脱离标记；
   - **依赖锁与诊断变化**：能力包版本变动及新引入或消除了多少条活动诊断。

## 常见问题排查

- **端口报错 `L005: Port kinds differ`**：检查连接两端的 `kind` 是否完全一致（例如 `water` 不能直接连到 `power`），并核对 `from` / `to` 是否把供水出口误接成了回水出口。
- **执行 `texsys check` 返回退出码 `3`（`indeterminate`）**：说明模型里存在标为 `unknown` / `missing` 的关键参数或查表条件落出已知范围；按诊断提示补齐参数状态为 `known` 或明确在 `assumed` 范围标定后再复查。
- **担心 `texsys format` 会不会悄悄改掉数值精度**：不会。`texsys format` 只整理缩进与键序并严格保持数值等价；如果想先预览而不写入磁盘，传入 `--check --diff` 即可只看不改。

## 下一步

- 把拓扑模型放到三维机房空间里提取真实管阻与线长：[PEX 提取、联仿与双循环综合](/docs/workflows/pex-and-simulation)
- 理解 `pass`、`fail`、`indeterminate` 与人工签核边界：[读懂结果、证据与人工签核](/docs/workflows/evidence-and-signoff)
- 在团队仓库配置每次提交自动跑诊断与语义对比：[无界面 CI/CD 与质量门禁](/docs/workflows/ci-devops)
