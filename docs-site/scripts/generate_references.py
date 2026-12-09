"""Generate SSOT reference Markdown and JSON Schema files for docs-site."""

from __future__ import annotations

from importlib.metadata import version as package_version
import json
from pathlib import Path
import shutil
import subprocess
import tomllib
from typing import Any

import typer

import texsys.cli
from texsys.schemas import all_schemas, export_schemas

DOCS_SITE = Path(__file__).resolve().parents[1]
REPO_ROOT = DOCS_SITE.parent

COMMAND_ZH: dict[str, str] = {
  "init": "初始化最小 `texsys` 工程目录结构（`texsys.toml`、`src/`、`assets/`、`build/`、`.gitignore`），不覆盖已有文件。",
  "info": "扫描并报告项目元数据、布局目录、依赖声明与 `texsys.lock` 锁定状态。",
  "add": "向项目添加本地开发路径包或只读包源（Registry）版本包，重新解析依赖图、写入锁文件并同步。",
  "remove": "移除指定的直接依赖项，重新锁定并同步依赖目录。",
  "lock": "解析声明的设计依赖并写入或核验 `texsys.lock`（加 `--check` 时只检不写）。",
  "sync": "严格按照 `texsys.lock` 将工程能力包内容还原至构建依赖目录，不修改锁文件。",
  "check": "校验项目布局、解析并执行 SDL 形式检查及所声明的领域静态规则，返回规范四态退出码。",
  "lint": "报告 SDL 源文件的风格与静态规则问题，不修改源文件内容。",
  "format": "规范化格式化 SDL JSON 交换文件，不改变语义取值（别名 `texsys fmt`）。",
  "build": "校验锁定输入与依赖，按拓扑顺序确定性构建选定的工程目标与交付物，支持监听模式。",
  "test": "执行声明的行为与容量测试工况（激励、求解与断言），可选输出 JUnit XML 报告。",
  "sim": "执行几何安装事件与独立碰撞断言验证。",
  "studio": "启动本地 Electron 桌面工作台 Tex Studio，可选直接绑定指定项目目录。",
  "diagnostics": "汇总 Tier 1（形式检查）、Tier 2（领域规则）与 Tier 3（构建/PV：DRC/LVS/PEX）双锚定诊断，支持导出 SARIF 2.1.0。",
  "diff": "计算工程语义差异（SDL、IR、布局移动/脱离、依赖与活动诊断对比），支持 Markdown 与 JSON。",
  "run": "发现并无界面执行项目验证、构建、PEX、SysDA 与工作区 `.vscode/tasks.json` 任务。",
  "mcp": "通过标准 stdio 启动 Model Context Protocol（MCP）服务端，为外部智能体提供确定性工程工具与只读资源。",
  "lsp": "通过标准 stdio 启动 Texsys Language Server（LSP 3.17），提供三级双锚定诊断、Hover、补全与 InlayHint。",
  "design": "检查、预览并应用经过版本校验的 SDL 设计编辑或布局生成结果。",
  "design inspect": "返回当前 SDL 或布局源文件及其输入修订摘要 JSON。",
  "design index": "索引项目部件库定义、模块清单（`module.toml`）及实例组合层级。",
  "design plan": "从文件或标准输入读取编辑请求并生成带内容摘要的变更预览。",
  "design apply": "在输入修订未漂移的前提下应用已预览的设计变更请求。",
  "design generate": "将布局生成器的输出以显式归属记录写入 `.placement.json` 布局源文件。",
  "engineering": "检查工程适配器输入并在独立工作进程中执行可复现的工程判据评价。",
  "engineering inspect": "以 JSON 返回工程适配器输入、运行历史、当前适用性与诊断。",
  "engineering run": "针对固定设计基线执行工程检查并保留可追溯证据；工程不满足时返回退出码 `1`。",
  "package": "打包、发布、浏览并管理带版本与适用范围声明的工程能力包。",
  "package pack": "将能力包源码、资产及声明依赖打包为可移植 `.texpkg` 不可变归档。",
  "package publish": "将不可变精确版本的能力包发布到本地或共享仓库（Registry），禁止覆盖同版本。",
  "package list": "浏览指定包源中的可用能力包与版本，不修改当前项目。",
  "package show": "查看已发布能力包的内容清单、声明能力、适用范围与运行时要求。",
  "package status": "分别报告项目声明、锁定、同步与运行时依赖的真实状态。",
  "package plan": "在应用前预览能力包版本与内容变更影响。",
  "package test": "运行能力包自带单元测试（包测试通过不代表消费项目设计签核通过）。",
  "package apply": "仅在输入未漂移时应用已明确预览的依赖变更请求。",
  "pex": "执行空间路由寄生参数提取（PEX）、LVS 对账、Layout 后仿真与 3D CAE 场叠加刷新。",
  "pex extract": "从三维路由几何提取物理寄生参数，执行 LVS 与预算校核，并刷新诊断与叠加层。",
  "pex eval": "按 Pre-Layout 或 Post-Layout（PEX 反注）模式运行动态工况评估并刷新 Tier 3 诊断。",
  "pex status": "展示当前项目的 PEX 提取产物、LVS 一致性状态与性能预算余量摘要。",
  "sysda": "检视多视图灰盒 PDK、解析 FMI/FMU 灰盒包，并运行快/慢双循环 AIDC 综合与签核。",
  "sysda pdk-inspect": "检视包含 `module.toml` 的多视图 PDK 标准单元（LEF、Symbol、Liberty `.lib`、Behavior 与 FMU）。",
  "sysda fmu-inspect": "在不执行原生二进制代码的前提下静态解析标准 FMI 2.0/3.0 `.fmu` 归档清单与端口。",
  "sysda synthesize": "从 `aidc.intent.json` 出发运行快循环帕累托综合，并将 Top-K 方案送入慢循环多灰盒动态签核。",
  "ide": "同步生成无工具锁定的跨 IDE（VS Code / Antigravity）与 CI 配置文件。",
  "ide sync": "生成纯标准 `.vscode/tasks.json`、`.vscode/launch.json`，可选同步 `.vscode/mcp.json` 与 GitHub Actions 工作流。",
  "schema": "导出用于跨 IDE 校验与自动补全的标准 JSON Schema（Draft 2020-12）。",
  "schema export": "导出 5 份标准 JSON Schema 文件至目标目录，支持零扩展编辑校验。",
  "scene": "无界面读取并检查 OpenUSD（`.usda` / `.usd`）工程三维场景。",
  "scene inspect": "将 OpenUSD 场景无界面解析为 ViewBridge 兼容的 SceneRenderer JSON（含对象、源映射与 CAE 色标）。",
  "judge": "执行约束落地验证、防自报审计与五维工程估值（默认 `strict-derived` 模式）。",
  "sysda fsm-check": "校验声明式有限状态机契约（`FSM001`–`FSM007`），可选导出 `stateDiagram-v2` Mermaid 状态图。",
  "sysda mpc-check": "校验声明式模型预测控制契约（`MPC001`–`MPC006`）并执行名义可行性核验。",
  "sysda hybrid-sim": "编译 SDL 与 PDK 混合控制图并运行多采样率闭环协同仿真。",
  "requirements": "追踪并验证项目声明的工程需求、指标预算与分层验收门禁。",
  "requirements trace": "基于既有构建与仿真证据追踪需求满足情况与预算余量。",
  "requirements verify": "按指定档位自动执行缺失或过期的检查、构建与工况，再汇总需求满足结论。",
  "signoff": "管理声明式里程碑签核卷宗（`.deck.json`），执行门禁封存、密码学见证与离线核验。",
  "signoff init": "在工程 `src/` 目录下初始化声明式签核卷宗规范模板。",
  "signoff list": "列出并校验工程 `src/` 目录下的所有签核卷宗规范文件。",
  "signoff pack": "执行或复核签核验证计划并将交付物与证据封存为不可变 `.txdeck` 卷宗。",
  "signoff keygen": "生成 Ed25519 PEM 签名密钥对与 SPKI SHA-256 公钥指纹。",
  "signoff attest": "向已封存的签核卷宗附加分离式角色见证记录或密码学签名。",
  "signoff verify": "离线核验签核卷宗的哈希摘要、打包文件完整性、角色签名与交付物溯源。",
  "signoff diff": "对比两份已封存签核卷宗并输出结构化基线变更（ECN）差异报告。",
}

GROUP_TITLES: dict[str, str] = {
  "design": "设计编辑与索引（`texsys design`）",
  "engineering": "工程适配与评价（`texsys engineering`）",
  "package": "工程能力包管理（`texsys package`）",
  "pex": "寄生参数提取与后仿（`texsys pex`）",
  "sysda": "SysDA 多视图 PDK 与综合（`texsys sysda`）",
  "ide": "跨 IDE 与 CI 配置同步（`texsys ide`）",
  "schema": "JSON Schema 导出（`texsys schema`）",
  "scene": "OpenUSD 场景无界面检视（`texsys scene`）",
  "requirements": "需求与预算追踪验证（`texsys requirements`）",
  "signoff": "里程碑签核卷宗与密码学见证（`texsys signoff`）",
}

PARAM_ZH: dict[str, str] = {
  "path": "目标工程根目录路径，默认为当前工作目录。",
  "check": "仅执行检查，不写入或修改任何文件。",
  "diff": "输出统一文本差异而不修改文件。",
  "json_output": "以机器可读的结构化 JSON 格式输出。",
  "source": "本地路径、源文件名或能力包目录路径。",
  "name": "直接依赖或目标能力包的名称。",
  "version": "要求精确匹配的能力包版本号。",
  "registry": "共享包目录路径或只读 HTTP 包源地址。",
  "target": "指定构建目标及其上游依赖，可重复传入。",
  "profile": "覆盖目标默认使用的构建配置档案（profile）。",
  "scope": "以 JSON 对象字符串覆盖目标构建范围（scope）。",
  "watch": "监听源输入落盘稳定后自动重新触发构建。",
  "debounce": "`--watch` 模式的防抖静默时间（秒）。",
  "scenario": "工程 `assets/` 目录下的固定测试或仿真工况路径。",
  "backend": "物理求解后端选择（`scipy` 或 `openmodelica`）。",
  "junit": "将测试结果导出为标准 JUnit XML 报告路径。",
  "kind": "仿真模型类型（当前实现为 `event`）。",
  "tier": "筛选诊断层级：`all`、`1`、`2`、`3` 或逗号组合（如 `1,2`）。",
  "output_format": "输出格式选择（如 `text`、`json`、`sarif`、`markdown`）。",
  "output_file": "输出文件路径（相对工程根目录或绝对路径）。",
  "base": "用于差异对比的 Git 基线引用（默认 `HEAD`）。",
  "base_dir": "指定另一目录替代 Git 引用进行对比。",
  "task_id": "由 `texsys run --list` 发现的任务标识或唯一名称。",
  "list_tasks": "列出当前工程与工作区发现的所有可执行任务。",
  "dry_run": "仅打印解析后的任务命令而不实际执行。",
  "request": "变更请求 JSON 文件路径，或传入 `-` 从标准输入读取。",
  "plan": "由 `plan` 预览命令返回的输入摘要指纹。",
  "generator": "布局生成器标识，格式为 `<package>:<generator>`。",
  "apply": "配合先前预览返回的摘要指纹直接应用生成结果。",
  "adapter": "工程适配器标识（如 `datacenter:fws-change` 或 `hvac:capacity-change`）。",
  "output": "导出文件或交付物输出目录路径。",
  "routing": "指定相对工程根目录的路由 JSON 文件路径。",
  "discipline": "按专业过滤（如 `hvac`、`electrical`、`optical`）。",
  "scene": "同时生成与 PEX `prim_path` 对应的三维 OpenUSD（`.usda`）场景。",
  "mode": "仿真参数模式：`auto`、`pre-layout` 或 `post-layout`。",
  "module_dir": "包含 `module.toml` 的 PDK 模块目录路径。",
  "fmu_path": "标准 FMI 2.0/3.0 `.fmu` 归档文件路径。",
  "intent_file": "`aidc.intent.json` 综合意图文件路径。",
  "output_dir": "综合交付物输出目录路径。",
  "top_k": "送入慢循环灰盒联合仿真的帕累托候选方案上限数量。",
  "pdk_root": "包含官方 PDK 模块的 `texsys` 仓库根目录（可选）。",
  "fmu": "在慢循环签核中挂载到首台 CDU 的原生 FMI 2.0 `.fmu` 灰盒路径。",
  "vscode": "生成标准 `.vscode/tasks.json` 与 `.vscode/launch.json`。",
  "mcp": "生成标准 `.vscode/mcp.json` 供外部 AI 客户端连接。",
  "github_actions": "生成无界面 `.github/workflows/texsys-verify.yml` 工作流。",
  "force": "强制覆盖工作区中已有的配置文件。",
  "scene_file": "相对项目目录或绝对路径的 `.usda` / `.usd` 场景文件。",
  "geometry_only": "省略 authored prim 属性以减小 JSON 负载体积。",
  "query": "按关键字搜索能力包名称或描述。",
  "project": "目标工程根目录路径。",
  "pdk_overlay": "私有或项目级 PDK 标准单元覆盖目录路径。",
  "rule_profile": "企业单调收紧阈值规范配置 JSON 路径。",
  "cost_quota": "企业造价与定额清单 JSON 路径。",
  "weights": "估值权重预设名称或自定义权重 JSON 路径。",
  "weather_epw": "EnergyPlus `.epw` 气象年数据文件路径。",
  "climate_profile": "合成典型气象年档位（`cold-dry`、`temperate`、`hot-humid` 或 `high-altitude`）。",
  "report_md": "总工审阅 Markdown 评估报告输出路径。",
  "fsm_file": "声明式 `.fsm.json` 状态机规范文件路径。",
  "mermaid": "导出 `stateDiagram-v2` Mermaid 文本的输出路径。",
  "mpc_file": "声明式 `.mpc.json` 模型预测控制规范文件路径。",
  "sdl": "`src/` 下的源 SDL 文件名（默认 `system.sdl.json`）。",
  "nightly": "生成定时回归 `.github/workflows/texsys-nightly.yml` 工作流。",
  "git_hooks": "生成本地快速检查 `.githooks/pre-commit` 与 `.githooks/pre-push` 钩子脚本。",
  "execute": "在追踪或封存前自动运行缺失或过期的检查、构建与验证器。",
  "deck": "目标签核卷宗标识符（`deck_id`）。",
  "milestone": "工程里程碑标识（如 `preliminary-greybox`、`engineering-baseline`、`construction`）。",
  "archive": "同时导出确定性 `.txdeck.tar.gz` 压缩归档。",
  "allow_draft": "当门禁为 `fail` 或 `indeterminate` 时允许导出带 `diagnostic-draft` 标记的诊断草稿卷宗。",
  "require_clean_git": "覆盖卷宗策略中的 `policy.require_clean_git` 开关。",
  "deck_path": "`.txdeck` 卷宗目录或 `.txdeck.tar.gz` 归档路径。",
  "role": "签核责任角色标识（如 `chief-engineer`、`discipline-lead`）。",
  "principal": "签署人姓名或自动化执行主体标识。",
  "decision": "签署结论：`approved`、`approved-with-waivers` 或 `rejected`。",
  "org": "签署人所属设计院或组织机构名称。",
  "qualification_id": "注册工程师执业印章或资质编号。",
  "comment": "签核审查意见说明。",
  "key": "用于非对称密码学签名的 PEM 私钥文件路径。",
  "secret_env": "存放 HMAC-SHA256 共享密钥的环境变量名称。",
  "timestamp_token": "可选 RFC 3161 `.tsr` 可信时间戳令牌文件路径。",
  "require_attestations": "要求所有必选责任角色均具备有效批准见证记录。",
  "require_crypto": "要求所有必选责任角色均具备有效非对称密码学签名。",
  "artifact": "对照已封存卷宗摘要核验外部交付物文件真伪。",
  "hmac_secret_env": "核验 HMAC 见证签名所读取的环境变量名称。",
  "base_deck": "基线 `.txdeck` 卷宗目录或 `.txdeck.tar.gz` 归档路径。",
  "target_deck": "目标 `.txdeck` 卷宗目录或 `.txdeck.tar.gz` 归档路径。",
}

SCHEMA_META: dict[str, dict[str, str]] = {
  "sdl.schema.json": {
    "title": "SDL JSON 交换文档（`*.sdl.json`）",
    "pattern": "`*.sdl.json`",
    "desc": "声明式系统描述语言（SDL）交换子集 v2，表达组件定义、端口契约、实例化、显式连接、具名网络与参数行为状态。",
  },
  "placement.schema.json": {
    "title": "权威空间布局源（`*.placement.json`）",
    "pattern": "`*.placement.json`",
    "desc": "记录工程实例在本地参考坐标系中的三维位姿、旋转角、固定/自由约束状态，以及手工编辑脱离生成器的 `detached_from` 溯源。",
  },
  "routing.schema.json": {
    "title": "三维空间路由源（`*.routing.json`）",
    "pattern": "`*.routing.json`",
    "desc": "描述暖通管路、电力母排、光缆与给排水通道的三维航点序列与关联实体映射，供 PEX 寄生参数提取消费。",
  },
  "intent.schema.json": {
    "title": "SysDA 双循环综合意图（`*.intent.json`）",
    "pattern": "`*.intent.json`",
    "desc": "定义 AIDC 算力负载规模、多目标权重、搜索空间离散轴、约束红线及慢循环故障穿越工况清单。",
  },
  "ir.schema.json": {
    "title": "设施场地中间表示（`*.ir.json`）",
    "pattern": "`*.ir.json`",
    "desc": "承载固化后的机房建筑边界、立柱障碍、机柜阵列、空调与 CDU 实体清单等结构化中间表示。",
  },
  "requirements.schema.json": {
    "title": "工程需求与预算追踪契约（`*.requirements.json`）",
    "pattern": "`*.requirements.json`",
    "desc": "声明工程指标预算、验证器绑定、分层验收档位（`fast`/`pr`/`nightly`）与显式豁免记录。",
  },
  "signoff-deck.schema.json": {
    "title": "声明式签核卷宗规范（`*.deck.json`）",
    "pattern": "`*.deck.json`",
    "desc": "定义里程碑签核范围、跨专业责任角色、跨专业接口绑定、验证计划与不可变 `.txdeck` 打包策略。",
  },
  "fsm.schema.json": {
    "title": "混合有限状态机控制契约（`*.fsm.json`）",
    "pattern": "`*.fsm.json`",
    "desc": "描述群控切换、故障保护与安全关键不变量的声明式有限状态机模型及参数状态溯源。",
  },
  "control-graph.schema.json": {
    "title": "混合控制图联仿工况（`*.control.json`）",
    "pattern": "`*.control.json`",
    "desc": "定义多采样率、传输延迟、信号路由与时序断言的闭环控制图实验配置。",
  },
  "mpc.schema.json": {
    "title": "模型预测控制契约（`*.mpc.json`）",
    "pattern": "`*.mpc.json`",
    "desc": "声明预测时域、控制时域、状态/控制量约束、预测模型及求解退化安全回退策略。",
  },
}

SCHEMA_PROP_ZH: dict[str, str] = {
  "$schema": "可选 JSON Schema 校验地址，用于编辑器智能提示。",
  "schema_version": "数据模式版本号（整数）。",
  "root": "顶层根组件名称。",
  "imports": "外部引用映射表（别名到相对 `.sdl.json` 或 `@package/module`）。",
  "components": "组件定义字典，含端口、子实例、连接、具名网络与行为绑定。",
  "component": "该布局文件所属的 SDL 组件名称。",
  "frame": "空间坐标参考系、长度单位（`m`）与垂直朝向轴（`Z`）。",
  "placements": "按实例路径索引的位姿记录集合，支持 `fixed`/`partial`/`unplaced` 及 `detached_from`。",
  "discipline": "路由所属工程专业（`hvac`、`electrical`、`optical`、`plumbing`）。",
  "routes": "三维路由条目数组，每条包含 `id`、`entity_id`、`waypoints` 及可选 `prim_path`。",
  "project_name": "综合项目名称。",
  "it_load_mw": "目标 IT 总功率（MW，必须大于 0）。",
  "constraints": "场地尺寸、铜缆直连上限、通道净宽、PUE 上限等强约束对象。",
  "objectives": "帕累托优化目标键列表（如 CAPEX、PUE、占地）。",
  "search_space": "综合器遍历的离散参数空间定义。",
  "fault_scenarios": "慢循环动态仿真需要验证的阶跃、闪断与设备退出工况。",
  "project": "项目基础信息与元数据对象。",
  "room": "机房几何边界与标高定义。",
  "racks": "机柜实体清单及其功耗/冷却属性。",
  "aisles": "冷热通道与检修走廊几何定义。",
  "columns": "需要避让的建筑结构柱障碍清单。",
  "ac_units": "风侧列间或精密空调设备清单。",
  "cdus": "液冷冷却液分配单元（CDU）设备清单。",
  "budgets": "可复用工程指标预算限值清单（含比较算子、限值与单位）。",
  "requirements": "需求条目清单，绑定目标对象、预算、自动验证器及审批豁免信息。",
  "profiles": "自定义需求验证档位及包含层级集合。",
  "deck_id": "签核卷宗唯一标识符。",
  "title": "签核卷宗或规范标题。",
  "milestone": "所属工程设计里程碑标识。",
  "commitment_level": "对应的设计承诺层级声明。",
  "previous_deck_digest": "上一版已封存签核卷宗的 SHA-256 摘要链。",
  "scope": "本次签核覆盖范围、工况角点、排除项及已批准遗留项。",
  "disciplines": "参与签核的各工程专业角色、当前阶段与必需交付物。",
  "principals": "各签核责任角色、组织、专业归属与期望公钥指纹。",
  "verification_plan": "封存前必须执行的检查、构建目标、工程适配器、工况与规则报告。",
  "interface_bindings": "跨专业提资与消费接口契约及对应产物路径。",
  "deliverables": "随签核卷宗一同封存的交付物相对路径清单。",
  "policy": "封存策略开关（如是否要求干净 Git 工作区、是否允许假设参数）。",
  "kind": "声明式契约类型常量标识。",
  "model": "控制或状态机模型名称。",
  "state": "模型参数证据状态（`known`、`calibrated-reference` 或 `assumed`）。",
  "source": "模型与参数的公开文献、标准或设计依据出处。",
  "safety_critical": "是否为安全关键控制逻辑。",
  "initial_state": "状态机初始状态名称。",
  "fail_safe_state": "异常或越界时退入的故障安全状态名称。",
  "inputs": "输入信号端口定义列表。",
  "outputs": "输出控制信号端口定义列表。",
  "parameters": "命名控制参数字典。",
  "states": "状态定义或状态变量约束集合。",
  "transitions": "状态机迁移条件、守卫与动作列表。",
  "safety_invariants": "运行全程必须满足的安全不变量断言列表。",
  "duration_s": "控制图仿真总时长（秒）。",
  "step_size_s": "基础推进步长（秒）。",
  "step_mode": "多组件步进耦合模式（`jacobi` 或 `gauss-seidel`）。",
  "sample_periods_s": "各控制器离散采样周期映射（秒）。",
  "delays": "信号链路传输或执行延迟配置。",
  "signals": "外部激励与参考轨迹信号定义。",
  "assertions": "控制响应性能与安全断言清单。",
  "sample_time_s": "MPC 离散采样周期（秒）。",
  "prediction_horizon": "预测步数时域长度。",
  "control_horizon": "控制优化步数时域长度。",
  "controls": "受控操纵变量及上下界/速率约束清单。",
  "disturbances": "可测或预测扰动变量清单。",
  "prediction_model": "离散状态空间或灰盒预测模型定义。",
  "solver": "在线优化求解器容差与迭代上限配置。",
  "fallback": "求解不可行或超时时的安全回退模式与安全输出值。",
}

PACKAGE_ZH_EXTRA: dict[str, str] = {
  "texsys-studio-hvac": "Tex Studio 暖通专业工作台插件（系统图/原理图投影、图元比例与动态工况回放）。",
  "texsys-studio-rack-planner": "Tex Studio 机柜规划独立活动插件（47U 立面排布、供电/交换拓扑与端口容量核对）。",
}


def _format_default(value: Any) -> str:
  if value is None:
    return "无"
  if isinstance(value, bool):
    return f"`{str(value).lower()}`"
  return f"`{value}`"


def _escape_cell(text: str) -> str:
  return text.replace("|", "\\|").replace("\n", " ").strip()


def _param_desc(param: Any) -> str:
  if param.name in PARAM_ZH:
    return PARAM_ZH[param.name]
  return _escape_cell(param.help or "命令参数。")


def _render_command_block(full_name: str, sub: Any) -> list[str]:
  key = full_name.removeprefix("texsys ")
  summary = COMMAND_ZH.get(key, _escape_cell((sub.help or sub.short_help or "命令行子入口。").splitlines()[0]))
  lines: list[str] = [
    f"### `{full_name}`",
    "",
    summary,
    "",
  ]
  args = [p for p in sub.params if p.name != "help" and p.param_type_name == "argument"]
  opts = [p for p in sub.params if p.name != "help" and p.param_type_name != "argument"]

  usage_parts = ["uv run --locked", full_name]
  for arg in args:
    token = f"<{arg.name}>" if arg.required else f"[{arg.name}]"
    usage_parts.append(token)
  if opts:
    usage_parts.append("[选项]")

  lines.extend(["```bash", " ".join(usage_parts), "```", ""])

  params = [p for p in sub.params if p.name != "help"]
  if params:
    lines.extend([
      "| 参数 / 选项 | 类型 | 必填 | 默认值 | 说明 |",
      "| :--- | :--- | :--- | :--- | :--- |",
    ])
    for param in params:
      label = ", ".join(f"`{opt}`" for opt in param.opts)
      type_name = getattr(param.type, "name", str(param.type))
      required = "是" if param.required else "否"
      default = _format_default(param.default)
      desc = _param_desc(param)
      lines.append(f"| {label} | `{type_name}` | {required} | {default} | {desc} |")
    lines.append("")

  return lines


def generate_cli_markdown() -> str:
  cmd = typer.main.get_command(texsys.cli.app)
  ver = package_version("texsys")
  top_cmds: list[tuple[str, Any]] = []
  groups: list[tuple[str, Any]] = []

  for name, sub in cmd.commands.items():
    if getattr(sub, "hidden", False):
      continue
    if getattr(sub, "commands", None):
      groups.append((name, sub))
    else:
      top_cmds.append((name, sub))

  lines: list[str] = [
    "---",
    "title: CLI 命令参考手册",
    "description: 由 texsys.cli 内核自动导出的完整命令行参考（v" + ver + "）",
    "---",
    "",
    "# CLI 命令参考手册",
    "",
    f"> 本文档由 `docs-site/scripts/generate_references.py` 从 `src/texsys/cli.py`（当前包版本 `texsys {ver}`）自动提取生成，确保命令树、选项与默认值与可执行内核严格一致。",
    "",
    "在仓库源码环境中统一通过 `uv run --locked texsys <子命令>` 调用；配置好全局路径后可直接运行 `texsys <子命令>`。所有无界面校验、构建与综合命令均遵守[四态退出码](/docs/reference/exit-codes)（`0=pass`、`1=fail`、`2=error`、`3=indeterminate`）。",
    "",
    "## 命令速览总表",
    "",
    "| 入口命令 | 分类 | 中文职责摘要 |",
    "| :--- | :--- | :--- |",
  ]

  for name, _ in top_cmds:
    lines.append(f"| `texsys {name}` | 顶层命令 | {COMMAND_ZH.get(name, '')} |")
  for name, _ in groups:
    lines.append(f"| `texsys {name}` | 子命令组 | {COMMAND_ZH.get(name, '')} |")

  lines.extend(["", "## 顶层命令详解", ""])
  for name, sub in top_cmds:
    lines.extend(_render_command_block(f"texsys {name}", sub))

  for group_name, group_cmd in groups:
    heading = GROUP_TITLES.get(group_name, f"`texsys {group_name}` 命令组")
    lines.extend([
      f"## {heading}",
      "",
      COMMAND_ZH.get(group_name, ""),
      "",
    ])
    for sub_name, sub_cmd in group_cmd.commands.items():
      if getattr(sub_cmd, "hidden", False):
        continue
      lines.extend(_render_command_block(f"texsys {group_name} {sub_name}", sub_cmd))

  return "\n".join(lines).rstrip() + "\n"


def generate_schemas_markdown_and_files() -> str:
  schema_dir = DOCS_SITE / "public" / "schemas"
  export_schemas(schema_dir)
  schemas = all_schemas()

  lines: list[str] = [
    "---",
    "title: JSON Schema 数据契约参考",
    f"description: 由 texsys.schemas 自动导出的 {len(schemas)} 份标准 Draft 2020-12 JSON Schema 参考手册",
    "---",
    "",
    "# JSON Schema 数据契约参考",
    "",
    "> 本文档及可下载的 Schema 文件由 `docs-site/scripts/generate_references.py` 从 `src/texsys/schemas.py` 自动导出，遵循 JSON Schema Draft 2020-12 标准。",
    "",
    "将以下任意 Schema 下载或通过 `texsys schema export` 导出到本地后，VS Code、Antigravity IDE 与各类编辑器无需安装专用插件即可直接获得结构校验与字段自动补全。",
    "",
    "## 本地导出与编辑器零扩展接入",
    "",
    "```bash",
    "uv run --locked texsys schema export -o .vscode/schemas",
    "```",
    "",
    "也可以在工作区 `.vscode/settings.json` 中显式绑定文件模式：",
    "",
    "```json",
    json.dumps(
      {
        "json.schemas": [
          {"fileMatch": ["*.sdl.json"], "url": "./.vscode/schemas/sdl.schema.json"},
          {"fileMatch": ["*.placement.json"], "url": "./.vscode/schemas/placement.schema.json"},
          {"fileMatch": ["*.routing.json"], "url": "./.vscode/schemas/routing.schema.json"},
          {"fileMatch": ["*.intent.json"], "url": "./.vscode/schemas/intent.schema.json"},
          {"fileMatch": ["*.ir.json"], "url": "./.vscode/schemas/ir.schema.json"},
        ]
      },
      ensure_ascii=False,
      indent=2,
    ),
    "```",
    "",
    "## 模式总览与直接下载",
    "",
    "| Schema 文件 | 匹配文件名 | 用途说明 | 离线下载 |",
    "| :--- | :--- | :--- | :--- |",
  ]

  for filename in schemas:
    meta = SCHEMA_META[filename]
    lines.append(
      f"| `{filename}` | {meta['pattern']} | {meta['desc']} | [下载 {filename}](/schemas/{filename}) |"
    )

  lines.append("")

  for filename, payload in schemas.items():
    meta = SCHEMA_META[filename]
    required = ", ".join(f"`{item}`" for item in payload.get("required", [])) or "无强制字段"
    props: dict[str, Any] = payload.get("properties", {})
    lines.extend([
      f"## {meta['title']}",
      "",
      f"- **标准标识 (`$id`)**：`{payload.get('$id', '')}`",
      f"- **顶层必填字段**：{required}",
      f"- **在线文件**：[{filename}](/schemas/{filename})",
      "",
      "| 顶层属性 | 类型 | 中文说明 |",
      "| :--- | :--- | :--- |",
    ])
    for prop_name, prop_spec in props.items():
      prop_type = prop_spec.get("type", "any")
      if "const" in prop_spec:
        prop_type = f"{prop_type} (常量 `{prop_spec['const']}`)"
      prop_desc = SCHEMA_PROP_ZH.get(prop_name, _escape_cell(prop_spec.get("description", "结构化字段。")))
      lines.append(f"| `{prop_name}` | `{prop_type}` | {prop_desc} |")
    lines.append("")

  return "\n".join(lines).rstrip() + "\n"


def generate_packages_catalog_markdown() -> str:
  packages_dir = REPO_ROOT / "packages"
  capability_pkgs: list[dict[str, str]] = []
  studio_plugins: list[dict[str, str]] = []

  for pkg_dir in sorted(packages_dir.iterdir()):
    if not pkg_dir.is_dir():
      continue
    manifest_path = pkg_dir / "texsys.toml"
    pyproject_path = pkg_dir / "pyproject.toml"
    if manifest_path.exists():
      data = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
      proj = data.get("project", {})
      pkg = data.get("package", {})
      caps = ", ".join(f"`{c}`" for c in pkg.get("capabilities", [])) or "—"
      capability_pkgs.append({
        "dir": pkg_dir.name,
        "name": str(proj.get("name", pkg_dir.name)),
        "version": str(proj.get("version", "0.1.0")),
        "kind": str(pkg.get("kind", "capability")),
        "caps": caps,
        "desc": _escape_cell(str(pkg.get("description", ""))),
      })
    elif pyproject_path.exists() and pkg_dir.name.startswith("studio-"):
      data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
      proj = data.get("project", {})
      eps = proj.get("entry-points", {}).get("texsys.studio", {})
      ep_str = ", ".join(f"`{k}`" for k in eps) or "—"
      pkg_name = str(proj.get("name", pkg_dir.name))
      studio_plugins.append({
        "dir": pkg_dir.name,
        "name": pkg_name,
        "version": str(proj.get("version", "0.1.0")),
        "entry": ep_str,
        "desc": PACKAGE_ZH_EXTRA.get(pkg_name, "Tex Studio 专业工作台插件。"),
      })

  ocp_modules: list[dict[str, str]] = []
  ocp_modules_dir = packages_dir / "ocp-pdk" / "src" / "library" / "modules"
  if ocp_modules_dir.exists():
    for mod_dir in sorted(ocp_modules_dir.iterdir()):
      mod_toml = mod_dir / "module.toml"
      if not mod_toml.exists():
        continue
      data = tomllib.loads(mod_toml.read_text(encoding="utf-8"))
      assets = sorted(data.get("assets", {}).keys())
      ports = len(data.get("port_bindings", {}))
      ocp_modules.append({
        "id": mod_dir.name,
        "name": _escape_cell(str(data.get("name", mod_dir.name))),
        "version": str(data.get("version", "0.1.0")),
        "assets": ", ".join(f"`{a}`" for a in assets),
        "ports": str(ports),
      })

  pdk_modules: list[dict[str, str]] = []
  pdk_modules_dir = packages_dir / "aidc-vendor-pdk" / "src" / "library" / "modules"
  if pdk_modules_dir.exists():
    for mod_dir in sorted(pdk_modules_dir.iterdir()):
      mod_toml = mod_dir / "module.toml"
      if not mod_toml.exists():
        continue
      data = tomllib.loads(mod_toml.read_text(encoding="utf-8"))
      assets = sorted(data.get("assets", {}).keys())
      ports = len(data.get("port_bindings", {}))
      pdk_modules.append({
        "id": mod_dir.name,
        "name": _escape_cell(str(data.get("name", mod_dir.name))),
        "version": str(data.get("version", "0.1.0")),
        "assets": ", ".join(f"`{a}`" for a in assets),
        "ports": str(ports),
      })

  lines: list[str] = [
    "---",
    "title: 官方工程能力包与 PDK 目录",
    "description: 由仓库 packages 清单自动导出的工程能力包、Studio 插件与 12 族厂商 PDK 标准单元索引",
    "---",
    "",
    "# 官方工程能力包与 PDK 目录",
    "",
    "> 本目录由 `docs-site/scripts/generate_references.py` 直接读取 `packages/*/texsys.toml`、`packages/studio-*/pyproject.toml` 与 `packages/aidc-vendor-pdk/` 清单自动生成。",
    "",
    f"当前主仓库共包含 **{len(capability_pkgs)} 个**声明了 `texsys.toml` 的工程能力包与组件库、**{len(studio_plugins)} 个** Tex Studio 专业工作台插件，以及同级独立规则包仓库中的 **GB 50174-2017** 规范数字包（详见[GB 50174 规则包专页](/docs/packages/gb50174)）。",
    "",
    "## 工程能力包与组件库（`texsys.packages`）",
    "",
    "| 包名称 | 目录 | 版本 | 类型 | 声明能力 | 职责说明 |",
    "| :--- | :--- | :--- | :--- | :--- | :--- |",
  ]

  for item in capability_pkgs:
    lines.append(
      f"| `{item['name']}` | `packages/{item['dir']}` | `{item['version']}` | `{item['kind']}` | {item['caps']} | {item['desc']} |"
    )

  lines.extend([
    "",
    "## Tex Studio 专业工作台插件（`texsys.studio`）",
    "",
    "桌面工作台插件与项目工程依赖包各自独立注册，互不污染项目依赖锁。",
    "",
    "| Python 分发包 | 目录 | 版本 | 入口键 | 用途说明 |",
    "| :--- | :--- | :--- | :--- | :--- |",
  ])

  for item in studio_plugins:
    lines.append(
      f"| `{item['name']}` | `packages/{item['dir']}` | `{item['version']}` | {item['entry']} | {item['desc']} |"
    )

  lines.extend([
    "",
    f"## `ocp-pdk` OCP 多视图标准单元目录（{len(ocp_modules)} 族）",
    "",
    "依据 OCP Open Rack v3（Base/HPR）、OCP ACS 液冷与 OCP DCF 公开规范构建的标准参考单元，与具体厂商解耦并作为存量库重建底座。",
    "",
    "| 模块标识 | OCP 标准单元名称 | 版本 | 多视图资产 | 绑定端口数 |",
    "| :--- | :--- | :--- | :--- | ---: |",
  ])

  for mod in ocp_modules:
    lines.append(
      f"| `{mod['id']}` | {mod['name']} | `{mod['version']}` | {mod['assets']} | {mod['ports']} |"
    )

  lines.extend([
    "",
    f"## `aidc-vendor-pdk` 多视图标准单元目录（{len(pdk_modules)} 族）",
    "",
    "以下标准单元全部依据公开厂商参考架构、技术目录与国际标准标定，`.lib` 性能表标注 `calibrated-reference` 并带越界 `indeterminate` 拦截；不可替代中标厂家项目实测与商务选型单。",
    "",
    "| 模块标识 | 设备与标准单元名称 | 版本 | 多视图资产 | 绑定端口数 |",
    "| :--- | :--- | :--- | :--- | ---: |",
  ])

  for mod in pdk_modules:
    lines.append(
      f"| `{mod['id']}` | {mod['name']} | `{mod['version']}` | {mod['assets']} | {mod['ports']} |"
    )

  lines.extend([
    "",
    "使用 CLI 检视任意 PDK 模块的物理边界与 `.lib` 维度：",
    "",
    "```bash",
    "uv run --locked texsys sysda pdk-inspect packages/aidc-vendor-pdk/src/library/modules/vertiv-liebert-xdu1350-cdu",
    "uv run --locked texsys sysda pdk-inspect packages/aidc-vendor-pdk/src/library/modules/nvidia-gb300-nvl72-rack",
    "```",
    "",
  ])

  return "\n".join(lines)


def main() -> None:
  ref_dir = DOCS_SITE / "docs" / "reference"
  pkg_dir = DOCS_SITE / "docs" / "packages"
  ref_dir.mkdir(parents=True, exist_ok=True)
  pkg_dir.mkdir(parents=True, exist_ok=True)

  outputs = [
    ref_dir / "cli.md",
    ref_dir / "schemas.md",
    pkg_dir / "catalog.md",
  ]
  outputs[0].write_text(generate_cli_markdown(), encoding="utf-8")
  outputs[1].write_text(generate_schemas_markdown_and_files(), encoding="utf-8")
  outputs[2].write_text(generate_packages_catalog_markdown(), encoding="utf-8")

  prettier_bin = REPO_ROOT / "node_modules" / "prettier" / "bin" / "prettier.cjs"
  js_bin = shutil.which("bun") or shutil.which("node")
  if js_bin and prettier_bin.exists():
    subprocess.run(
      [js_bin, str(prettier_bin), "--write", "--log-level", "warn", *(str(p) for p in outputs)],
      cwd=str(REPO_ROOT),
      check=True,
    )

  print("Generated CLI, JSON Schema, and package catalog docs successfully.")


if __name__ == "__main__":
  main()
