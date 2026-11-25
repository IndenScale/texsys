---
title: Tex Studio 内置智能体与权限配置
description: 在 Tex Studio 中使用 ACP / DeepSeek Harness（DSH）内置智能体或安全配置 BYOK / BYOA 连接，并掌握沙盒权限预设、配置路径与凭据脱敏机制。
related:
  - title: 计划式安全改图指南
    desc: 配合设计计划预览（plan）与防漂移写入（apply），把智能体操作牢牢锁在安全护栏内。
    cta: 查看安全改图指南 →
    href: /docs/ai-agents/plan-and-apply
  - title: MCP Server 接入与 11 项工具
    desc: 查看智能体与外部 IDE 共用的 11 项确定性检查与读取工具清单。
    cta: 查阅工具参考 →
    href: /docs/ai-agents/mcp
---

# Tex Studio 内置智能体与权限配置

**Tex Studio** 右侧边栏自带原生**智能体面板**（快捷键 `Option + Cmd + B`，Windows/Linux 为 `Ctrl + Alt + B`；按 `Cmd + L` / `Ctrl + L` 立刻新建独立会话），让 AI 在同一个本地项目上下文中直接帮你读报错、算语义差异并生成可控修改。

<DocCallout
  eyebrow="隐私与隔离设计"
  title="本地持久化、HTTPS 传输强校验与日志密钥脱敏"
  desc="Tex Studio 遵循 XDG 目录规范把会话历史、API 密钥和权限策略保存在用户本地目录（不污染项目 Git 仓库），并对密钥文件强制 0600 权限与自动日志脱敏。"
  ctaLabel="了解全部互操作协议 →"
  ctaHref="/docs/ai-agents/protocols"
/>

## 两种运行时接入路线

桌面端智能体后端支持两种互不冲突的本地连接模式，视你的使用需求二选一或搭配配置：

### 方式 A：通过 ACP 接入 DeepSeek Harness（DSH，默认完整智能体运行时）

- **托管运行时与命令发现**：桌面安装包优先使用随应用集成的托管运行时；若本机另有定制版本，可通过 `~/.config/texsys/studio-agents.json` 指定执行入口（默认启动 `dsh --profile acp`，均严格遵循 `XDG_CONFIG_HOME` 环境变量）。
- **模型列表与凭据读取**：自动识别 `DSH_HOME`（未设置时默认为 `~/.dsh`）下的 `settings.yaml`、`profiles/{desktop,acp}/cordis.patch.yml`、`.env` 与 `.credentials.yaml`；智能体会话记录保存在 `~/.local/state/texsys/agent-sessions`。

### 方式 B：轻量直连模型设置（BYOK / BYOA）

如果你只希望在工作台直接连接标准 OpenAI 协议兼容接口（自带密钥 `byok` 或自带 Agent 服务 `byoa`），可在设置里配置基础地址、模型标识与 API 密钥，配置安全保存在 `~/.config/texsys/studio-ai.json`。

安全校验护栏（基于 `desktop/main/ai.mjs` 源码实现）：

- **传输安全红线**：远程 AI 接入点强制要求 `https://`，**仅回环地址**（`127.0.0.1`、`localhost`、`[::1]`）允许使用本地 `http://`，且地址禁止夹带 URL 用户名密码或查询参数片段；
- **文件权限锁死**：保存配置文件时自动设置 Unix `0600` 权限（仅当前文件所有者可读写），读取前校验归属权，拒绝读取权限过宽或非当前用户的凭据文件；
- **直连确认目标与错误脱敏**：仅向用户显式确认的目标端口发起连接（绕开未经确认的全局代理），并在诊断缓冲区中自动将所有包含 `KEY` / `TOKEN` / `PASSWORD` / `SECRET` 的环境变量与密钥字段替换为 `[redacted]`。

## 配置智能体沙盒与审批权限策略

在协作修改重要工程文件前，最稳妥的做法是按任务阶段设置合适的权限预设。Tex Studio 在启动根 Agent 会话时会强制校验并注入当前选定的权限预设，也可在 `~/.config/texsys/config.toml` 定义自定义权限策略：

```toml
# 文件路径：~/.config/texsys/config.toml（或 $XDG_CONFIG_HOME/texsys/config.toml）
[agent.permissions]
sandbox_mode = "workspace-write"   # 可选："read-only" | "workspace-write" | "danger-full-access"
approval_policy = "ask"            # 可选："ask" | "never"
```

推荐不同场景的权限组合：

- **只读摸排报错 / 方案会审（零修改风险）**：将 `sandbox_mode` 设为 `"read-only"`、`approval_policy` 设为 `"ask"`，智能体可以读取源文件、运行诊断、总结差异，但不能改动磁盘文件；
- **日常协同改图（推荐）**：设为 `"workspace-write"` + `"ask"`，写盘严格受限于当前打开的项目边界之内（自动拦截路径逃逸与危险符号链接），每次关键修改前先提示用户确认；
- **高风险限制提示**：`"danger-full-access"` 与 `"never"` 仅应在受控测试或隔离容器环境下慎重启用，且所有变更仍应在提交前于 Git 源代码管理视图逐行检查。

## 安全边界内置护栏

1. **项目路径与符号链接防逃逸**：读写路径校验禁止悬空或跨出项目根边界的符号链接操作，防止间接改到系统或其他仓库的文件。
2. **配置变更并发冲突拦截**：如果在设置界面更新了 AI 目标服务或密钥，正在发起中的并发请求会捕获修订冲突（`HTTP 409 CONFLICT`）并提示重新确认，避免发错接口。
3. **一切修改回落源文件**：无论用哪种智能体模式，所有模型调整结果均写入你的项目 `src/` 文本中，并立刻接受「源代码管理」与「运行与验证」审查。

## 常见问题排查

- **智能体会话刚发起就提示权限初始化失败或未读取到默认模型**：检查 `~/.config/texsys/config.toml`（如有）中的 `[agent.permissions]` 枚举值拼写是否准确（`sandbox_mode` 与 `approval_policy` 仅接受上方列出的合法字符串），以及 `$DSH_HOME/settings.yaml` 格式是否正确。
- **使用远程 HTTP 模型网关被提示拦截**：除本机 `localhost` / `127.0.0.1` / `[::1]` 以外，桌面端出于密钥防明文传输保护拒绝连接非 HTTPS 远程接口，请为网关配置 TLS 证书或通过本地安全隧道转发。

## 下一步

- 掌握“先预览、再落盘”的标准改图护栏：[计划式安全改图指南](/docs/ai-agents/plan-and-apply)
- 查看外部编辑器如何分享同套工程工具：[MCP Server 接入与 11 项工具](/docs/ai-agents/mcp)
- 查看每处修改后的 Git 逐行审批流程：[源代码管理（Git）与语义 Diff](/docs/studio/source-control)
