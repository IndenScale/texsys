# TexSys 独立官网、下载中心与文档站

本目录是 **TexSys**（工具与确定性工程验证层）的独立产品官网、统一下载中心与技术文档站源码，基于 **VitePress** 构建，服务于 **System Design Automation（系统设计自动化，SysDA）** 工具链的对外展示、快速上手与工程参考查阅。

## 与 Movement 网站的分工边界

| 站点                                  | 视觉锚点                         | 职责边界                                                                                     | 目标读者                                   |
| :------------------------------------ | :------------------------------- | :------------------------------------------------------------------------------------------- | :----------------------------------------- |
| **TexSys 文档站（本目录）**           | Proof Teal `#087f72` / `#15796e` | 产品总览、下载安装、Tex Studio / VS Code 扩展 / CLI / MCP 工作流、领域实战与自动派生参考手册 | 一线系统与专业工程师、CI/DevOps、AI 智能体 |
| **Movement. 思想站**（`../website/`） | 工程蓝 `#2457e7`                 | 思想宣言、设计空间与承诺、提取反注、工程证据方法论、Lab 实验回放与术语词典                   | 架构师、总工、方法论研究者与决策者         |

双方通过导航互链，保持品牌视觉、排版克制（全局字重 `<= 500`）与事实证据边界的统一。

## 目录结构

```text
docs-site/
├── .vitepress/
│   ├── config.mts              # 站点导航、VS Code 式侧栏与本地全文搜索配置
│   ├── data/
│   │   └── release-manifest.json # 下载中心与多形态交付元数据（SSOT）
│   └── theme/                  # Proof Teal 主题、tokens.css、自定义布局与产品组件
├── docs/                       # 文档站正文（Markdown）
│   ├── get-started/            # 概览、10 分钟快速开始、核心概念、项目目录
│   ├── setup/                  # 安装与多端集成（CLI / Studio / VSIX / OCI）
│   ├── studio/                 # Tex Studio 工作台与 Run & Verify 指南
│   ├── workflows/              # 建模诊断、PEX/双循环综合、CI/CD、证据与签核
│   ├── ai-agents/              # MCP Server 与跨宿主互操作协议
│   ├── domains/                # AIDC 智算中心与暖通冷站实战
│   ├── packages/               # 能力包、TPM、GB 50174 与自动生成目录
│   └── reference/              # 自动生成的 CLI / Schema 文档与退出码速查
├── products/                   # 桌面端、IDE 扩展与 CLI 独立产品页
├── public/                     # 矢量标识、导出 JSON Schema（构建时生成）
├── scripts/                    # SSOT 参考文档生成、产物同步、Markdown 导出与合规检查
├── download.md                 # 统一下载中心入口
├── index.md                    # 产品首页入口
└── releases.md                 # 版本发布记录与能力边界
```

## 本地构建与预览

在 `docs-site/` 目录或从仓库根目录使用 `--prefix docs-site` 运行：

```bash
# 安装前端依赖
npm --prefix docs-site install

# 自动生成 CLI / Schema / 能力包目录，并执行生产构建 + 产物同步 + .md / llms.txt 导出
npm --prefix docs-site run build

# 启动开发预览（带参考文档热生成）
npm --prefix docs-site run dev

# 预览生产构建产物（http://127.0.0.1:4189）
npm --prefix docs-site run preview
```

## SSOT 自动派生与门禁检查

为避免文档与 `texsys` 内核漂移，三份高频参考手册在每次构建前由脚本从权威源码自动生成，请勿手动改写生成结果：

- `docs/reference/cli.md`：派生自 `src/texsys/cli.py`（Typer 命令树）。
- `docs/reference/schemas.md` 与 `public/schemas/*.schema.json`：派生自 `src/texsys/schemas.py`。
- `docs/packages/catalog.md`：派生自 `packages/*/texsys.toml` 与 `packages/aidc-vendor-pdk/` 清单。

构建完成后，`scripts/sync-release-assets.mjs` 会同步本地构建好的 VSIX 产物与 SHA-256 校验文件到 `dist/downloads/`；`scripts/export-ai-markdown.mjs` 为每个页面生成纯文本 `.md` 镜像与全站 `/llms.txt` 索引。

执行合规与完整性检查：

```bash
npm --prefix docs-site run check
node node_modules/markdownlint-cli2/markdownlint-cli2.mjs "docs-site/**/*.md"
node node_modules/prettier/bin/prettier.cjs --check docs-site
```
