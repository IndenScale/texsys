---
title: 编写、测试与发布自定义能力包
description: 学习编写带 [package] 清单的工程能力包与五视图厂商 PDK 模块（LEF、Symbol、Liberty .lib、Behavior、FMU），使用 package test / pack / publish 构建与发布不可变归档。
related:
  - title: 搭建本地与静态 TPM 包源
    desc: 学习如何导出 index.json 并把发布的 .texpkg 托管到内网静态 HTTP 服务。
    cta: 查看包源搭建指南 →
    href: /docs/packages/registry
  - title: 依赖管理与版本锁定
    desc: 了解下游项目如何通过 add / lock / sync 精确消费你的能力包。
    cta: 了解消费侧命令 →
    href: /docs/packages/dependencies
---

# 编写、测试与发布自定义能力包

当你的团队积累了一批企业定型机柜、冷机/水泵厂家性能表、A3 国标出图模板或企业专用核查规则时，把它们封装成可版本号追溯的**工程能力包（TPM Capability / Component Package）**，就能让所有新老项目通过一条 `texsys add` 安全复用，且升级过程完全受 Git 和 SHA-256 哈希保护。

<DocCallout
  eyebrow="先看现成模板"
  title="主仓 packages/ 目录共有多套现成官方包可作范本"
  desc="你可以直接打开 packages/aidc-vendor-pdk 学习多视图设备族写法，或参考 packages/gb50174 与 packages/hvac-linter 的规则检查结构。"
  ctaLabel="查看官方能力包清单 →"
  ctaHref="/docs/packages/catalog"
/>

## 一、能力包根目录 `texsys.toml` 清单契约

在包根目录建立标准工程结构与 `texsys.toml`（以 `packages/aidc-vendor-pdk/texsys.toml` 为真实例子）：

```toml
schema_version = 1

[project]
name = "my-enterprise-pdk"
version = "0.1.0"

[layout]
source = "src"
assets = "assets"
build = "build"

[package]
kind = "component" # 能力扩展/规则校验包填写 "capability"，标准设备库填写 "component"
description = "面向企业内部工程项目的标准设备选型与校验单元库"
capabilities = ["models", "geometry", "liberty"]
scope = "依据厂商公开手册与企业标准构建，明确标注适用边界与曲线出处。"
include = ["README.md"]

[package.runtime]
api_version = 1
modules = ["my_enterprise_pdk"]
requires = ["texsys>=0.1,<0.2"]

[package.exports]
components = ["src/library"]
```

关键字段解析：

- **`kind`**：工程能力包核心值为 `"capability"` 或 `"component"`（`export_static_registry.py` 等分发工具据此处识别可发布工程包）；
- **`scope`**：必须显式写清本包的**适用条件与不承诺范围**（例如仅限某类系统、不替代现实项目商务契约等），下级消费项目运行 `texsys package show` 时可直接看到该声明；
- **`[package.exports] components`**：显式声明对外公开的组件路径，只有公开导出的模块才会出现在外部项目的「母版库（Template Library）」索引树中。

## 二、构建五视图标准设备单元（Multi-View PDK）

一个完整标准设备目录包含唯一标识清单 `module.toml`、接口定义 SDL 及五类资产（参照 `packages/aidc-vendor-pdk/src/library/modules/york-yz-600rt-chiller`）：

```text
my-chiller-module/
├── module.toml                # 绑定模块 ID、五视图相对路径与公开资料出处版本
├── my-chiller-module.sdl.json # 端口 direction/kind 与行为参数默认值/状态
└── assets/
    ├── geometry.usda          # LEF：三维外形边界、运维检修净空、接管法兰位姿
    ├── symbol.svg             # Symbol：矢量原理图符号与 [port_bindings.*] 映射
    ├── specification.json     # 接口口径、设备重量、envelope_m 与运行极限摘要
    ├── liberty.json           # Liberty .lib：多维工况性能表（附 calibrated-reference 与包络上限）
    └── behavior.json          # Behavior：端口热力学与水力稳态/瞬态耦合关系（或附加 .fmu）
```

> **多维性能曲线两条不可碰的红线**：
>
> 1. 所有实测/参考样本曲线必须显式标注状态（如 `calibrated-reference`）与手册出处编号；
> 2. 必须在 `operating_envelope` 字段清楚标出冷量、负荷率或温度允许上下限——查表一旦越界，必须老实返回 `indeterminate`，禁止代码偷偷线性外推！

可用内建检视器检验你的多视图模块是否符合契约：

```bash
texsys sysda pdk-inspect path/to/my-chiller-module --json
```

## 三、自测、打包与发布不可变归档

### 1. 运行包自身内嵌测试：`texsys package test`

当你在一个使用并锁定了该能力包的工程项目里想专门验证能力包自带单元测试是否自洽时（独立于具体项目业务设计）：

```bash
texsys package test my-enterprise-pdk -p path/to/test-project
```

### 2. 打包为自包含 `.texpkg` 便携归档：`texsys package pack`

校验包清单、资产及它自身所声明传递依赖的完整性，生成不可变版本归档包：

```bash
texsys package pack path/to/my-enterprise-pdk -o build/releases
```

### 3. 发布到本地或团队共享仓库目录：`texsys package publish`

可以将源码包目录或前面打包好的 `.texpkg` 归档直接发布进共享包源目录（遵循不可变原则，同版本号不可随意覆盖已发布制品）：

```bash
# 发布源码包目录
texsys package publish path/to/my-enterprise-pdk --registry /path/to/company-registry

# 或直接发布打包好的 .texpkg 文件
texsys package publish build/releases/my-enterprise-pdk-0.1.0.texpkg --registry /path/to/company-registry
```

## 常见问题排查

- **为什么我把组件放进包的 `src/` 里，消费项目却引不到**：检查包的 `texsys.toml` 是否漏了 `[package.exports]` 下的 `components = [...]` 公开声明，未声明导出的路径默认视为内部私有组件。
- **`package publish` 提示版本已存在冲突**：TPM 包源对已发布版本执行不可变保护；修改包代码或数据时必须先递增 `texsys.toml` 中的 `project.version` 再重新 pack/publish。

## 下一步

- 把发布后的包目录进一步做成团队可静态托管的无库服务：[搭建本地与静态 TPM 包源](/docs/packages/registry)
- 学习项目侧怎么锁定和同步你的新包：[依赖管理与版本锁定](/docs/packages/dependencies)
