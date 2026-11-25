---
title: 从传统 CAD 与 Excel 迁移
description: 面向习惯 AutoCAD、Revit、Excel 设备清册与手工计算书的团队，提供分阶段渐进迁移到 TexSys 单一事实来源工作流的操作路径。
related:
  - title: 项目目录与配置文件
    desc: 看清 src/、assets/ 与 build/ 在新工程中的职责分离。
    cta: 查阅目录约定 →
    href: /docs/get-started/project-layout
  - title: 暖通冷站与同源出图实战
    desc: 看一份实际冷站工程如何同源生成图纸、清册与动态验证报告。
    cta: 查看冷站实战 →
    href: /docs/domains/hvac
---

# 从传统 CAD 与 Excel 迁移

切换到宣言式工程开发，**不需要**团队在一夜之间停下手里全部 AutoCAD / Revit / Excel 交付项目。最稳妥的实践是把“新工程的核心拓扑与关键校核”先建立在可读的纯文本模型上，再利用 `assets/` 与同源构建把原有资产平滑接入，最后逐步接管自动化出图与审查。

<DocCallout
  eyebrow="渐进落地"
  title="先保留既有参考资料，从单点拓扑校核切入"
  desc="你可以先把既有的 Excel 设备清册和参考图纸放进 assets/ 目录作为外部事实基线，用 1 天时间先跑通原理图接口检查与清册对账。"
  ctaLabel="看清目录分工 →"
  ctaHref="/docs/get-started/project-layout"
/>

## 传统习惯与 TexSys 概念对照表

| 你熟悉的传统工作方式                   | TexSys 对应的载体与动作                                  | 迁移后的直接收益                                                         |
| :------------------------------------- | :------------------------------------------------------- | :----------------------------------------------------------------------- |
| Excel 手工统计设备清册与负荷表         | 由上游 `src/*.sdl.json` 经 `texsys build` 确定性派生 BOM | 改一处设备数量或功率后清单同步重算，不再漏改合计或用错版本               |
| CAD 里用不同图层画冷水管、供电线与控制 | 在 SDL 端口显式声明 `kind`（`water`/`power`/`signal`）   | 保存瞬间抓出跨介质错连（`L005`）和方向反接（`L006`），不必等会审人工翻图 |
| 各专业发来散落的 CAD 总图叠图查碰撞    | `*.placement.json` + `*.routing.json` + `texsys sim`     | 每次调整机柜或冷机位置即可在无界面脚本与 3D 白模里复算碰撞与净空         |
| CAD 画完再回到手算表格估弯头与总阻     | `texsys pex extract` 提取三维真实管长与局部弯头压降反注  | 自动算回实际安装路线造成的阻力/线缆超距，提前击碎“理想图通过”假象        |
| 发微信/邮件传“最终版\_v3\_改.dwg”评审  | Git 分支提交 + `texsys diff --base HEAD` 语义差异报告    | 每次评审精确列出修改设备、新增接口、功耗浮动与违规条数变化               |

## 四阶段平滑迁移路线图

### 阶段 1：留住旧资料，先把核心系统拓扑与参数“写明出处”

1. 运行 `texsys init -p ./my-project` 建立工程骨架；
2. 把现有项目移交过来的原始 Excel 机柜表、设备明细、边界条件说明放进 `assets/`（必要时整理为结构化的固化中间表 `*.ir.json`，例如仓库里的 `shaoguan-407-demo` 即示范了如何将真实 4FZ7 机房 Excel 表固化为可校核 IR）；
3. 用 `*.sdl.json` 描述核心系统设备（冷机、水泵、CDU、UPS、机柜列）及端口连接；暂时尚未拿定厂家规格的字段如实标记为 `"status": "assumed"` 或 `"unknown"`，而不要随手填进一个无标注经验数。
4. 运行 `texsys check` 验证端口流向与类型无误。

### 阶段 2：补齐三维场地约束与 PEX 寄生反算

1. 在 `src/*.placement.json` 中录入真实场地边界、结构立柱障碍（例如 `COL-A1`）及设备二维/三维坐标；可以在 **Tex Studio** 的布局编辑器或 **VS Code Layout Editor** 中直接可视化微调坐标，保存后依然以纯文本存回 `src/`；
2. 声明或生成主干冷管、母排与弱电线缆路由（`*.routing.json`）；
3. 执行 `texsys pex extract` 对账原理图与三维路径是否吻合（LVS 检查），并抽取真实管长、弯头压降或跳线超距（例如 `4.8 m` 高速铜缆红线）。

### 阶段 3：启用同源出图与多专业交付（接管繁琐出图）

当源模型与三维布置已经跑通校验后，就可以用 `texsys.toml` 中的 `[build.targets.<name>]` 让编译器直接吐出交付级图纸和统计文件，替代重复的手工整理：

- A3 规格带图签的 SVG 图纸（`sheet:compose`）；
- 可继续导入第三方工具或归档的 Draw.io 图、原生 DXF 与设备清册 CSV/JSON；
- 带源码映射与热流叠加的协调 OpenUSD（`.usda`）三维白模。

### 阶段 4：将团队标准沉淀为能力包与 CI 质量门禁

1. 把公司常用的设备尺寸、厂家样本性能曲线和地方规范条文，整理进版本化的独立**工程能力包 / PDK**（详见[编写与发布自定义能力包](/docs/packages/authoring)）；
2. 用 `texsys ide sync --github-actions` 启用流水线，每次改图提交自动跑 `texsys lock --check`、`texsys check` 与 `texsys test`，把隐患挡在合并之前。

## 迁移中最常见的三个思维误区

1. **试图在 3D 视图或 SVG 图纸上改数据来“反改源模型”**
   在 TexSys 中，SVG、Draw.io、BOM 清册和 `.usda` 都是**只读派生视图**。改设备口径请回到 `src/*.sdl.json`（或通过可编辑的 `*.placement.json` 与 `plan/apply` 工具改输入），切忌直接手动修改 `build/` 下的输出，否则下次构建即被覆盖。
2. **用“概念默认值”悄悄代替缺测参数只为了先把检查跑绿**
   迁移初期数据不全非常正常。请显式保留 `assumed` / `unknown` 标记并让系统老实输出 `indeterminate`（退出码 `3`），等到招标定型或厂家确认后再更新为 `known`。
3. **一次把全楼宇几十个系统全都硬写成一张巨大 JSON**
   SDL 原生支持通过模块库与 `imports` 分层组合组件。先为一个冷站单元、一间智算机房或一根冷水主环路建独立项目跑通闭环，远比一上来大而全更稳妥。

## 下一步

- 参考完整暖通工程迁移示例：[暖通冷站与同源出图实战](/docs/domains/hvac)
- 参考大型机房表格固化 IR 与综合案例：[AIDC 智算中心实战](/docs/domains/aidc)
- 理解哪些内容能交给插件与 CI：[能力包、TPM 与多视图 PDK 概览](/docs/packages/overview)
