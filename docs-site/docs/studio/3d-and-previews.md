---
title: 三维 OpenUSD 场景与图纸预览
description: 在工作台与 VS Code ViewBridge 中交互查看 .usda 三维白模、剖切测距、叠加压降与热流物理场、并从三维构件一键跳回源码位置。
related:
  - title: 可视化布局与机柜规划
    desc: 了解当确实需要拖动设备位置时如何安全编辑 *.placement.json。
    cta: 进入布局编辑器 →
    href: /docs/studio/layout-and-rack-planner
  - title: LVS 对账与三维 PEX 寄生提取
    desc: 了解驱动三维色标叠加的 PEX 寄生提取与 CAE 反算原理。
    cta: 学习 PEX 提取 →
    href: /docs/workflows/pex-and-simulation
---

# 三维 OpenUSD 场景与图纸预览

在传统工程流程中，三维检查要导进几十 GB 的专业软件，原理图与清册又要切另一套看图工具，看图发现问题却找不到要回原始计算书的哪一行改。**Tex Studio** 与 **VS Code 扩展（ViewBridge）** 把 **`.usda` 三维场景、`.svg` 图纸与 `.drawio` 文件**直接放进同一套编辑器标签页里——看图就能直接指路回源码。

<AnnotatedShot
  src="/showcase/aidc-hall-pdk.webp"
  alt="GB300 AI Factory 3D OpenUSD 白模渲染与避障路由三维视口"
  title="Tex Studio · 三维 OpenUSD 场景检查"
  caption="在工作台三维视口直接核对机柜阵列、顶部正交桥架、建筑结构立柱避让区与末端 CDU 管线。"
  :pins="[
    { num: 1, x: 52, y: 38, title: '顶部母排与桥架路由', desc: '自动正交避障后的三维管排与母线路由，可点选核对关联路由定义。' },
    { num: 2, x: 46, y: 56, title: '结构立柱净空避障', desc: '通过构件筛选与剖切功能检查立柱四周安全净空是否余量充足。' },
    { num: 3, x: 68, y: 76, title: '末端 CDU 与供回总管', desc: '点选设备即可在属性卡查阅出处源码位置与流体预算占用。' }
  ]"
/>

## 三维 OpenUSD（`.usda`）视口交互能力

打开项目 `build/` 下生成或导出的 `.usda` 文件（如 `recommended-layout.usda`、`build/scenes/shaoguan-407-hall.usda`），视口工具栏提供以下核心工程检查能力：

1. **视角操纵与全屏聚焦**：支持标准轨道旋转、平移、滚轮缩放、视角归位以及一键将当前 3D 视口切换至全屏专注模式（聚焦视口 / 场景全屏），专注检查复杂交汇点。
2. **构件与专业集合筛选**：按楼层、专业或对象集合一键显隐机柜、冷机、桥架或结构柱，排除遮挡专注检查管井内部走向。
3. **轴向剖切与两点测距**：沿 X/Y/Z 轴拖动剖切面查看机房内部检修净空与穿管分层标高，并用测量工具现场复核通道宽、管道净距。
4. **点选三维构件反向跳回源码（`source_map`）**：场景文件内部保留从三维网格节点（`prim_path`）回到源文件 `*.sdl.json` / `*.placement.json` / `*.ir.json` 的精确溯源映射；在三维画面里发现一台设备摆歪了或管径太细，点一下即可把编辑器光标带到对应的源文件文本行。
5. **物理场与寄生结果色标叠加（`cae_overlay`）**：在运行过 `texsys pex extract --scene` 与 `pex eval` 后，场景自动附带各管段真实压降、流阻占用率或机柜热流极值图层，用直观颜色标出超预算红区。

## 二维图纸（`.svg` / `.drawio`）与分栏实时对照

- 从 `build/` 目录打开生成的原理图、系统拓扑图或带图签的 A3 `*.svg` / `*.drawio` 工程图纸时，支持平滑缩放平移审图；
- 把左边编辑区留给 `src/system.sdl.json`、右边分栏固定给生成好的 SVG 图纸，并在底部终端打开 **`texsys build --watch`**：每次按 `Cmd + S` 保存源码修改，几秒后右侧图纸预览窗口就会热更新出重新排版后的管线与设备编号。

## 记住一条保护机制：派生预览视图是只读的

> **为什么不能在生成的 SVG 或 3D `.usda` 视口里直接拖线条改连接？**
> 因为 SVG 和 `.usda` 是下游编译输出产物。如果在下游视图允许随意涂改却不回写源拓扑，立刻就会造成“图纸与清册再次分裂”。需要手工调整坐标请前往**可编辑布局源 `*.placement.json`**，需要调整连接请回到 `src/*.sdl.json`。

## 无界面命令行检查同一场景

在远程服务器、终端或 AI 智能体调用环境里，同样可以用统一引擎无界面读取 `.usda` 中的对象清单、`source_map` 溯源映射与 `cae_overlay` 物理场数据：

```bash
texsys scene inspect examples/nvidia-gb300-ai-factory/build/sysda/recommended-layout.usda
```

（在 VS Code 中通过右键 `.usda`/`.svg`/`.drawio` 选择 **Open With → Texsys Engineering Preview** 即可唤醒完全一致的 ViewBridge 视图。）

## 下一步

- 学习什么时候该用可写交互界面微调坐标：[可视化布局与机柜规划](/docs/studio/layout-and-rack-planner)
- 查看 PEX 如何生成三维 CAE 色标图层：[LVS 对账与三维 PEX 寄生提取](/docs/workflows/pex-and-simulation)
