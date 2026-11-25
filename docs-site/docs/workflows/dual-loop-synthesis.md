---
title: 快/慢双循环工程综合
description: 使用 texsys sysda synthesize 执行带障碍布局布线的快循环帕累托初筛，以及融合 PEX 寄生与瞬态故障穿越的慢循环精密淘汰与签核推荐。
related:
  - title: AIDC 智算中心实战
    desc: 立即在 GB300 NVL72（192 候选）与 48 柜超节点（486 候选）上实跑双循环综合。
    cta: 运行 AIDC 实战 →
    href: /docs/domains/aidc
  - title: 读懂结果、证据与人工签核
    desc: 深入理解为什么综合推荐方案仍需要工程师亲自核对帕累托报告并做最终签核。
    cta: 查看签核清单 →
    href: /docs/workflows/evidence-and-signoff
---

# 快/慢双循环工程综合

做一个大型智算机房或冷站选型时，工程师往往要面对成百上千种组合：冷机配几台、CDU 分布在哪里、高密列阵怎么绕开混凝土立柱、铜缆超了 4.8 米什么时候该换光模块。

靠人手拍两套方案一算，往往只顾上比较“账面初期造价（CAPEX）”和“满载额定 PUE”——最危险的是**恰好选出一个静态账面最便宜、但一到市电闪断 10 秒或一台 CDU 退出就迅速超温振荡的“陷阱方案”**。

<DocCallout
  eyebrow="实战看数字"
  title="真实算例如何当场淘汰 3 组静态帕累托陷阱"
  desc="在 48 柜超节点示例中，快循环初步算出 486 组可行拓扑与路由；紧接着慢循环自动反注真实 PEX 管长并跑过瞬态故障测试，精准淘汰了 3 组看似更省钱但在闪断中超温的脆弱方案。"
  ctaLabel="查看完整 AIDC 实战 →"
  ctaHref="/docs/domains/aidc"
/>

## 为什么必须是“快循环 + 慢循环”两层过滤？

```text
[设计意图 *.intent.json + 多视图 PDK]
         │
         ▼  第一层：快循环（Fast Loop）——毫秒级评估数百组构型
   ├─ 正交切片避障摆位（主动避开矩形结构立柱）+ 0 碰撞校验
   ├─ 避障正交 A* 路由 + 高速铜缆长度核查（超红线自动换光模块）
   ├─ 查表 12 族厂商 PDK 曲线（超出包络标定范围即标 indeterminate）
   └─ 筛选成本与 PUE 最优的 Top-K 帕累托候选方案
         │
         ▼  第二层：慢循环（Slow Loop）——精细物理与时域淘汰陷阱
   ├─ 把三维真实路由长度与管容通过 PEX 自动反注回物理求解模型
   ├─ 并行/可选挂载厂商 CDU .fmu 控制灰盒执行瞬态工况（阶跃 / 闪断 / 机组退出）
   ├─ 捕捉瞬态超温、蓄冷容积不足与群控 PID 震荡反例
   └─ 淘汰脆弱候选项并输出可复核签核推荐方案
```

## 运行 `texsys sysda synthesize` 全参数说明

```bash
# 1. 运行标准快/慢双循环综合（默认促进 Top-8 进入慢循环精细仿真）
texsys sysda synthesize examples/nvidia-gb300-ai-factory/src/aidc.intent.json --top-k 8

# 2. 自定义结果输出目录、指定外部 PDK 根路径，或为 CDU-1 挂载厂商 FMI 2.0 .fmu 灰盒
texsys sysda synthesize examples/nvidia-gb300-ai-factory/src/aidc.intent.json \
  --top-k 8 \
  --output build/sysda-custom \
  --fmu path/to/cdu-controller.fmu \
  --json
```

常用参数含义：

- `{intent_file}`：指向描述机房边界、障碍立柱坐标、负荷约束与待搜寻候选空间的设计意图文件（`*.intent.json`）；
- `--top-k`：快循环帕累托前沿中最多推举多少组候选进入慢循环高保真复核（默认 `8`）；
- `--output` / `-o`：综合结果输出目录（默认写入 `<intent_dir>/../build/sysda`）；
- `--pdk-root`：需要脱离默认仓库结构自定义官方 PDK 搜索根目录时使用；
- `--fmu`：向慢循环中的一号冷分配单元（`CDU-1`）挂载外部标准 FMI 2.0 `.fmu` 控制模型；
- `--json`：同时向标准输出打印结构化 JSON 综合摘要。

## 如何读懂 `build/sysda/` 里的四份核心产物？

1. **`dual-loop-report.md` / `.json`**
   逐行对比所有评估过的候选组：不仅告诉你最终推荐的方案（例如 GB300 案例的 `CAND-0143`、`PUE 1.1577`，48 柜案例的 `CAND-0024`、`CAPEX 4.642 M$ / PUE 1.1970`），更关键的是列出**被慢循环打掉的那几组“高性价比脆弱候选”具体是在哪一秒、哪个监测变量上超限或振荡的**。
2. **`pareto-and-signoff.svg`**
   一张横纵坐标直观展示 CAPEX vs PUE 的散点前沿图：用显著图例标出静态优胜点里哪些在慢循环后变成了不可行叉号，为什么最后推荐的是右移一点但稳健穿越故障的签核方案。
3. **`recommended-layout.usda`**
   可直接拖进 **Tex Studio** 或 **VS Code Preview** 审视的三维机房白模，一目了然确认结构立柱净空、冷水支管标高与机柜通道。
4. **`recommended-routing.json`**
   与推荐方案一一对应的正交三维桥架/管道航点路由源数据，便于后续接手深化修改。

## 常见问题排查

- **为什么某些看似最便宜的配置直接没出现在帕累托图里**：先检查 `dual-loop-report.json` 里的拦截列表——很可能是这些组合超出铜缆直连线长被迫高价换光模块、越过了单台设备厂商曲线包络返回 `indeterminate`，或者绕不过场地内的矩形立柱而触发空间碰撞拦截。
- **可不可以把综合选定下来的方案拿来做人为微调而不受下次生成覆盖**：可以把输出路由/坐标并入工程 `src/*.placement.json` 后在布局编辑器微调保存（带 `detached_from` 保护标记），之后重跑 `texsys pex extract`、`texsys check` 与 `texsys test` 单独复核你的手调修改版。

## 下一步

- 查看两个可立即本地重跑的双循环大型机房算例：[AIDC 智算中心实战](/docs/domains/aidc)
- 搞清为什么双循环签核推荐仍然必须留给工程师做终局把关：[读懂结果、证据与人工签核](/docs/workflows/evidence-and-signoff)
