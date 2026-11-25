---
title: 同源出图与多专业交付构建
description: 使用 texsys build 基于 texsys.toml 目标依赖图从单一源模型确定性编译出设备清册 BOM、原理图、带图签 A3 SVG 图纸、DXF 与 OpenUSD 三维场景。
related:
  - title: 暖通冷站与同源出图实战
    desc: 查看 hvac-dynamic-station 如何一套模型同步产出图纸、清册与动态工况报告。
    cta: 查看冷站出图实战 →
    href: /docs/domains/hvac
  - title: texsys.toml 与工作区配置参考
    desc: 完整查阅 [build] default_targets、目标 scope、dependencies 与 hooks 语法。
    cta: 查阅配置字段字典 →
    href: /docs/reference/manifest
---

# 同源出图与多专业交付构建

工程团队长期承受的一个重复劳动是：**原理图改了冷机型号，还得挨个打开 CAD 总图、设备清册 Excel、设计说明表格和三维汇报模型去手动同步改字**。在 TexSys 里，所有下游交付物均视为 **`texsys build` 的确定性编译产物**——源文件与锁定依赖不变，不管你在哪个时间点、哪台电脑或哪条 CI 流水线重跑，都必然产出字节级或语义级完全可复现的整套交付文件。

<DocCallout
  eyebrow="边写边出图"
  title="配合 --watch 实现改完代码即刷新图纸"
  desc="在分屏工作区或集成终端执行 texsys build --watch，保存 SDL 改动几秒内就会自动重建受影响的原理图与三维白模。"
  ctaLabel="查看实时监听技巧 →"
  ctaHref="/docs/get-started/cli-tips"
/>

## 在 `texsys.toml` 中编排交付目标图

每个项目的构建目标均在根目录 `texsys.toml` 的 `[build]` 与 `[build.targets.<id>]` 下显式声明，不需要记忆晦涩命令参数。以真实冷站示例 `examples/hvac-dynamic-station/texsys.toml` 为例：

```toml
[build]
default_targets = [
  "hvac:equipment-bom",
  "hvac:physical-model",
  "system-schematic",
  "system-topology",
  "hvac:project-layout",
  "drawing-system",
  "drawing-notes",
]

[build.targets.system-schematic]
using = "hvac:system-schematic"
output = "build/drawings/schematics/system.json"

[build.targets.drawing-system]
using = "sheet:compose"
scope = { source = "assets/sheets/system.sheet.json" }
dependencies = ["system-schematic"]
output = "build/drawings/sheets/system.svg"
```

关键声明含义：

- **`default_targets`**：不带 `--target` 运行 `texsys build` 时按拓扑序执行的默认交付集合；
- **`using`**：引用已锁定能力包暴露出的标准生成器能力（例如 `hvac:equipment-bom`、`hvac:system-schematic`、`sheet:compose`）；
- **`dependencies`**：显式声明上游构建产物依赖（例如出整页图 `drawing-system` 前必须先生成 `system-schematic`）；
- **`scope` & `output`**：指定本目标的模板切片范围与精确落盘相对路径；此外还支持在 `[build]` 下挂载构建钩子（`hooks`）。

## 运行 `texsys build` 常用方式

```bash
# 1. 先检查锁定输入，再构建所有默认交付目标
texsys build -p examples/hvac-dynamic-station

# 2. 只选择构建特定目标（--target 可重复传入，自动补跑其前置 dependencies）
texsys build -p . --target drawing-system --target hvac:equipment-bom

# 3. 覆盖目标配置档或临时传递 scope JSON 对象
texsys build --target drawing-system --profile review --scope '{"sheet_size": "A3"}'

# 4. 监听模式：源文件改动静默 1.5 秒防抖后自动重算构建
texsys build --watch --debounce 1.5
```

## 常见的同源产出交付物类型

| 能力包 / 生成器生态  | 典型产出文件                                       | 工程审查与下游用途                                               |
| :------------------- | :------------------------------------------------- | :--------------------------------------------------------------- |
| **设备清册与表计**   | `build/.../*.csv` / `.bom.json`                    | 按当前生效 `known`/`assumed` 统计冷量、功耗、台数与口径明细      |
| **原理图与拓扑网表** | `build/drawings/schematics/*.json`                 | 供工作台 SVG 视图、Draw.io 导出器与 LVS 对账消耗的中间图纸       |
| **标准出图排版**     | `build/drawings/sheets/*.svg` / `.dxf` / `.drawio` | 带标准国标图签边框的 A3 SVG、可二次查看归档的原生 DXF 与 Draw.io |
| **三维协调白模**     | `build/scenes/*.usda`                              | 带 `source_map` 源码反查映射的 OpenUSD 三维机房/设备模型         |

## 锁定输入校验与 `Current` / `Stale` 指纹记录

在开始真正生成任何一张图纸前，`texsys build` 首先强制核对**项目目录完整性、`texsys.lock` 依赖锁定状态与输入合法性**。成功构建后，底层会写出构建清单记录输入指纹——只要你在 `src/` 里改过任何一行参数，或者更新了能力包版本，工作台「运行记录与证据」立即会把旧批次产物标注为 **Stale（已过期）**，直到你重跑 `texsys build` 恢复为 **Current（当前有效）**。

## 常见问题排查

- **修改了 `src/system.sdl.json` 但没改任何构建声明，输出图纸却依然保持旧内容**：排查两件事——首先检查你查看的是不是 `build/` 下正确的 `output` 目标路径；其次检查当次 `texsys build` 是否因前面静态检查失败（退出码 `1`/`2`）而提前中止（构建在校验失败时拒绝吐出伪造的假图纸）。

## 下一步

- 在真实冷站工程走一遍“改设备参数 → 原理图/清册/图签自动齐变”：[暖通冷站与同源出图实战](/docs/domains/hvac)
- 在三维视口里检视 `.svg` 与 `.usda` 构建产物：[三维 OpenUSD 场景与图纸预览](/docs/studio/3d-and-previews)
