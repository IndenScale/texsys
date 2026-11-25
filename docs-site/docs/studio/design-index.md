---
title: 母版库与项目设计索引
description: 在 Tex Studio 与 VS Code 中通过 Template Library 与 Project Instances 双视图按楼层、专业与标段浏览标准单元与实例层级。
related:
  - title: 可视化布局与机柜规划
    desc: 从母版库与设计索引将设备直接引用拖入可视化布局编辑器。
    cta: 学习布局编辑 →
    href: /docs/studio/layout-and-rack-planner
  - title: 能力包、TPM 与多视图 PDK 概览
    desc: 了解母版单元里的 LEF 外形、Symbol 符号与 Liberty 曲线如何封装。
    cta: 深入 PDK 机制 →
    href: /docs/packages/overview
---

# 母版库与项目设计索引

面对动辄几百台机柜、几十台水泵冷机的真实工程，只靠展开 `src/` 文件夹树找文件很快会迷失方向。TexSys 自动从本地源模型与已锁定的能力包里提取出一套只读**工程设计索引（Design Index）**，在 **Tex Studio** 和 **VS Code `texsys-vscode` 扩展**中以结构化目录树呈现。

<DocCallout
  eyebrow="跨端同源"
  title="资源管理器与 CLI 共用同一份索引"
  desc="不论在 Tex Studio 左侧栏、VS Code Activity Bar（Template Library / Project Instances），还是在命令行执行 texsys design index，看到的结构与版本号都完全一致。"
  ctaLabel="看清项目目录结构 →"
  ctaHref="/docs/get-started/project-layout"
/>

## 两大只读导航视图

设计索引把工程元素清清楚楚分成“有什么可选设备模板”与“项目里实际放了哪些设备实例”两张视图：

1. **母版库（Template Library）**
   - 收录当前工程本地 `src/` 中声明的可复用组件，以及你在 `texsys.lock` 里显式锁定并导出的能力包模块（例如 `@aidc-vendor-pdk` 下的 12 族厂商标准单元）；
   - 能自动识别能力包内部标记为私有 vs 公开导出的模块，并在母版节点附带 **参考外形包络尺寸**（`envelope_m`）与小型矢量平面/符号预览（来自模块的 `plan`/`symbol` SVG 资产）；
   - 每个外部能力包来源都会附上精确版本号与 SHA-256 摘要，方便核对出自哪一版 PDK。
2. **项目实例（Project Instances）**
   - 从项目根组件（`root`）出发递归展开整棵系统实例化层级树，例如 `hall-a.cdu-01`、`station.chiller-02`；
   - 点击任意实例即可在编辑器里跳到对应的实例化位置或属性配置处，并能看到对应的布局文件位置。

## 用 `[studio.instance_tags]` 按楼层、专业与标段分组

当设备清单上百台时，可以在工程根目录的 `texsys.toml` 中通过 `[studio.library_tags]` 与 `[studio.instance_tags]` 为模板和具体设备实例挂载工程维度标签：

```toml
[studio.instance_tags."TwoPumpLoop.pump-01"]
floor = "B1"
discipline = "hvac"
lot = "Lot-1"
```

重要约束边界：

- **实例（`studio.instance_tags`）**：支持按 `floor`（楼层）、`discipline`（专业）、`lot`（标段）及自定义维度分组定位；
- **母版库（`studio.library_tags`）**：由于标准器件模板本身脱离具体建筑楼层或招标标段而独立存在，因此在 `library_tags` 中声明 `floor` 或 `lot` 会被索引器过滤并记录提示，模板分组建议使用专业、系统分类或厂家维度。

## 与布局编辑、智能体草稿的拖放联动

设计索引不只是“只读目录树”，在图形工作流里它还是快捷资产来源：

- 打开 `*.placement.json` 布局编辑器时，可以直接从模板母版或项目实例索引中选择未摆放设备引用并放置到二维平面图上；
- 在右侧智能体对话面板草拟改图请求时，也可从索引中引用标准的实体路径（如 `TwoPumpLoop.pump-01`），让 AI 精确指向目标实例而不拼错名称。

## 命令行与 MCP 同步检视

想在无界面终端、脚本或外部智能体中获取与图形面板完全一样的索引结构，可以运行：

```bash
texsys design index -p examples/nvidia-gb300-ai-factory --json
```

外部 MCP 客户端也可以直接读取对应 Tools/Resources（`texsys_design_index` 与 `texsys://project/design-index`）获得同样的模板清单与实例递归树。

## 常见问题排查

- **依赖刚更新但母版库里看不到新加的厂商模块**：首先确认已在项目目录执行过 `texsys lock` 与 `texsys sync`，且目标能力包根目录 `texsys.toml` 的 `[package.exports]` 中已公开导出了该组件路径（私有的内部辅助组件不会暴露到外部项目母版库）；随后在 VS Code 命令面板运行 `Texsys: Refresh Template Library & Instances` 刷新树视图。

## 下一步

- 把索引里的设备排到场地坐标系里：[可视化布局与机柜规划](/docs/studio/layout-and-rack-planner)
- 查看 `texsys.toml` 全字段格式说明：[texsys.toml 与工作区配置参考](/docs/reference/manifest)
