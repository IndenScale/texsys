# SDL 批量编辑契约

语义编辑入口供 Agent、Studio 和本地工具使用。它把操作应用到一个 `.sdl.json` 或 `.placement.json` 候选文件，通过与 `texsys check` 共用的模式和语义校验后才写入。手工逐条编辑是基础能力，生成器写回是在此之上的高级能力，见 [ADR-0036](../../docs/adr/0036-manual-first-design-sources-and-generated-layouts.md)。设计仍保存在项目源文件中，任一编辑器都能修改这些文件。领域检查、出图和工程交付条件由 `texsys check` 和 `texsys build` 按各自契约处理。

## 命令与 API

`texsys design inspect -p <项目>` 返回当前 SDL 文件和项目输入 `revision`。用 `--source` 选择源目录内的其他 `.sdl.json` 或 `.placement.json` 文件。不存在的文件返回 `document: null`，可由 `create-design` 或 `create-layout` 创建。`source` 相对于项目声明的源目录，编辑入口拒绝符号链接和越界路径。

`texsys design plan <请求文件> -p <项目>` 返回统一差异、诊断和 `plan` 摘要。`texsys design apply <请求文件> --plan <摘要> -p <项目>` 重新验证同一请求和输入修订后应用。两个命令均接受 `-` 作为请求文件，从标准输入读取 JSON。状态 `pass`、`fail`、`error` 和 `conflict` 分别对应退出码 `0`、`1`、`2` 和 `3`。

Python 对应入口为 `texsys.api.read_design(path, source)`、`plan_edit(path, request)` 和 `apply_edit(path, request, plan)`。命令与 Python API 共用编辑实现。

## 请求与操作

以下请求在空项目中创建根部件，声明供水和负载部件，建立实例、连接和网络。调用时用 `inspect` 返回的 `revision` 替换示例值。

```json
{
  "version": 1,
  "source": "system.sdl.json",
  "revision": "sha256:替换为当前项目输入修订",
  "operations": [
    { "op": "create-design", "id": "Plant" },
    {
      "op": "declare-component",
      "id": "Pump",
      "definition": { "ports": { "outlet": { "kind": "chilled-water", "direction": "out" } } }
    },
    {
      "op": "declare-component",
      "id": "Load",
      "definition": { "ports": { "inlet": { "kind": "chilled-water", "direction": "in" } } }
    },
    { "op": "add-instance", "id": "pump", "component": "Pump" },
    { "op": "add-instance", "id": "load", "component": "Load" },
    { "op": "add-connection", "id": "feed", "from": "pump.outlet", "to": "load.inlet" },
    { "op": "declare-net", "id": "CHW", "kind": "chilled-water", "connections": ["feed"] }
  ]
}
```

`name-connection` 接受与 `add-connection` 相同的字段，为唯一匹配的未命名连接补上标识。`set-net-members` 以 `id` 和 `connections` 替换已有网络的成员。连接标识或显式网络会使用 SDL 交换格式 v2。操作按数组顺序执行，最终候选文件统一检查引用及归属。新增对象的名称冲突会报告错误。

### 手工组成与拓扑

以下操作使任何组成和连接都能逐条手工修改，不依赖生成代码：

| 操作                | 字段         | 作用                                                                                                                                  |
| ------------------- | ------------ | ------------------------------------------------------------------------------------------------------------------------------------- |
| `import-component`  | `id`、`path` | 以别名 `id` 导入部件库入口，例如 `@architecture/library/modules/door-opening/door-opening.sdl.json`。相同别名和路径重复导入不改变文件 |
| `remove-instance`   | `id`         | 删除根部件的内部实例。仍有连接引用该实例时拒绝，先删除连接                                                                            |
| `remove-connection` | `id`         | 删除具名连接。未命名连接先用 `name-connection` 命名。网络成员仍引用该连接时由校验报告 `L011`                                          |

删除不会级联：连接、网络成员和布局摆放分别由各自的操作删除，差异中只出现请求的改动。SDL 编辑同时校验引用该文件根部件的布局源，被删除实例仍有布局记录时报告 `L017`，先在布局源中执行 `remove-placement`。已脱离记录删除后，生成器下次运行会重新写入；需要长期排除时保留为已脱离的 `unplaced` 记录。

### 布局操作

`source` 为 `.placement.json` 时，请求修改一份 [布局源](05-layout-source.md)：

| 操作               | 字段                 | 作用                                                                  |
| ------------------ | -------------------- | --------------------------------------------------------------------- |
| `create-layout`    | `component`、`frame` | 创建空布局，归属 `component`                                          |
| `place`            | `id`、`placement`    | 新增或替换实例 `id` 的摆放，`placement` 的状态为 `fixed` 或 `partial` |
| `unplace`          | `id`                 | 将实例改为 `unplaced`，保留脱离标记                                   |
| `remove-placement` | `id`                 | 删除实例的整条记录，常用于删除实例之前                                |
| `detach`           | `id`                 | 将生成记录的 `origin` 改为 `detached_from`，此后生成器跳过该记录      |

`placement` 不接受 `origin` 和 `detached_from`。`place`、`unplace` 与 `remove-placement` 拒绝修改带 `origin` 的生成记录，须在同一批次中先执行 `detach`。已脱离记录修改后继续保留 `detached_from`。布局请求按 [静态校验](05-layout-source.md#静态校验) 检查候选文件。

```json
{
  "version": 1,
  "source": "cooling-room.placement.json",
  "revision": "sha256:替换为当前项目输入修订",
  "operations": [
    { "op": "detach", "id": "CDU-B" },
    { "op": "place", "id": "CDU-B", "placement": { "state": "fixed", "position": [1.4, 6, 0] } }
  ]
}
```

### 生成器

专业包可以通过 `TexsysPackage.layout_generators()` 提供布局生成器。生成器声明名称、目标布局源、归属 Component 与根坐标系，运行时返回实例摆放以及实际读取的项目输入文件。

`texsys design generate <包名>:<生成器名> -p <项目>` 运行生成器，返回统一差异、`plan` 摘要和合并报告。加 `--apply <摘要>` 时重新运行生成器，摘要一致才写入。Python 对应入口为 `texsys.api.plan_generation(path, generator)` 和 `apply_generation(path, generator, plan)`。

合并规则：

- 新实例写入生成记录，带 `origin`；
- 同一生成器的已有记录更新为新结果；生成结果中不再出现的同源记录删除；
- 手工记录和已脱离记录保持不变，报告中列出生成结果与它们的差异；
- 记录属于另一个生成器时拒绝合并，报告冲突。

生成写回与普通编辑一样：校验失败或修订过期时不写文件，写入后通过 Git 审查差异。

## 写入与构建

项目输入修订覆盖清单、设计锁、源文件和资产。预览只读。应用串行执行并复核修订与计划摘要，校验失败或修订过期时不发布候选文件。一次应用只原子替换或创建一个文件。人工或外部工具直接编辑时，应避开同一个文件正在应用的时段。应用完成后可直接从源文件构建，也可以继续通过 Git 审查差异。

设计依赖使用 `texsys add`、`remove`、`lock` 和 `sync`，Python 对应入口是 `add_dependency`、`remove_dependency`、`lock_dependencies` 和 `sync_dependencies`。依赖操作和设计应用共用项目写锁，分别执行。`add` 和 `remove` 先解析依赖图，再写清单、锁和同步结果。若同步抛出错误，会恢复本次写入且仍匹配本次内容的清单与锁。异常进程退出后，确认写入进程已经停止，才可以清理项目根目录下遗留的 `.texsys-write.lock` 空目录，并用 `texsys lock --check` 检查依赖状态。
