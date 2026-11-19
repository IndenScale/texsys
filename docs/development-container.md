# Tex Studio 桌面开发与 Linux 容器

## 启动与开发

在仓库根目录按 [README](../README.md#打开-tex-studio) 安装 Python、两份锁定的 Node 依赖和本机 Electron。使用 Node 24.9 或更高的 24.x 可同时运行受管 DSH。macOS 和 Linux 的交互终端需要本机 shell，Linux 安装原生模块需要 C/C++ 工具链，启动应用需要图形显示及 Electron 运行库。

| 任务                             | 命令                                                                        |
| -------------------------------- | --------------------------------------------------------------------------- |
| 构建渲染器、Preload 和受信工作台 | `npm --prefix desktop run build`                                            |
| 打开空窗口                       | `uv run --locked texsys studio`                                             |
| 新窗口打开目录                   | `uv run --locked texsys studio -p examples/minimal`                         |
| 开发时自动更新                   | `npm --prefix desktop run dev -- --workspace examples/hvac-dynamic-station` |
| 安装锁定的 DSH 运行时            | `npm --prefix desktop run setup:agent`                                      |
| 运行桌面验收                     | `npm --prefix desktop run test:desktop`                                     |
| 测试宿主与前端                   | `node --test tools/test_*.mjs desktop/test/*.test.mjs`                      |
| 测试 Python 与项目工具链         | `uv run --locked pytest`                                                    |

开发入口监视实际参与构建的渲染器、插件和 Preload 源文件，构建成功后用新资源替换上一版。CSS 原位更新。JavaScript 变更会在窗口允许时重载；未保存的文件、终端和正在编辑或执行的智能体对话会推迟重载。修改 Main 或已加载的 Python 模块后，保存工作并重新启动应用。Linux 无桌面会话的验收命令为 `xvfb-run -a npm --prefix desktop run test:desktop`。

应用将窗口绑定到所选目录。普通文件夹支持文件、搜索、Git 和终端。含有效 `texsys.toml` 的工程还可以使用工作台、运行任务并读取预览。CLI 将自身的 Python 解释器交给桌面主进程。直接使用 Node 入口时，源码开发默认选仓库的 `.venv`，也可以设置绝对路径 `TEXSYS_PYTHON`。同一系统用户的所有启动入口都由一个主进程处理，包括指定其他 Electron 用户数据目录时。后续窗口使用已运行主进程的用户配置和受信解释器。工程求解依赖仍取自各自的锁定闭包。

## 本机应用包

保存工作并退出正在使用的应用后，运行 `npm --prefix desktop run package:app` 生成当前操作系统和架构的应用。需要随包携带独立 Node 与 DSH 时，先运行 `setup:agent`，再运行 `npm --prefix desktop run package:app -- --with-agent`。产物在 `desktop/build/<platform>-<arch>/`。macOS 每次更新该目录下的 `Tex Studio.app`，打包会检查 `desktop/build/` 内其他目录中的同名应用包。版本回退使用 Git 和重新打包。macOS 使用本机 ad-hoc 签名，向其他用户分发时需另行处理发布签名和公证。

将应用移出源码树后，保留已安装 texsys 和所需专业插件的 Python 环境。将 `TEXSYS_STUDIO_DESKTOP` 设为打包后的可执行文件绝对路径，再执行该环境的 `texsys studio -p DIR`。macOS 的可执行文件位于 `Tex Studio.app/Contents/MacOS/Electron`。直接打开应用时可通过 `TEXSYS_PYTHON` 指定解释器，打包版也可从启动环境的 PATH 查找 Python。安装或更新提供前端的受信专业插件后，需在对应 Python 环境中重新构建渲染器和应用包。退出实际应用后可运行 `npm --prefix desktop run test:package`，它会在临时路径中测试当前产物、领域上下文和跨配置的重复启动。

## Agent 与本机数据

Node 主进程为每个窗口运行 DSH ACP 会话。显式配置的 `command` 优先，随后选择已安装的受管 DSH，最后查找 PATH 中的 `dsh`。本机配置位于 `$XDG_CONFIG_HOME/texsys/studio-agents.json`，默认 `~/.config/texsys/studio-agents.json`。DSH 使用自身用户配置。凭据在本机由运行时读取，工作区间的会话和目录授权由 Main 校验。安装受管 DSH 后的桌面验收采用实际 DSH 及隔离的回环测试模型服务。

最近项目保存在 Electron 用户数据目录的 `recent.json`。布局、语言和编辑器偏好保存在应用自己的用户配置。首次切换到桌面后，可从原生目录对话框重新打开本地工程。旧浏览器中的未保存内容须在旧工作区保存。

## CLI 与工程测试容器

需要复现 Linux 工具链时，在已运行的 Podman 环境中执行：

```bash
uv run --locked tools/dev_container.py build
uv run --locked tools/dev_container.py shell
```

容器以当前工作树作为工程输入，用独立的卷保存 Python 环境、Node 工具和容器用户目录。交互 shell 退出后容器结束。工程计算可在容器中运行，桌面工作区继续由本机 Electron 管理。

原有 Podman 开发容器和登录服务的停止由使用者安排。确认相关用户已保存工作后，可用 `launchctl disable "gui/$(id -u)/local.texsys.studio"` 和 `launchctl bootout "gui/$(id -u)/local.texsys.studio"` 退役该用户的旧 Studio 登录项。独立软件包源和其他 Podman 工作负载各自维护。
