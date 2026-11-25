---
title: 能力包、TPM 与多视图 PDK
description: 理解工程能力包与界面插件的隔离边界、多视图标准单元（Multi-View PDK）目录契约，以及从静态包源查询、锁定、打包与发布流程。
related:
  - title: 官方能力包与 PDK 目录
    desc: 浏览自动提取的全部官方工程包、工作台插件与 12 族厂商 PDK 详情。
    cta: 浏览官方目录 →
    href: /docs/packages/catalog
  - title: GB 50174-2017 规范规则包
    desc: 看看国家数据中心设计规范如何作为独立可锁定能力包接入项目校验。
    cta: 查看国标规则包 →
    href: /docs/packages/gb50174
---

# 能力包、TPM 与多视图 PDK

在传统设计团队里，厂家样本参数、选型经验表与规范核对脚本往往散落在个人的本地文件夹里，换台电脑就跑不通。TexSys 借鉴半导体行业的 **PDK（Process Design Kit）** 机制，把设备族库、性能曲线、行为灰盒与国标规则统一封装为**带版本与哈希校验的工程能力包（TPM）**。

<CapabilityGrid
  :columns="2"
  :items="[
    {
      tag: '项目消费与锁定',
      title: '依赖管理与版本锁定',
      desc: '掌握 texsys add / remove / lock / sync 与 package status / plan / apply 完整操作。',
      href: '/docs/packages/dependencies'
    },
    {
      tag: '开发与打包',
      title: '编写、测试与发布自定义能力包',
      desc: '封装多视图标准单元（LEF / Symbol / Liberty / Behavior / FMU）并发布 .texpkg。',
      href: '/docs/packages/authoring'
    },
    {
      tag: '团队与离线托管',
      title: '搭建本地与静态 TPM 包源',
      desc: '了解零数据库 index.json 静态包源目录结构与内网离线分发方案。',
      href: '/docs/packages/registry'
    },
    {
      tag: '规范与官方目录',
      title: 'GB 50174-2017 规范规则包 & 目录',
      desc: '查看 23 个官方能力包详情以及国标 242 条正文、93 条附录 A 规则包接法。',
      href: '/docs/packages/catalog'
    }
  ]"
/>

## 两类独立的包边界

为了确保“换个桌面界面插件不会偷偷改变工程计算结果”，TexSys 把扩展包严格划成两类完全独立的体系：

| 维度         | 工程能力包（`texsys.packages`）                                   | IDE 工作台插件（`texsys.studio`）                              |
| :----------- | :---------------------------------------------------------------- | :------------------------------------------------------------- |
| **注册清单** | 包根目录 `texsys.toml`（`kind = "capability"` 或 `"component"`）  | Python `pyproject.toml` 中的 `texsys.studio` entry point       |
| **管理入口** | 项目 `texsys.toml` + `texsys.lock` + `texsys add/lock/sync`       | 桌面安装包或 VS Code 扩展运行环境                              |
| **隔离红线** | 负责设备族、物理求解、规则检查与出图投影，参与项目 SHA-256 锁校验 | 只负责界面交互与图表呈现；界面插件不能隐式注入项目工程计算依赖 |

## 认识多视图标准单元（Multi-View PDK）

一个完整的现代设备标准单元在包内通过 `module.toml` 统一绑定五种工程视角，确保三维布置、二维出图、工况选型与瞬态仿真指向同一个物理对象。以 `packages/aidc-vendor-pdk` 中的一台冷机单元为例，其标准文件组织如下：

```text
york-yz-600rt-chiller/
├── module.toml                      # 模块总清单与五视图路径及出处声明
├── york-yz-600rt-chiller.sdl.json   # 端口语义、流体/电气连接与默认约束
└── assets/
    ├── geometry.usda                # 1. 物理外形、检修净距与法兰接口位姿（LEF）
    ├── symbol.svg                   # 2. 原理图矢量符号与端口锚点（Symbol）
    ├── specification.json           # 接口口径、设备重量与运行包络摘要
    ├── liberty.json                 # 3. 多维稳态工况性能插值表（Liberty .lib）
    └── behavior.json                # 4. 端口耦合与动态行为契约（Behavior）
```

五种视角的核心分工：

1. **物理与接口视图（LEF）**：`geometry.usda` 定义三维外形、抽管检修净空与端口位姿；`specification.json` 记录接口口径与重量限值。
2. **符号视图（Symbol）**：`symbol.svg` 矢量工程符号及与三维模型一一对应的 `[port_bindings.*]` 端口锚点。
3. **多维非线性稳态性能表（Liberty `.lib`）**：`liberty.json` 定义多维工况插值表（例如按 `(负荷率, 湿球温度, 冷水出水温度)` 查算 `COP` 与容量系数）。所有公开手册曲线强制标注 `calibrated-reference` 与数据源版本；**查询工况一旦超出 `operating_envelope` 包络，系统默认返回 `indeterminate`，禁止静默线性外推**。
4. **可运行行为契约（Behavior）**：`behavior.json` 声明稳态或瞬态端口能量/流体耦合关系。
5. **灰盒动态执行体（FMU）**：支持同时挂载标准 **FMI 2.0/3.0 `.fmu`** 二进制归档，无需设备商暴露内部控制源码即可参与系统级联仿。

## 消费者工作流：从静态包源查询、添加与锁定

TPM 包源无需动态数据库后端——只要按静态目录 `packages/<name>/<version>/{package.json, artifact.texpkg}` 与总索引 `index.json` 托管（且禁用 HTTP 重定向），即可被 `texsys` 客户端直接读取。本网站已同步导出 **23 个**官方能力包的只读静态索引（[查看 registry/index.json](/registry/index.json)）。

按以下四步在独立项目中使用静态包源：

1. **先查看包详情与适用边界（不修改当前项目）**：

   ```bash
   texsys package show aidc-vendor-pdk --version 0.1.0 --registry https://<你的文档站域名>/registry
   ```

   也可以用 `texsys package list --registry <包源URL>` 浏览包源里所有可用版本，或运行 `texsys sysda pdk-inspect packages/aidc-vendor-pdk` 检视本地多视图模块。

2. **初始化项目并按精确版本添加依赖**：

   ```bash
   texsys init -p my-aidc-project
   texsys add aidc-vendor-pdk --version 0.1.0 --registry https://<你的文档站域名>/registry -p my-aidc-project
   ```

3. **还原缓存并核对锁定状态**：

   ```bash
   texsys sync -p my-aidc-project
   texsys package status -p my-aidc-project
   ```

4. **预览变更再落盘（团队评审升级包版本时推荐）**：

   ```bash
   texsys package plan dep-change.json -p my-aidc-project
   texsys package apply dep-change.json --plan <plan_digest> -p my-aidc-project
   ```

## 作者工作流：打包、发布与离线静态导出

如果你所在团队需要内部沉淀企业设备族库或校核规则包，按以下步骤打包发布不可变版本：

1. **校验并打包 `.texpkg` 归档**（包含声明依赖）：

   ```bash
   texsys package pack packages/aidc-vendor-pdk -o build/releases
   ```

2. **在已锁定的工程中运行包自身测试**（仅校验包内部契约是否自洽）：

   ```bash
   texsys package test aidc-vendor-pdk -p my-aidc-project
   ```

3. **发布到共享静态包源目录**（不可变约束，禁止用同版本号覆盖已有归档）：

   ```bash
   texsys package publish build/releases/aidc-vendor-pdk-0.1.0.texpkg --registry /path/to/registry
   ```

4. **离线环境一键导出全站兼容静态包源目录**（在源码仓库根目录执行）：

   ```bash
   uv run --locked tools/export_static_registry.py --output build/static-registry
   ```

## 常见问题排查

- **发布包时提示版本已存在被拒绝**：`texsys package publish` 坚持版本不可变原则，避免同版本号暗中替换导致老项目复算失真；修改内容后请先递增 `texsys.toml` 中的 `version` 再打包发布。
- **拉取远程静态包源报重定向或下载失败**：确认托管静态目录的 HTTP 服务没有做 `301/302` 跳转（例如末尾斜杠重定向或认证跳转），`texsys` 会显式拒绝 HTTP 重定向以保证内容摘要可信。
- **内网环境如何修改缓存位置**：能力包默认缓存在 `~/.cache/texsys/packages/`，设置 `TEXSYS_CACHE_DIR` 环境变量即可指向统一挂载目录。

## 下一步

- 浏览所有官方能力包与 12 族厂商 PDK 的自动生成索引：[官方能力包与 PDK 目录](/docs/packages/catalog)
- 深入查看国标规则包的条款覆盖与未决裁决流程：[GB 50174-2017 规范规则包](/docs/packages/gb50174)
- 了解工程目录布局与 `texsys.toml` 清单细节：[项目目录与配置文件](/docs/get-started/project-layout)
