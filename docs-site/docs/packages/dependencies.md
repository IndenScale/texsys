---
title: 依赖管理与版本锁定
description: 全面掌握 texsys add / remove / lock / sync 与 package status / plan / apply，理解 SHA-256 锁定确定性与项目防并发写入机制。
related:
  - title: 搭建本地与静态 TPM 包源
    desc: 为团队和离线机房托管内部 HTTP / 静态目录包源。
    cta: 搭建静态 TPM 包源 →
    href: /docs/packages/registry
  - title: 编写、测试与发布自定义能力包
    desc: 将企业自有设备单元、标准符号与规范校验写成可锁定的能力包。
    cta: 学习能力包开发 →
    href: /docs/packages/authoring
---

# 依赖管理与版本锁定

“在我电脑上跑得好好的，怎么发到你那儿或者传到 CI 就少了一张国标规范表、冷机系数也对不上了？”

工程项目中如果直接靠手动复制文件夹引入设备库和检查脚本，版本漂移几乎无法避免。TexSys 使用声明式清单（`texsys.toml`）+ 精确 SHA-256 密码学锁文件（`texsys.lock`）+ `texsys add / remove / lock / sync` 命令，保证团队里每个人、每台 CI 机器还原出的**一模一样**的能力包版本与字节级校验摘要。

<DocCallout
  eyebrow="分清状态层级"
  title="用 texsys package status 分别看清声明、锁定与同步现状"
  desc="TexSys 故意将「manifest 已声明」、「lock 已锁定」、「本地缓存已同步」和「运行时可用」拆成四组独立状态展示，绝不混为一谈。"
  ctaLabel="浏览官方能力包目录 →"
  ctaHref="/docs/packages/catalog"
/>

## 日常依赖生命周期五条核心命令

### 1. 添加工程能力包依赖：`texsys add`

可以从本地开发目录直接引用正在联调的包，也可以从共享目录或只读静态 HTTP TPM 包源按精确版本号安装（写入时自动执行 `.texsys-write.lock` 并发锁保护并同步刷新锁文件）：

```bash
# 方式 A：添加本地路径上的能力包（常用于同一仓库内示例与包联调）
texsys add ../../packages/aidc-vendor-pdk -p .

# 方式 B：从托管静态/HTTP TPM 包源按精确版本号安装
texsys add aidc-vendor-pdk \
  --version 0.1.0 \
  --registry https://example.invalid/registry \
  -p .
```

### 2. 移除直接依赖：`texsys remove`

当某个子系统不再需要某套规范或设备库时，干净卸除并重新计算依赖图：

```bash
texsys remove aidc-vendor-pdk -p .
```

### 3. 解析与校验锁定图：`texsys lock` & `--check`

- **生成/更新锁定图**：当手工改写了 `texsys.toml` 里的 `[dependencies]` 后，执行 `texsys lock -p .` 解析所有传递依赖并写回精确的 `texsys.lock`。
- **无修改校验（CI 门禁必配）**：在提交审核或自动化流水线中运行：

  ```bash
  texsys lock --check -p .
  ```

  只要 `texsys.toml` 声明与 `texsys.lock` 不一致（未重新 lock），立刻返回失败，确保不允许“改了需求没重新锁包”。

### 4. 按锁文件精确还原环境：`texsys sync`

同事克隆了仓库后，或准备脱离互联网环境构建以前，运行 `texsys sync -p .` 严格按照 `texsys.lock` 中的版本和 SHA-256 摘要把缺失能力包拉取并检验就绪。**`sync` 永远以 `texsys.lock` 为准，不会擅自给你自动“升最新版”。**

### 5. 审慎核查与计划式包变更：`status` / `plan` / `apply`

团队升级关键厂商 PDK 或规范版本（例如国标升版）时，推荐用分步核查替代一键覆盖：

```bash
# 1. 分别查看 声明 / 锁定 / 同步 / 运行时 四组状态
texsys package status -p .

# 2. 基于一份 JSON 依赖变更请求生成预览与计划摘要（不写磁盘）
texsys package plan path/to/dep-change.json -p .

# 3. 确认计划摘要无误且期间项目未漂移时，持 --plan digest 写入
texsys package apply path/to/dep-change.json --plan <digest> -p .
```

## 工程并发安全：`.texsys-write.lock` 机制

所有改写依赖与锁文件的操作（`add` / `remove` / `lock` / `sync` / `package apply`）都会在工程根目录创建原子目录锁 `.texsys-write.lock`，保证即使后台 MCP 智能体与你在终端同时触碰同一工程，也不会损坏 `texsys.toml` 或 `texsys.lock`。操作正常结束即自动释放；若前次进程意外强杀残存该锁，确认无并发写入后删除 `.texsys-write.lock` 目录即可重试。

## 常见问题排查

- **运行 `texsys check` 时报 `P003` 错且提及锁文件缺失或版本不符**：当项目在 `texsys.toml` 中声明了 `[dependencies]` 却从未执行过 `lock`，或拉代码后只改了清单没跑 `texsys sync` 时就会出现该提醒。按 `texsys lock -p . && texsys sync -p .` 顺序执行即可对齐。
- **使用 HTTP 静态包源时提示拉取失败**：确认提供的 `--registry` URL 没有发生 301/302 跨站跳转（出于防意外重定向与校验完整性，TPM 客户端要求直接命中有效静态目录结构 `index.json` 与 `packages/.../artifact.texpkg`）。

## 下一步

- 自己给公司或行业项目编写一套可锁定的多视图包：[编写、测试与发布自定义能力包](/docs/packages/authoring)
- 在公司内网搭起零数据库的包分发服务器：[搭建本地与静态 TPM 包源](/docs/packages/registry)
- 看看大型消费项目是如何零源代码依赖纯靠锁文件复现 108 张图纸的：[AIDC 智算中心实战](/docs/domains/aidc)
