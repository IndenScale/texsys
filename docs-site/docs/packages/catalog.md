---
title: 官方工程能力包与 PDK 目录
description: 由仓库 packages 清单自动导出的工程能力包、Studio 插件与 12 族厂商 PDK 标准单元索引
---

# 官方工程能力包与 PDK 目录

> 本目录由 `docs-site/scripts/generate_references.py` 直接读取 `packages/*/texsys.toml`、`packages/studio-*/pyproject.toml` 与 `packages/aidc-vendor-pdk/` 清单自动生成。

当前主仓库共包含 **17 个**声明了 `texsys.toml` 的工程能力包与组件库、**2 个** Tex Studio 专业工作台插件，以及同级独立规则包仓库中的 **GB 50174-2017** 规范数字包（详见[GB 50174 规则包专页](/docs/packages/gb50174)）。

## 工程能力包与组件库（`texsys.packages`）

| 包名称                 | 目录                            | 版本     | 类型         | 声明能力                                                                | 职责说明                                                                                                                                                                                                                                                                                                               |
| :--------------------- | :------------------------------ | :------- | :----------- | :---------------------------------------------------------------------- | :--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `aidc-vendor-pdk`      | `packages/aidc-vendor-pdk`      | `0.1.0`  | `component`  | `models`, `geometry`, `liberty`                                         | 基于厂商公开技术资料与参考架构标定的 AIDC 全链路多视图灰盒 PDK 标准单元库（15 个标准单元：NVIDIA GB300 NVL72 / Vera Rubin NVL72 / Spectrum-X / SN6800-LD CPO / Quantum-X800 Q3450-LD / Vertiv XDU 1350 / YORK YZ / BAC FXV-1218 / Grundfos NK / Schneider Galaxy VL, Trihal, Canalis KTC / Cummins C2750 D5）          |
| `architecture`         | `packages/architecture`         | `0.1.0`  | `component`  | `models`, `geometry`                                                    | 建筑空间与构造模块                                                                                                                                                                                                                                                                                                     |
| `bom`                  | `packages/bom`                  | `0.1.0`  | `capability` | `projection`, `rules`                                                   | 专业无关的清单投影、比较和检查                                                                                                                                                                                                                                                                                         |
| `controls`             | `packages/controls`             | `0.1.0`  | `component`  | `models`, `rules`                                                       | 控制点、执行器与联锁模块                                                                                                                                                                                                                                                                                               |
| `datacenter`           | `packages/datacenter`           | `0.1.0`  | `capability` | `rules`, `solver`, `engineering`                                        | 数据中心固定研究结构的跨专业概念计算                                                                                                                                                                                                                                                                                   |
| `datacenter-reference` | `packages/datacenter-reference` | `0.32.0` | `component`  | `models`, `geometry`, `rules`, `drawings`                               | 数据中心参考设计器件/单元库：设备、方舱与构造体族，供下游参考设计装配                                                                                                                                                                                                                                                  |
| `diagram`              | `packages/diagram`              | `0.2.0`  | `capability` | `projection`                                                            | 专业无关的系统图投影契约、ELK 布局后端校验与工程图页编译                                                                                                                                                                                                                                                               |
| `domain-rc`            | `packages/domain-rc`            | `0.1.0`  | `capability` | `rules`, `geometry`                                                     | 几何（GRC）、电子电气光学（EEO-RC）、结构（SRC）、流体（FRC）、热学（TRC）与时序（TSRC）领域规则检查                                                                                                                                                                                                                   |
| `electrical`           | `packages/electrical`           | `0.1.0`  | `component`  | `models`, `rules`, `solver`                                             | 电气构造、配电与保护概念计算                                                                                                                                                                                                                                                                                           |
| `fire-protection`      | `packages/fire-protection`      | `0.1.0`  | `capability` | `rules`                                                                 | 防火协调、疏散与贯穿筛查                                                                                                                                                                                                                                                                                               |
| `hvac`                 | `packages/hvac`                 | `0.2.0`  | `capability` | `rules`, `formatter`, `projection`, `graphics`, `solver`, `engineering` | 暖通工程能力包：静态检查、源文件格式化、容量与露点设计校核、目标清单、工程图元与系统原理图投影、准稳态水力及集总热动态求解                                                                                                                                                                                             |
| `hvac-equipment`       | `packages/hvac-equipment`       | `0.1.0`  | `component`  | `models`, `geometry`, `simulation`                                      | 暖通设备族、接口、概念几何与安装事件                                                                                                                                                                                                                                                                                   |
| `ocp-pdk`              | `packages/ocp-pdk`              | `0.1.0`  | `component`  | `models`, `geometry`, `liberty`                                         | 基于 OCP（Open Compute Project）公开标准构建的 Open Rack v3 / ACS 液冷 / Mt. Diablo 800 VDC / DCF 设施多视图灰盒 PDK 标准单元库（16 族：ORv3 机框、48V 母排、电源框、HPR V2 72 kW 电源框、Mt. Diablo ±400V/800V DC 电源柜、BBU、液冷歧管、UQD/BMQC 与 UQD04 v2 快接头、1OU 液冷托盘、1 MW CDU、母线槽与模块化 IT Pod） |
| `ocp-standards`        | `packages/ocp-standards`        | `0.1.0`  | `capability` | `rules`, `geometry`                                                     | OCP（ORv3 / ACS 液冷 / DCF 设施）可执行工程规范库与合规校核规则包                                                                                                                                                                                                                                                      |
| `plumbing`             | `packages/plumbing`             | `0.1.0`  | `capability` | `solver`                                                                | 给排水及补排水概念计算                                                                                                                                                                                                                                                                                                 |
| `spatial`              | `packages/spatial`              | `0.1.0`  | `capability` | `geometry`                                                              | 空间包络、USD资产与几何检查                                                                                                                                                                                                                                                                                            |
| `structure`            | `packages/structure`            | `0.1.0`  | `component`  | `models`, `geometry`, `solver`                                          | 结构构造模块与有限承载筛查                                                                                                                                                                                                                                                                                             |

## Tex Studio 专业工作台插件（`texsys.studio`）

桌面工作台插件与项目工程依赖包各自独立注册，互不污染项目依赖锁。

| Python 分发包                | 目录                           | 版本    | 入口键         | 用途说明                                                                       |
| :--------------------------- | :----------------------------- | :------ | :------------- | :----------------------------------------------------------------------------- |
| `texsys-studio-hvac`         | `packages/studio-hvac`         | `0.1.0` | `hvac`         | Tex Studio 暖通专业工作台插件（系统图/原理图投影、图元比例与动态工况回放）。   |
| `texsys-studio-rack-planner` | `packages/studio-rack-planner` | `0.1.0` | `rack-planner` | Tex Studio 机柜规划独立活动插件（47U 立面排布、供电/交换拓扑与端口容量核对）。 |

## `ocp-pdk` OCP 多视图标准单元目录（16 族）

依据 OCP Open Rack v3（Base/HPR）、OCP ACS 液冷与 OCP DCF 公开规范构建的标准参考单元，与具体厂商解耦并作为存量库重建底座。

| 模块标识                          | OCP 标准单元名称                             | 版本    | 多视图资产                                                   | 绑定端口数 |
| :-------------------------------- | :------------------------------------------- | :------ | :----------------------------------------------------------- | ---------: |
| `ocp-busway-tap-ac`               | OCP DCF 列顶高密交流母线槽段 (1600A)         | `0.1.0` | `behavior`, `geometry`, `liberty`, `specification`, `symbol` |          6 |
| `ocp-cdu-inrow-1mw`               | OCP ACS 1 MW 列间液-液冷却分配单元 (CDU)     | `0.1.0` | `behavior`, `geometry`, `liberty`, `specification`, `symbol` |          7 |
| `ocp-compute-tray-1ou-lc`         | OCP ORv3 1OU 液冷算力托盘 (6.5 kW)           | `0.1.0` | `behavior`, `geometry`, `liberty`, `specification`, `symbol` |          7 |
| `ocp-dcf-modular-it-pod`          | OCP DCF 液冷模块化 IT Pod (4x ORv3 + 2x CDU) | `0.1.0` | `behavior`, `geometry`, `liberty`, `specification`, `symbol` |          6 |
| `ocp-mt-diablo-power-rack-800vdc` | OCP Mt. Diablo ±400V / 800V DC 解耦电源柜    | `0.1.0` | `behavior`, `geometry`, `liberty`, `specification`, `symbol` |          5 |
| `ocp-orv3-liquid-rack-assembly`   | OCP ORv3 HPR 液冷整机柜装配体 (96 kW)        | `0.1.0` | `behavior`, `geometry`, `liberty`, `specification`, `symbol` |          7 |
| `ocp-uqd-bmqc-coupler`            | OCP UQD04 / BMQC 无滴漏盲插快接头对          | `0.1.0` | `behavior`, `geometry`, `liberty`, `specification`, `symbol` |          2 |
| `ocp-uqd04-v2-coupler`            | OCP UQD04 v2.0.0 通用干断快接头              | `0.1.0` | `behavior`, `geometry`, `liberty`, `specification`, `symbol` |          2 |
| `orv3-bbu-shelf-15kw`             | OCP ORv3 机柜级 BBU 备电框 (15 kW)           | `0.1.0` | `behavior`, `geometry`, `liberty`, `specification`, `symbol` |          2 |
| `orv3-bmqc-blind-mate-coupler`    | OCP ORv3 BMQC 盲插快接头 (Rev 1.0)           | `0.1.0` | `behavior`, `geometry`, `liberty`, `specification`, `symbol` |          2 |
| `orv3-busbar-48v-hpr`             | OCP ORv3 HPR 48V/50V 盲插直流母排 (3000A)    | `0.1.0` | `behavior`, `geometry`, `liberty`, `specification`, `symbol` |          3 |
| `orv3-frame-48ou`                 | OCP ORv3 标准机柜框架 (21" / 48OU)           | `0.1.0` | `behavior`, `geometry`, `liberty`, `specification`, `symbol` |          5 |
| `orv3-hpr-frame-48ou`             | OCP ORv3 HPR 高密液冷机柜框架 (48OU)         | `0.1.0` | `behavior`, `geometry`, `liberty`, `specification`, `symbol` |          6 |
| `orv3-hpr-v2-power-shelf-72kw`    | OCP ORv3 HPR V2 72 kW 电源框 (6x12 kW)       | `0.1.0` | `behavior`, `geometry`, `liberty`, `specification`, `symbol` |          4 |
| `orv3-power-shelf-33kw`           | OCP ORv3 33 kW 电源框 (6x5.5 kW PSU)         | `0.1.0` | `behavior`, `geometry`, `liberty`, `specification`, `symbol` |          4 |
| `orv3-rack-manifold-bmqc`         | OCP ACS 机柜液冷盲插歧管 (DN32 / BMQC)       | `0.1.0` | `behavior`, `geometry`, `liberty`, `specification`, `symbol` |          5 |

## `aidc-vendor-pdk` 多视图标准单元目录（15 族）

以下标准单元全部依据公开厂商参考架构、技术目录与国际标准标定，`.lib` 性能表标注 `calibrated-reference` 并带越界 `indeterminate` 拦截；不可替代中标厂家项目实测与商务选型单。

| 模块标识                               | 设备与标准单元名称                                              | 版本    | 多视图资产                                                   | 绑定端口数 |
| :------------------------------------- | :-------------------------------------------------------------- | :------ | :----------------------------------------------------------- | ---------: |
| `bac-fxv-1218-cooling-tower`           | BAC FXV-1218 闭式冷却塔 (单格 1400 kW 级)                       | `0.1.0` | `behavior`, `geometry`, `liberty`, `specification`, `symbol` |          5 |
| `cummins-c2750d5-genset`               | Cummins C2750 D5 备用柴油发电机组 (2750 kVA / 2200 kW)          | `0.1.0` | `behavior`, `geometry`, `liberty`, `specification`, `symbol` |          7 |
| `grundfos-nk150-250-pump`              | Grundfos NK 150-250/242 变频卧式端吸离心水泵 (22 kW / 350 m3/h) | `0.1.0` | `behavior`, `geometry`, `liberty`, `specification`, `symbol` |          4 |
| `nvidia-gb300-dual-su-pod`             | NVIDIA GB300 NVL72 双机柜算力宏单元 Pod (144 GPUs / Dual-Plane) | `0.1.0` | `behavior`, `geometry`, `liberty`, `specification`, `symbol` |          9 |
| `nvidia-gb300-nvl72-rack`              | NVIDIA GB300 NVL72 液冷超节点整机柜 (1 SU)                      | `0.1.0` | `behavior`, `geometry`, `liberty`, `specification`, `symbol` |         11 |
| `nvidia-quantum-x800-q3450-switch`     | NVIDIA Quantum-X800 Q3450-LD 144x800G InfiniBand 交换机         | `0.1.0` | `behavior`, `geometry`, `liberty`, `specification`, `symbol` |          5 |
| `nvidia-sn2201-oob-switch`             | NVIDIA Spectrum SN2201 48口 1GbE 带外管理交换机                 | `0.1.0` | `behavior`, `geometry`, `liberty`, `specification`, `symbol` |          6 |
| `nvidia-sn5610-switch`                 | NVIDIA Spectrum-4 SN5610 800GbE 64口 AI 交换机                  | `0.1.0` | `behavior`, `geometry`, `liberty`, `specification`, `symbol` |          8 |
| `nvidia-sn6800-cpo-switch`             | NVIDIA Spectrum-X SN6800 CPO 512x800G 硅光交换机                | `0.1.0` | `behavior`, `geometry`, `liberty`, `specification`, `symbol` |          5 |
| `nvidia-vera-rubin-nvl72-rack`         | NVIDIA Vera Rubin NVL72 全液冷超节点机柜 (2026)                 | `0.1.0` | `behavior`, `geometry`, `liberty`, `specification`, `symbol` |          6 |
| `schneider-canalis-ktc1600-busway`     | Schneider Electric Canalis KTC 1600A 铜导体高密母线槽 (3L+N+PE) | `0.1.0` | `behavior`, `geometry`, `liberty`, `specification`, `symbol` |          5 |
| `schneider-galaxy-vl-500kw-ups`        | Schneider Electric Galaxy VL 500 kW 模块化 UPS                  | `0.1.0` | `behavior`, `geometry`, `liberty`, `specification`, `symbol` |          6 |
| `schneider-trihal-2500kva-transformer` | Schneider Electric Trihal 2500 kVA 浇注式干式变压器 (EU Tier 2) | `0.1.0` | `behavior`, `geometry`, `liberty`, `specification`, `symbol` |          5 |
| `vertiv-liebert-xdu1350-cdu`           | Vertiv Liebert XDU 1350 液-液冷却分配单元 (1368 kW)             | `0.1.0` | `behavior`, `geometry`, `liberty`, `specification`, `symbol` |          6 |
| `york-yz-600rt-chiller`                | YORK YZ 磁悬浮变频离心式冷水机组 (600 RT / 2110 kW)             | `0.1.0` | `behavior`, `geometry`, `liberty`, `specification`, `symbol` |          5 |

使用 CLI 检视任意 PDK 模块的物理边界与 `.lib` 维度：

```bash
uv run --locked texsys sysda pdk-inspect packages/aidc-vendor-pdk/src/library/modules/vertiv-liebert-xdu1350-cdu
uv run --locked texsys sysda pdk-inspect packages/aidc-vendor-pdk/src/library/modules/nvidia-gb300-nvl72-rack
```
