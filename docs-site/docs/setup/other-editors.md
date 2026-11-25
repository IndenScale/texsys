---
title: 其他编辑器与 LSP / ACP
description: 在 Neovim、Zed、Helix、JetBrains 等任意编辑器中通过标准 LSP 3.17、JSON Schema 与 CLI 监听模式接入 TexSys 语言与工程能力。
related:
  - title: 跨宿主互操作协议总览
    desc: 从系统层面理解 LSP 3.17、Tasks、SARIF、MCP、ACP 与 ViewBridge 的定位分工。
    cta: 查阅开放协议架构 →
    href: /docs/ai-agents/protocols
  - title: CLI 设置与实用技巧
    desc: 结合 --watch 监听构建、--json 结构化输出与退出码打造顺手的终端工作流。
    cta: 查看 CLI 实用技巧 →
    href: /docs/get-started/cli-tips
---

# 其他编辑器与 LSP / ACP

TexSys 刻意把语言检查、结构校验与任务运行全部留在无界面 CLI 内核里，而不是绑死在某一家专有界面中。如果你长期使用 **Neovim、Helix、Zed、Emacs、JetBrains** 或团队自研编辑器，只需要挂载 **`texsys lsp`（LSP 3.17 over stdio）** 与 **5 份标准 JSON Schema**，就能获得核心建模辅助能力。

<DocCallout
  eyebrow="零锁定协议"
  title="所有语言能力来自标准 stdio 服务"
  desc="只要你的编辑器支持 Language Server Protocol 3.17 和 Draft 2020-12 JSON Schema，5 分钟即可配通实时诊断、悬停提示与一键格式化。"
  ctaLabel="查看互操作协议全景 →"
  ctaHref="/docs/ai-agents/protocols"
/>

## 接入方式 1：挂载 `texsys lsp`（LSP 3.17）

底层命令通过标准输入/输出（`stdio`）运行语言服务，支持省略 `rootUri` 时的 `--path/-p` 默认根路径回退：

```bash
texsys lsp
# 或在尚未触发 workspace root 的轻客户端中显式指定工作区：
texsys lsp -p /path/to/your-project
```

语言服务端（`src/texsys/lsp/server.py`）当前实测支持的 10 项标准 LSP 方法：

| LSP 方法                          | 为编辑器提供的能力                                                 |
| :-------------------------------- | :----------------------------------------------------------------- |
| `textDocument/publishDiagnostics` | 保存与打开时推送 Tier 1 / 2 / 3 统一诊断（含行列与 `code` 规则码） |
| `textDocument/hover`              | 悬停查看组件定义、端口性质与参数状态出处                           |
| `textDocument/definition`         | 从连接端点或实例化引用跳转到组件定义行                             |
| `textDocument/completion`         | SDL 与布局字段上下文补全                                           |
| `textDocument/documentSymbol`     | 为大纲视图提供组件、端口与实例层级结构                             |
| `textDocument/codeAction`         | 针对可自动修复问题（如 `F001` 格式不规范）提供一键修复动作         |
| `textDocument/codeLens`           | 在模型关键区块上方提供可点击的验证或摘要辅助标签                   |
| `textDocument/inlayHint`          | 在布局/路由文件旁内联展示 PEX 提取出的真实压降、线长与预算余量     |
| `textDocument/formatting`         | 调用统一规范格式器整理 JSON 键序与缩进                             |
| `workspace/executeCommand`        | 响应触发刷新与格式化命令                                           |

推荐为语言服务器绑定的文件匹配模式与 `texsys-vscode` 完全一致：`texsys.toml`、`texsys.lock`、`*.sdl.json`、`*.ir.json`、`*.placement.json`、`*.routing.json`、`*.intent.json`。

### Neovim（`nvim-lspconfig` 示例思路）

在你的 Lua 配置中为 `json` 文件类型补充注册一个自定义 `texsys` LSP 客户端，只要向上查找到 `texsys.toml` 即启动 `texsys lsp`：

```lua
vim.api.nvim_create_autocmd("FileType", {
  pattern = { "json", "toml" },
  callback = function(args)
    local root = vim.fs.root(args.buf, { "texsys.toml" })
    if not root then return end
    vim.lsp.start({
      name = "texsys",
      cmd = { "texsys", "lsp", "-p", root },
      root_dir = root,
    })
  end,
})
```

## 接入方式 2：导出标准 JSON Schema 启用静态校验

即使你的轻量编辑器只配了通用的 `yaml/json-language-server`，也可以直接导出 5 份 Draft 2020-12 标准 JSON Schema 挂载到本地编辑设置中：

```bash
texsys schema export -o .vscode/schemas
```

导出的 5 份契约及推荐绑定的文件通配符：

| Schema 文件             | 对应工程文件       | 作用                                    |
| :---------------------- | :----------------- | :-------------------------------------- |
| `sdl.schema.json`       | `*.sdl.json`       | 校验组件、端口方向/介质、实例与网络拓扑 |
| `placement.schema.json` | `*.placement.json` | 校验二维/三维设备摆放坐标与旋转朝向     |
| `routing.schema.json`   | `*.routing.json`   | 校验三维正交桥架、冷水主管与航点路由    |
| `intent.schema.json`    | `*.intent.json`    | 校验 AIDC 综合目标、约束门限与搜索范围  |
| `ir.schema.json`        | `*.ir.json`        | 校验固化中间表示（IR）与跨专业导出结构  |

## 接入方式 3：搭配监听模式与通用 AI 协议

- **无界面实时出图**：在分屏终端开启 `texsys build --watch --debounce 1.5`，保存源文件后会自动增量重建选定目标；生成的 `.svg` 图纸可用浏览器或支持实时刷新的预览插件随时对照。
- **任意支持 MCP / ACP 的终端智能体**：通过标准 `stdio` 注册 `texsys mcp -p <项目目录>`，任何支持 MCP Tool 调用的命令行智能体或编辑器（如 Zed、Claude Code、Codex 等）都能以同样严格的边界协助读错和改图。

## 常见问题排查

- **通用 JSON 语言服务器与 `texsys lsp` 同时提示重复诊断**：如果编辑器自带的 JSON 插件已挂载上述 `.schema.json`，出现重复语法告警时保留 Schema 用于补全、或在特定设置中过滤来自通用 JSON 解析器的重复风格警告即可；语义连接校验（`L001~L015`）与 PEX 提示仅由 `texsys lsp` 提供。

## 下一步

- 看看官方 `texsys.lsp`、`MCP` 与 `ViewBridge` 如何分工：[跨宿主互操作协议总览](/docs/ai-agents/protocols)
- 在终端里更高效地调度构建与任务：[CLI 设置与实用技巧](/docs/get-started/cli-tips)
