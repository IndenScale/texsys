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
