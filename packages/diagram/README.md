# 通用系统图投影与工程图页编译包（`diagram`）

本包按 [ADR-0044](../../docs/adr/0025-package-component-ide-boundaries.md) 统一承载三部分领域中立的二维投影底座能力：

1. **通用系统图投影与完整性校验（`texsys_diagram`）**：提供专业无关的图元端口签名解析（`resolve_symbol`）、人工排版覆盖层合并（`apply_overlay`）、文档完整性检查（`check_document`）及 draw.io XML 导出（`render_drawio`）。
2. **本地锁定 ELK 布局后端校验（`texsys_diagram.elk`）**：仅从锁内源码所在工作区读取 `elkjs`，按 `backend-lock.json` 校验版本与内容摘要。构建时使用已验证的字节，不搜索当前目录、父级依赖或环境变量。
3. **工程图页组件编译（`texsys_diagram.sheet` / 构建目标 `sheet:compose`）**：将已构建视图、图框设计组件和项目文字编译为独立毫米纸面 SVG 图页，适用于原理图、空间示意图和总说明草稿；不证明工程内容满足、施工深度、责任审核或签章效力。

## 图页组件与项目内容分开维护

- 本包 `src/texsys_diagram/assets/` 中的 JSON 是可复用图页设计组件：`frame` 图框、`title-block` 标题栏、`notes` 说明文字、`footer` 页脚文字和 `view` 视图。
- `a3-landscape` 模板将上述组件放到 A3 横向纸面；`a3-notes` 模板用于独立总说明页。模板以 `components[].component` 引用组件，`box` 为纸面毫米坐标 `[x, y, width, height]`。组件与模板可以分别替换为项目 `source/assets` 下的 JSON 文件。
- 项目的 `assets/sheets/` 保存图页装配 JSON、标题栏元数据 JSON 和 UTF-8 纯文本说明。内容与组件几何独立，编译不会回写手写文字。

```toml
[build.targets.drawing-system]
using = "sheet:compose"
dependencies = ["system-schematic"]
scope = { source = "assets/sheets/system.sheet.json" }
output = "build/drawings/sheets/system.svg"

[dependencies]
diagram = { path = "../../packages/diagram", version = "0.2.0" }
```

```json
{
  "schema_version": 1,
  "template": "sheet:a3-landscape",
  "metadata": "assets/sheets/title.json",
  "texts": {
    "notes": "assets/sheets/general-notes.txt",
    "footer": "assets/sheets/footer.txt"
  },
  "views": {
    "main": { "path": "build/drawings/schematics/system.svg", "scale": "fit" }
  }
}
```

元数据是非空文本键值。内置标题栏使用 `project`、`title`、`drawing_number`、`revision`、`date`、`stage`、`scale`、`sheet`、`designed_by`、`checked_by`、`approved_by`。没有责任审核时显式填写“待复核”；这些文本不产生签名。日期与修订由源文件声明，编译不自动生成日期。

文字可用 `{{project}}`、`{{revision}}` 等引用元数据。显式换行和空行保留，长行自动换行；不支持 Markdown 富文本、自动分页或任意表达式求值。组件定义纸面字高和行距，排版超出区域会失败，不截断文字。没有视图的总说明页可用 `sheet:a3-notes`，省略 `views` 和上游依赖。

## 编译与检查

```bash
uv run --locked texsys lock -p examples/hvac-dynamic-station
uv run --locked texsys build -p examples/hvac-dynamic-station --target drawing-system --target drawing-notes
```

输出为自包含 SVG 和同名 `-sheet.json` 来源报告。报告记录图框组件、模板、元数据、文字及上游视图的路径／摘要、纸张尺寸、内容区域与字高。上游视图只从本次构建的依赖快照读取；缺少依赖声明时，即使公开目录已有旧图也会失败。缺少文字、未解析字段、重叠内容区域、越界、文字溢出和无效 SVG 均不能覆盖上次图页。

## 适用边界

纸面为毫米。视图可指定 `fit` 或统一的 `1:N`，在标题栏填相同的工程比例。工程比例要求上游 SVG 明示 `data-coordinate-unit="m"` 和正的 `data-units-per-meter`，用 `viewBox` 计算纸面宽高。排布越界会失败。工程比例按原纸幅 100% 打印。采用 `fit` 的视图在 `metadata.scale` 填 `示意，不按比例` 或 `NTS`，纯文字页还可填 `不适用`。视图字高随视图缩放，独立图页文字保持声明字高。

文字使用固定字符进宽排版并以 SVG `textLength` 约束宽度；字体族为系统中文无衬线回退链，没有嵌入字体。字符外观和打印效果需人工核对，排版结果不证明跨主机字体一致。完整合同见仓库 `spec/build/03-system-schematic.md` 与 `spec/build/06-sheet-composition.md`。
