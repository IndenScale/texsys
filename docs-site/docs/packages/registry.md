---
title: 搭建本地与静态 TPM 包源
description: 了解 TPM 包源如何脱离复杂数据库运行，掌握本地目录包源、开发期 HTTP 只读服务与全静态网站包源导出/托管全流程。
related:
  - title: 依赖管理与版本锁定
    desc: 学习消费端项目如何指定 --registry 从你的私有包源拉包与校验锁定。
    cta: 学习 add / sync 用法 →
    href: /docs/packages/dependencies
  - title: AIDC 智算中心实战
    desc: 参考 aidc-reference-design 独立消费项目如何在无主仓源码下凭锁包复现 108 张图纸。
    cta: 查看独立拉包实战 →
    href: /docs/domains/aidc
---

# 搭建本地与静态 TPM 包源

很多工程软件团队最头疼搭建“内部套件服务器”——不仅要部署后端数据库、配置鉴权进程，一旦公司断网或内网隔离就全线瘫痪。

TexSys 的工程能力包源（**TPM Registry**）天然采用**零数据库静态目录约定**：不论是一块共享硬盘路径、一台内网只读 HTTP 文件服务器，还是 Nginx / OSS / GitHub Pages 静态托管站，只要能按规定目录结构放出三个标准静态文件，就能作为企业级官方包源使用。

<DocCallout
  eyebrow="随站内置参考"
  title="本网站已经同步托管了一份完整的静态只读包源"
  desc="你可以直接点击下方链接查看本站在构建阶段自动导出的 registry/index.json，里面完整记录了包名、版本、适用能力与归档 SHA-256 摘要。"
  ctaLabel="查看官方目录介绍 →"
  ctaHref="/docs/packages/catalog"
/>

## TPM 包源目录与静态结构

一个标准的 TPM 包源根目录只需要包含如下纯净文件树：

```text
<registry_root>/
├── index.json                           # 全局包清单与 SHA-256 / 字节大小总表
└── packages/
    └── <package-name>/
        └── <version>/
            ├── package.json             # 精确版本元数据、capabilities 与 scope 摘要
            └── artifact.texpkg          # 不可变工程能力包压缩归档
```

## 三种常见团队包源部署方式对比

| 部署形态               | 适用场景                                    | 典型 `--registry` 写法                             |
| :--------------------- | :------------------------------------------ | :------------------------------------------------- |
| **本地/共享磁盘目录**  | 单人开发包联调、公司共享 NAS 只读盘         | `--registry /path/to/local-registry`               |
| **轻量只读 HTTP 服务** | 同事联调同级消费项目（如 `127.0.0.1:8711`） | `--registry http://127.0.0.1:8711`                 |
| **纯静态站点托管**     | 跨团队发布、全离线压缩包分发或 CI 自动拉取  | `--registry https://docs.example.invalid/registry` |

## 实操一：向团队包源目录发布单个能力包

当你修改完内部规范库或 PDK 包后，在任意可写包源目录运行一次发布即可自动生成对应 `packages/<name>/<version>/`：

```bash
texsys package publish path/to/my-package --registry /path/to/company-registry
```

## 实操二：全量导出独立静态包源（含总索引 `index.json`）

如果需要把工作区中全部 `kind = "capability"` / `"component"` 工程包批量清理重建为一个带全量 `index.json`（含 `schema_version`、`package_count`、`digest`、`archive_digest`）的可部署静态包目录，主仓库已内置工具脚本：

```bash
uv run --locked tools/export_static_registry.py \
  --output build/static-registry \
  --base-url https://docs.example.invalid/registry
```

将导出好的 `build/static-registry/` 完整拷贝至：

- **公司内网 Nginx / Caddy / 对象存储只读桶**，或随团队技术文档站一同发布；
- **纯物理隔离涉密环境**：直接整体拷进内网机房 U 盘挂载点，作为本地只读目录 `--registry /mnt/usb/static-registry` 原样工作！

> **HTTP 托管注意细节**：为了严格防止未授权跨站重定向混淆包来源与 SHA-256 验证，托管 HTTP 包源时应确保 `/registry/packages/...` 路径直出 `200 OK`，避免再套一层 301/302 跳转。

## 实操三：消费侧浏览、验明正文与安装复现

独立业务项目（例如 `aidc-reference-design` 完全独立工程）可以通过以下命令安全浏览与拉包，无需主仓代码存在：

```bash
# 1. 搜索包源中的可用能力包（支持目录包源和按关键字过滤）
texsys package list --registry /path/to/company-registry -q pdk

# 2. 不改动当前项目，直接查验指定包的范围声明与运行时要求（支持 HTTP URL 或本地目录）
texsys package show aidc-vendor-pdk \
  --version 0.1.0 \
  --registry http://127.0.0.1:8711

# 3. 精确锁定安装到你的独立项目
texsys add aidc-vendor-pdk \
  --version 0.1.0 \
  --registry http://127.0.0.1:8711 \
  -p path/to/independent-project
```

如果独立项目仓库里已经签入了别人锁好的 `texsys.toml` 与 `texsys.lock`，新加入项目的同事只需一条命令即可一键对齐全部环境依赖：

```bash
texsys sync -p path/to/independent-project
```

## 常见问题排查

- **`package show` 成功但 `add` 从某个内网代理地址失败**：检查公司网关是否对 `.texpkg` 后缀做 302 鉴权重定向或内容改写；尝试先切换至静态本地镜像盘验证连通性，再配置静态服务器直出二进制文件头。
- **为什么 `package list` 在某个远程 HTTPS 地址上报错**：`texsys package list` 当前主要用于检索共享目录式本地仓库根目录，跨 HTTP 远程检索与元数据查看推荐直接使用 `index.json` 浏览器查看配合精确版本号的 `texsys package show <name> --version <ver> --registry <url>`。

## 下一步

- 学习如何创作属于团队的规范或设备包：[编写、测试与发布自定义能力包](/docs/packages/authoring)
- 查看现成托管全部 23 个能力包的详细摘要：[官方能力包与 PDK 目录](/docs/packages/catalog)
