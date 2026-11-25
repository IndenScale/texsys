---
title: 动态仿真与 FMU / OpenModelica 联仿
description: 使用 texsys test 运行瞬态行为与容量工况测试，对比 SciPy 内置求解与 OpenModelica 外部后端，并静态检视 FMI 2.0/3.0 .fmu 灰盒归档。
related:
  - title: LVS 对账与三维 PEX 寄生提取
    desc: 对比理想预设参数（pre-layout）与三维反注（post-layout）下的动态曲线偏移。
    cta: 查看 PEX 反注仿真 →
    href: /docs/workflows/pex-and-simulation
  - title: 结果解读、证据溯源与人工签核
    desc: 学习解读时间序列曲线、质量/能量守恒残差与 JUnit 门禁报告。
    cta: 阅读结果解读 →
    href: /docs/workflows/evidence-and-signoff
---

# 动态仿真与 FMU / OpenModelica 联仿

静态设计算得再好看，到了真实机房遇到 **中午室外湿球温度骤升、冷机台数群控切换、水泵突发停机，或 10 秒市电闪断切换备电** 时，水流惯性、管道蓄热容积与 PID 阀控制滞后往往会引发瞬态超温与抢水振荡。`texsys test` 负责把 **工况激励 → 时域求解 → 工程红线断言**（Stimulus → Solve → Assertions）全部跑成可复现的工程证据。

<DocCallout
  eyebrow="绝不冒充执行"
  title="SciPy 与 OpenModelica 双后端分离，缺失外部工具时诚实报错"
  desc="TexSys 默认内置 SciPy 行为求解器；当显式指定 --backend openmodelica 而本机未配置外部环境时，内核会直接报错（退出码 2），绝不悄悄回退到其它求解器冒充完成。"
  ctaLabel="查看暖通动态工况案例 →"
  ctaHref="/docs/domains/hvac"
/>

## 一、运行动态工况与容量测试（`texsys test`）

对于已在工程 `assets/` 下声明好激励工况的项目（例如负荷阶跃 `load-step`、泵调速、停泵故障），一条命令即可运行完整求解与自动断言检查：

```bash
# 1. 运行默认内置 SciPy 后端的全部或指定场景
texsys test -p examples/hvac-dynamic-station

# 2. 单独运行某一故障/阶跃工况并导出标准 JUnit XML（供 CI 展示用例明细）
texsys test -p examples/hvac-dynamic-station \
  --scenario load-step \
  --backend scipy \
  --junit build/junit-dynamic.xml

# 3. 当本机已安装 OpenModelica 环境时，切换外部 Modelica 后端交叉复核
texsys test -p examples/hvac-dynamic-station \
  --scenario load-step \
  --backend openmodelica
```

### 工况断言如何判定 Pass vs Fail？

每个工况场景都会针对指定监控通道（附带精确 `semantic_ref` 与工程单位）设立越限断言，例如“末端供水温度全程不得超过 18.0 ℃”或“备泵切入延迟内不得触发欠压保护”。

- 所有断言满足 → `Status: pass`（退出码 `0`）；
- 一旦在任意采样时刻发生超温、振荡越界或容积不足（如停泵 300 s 事件导致温度击穿上限）→ `Status: fail`（退出码 `1`），并在 `build/tests/scenarios/**/results.json` 记录越限极值时刻、`time_s` 波形轨迹、质量/压力/能量守恒残差与 **`SIM301` 双锚定诊断**。

## 二、FMI 2.0 / 3.0 厂家灰盒联仿（`.fmu`）

为了在不要求冷机、CDU、UPS 设备商交出核心控制源码的前提下做高精度系统级联仿，TexSys 原生支持 **FMI 2.0/3.0 标准 `.fmu` 二进制归档**。

### 1. 不执行外部二进制下的静态开箱检视

拿到设备商发来的 `.fmu` 后，先用工具安全验明接口、变量单位、模型名称与平台二进制架构，全程不加载执行外部共享库：

```bash
texsys sysda fmu-inspect path/to/cdu-controller.fmu --json
```

### 2. 在后仿与双循环综合中挂接灰盒控制逻辑

- 在进行快/慢双循环综合时，可通过 `texsys sysda synthesize <aidc.intent.json> --fmu <path-to-cdu.fmu>` 将真实厂商 CDU 控制器挂载至慢循环瞬态阶段；
- 内置离散 PID 控制器、群控状态机与振荡审计器会在固定步长和严格量纲校验下共同演算，用于主动抓出“单个单元看手册都合格，6 台并联进同一条回水总管后因采样延迟和 PID 参数打架引发温度剧烈震荡”的系统级陷阱。

## 三、在工作台里直观回溯曲线、时间游标与约束

不喜欢看几千行波形数字？在 **Tex Studio** 中使用 **HVAC 工作台（`texsys-studio-hvac`）** 打开动态仿真结果时，你可以：

- 在多种场景、SciPy / OpenModelica 不同后端之间一键切换对比；
- 直接在多通道时域曲线上拖动**时间游标**，点击关键故障事件（例如 300 s 停泵点）跳转观察该时刻所有设备状态；
- 将下方「未满足约束」条目与波形曲线及系统图上的对应水泵/冷机高亮绑定起来，实现“看波形找病根、点报错回源参数”。

## 当前仿真模型物理边界

- 内置热流体瞬态核聚焦**单相水、集总热容与离散控制回路交互**，适用于冷热负荷阶跃、泵切换、蓄冷 buffer 缓冲时长与多机组并联稳定性审计；涉及水锤冲击波、高速气液两相相变或精细三维涡流传热的问题，需结合专门的高保真有限体积 CFD 或水力瞬变仿真工具复核。

## 下一步

- 把三维真实管长与弯头压降注回仿真再测一遍：[LVS 对账与三维 PEX 寄生提取](/docs/workflows/pex-and-simulation)
- 用快/慢双循环让工具自动帮你筛掉瞬态脆弱方案：[快/慢双循环工程综合](/docs/workflows/dual-loop-synthesis)
- 在工作台里跑一个包含停泵失效的真实现成项目：[暖通冷站与同源出图实战](/docs/domains/hvac)
