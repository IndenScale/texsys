---
title: 几何事件与三维碰撞检查
description: 使用 texsys sim 独立运行三维几何安装事件与 AABB 碰撞断言，检查设备外形、结构立柱净空并诚实区分已实现模型与预留字段。
related:
  - title: 三维 OpenUSD 场景与图纸预览
    desc: 在 3D 白模视口中使用轴向剖切面与测距工具复查碰撞节点位置。
    cta: 打开 3D 视口指南 →
    href: /docs/studio/3d-and-previews
  - title: 快/慢双循环工程综合
    desc: 了解自动布局 P&R 如何在搜索阶段内建零碰撞与立柱避让约束。
    cta: 了解双循环避障综合 →
    href: /docs/workflows/dual-loop-synthesis
---

# 几何事件与三维碰撞检查

原理图连对、仿真算对，不代表设备真的塞得进那间地下室或机房里——立柱凸缘、设备外形包络加上厂家要求的抽管/前后门开启净距，常常让两台设备在实际平面里直接“撞车”。`texsys sim` 负责从几何与空间维度单独做一套**不轻信上游假设的独立安装事件与空间碰撞断言**。

<DocCallout
  eyebrow="命令定位声明"
  title="texsys sim 当前专注于独立几何事件（event）碰撞断言"
  desc="CLI 参数 --kind 默认值为 event（几何安装事件碰撞测试）；另一枚参数选项 field 目前为预留接口（未实现），调用时内核会显式声明未实现，绝不返回虚假通过。"
  ctaLabel="查看布局微调工作流 →"
  ctaHref="/docs/studio/layout-and-rack-planner"
/>

## 它检查什么、与 P&R/LVS 有什么不同？

- **LVS（`texsys pex extract`）** 核对的是“连线网络拓扑上有没有少连/错连/断路”；
- **GRC（几何规则检查） / `texsys sim --kind event`** 独立检查的是物理空间关系：
  - 基于设备自身外形包络（如多视图模块声明的 `envelope_m` 与布局文件 `*.placement.json` 坐标朝向），按安装事件步骤依次检查各设施包络盒（AABB）之间、设备与房型边界以及场内矩形结构立柱障碍之间是否存在**空间重叠越界或违反最小净空约束**。

## 运行命令与参数说明

```bash
# 运行指定项目下的几何安装事件碰撞检验
texsys sim -p <项目目录>

# 显式指定模型类型（当前支持 event）
texsys sim -p <项目目录> --kind event
```

执行结果的退出码依然严守四态契约：

- **`0`（Pass）**：所记录全部几何安装事件均无碰撞冲突；
- **`1`（Fail）**：发现至少一处设备间或设备与场地立柱/边界碰撞越界；
- **`2` / `3`（Error / Indeterminate）**：缺少有效外形/坐标输入或调用了尚未实现的模型类型（如未实现的 `--kind field`）。

## 搭配三维白模与布局编辑器修错

当命令行报告几何位置冲突时，推荐的三步修复配合：

1. 在 **Tex Studio** 或 **VS Code** 打开项目的三维 `.usda` 场景，使用**构件筛选**与**轴向剖切面**直观定位发生干涉的设备对或结构柱角落；
2. 切到 `src/*.placement.json` 的**布局编辑器**，拖移冲突设备到合规安全距离以外并保存（自动保存 `detached_from` 避免被覆盖）；
3. 重跑 `texsys sim -p .` 与 `texsys pex extract -p . --scene`，确认碰撞清零且拉长路由后的新压降与铜缆长度依然达标。

## 常见问题排查

- **为什么在 `texsys sysda synthesize` 里号称零碰撞推荐了方案，还要保留单独的 `texsys sim`**：设计综合算法本身是一段寻优代码；在严肃的工程工具链里，**“生成结果的优化器”和“判卷打分的碰撞检查器”必须保持独立**，才能防止优化器写出 bug 时“自己给自己打满分”。

## 下一步

- 看看物理场（温度/压降）是怎样叠到 3D 视口上的：[LVS 对账与三维 PEX 寄生提取](/docs/workflows/pex-and-simulation)
- 在桌面工作台拖动设备解决碰撞：[可视化布局与机柜规划](/docs/studio/layout-and-rack-planner)
