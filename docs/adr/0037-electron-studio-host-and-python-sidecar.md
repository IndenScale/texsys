# ADR-0037：Electron 桌面宿主与 Python 工程 Sidecar

- 状态：已接受
- 日期：2026-11-19
- 承接 [ADR-0021](0021-tex-studio-plugin-based-disciplinary-workbenches.md) 的专业工作台契约、[ADR-0025](0025-package-component-ide-boundaries.md) 的工程依赖边界及 [ADR-0035](0035-deepseek-harness-as-agent-kernel.md) 的 Agent 内核选择。

## 背景

单个 Python HTTP 服务器启动时固定工程根目录。打开第二个工程需要另一套服务器状态，浏览器空窗口和目录句柄也拥有不同的文件读写、Git 和终端能力。Agent 还需由 Python 启动 Node 桥再与 DSH 通信。

## 决策

Electron Main 管理用户配置、原生窗口和工作区绑定。空窗口、普通文件夹、工程目录共用渲染器。每次切换目录都会更换绑定身份，取消尚未发出的请求并释放原绑定的资源。macOS 使用同一行容纳系统窗口按钮、导航、工程及当前文档名称、布局和设置。工作台的命令 ID 同时驱动原生菜单与命令中心。

Preload 在隔离上下文中发布版本化的具名方法。Main 根据顶层文档、发件窗口和当前绑定取得授权目录。原生终端、Git、用户设置、文件、搜索、扩展和 DSH 由 Node 管理。HTML 报告在独立沙箱文档中执行。插件继续使用 `WorkbenchProps.api` 的 v1 路径和响应，跨窗传递编辑器须由目标窗口确认。

Main 从受信 Python 环境按物理工程目录获取 Sidecar 引用，通过私有 stdio 协商协议版本并提供工作区上下文。同一工程的多个窗口共享作业、修订和领域缓存。最后一个窗口离开时，已提交的工程作业可以完成并落盘。Sidecar 意外退出时，未完成的调用以错误结束，后续请求重新握手，历史任务记录可恢复。退出应用会收回 Sidecar 和子进程。

## 结果与验证

SDL、布局、规则、求解、快照和专业视图的计算继续使用 Python 实现。可信 Studio 插件的安装环境与工程声明的依赖闭包各自维护。新增专业继续通过 `texsys.studio` 入口提供清单、前端和领域实现。

接口、模块迁移和通信消息见[宿主接口清单](../../spec/studio/03-host-adapters.md)。原生验收覆盖空窗、普通目录、工程切换、跨窗草稿、中文与英文、任务、预览、DSH 及最后引用释放。工程与包平台验收使用同一 Node 和 Sidecar 服务。[工程 POC 台账](../engineering-poc.md)
