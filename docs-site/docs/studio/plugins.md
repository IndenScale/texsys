---
title: 专业工作台插件（HVAC / 机柜）
description: 了解 Tex Studio 如何通过 texsys.studio 入口发现专业插件、内置暖通（HVAC）与机柜规划工作台的功能范围，以及界面与计算内核的严格隔离设计。
related:
  - title: 可视化布局与机柜规划
    desc: 查看机柜安装规划插件的四视图交互与命令行同源复算操作。
    cta: 体验机柜规划 →
    href: /docs/studio/layout-and-rack-planner
  - title: 能力包、TPM 与多视图 PDK 概览
    desc: 了解真正参与版本锁定与物理校验的 TPM 工程能力包机制。
    cta: 了解工程能力包 →
    href: /docs/packages/overview
---

# 专业工作台插件（HVAC / 机柜）

不同工程行业对可视化交互有着截然不同的专业视角：暖通工程师看的是冷站水力系统图与时变水温曲线，智算机房设计师关心的是 42U 机柜 U 位、0U PDU 分路和冷热通道走线。**Tex Studio** 通过基于 Python 入口点（entry points）的专业插件架构来承载这些行业工作台，同时用硬边界保证界面插件永远不会污染底层工程计算结果。

<DocCallout
  eyebrow="职责隔离原则"
  title="界面插件负责呈现，工程包负责算数"
  desc="texsys.studio 工作台插件严格限定在图形交互、图表渲染与表单草稿层面；所有涉及标准设备数据、物理规则与签核校核的资产必须由 texsys.lock 锁定的 TPM 工程能力包承担。"
  ctaLabel="看清两类包的隔离边界 →"
  ctaHref="/docs/packages/overview"
/>

## 目前内置的两大官方专业插件

### 1. `texsys-studio-hvac`（暖通冷站工作台）

面向冷站、冷冻水/冷却水一次泵二次泵等热流体系统（例如随仓库发布的 `examples/hvac-dynamic-station`），通过 `pyproject.toml` 中的 `texsys.studio` 入口点注册，核心界面包括五大分区：

- **项目概览与设计文档**：梳理冷站基础信息，呈现由同源引擎生成并汇总的系统图与原理图，支持从图面点击任意水泵、冷机或阀门直接联动定位参数；
- **设备与参数覆盖编辑**：选中具体实例可在右侧表单编辑完整参数绑定，点击保存会在源模型写入显式实例覆盖；支持**恢复继承**与**撤销（带源修订一致性检查）**——若外部文本编辑器已改动同一个文件基准，表单会自动保留草稿并弹出冲突提醒而非强行覆盖；
- **器件库只读浏览**：展示工程锁定的模型定义与共享工程图元（调整图元比例预览只改变图纸展示，不会篡改性能曲线或物理设备尺寸）；
- **工况与动态仿真**：支持触发单工况或全工况动态评估（可选内置 **SciPy** 或外部 **OpenModelica** 后端；外部后端缺失时诚实报告失败而不静默降级冒充执行），结果面板支持工况/后端切换、时间游标拖放、300 s 停泵/阶跃等事件跳转，以及曲线与约束违例双向定位；
- **检查、问题与成果集中导出**：汇总检查诊断并导出交付物清单。

### 2. `texsys-studio-rack-planner`（机柜安装规划工作台）

面向 19 英寸服务器机柜列阵与 0U 竖装配电规划（源码位于 `packages/studio-rack-planner`）：

- 提供左侧参数配置栏、四大联动核心视图（二维机柜立面 / 三维冷热通道场景 / 端口接线表检索 / 容量余量校核条）以及右侧逐端口安装明细；
- 规划输入明确保存至工作区根目录 `rack-plan.json` 接受 Git 管理；
- 共享同一套 `assets/planner.ts` 算法供界面、命令行复算（`node packages/studio-rack-planner/check.mjs`）和回归测试共同执行。

## 工作台插件发现与开发约定（面向扩展作者）

Tex Studio 宿主在加载项目时通过标准 Python 元数据入口自动发现可用专业插件，而前端页面与后端进程之间保持解耦：

1. **Entry Point 注册**：在插件包的 `pyproject.toml` 中声明：

   ```toml
   [project.entry-points."texsys.studio"]
   my-domain = "my_studio_plugin:plugin"
   ```

2. **前后端共用声明契约**：前端资产与描述通过 `assets/manifest.json` 注册，并与共享 Studio 宿主 SDK 通信（工作台宿主本身不硬编码导入任何特定领域包逻辑，实现“按项目加载”而非写死菜单）。
3. **无静默注入约束**：即使某个工作台插件在本地环境启用了，在项目未将其核心校验依赖声明进 `texsys.toml` 与 `texsys.lock` 的前提下，插件不能暗中改变 `texsys check` 或 `texsys build` 的无界面执行语义。

## 常见问题排查

- **打开某个文件夹后活动栏没有出现 HVAC 工作台入口**：首先确保根目录 `texsys.toml` 配置合法并已加载对应专业依赖（可在命令行运行 `texsys info -p .` 核实项目上下文）；如果是在源码仓库运行，确认已完成 `uv sync --locked` 让可编辑插件进入环境入口点。

## 下一步

- 详细操作暖通动态冷站全套流程：[暖通冷站与同源出图实战](/docs/domains/hvac)
- 查看机柜规划四视图与命令复算细节：[可视化布局与机柜规划](/docs/studio/layout-and-rack-planner)
- 查看运行中心如何把插件任务串成四层分区：[运行验证与仿真可观测性](/docs/studio/run-and-verify)
