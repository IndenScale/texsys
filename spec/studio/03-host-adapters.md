# Tex Studio 宿主适配

专业工作台通过 v1 的 `WorkbenchProps.api(path, body?, signal?)` 使用项目能力。省略请求体表示读取，提供请求体表示执行操作。渲染器将已登记的路径和动词转换为具名操作，桌面主进程可以据此校验调用来源和工作区归属。专业的清单、编辑、任务与视图契约见[工作台契约 v1](01-workbench.md)及 [ADR-0021](../../docs/adr/0021-tex-studio-plugin-based-disciplinary-workbenches.md)。

## 调用清单

下表中的路径均相对于原 Web 服务的 `/api`。读取列对应 GET，请求体操作列标明 POST 和终端的特殊传输。最后一列给出调用方及桌面实现的执行位置。

| 能力               | 读取                                                                     | 执行或特殊传输                                                                           | 调用方及执行位置                                                                                |
| ------------------ | ------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------- |
| 工作台状态         | `state`（全量、摘要及按专业）                                            |                                                                                          | 宿主轮询与专业工作台。Python 计算工程与任务状态，Node 补充分支及组合摘要修订。                  |
| 项目文件           | `files`、`file`、`file/host`                                             | `POST file`、`POST file/reveal`                                                          | 资源管理器、文件文档、快速打开、智能体上下文。Node 列举、读写和定位。Python 按需补充产物关联。  |
| 搜索               | `search`                                                                 | `POST search/replace`                                                                    | Code Search。Node 处理已保存文本、替换计划、快照与部分执行结果。                                |
| Git                | `scm`、`scm/branches`、`scm/history`、`scm/commit`、`scm/diff`           | `POST scm`、`POST scm/branches`                                                          | 源代码管理、分支选择器、文件时间线。Node 执行 Git，目标工程清单由 Python 校验。                 |
| AI 连接            | `ai/settings`                                                            | `POST ai/settings`、`POST ai/test`、`POST ai/commit-message`                             | 连接设置、源码管理提交草稿。Node 读取本机凭据并核验目的地和暂存快照。                           |
| 交互终端           |                                                                          | `WS terminal/ws`、兼容入口 `POST terminal`                                               | xterm 界面使用双向流及确认机制。Node 持有 PTY，单次命令有独立的工作目录与退出结果。             |
| 智能体             | `agent`、`agent/events`                                                  | `POST agent/{sessions,resume,mode,history/delete,prompt,cancel,permission,config,close}` | 智能体面板。Node 持有 DSH ACP 会话、工作目录、事件游标和历史。                                  |
| 扩展               | `extensions`、`extensions/{recommendations,search,detail,compatibility}` | `POST extensions`、`POST extensions/recommendations`                                     | 扩展活动及 snippets。Node 处理 Open VSX 和启用状态。外部 README 属于有界的网络文档读取。        |
| 设计与部件库       | `design-index`                                                           | `POST library`、`POST design`                                                            | 工程实例树、部件库、对象文档、布局源。Python 负责 index/reference 与 inspect/plan/edit。        |
| 编辑与求解         |                                                                          | `POST edit`、`POST jobs`、`POST jobs/{id}/cancel`                                        | 专业插件与任务面板。Python 负责修订、输入快照、执行和工程判定。                                 |
| 工程预览           | `preview`、`preview/artifact`、`scene`                                   | `POST scene`、`POST scene/properties`                                                    | 构建清单和选定产物的兼容查询，以及文件几何、草稿和构件属性。Python 核验路径、工程修订及适用性。 |
| 任务日志与产物导出 | `artifact`                                                               | 原始字节及 MIME 类型                                                                     | 任务面板读文本，HVAC 导出文件。Node 限定构建目录、文件类型及任务归属。                          |
| HTML 预览          | `html-preview`                                                           | 隔离页面及消息握手                                                                       | 通用文件预览。宿主提供无工程权限的预览页，内容来自当前编辑缓冲区。                              |

## 窗口与文件身份

打开、新建工作区和跨窗移动编辑器通过宿主完成。目标窗口成功接收后，源窗口才可释放移动的草稿。文件列表和摘要的 `poll_revision` 用于重新读取，保存仍使用磁盘内容版本；`AbortSignal` 取消对应的读取，用户发起的工程作业通过独立的作业标识取消。

专业发现使用受信 Studio 环境的 `texsys.studio` 入口。工程检查及求解继续使用工程自己的依赖闭包。工作区关联由宿主提供，各专业共用相同的项目身份、修订和任务记录。

## 实现与迁移对照

| 原位置                                                                                        | 桌面版位置与职责                                                                                                                                                          |
| --------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Python `studio/server.py` 的 HTTP、静态目录、Vite 启动和浏览器入口，Web 目录句柄与查询参数    | 原实现已删除。`desktop/main/index.mjs`、`menus.mjs`、`recents.mjs` 管理窗口与目录。`desktop/build.mjs` 和 `dev.mjs` 构建资源。`protocol.mjs` 提供应用内资源和独立预览页。 |
| `studio/files.py`、`finder.py`                                                                | 已删除。`desktop/main/files.mjs` 处理目录列表、文本、版本检查、原子保存、系统定位及产物字节，`domain.fileMetadata` 提供专业预览关联。                                     |
| `studio/search.py`、`search_worker.py`                                                        | 已删除。`desktop/main/search.mjs`、`search-worker.mjs` 搜索已保存文本，在独立 Worker 限时运行 PCRE2，对替换的目录及字节快照复核。                                         |
| `studio/source_control.py`、`studio/ai.py`                                                    | 已删除。`desktop/main/git.mjs` 调用本地 Git，`ai.mjs` 管理本机连接设置和暂存差异的提交说明。                                                                              |
| `studio/terminal.py`、`terminal_worker.py`                                                    | 已删除。`desktop/main/terminal.mjs` 持有每窗的 node-pty 会话和一次性命令，Preload 转发字节、尺寸、退出与消费确认。                                                        |
| `studio/agent.py`、`dsh_bridge.mjs`                                                           | 已删除。`desktop/main/agent/` 在 Node 中运行 ACP 客户端、权限和历史，直接拉起 DSH。                                                                                       |
| `studio/extensions.py`、`jsonc.py`                                                            | 已删除。`desktop/main/extensions.mjs` 管理 Open VSX、VSIX 声明式 snippets、全局启停和目录覆盖。                                                                           |
| `studio/runtime.py`、`preview.py`、`scene.py`、`design.py`、`library_sources.py`、`worker.py` | 保留 Python 领域实现。`studio/sidecar.py` 将显式工程上下文交给这些服务，`resources.py` 为场景和产物校验范围与版本。                                                       |
| `studio/host.tsx`、专业插件的 `WorkbenchProps.api`                                            | 保留工作台和插件契约。`studio-host.ts`、`studio-routes.ts` 适配现有调用。`desktop/renderer/init.ts` 注入桌面宿主。                                                        |

## 通信与进程生命周期

```mermaid
flowchart LR
    W1["工程 A 的窗口"] --> P["隔离 Preload"]
    W2["工程 B / 空窗口"] --> P
    P -->|"具名 IPC + 窗口绑定"| M["Electron Main"]
    M --> N["文件、搜索、Git、终端、扩展、DSH"]
    M -->|"stdio JSON-RPC"| A["工程 A 的 Python 上下文"]
    M -->|"按需创建"| B["工程 B 的 Python 上下文"]
    A --> C["SDL、检查、求解与专业视图"]
    B --> C
```

1. 顶层页面 `studio://app/` 预加载时取得当前窗口的绑定。Preload 暴露 `window.studioHost` v1 的公开操作和事件订阅。Main 验证发送方、绑定、操作名、负载类型和大小。请求响应为 `{ok:true,value}` 或 `{ok:false,status,error}`。PTY 使用独立的终端 ID 和输出确认。空窗和普通目录均可在没有工程 Sidecar 的情况下使用文件操作。
2. Main 对规范化物理工程路径持有引用。首次领域请求启动 `python -I -u -m texsys.studio.sidecar`，逐行交换 UTF-8 JSON-RPC 2.0。双方通过 `initialize(protocolVersion=1)`、`health`、`workspace.attach(contextId,root,...)` 建立上下文。受信插件的构建时发现使用独立的 `--plugins` 调用。
3. 工作区操作带有 `contextId`。例如 `domain.submitJob` 接收插件、动作、输入修订和选项，返回作业 ID。`domain.cancelJob` 显式取消工程作业。Renderer 的 AbortSignal 撤回等待与尚未发出的调用，已提交作业仍用作业 ID 管理。服务错误带 JSON-RPC 错误码和应用状态。单帧上限为 12 MiB，大型结果由 `rpc.chunk` 按请求 ID 分段，累计上限 256 MiB。
4. 最后一个引用释放后，Main 通过 `workspace.busy` 检查进行中的工程作业，在空闲时发送 `workspace.release` 和 `shutdown`。窗口关闭、目录切换和应用退出分别清理其所有的终端、Agent、待传递草稿及 Sidecar 引用。崩溃后后续调用可重新连接，失败的写入保持显式错误，由调用者复核。

## 五层金字塔与可能性空间只读 ViewBridge（`view.pyramidTrace`）

为响应 [ADR-0038](../../docs/adr/0038-protocol-decoupling-and-headless-interoperability.md) 的协议解耦边界并在 `Tex Studio` 冻结隔离期间预留无状态跨宿主检视能力（对应 `PB-12`），宿主与外部 Web / Omniverse 检视器统一通过只读通道 `view.pyramidTrace` 消费 `*.pyrtrace.json`、`CrossLayerIdentityIndex`、`*.fields.bin` 与 OpenUSD 多候选组合场景，严禁反向写回源模型或修改任何已冻结的 `studio/` 桌面实现。

| 操作名                                     | 方向        | 负载契约                                                              | 只读语义与约束                                                                                                                                           |
| :----------------------------------------- | :---------- | :-------------------------------------------------------------------- | :------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `view.pyramidTrace.selectLayer`            | 宿主 → 视图 | `{ layer: "L1" \| "L2" \| "L3" \| "L4" \| "L5", peelRatio?: number }` | 切换或连续剖切五层表征视口；`L1` 装饰网格必须维持 `engineeringValid = false` 只读隔离。                                                                  |
| `view.pyramidTrace.selectCandidate`        | 宿主 → 视图 | `{ candidateId: string, compareWithCandidateId?: string }`            | 驱动 OpenUSD `VariantSet("designCandidate")` 切换或左右反事实分屏对比；不得复制场景资产。                                                                |
| `view.pyramidTrace.scrubScenarioFrame`     | 宿主 → 视图 | `{ scenarioId: string, timeSec: number }`                             | 同步定位 `scenarios/<scenarioId>.usda` SubLayer 的 `TimeSamples` 与物理场帧缓冲；`indeterminate` 子域强制渲染斜纹灰网。                                  |
| `view.pyramidTrace.revealIdentityInSource` | 视图 → 宿主 | `{ identity: string, diagnosticCode?: string }`                       | 经 `PB-01` 统一身份图谱只读反查 `.sdl` 行列定位、SVG `data-texsys-id`、`IFC4X3` `GlobalId` 与 `.vtu` 区域 ID，仅触发编辑器高亮跳转，不产生任何文件写入。 |
