---
title: 更新日志与能力边界
description: TexSys v0.1.0 与 v0.1.1 版本演进记录、当前可执行范围矩阵以及独立分发流水线交付状态。
---

# 更新日志与能力边界

本页记录 `texsys` 公开版本的演进脉络、当前可重跑能力范围与分发交付现状。权威实现边界始终以主仓库 `docs/scope.md`、`docs/progress.md` 与 `docs/engineering-poc.md` 为准。

## `v0.1.1`（当前预览基线 · 2026-11-21）

本轮基线核心推进了面向 **System Design Automation（系统设计自动化，SysDA）** 的四大能力层与独立分发体系：

1. **多视图灰盒 PDK 与 FMI 2.0 协同仿真**
   - 新增 `packages/aidc-vendor-pdk/`，基于公开厂商架构与规格书交付覆盖供配电、制冷与算力互连全链路的 12 族多视图标准单元（LEF + Symbol + Liberty `.lib` + Behavior）。
   - 核心新增 `src/texsys/pdk.py` 与 `src/texsys/fmi.py`，支持多维 `.lib` 查表越界返回 `indeterminate`（禁止静默外推）以及原生 C-ABI FMI 2.0 `.fmu` 协同仿真。
2. **闭环 PID 抗振荡与带立柱障碍 P&R 综合**
   - `packages/controls` 新增 `DiscretePidController`、`StagingStateMachine` 与振荡检测；`packages/datacenter/src/texsys_datacenter/pnr.py` 与 `synthesis.py` 支持带结构立柱障碍的正交避障布置与 A* 三维路由。
   - 在 `examples/nvidia-gb300-ai-factory`（192 组候选，签核 `CAND-0143`，PUE 1.1577）与韶关 407 机房算例（648 组候选）完成双项目验证。
3. **跨宿主互操作协议与无界面内核**
   - 确立无界面 `texsys` 内核与各类工作端的严格解耦：内置 `texsys lsp`（LSP 3.17）、`texsys mcp`（stdio MCP Server）、`texsys diagnostics --format sarif`（SARIF 2.1.0）、`texsys test --junit`（JUnit XML）与 `texsys run` 统一任务目录。
   - 交付 `integrations/vscode/build/texsys-vscode-0.1.1.vsix` 与 `integrations/ci/Containerfile`、`texsys ide sync` 零锁定同步工具。
4. **独立可分发打包与跨平台发布体系**
   - 新增独立便携式 Python 3.12 运行时打包流水线：内嵌可重定位 CPython 3.12 与全套工作区运行包，在 macOS 生成可搬移独立安装包 `Tex-Studio-0.1.1-darwin-arm64.dmg`（`378,758,815` 字节）并验证无外部 Python 依赖独立启动。
   - 新增脱离源码树的 CLI 轮子归档 `texsys-cli-0.1.1-wheels.tar.gz` 与跨平台单行安装脚本（`install.sh` / `install.ps1`）。
   - 支持随文档站自动导出 23 个官方能力包的只读静态 TPM Registry（`/registry/`）及多平台自动发布工作流。

## `v0.1.0` 早期参考基线

- 确立 SDL JSON 交换子集 v2、依赖锁定与内容寻址缓存、同源暖通冷站链路（BOM / 系统图 / 原理图 / SciPy 与 OpenModelica 双后端）、以及 40 MW 概念级数据中心跨专业研究切片。

## 当前能力成熟度与适用边界

| 能力域                   | 当前实现状态                                                                                               | 不能据此声称的范围                                                           |
| :----------------------- | :--------------------------------------------------------------------------------------------------------- | :--------------------------------------------------------------------------- |
| **SDL 语言与建模**       | 已实现 JSON 交换子集 v2、形式检查、递归组合与显式网络                                                      | 最终文本语法尚待实现；不能作为无边界任意拓扑的最终规范                       |
| **工程物理求解与 PEX**   | 已实现单相水力、集总热动态、OpenModelica 校验、PEX 长度提取与 FMI 2.0 固定步长联仿                         | 不覆盖两相沸腾、水锤、通用精确 B-rep 内核与完整 CFD 求解                     |
| **AIDC PDK 与综合**      | 已交付 12 族公开参考 PDK（`calibrated-reference`）与正交 P&R 综合                                          | 不可替代中标厂家项目实测与施工图结构/暖通详图核证                            |
| **GB 50174-2017 规则包** | 正文 242 / 242 条文与附录 A 93 / 93 表项具备可执行检查                                                     | 条目覆盖不等于全项目自动审批通过，项目签核仍需实际工程依据                   |
| **桌面端、CLI 与包分发** | 已实现内嵌 Python 3.12 `.dmg` 自打包、CLI 一键安装脚本、VSIX、静态 TPM `/registry/` 与多平台 `release.yml` | Apple Developer 公证与 Open VSX / VS Code 商店上架待对应签名与凭据就绪后启用 |

前往 [下载中心](/download) 立即获取当前可用产物，或阅读 [快速入门](/docs/) 跑通第一个闭环。
