# `aidc-vendor-pdk`：基于厂商公开资料标定的 AIDC 全链路多视图 PDK 标准单元库

本能力包落实 [ADR-0039](../../docs/adr/0039-industrial-complex-sysda-paradigm-and-short-term-aidc-focus.md) 的近期聚焦策略，依据各厂商公开发布的参考架构、产品目录、工程指南与能源认证数据（严格遵守公开资料使用边界，不纳入受保密限制的闭源源码或私有选型软件逆向数据），建成覆盖 **“表后燃机 / 备用柴发 / 电网级 Megapack 储能 → 中压配电 / UPS / 母线槽 → NVIDIA GB200/GB300/Vera Rubin 与 Supermicro 4U H100/H200/B200 DLC 超节点及 800G 交换机 → 4U/列间 CDU / Carrier 30XV 500T 风冷冷机 / YORK 磁悬浮 / Liebert CW 精密空调 / 闭式冷却塔”** 全链路的 **26 个**多视图标准单元（`calibrated-reference`）。

## 厂商公开资料标准单元清单（26 个）

### 一、 算力与高速网络层（IT / Interconnect）

| 模块目录                           | 设备 / 宏单元名称                                         | 公开资料出处                                                                                           | 关键标定参数                                                                                                                                                      |
| :--------------------------------- | :-------------------------------------------------------- | :----------------------------------------------------------------------------------------------------- | :---------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `nvidia-gb300-nvl72-rack`          | NVIDIA GB300 NVL72 液冷超节点整机柜（1 SU）               | `NVIDIA NVL72 AI Factory Enterprise RA`（2026-03）公开参考架构、`DGX GB` 用户指南及 OEM 公开直冷选型表 | 600×1068×2495 mm，1,497 kg，标称 142 kW（EDPp 155 kW / 母排建议 192 kW），90% 液冷 / 10% 风冷，25–45 °C 供液 59–177 L/min 与 15.86–126.86 kPa 压降曲线            |
| `nvidia-vera-rubin-nvl72-rack`     | NVIDIA DGX Vera Rubin NVL72 机柜（`DGX-VR200-NVL72`）     | `NVIDIA DGX Vera Rubin NVL72 Hardware User Guide`（2026）与 NVIDIA EDPp 公开参考架构                   | 600×1200×2495 mm，1,680 kg，三相交流双路馈入机柜内 `OCP-ORv3-HPR-54V`（54 V 内部母排），220 kW 稳态 / 265 kW EDPp（300 kW 母线配置），100% 温水液冷（ASHRAE W45） |
| `nvidia-sn5610-switch`             | NVIDIA Spectrum-4 SN5610 64口 800GbE 交换机               | NVIDIA SN5610 公开硬件手册与 Enterprise RA（2026-03）                                                  | 2U（438×775×88 mm），24.5 kg，64×800G OSFP（128×400G breakout），无源典型 920 W、满插有源光模块 1.944 kW                                                          |
| `nvidia-sn6800-cpo-switch`         | NVIDIA Spectrum-X Photonics SN6800-LD CPO 交换机          | NVIDIA Spectrum-X Photonics 公开规格（2026）                                                           | 409.6 Tbps 总带宽（128×1.6T / 512×800G，MMC-16 保偏接插件，64 路外置光源 ELSFP 模块，液冷直驱）                                                                   |
| `nvidia-quantum-x800-q3450-switch` | NVIDIA Quantum-X800 Q3450-LD 液冷 InfiniBand 交换机       | NVIDIA Quantum-X800 Q3450-LD 公开规格手册                                                              | 4U（438×840×175 mm），57.2 kg，115.2 Tbps，144×800G OSFP，约 3.1 kW 液冷散热                                                                                      |
| `nvidia-sn2201-oob-switch`         | NVIDIA Spectrum SN2201 48口 1GbE 带外交换机               | NVIDIA SN2201 公开硬件手册与 Enterprise RA（2026-03）                                                  | 1U（428×432×43.9 mm），7.41 kg，48×1GbE + 4×100G，94–100 W ATIS，1+1 冗余电源                                                                                     |
| `nvidia-gb300-dual-su-pod`         | NVIDIA GB300 NVL72 双机柜算力宏单元 Pod                   | NVIDIA Enterprise RA（2026-03）§2 Racks 144 GPUs                                                       | 2× GB300 NVL72 + 10× SN5610 + 2× SN2201（144 GPUs，34 条双平面 SDL 拓扑连接，约 298.5 kW）                                                                        |
| `nvidia-gb200-nvl72-rack`          | NVIDIA GB200 NVL72 液冷超节点整机柜（120 kW）             | NVIDIA GB200 NVL72 MGX 公开参考架构（OEM 选型规格）                                                    | 600×1200×2260 mm，1,360 kg，120 kW TDP，90% 液冷 / 10% 风冷，25–45 °C 供液 76–152 L/min 曲线                                                                      |
| `supermicro-4u-hgx-h100-dlc`       | Supermicro 4U Universal GPU DLC（8×HGX H100）             | Supermicro 4U Universal GPU DLC 公开规格书（CSE-GP403TS）                                              | 449×895×174 mm（4U），84.0 kg，10.5 kW（88% 冷板捕获），后置双 QDC 液冷快接头与 4×3000W 电源                                                                      |
| `supermicro-4u-hgx-h200-dlc`       | Supermicro 4U Universal GPU DLC（8×HGX H200）             | Supermicro SYS-421GE-TNHR2-LCC 公开规格书                                                              | 449×895×174 mm（4U），85.5 kg，11.5 kW（90% 液冷捕获，支持 45 °C 温水直冷）                                                                                       |
| `supermicro-4u-hgx-b200-dlc`       | Supermicro 4U HGX B200/B300 DLC-2（`SYS-421GE-NBRT-LCC`） | Supermicro `SYS-421GE-NBRT-LCC` 公开规格与 DLC-2 参考资料                                              | 449×895×174 mm（4U），87.0 kg，4×6600W Titanium，14.2 kW（95% DLC-2 液冷捕获，支持 45 °C 温水）                                                                   |
| `supermicro-48u-dlc2-rack`         | Supermicro 48U 液冷 AI 整机柜（8×4U + 250kW CDU）         | Supermicro 48U DLC-2 Rack 公开参考架构（800×1470×2260 mm）                                             | 800×1470×2260 mm，1,480 kg，125 kW 标称（含 4U 250 kW 内置 CDU、8×4U 节点与后置双立管 CDM）                                                                       |
| `nvidia-sn5600-switch`             | NVIDIA Spectrum-4 SN5600 64口 800G 交换机                 | NVIDIA Spectrum-4 SN5600 公开硬件用户手册                                                              | 2U（438×720×88 mm），23.5 kg，51.2 Tbps，64×800G OSFP，0.67–1.45 kW / 满配光模块 1.96 kW                                                                          |

### 二、 液冷与冷源层（TCS / FWS）

| 模块目录                        | 设备名称                                    | 公开资料出处                                                            | 关键标定参数                                                                                                                           |
| :------------------------------ | :------------------------------------------ | :---------------------------------------------------------------------- | :------------------------------------------------------------------------------------------------------------------------------------- |
| `vertiv-liebert-xdu1350-cdu`    | Vertiv Liebert XDU 1350 液-液 CDU           | Vertiv Liebert XDU 1350 公开规格书与 360AI 参考设计                     | 900×1243×2069 mm，干重 650 kg，DN100（4-inch）接口，1,368 kW @ 4.0 K ATD，N+1 双泵 1,200 L/min @ 244 kPa（上限 13.7 kW）               |
| `york-yz-600rt-chiller`         | YORK YZ 磁悬浮变频离心式冷水机组（600 RT）  | 约克 `YORK YZ` 公开工程指南与 `AHRI 550/590` 性能区间                   | 3900×2050×2550 mm，6,300/7,100 kg，2,110 kW，R-1233zd(E)（GWP≈1），抽管净距 3.9 m，三维 `(load, wet_bulb, chw_supply)` COP `.lib` 曲面 |
| `bac-fxv-1218-cooling-tower`    | BAC FXV-1218 闭式冷却塔（单格 1,400 kW 级） | `BAC FXV` 公开选型手册（18×12 ft、8 英寸接口）与 `CTI STD-201` 认证标准 | 5490×3660×3850 mm，干/湿重 6,100/10,800 kg，22.4 kW 三风机变频立方律、湿球迫近度与蒸发补水 `.lib` 表                                   |
| `grundfos-nk150-250-pump`       | Grundfos NK 150-250/242 变频端吸离心水泵    | Grundfos NK 150-250/242 1450 rpm 50 Hz 公开规格（EN 733 / ISO 5199）    | 1550×650×820 mm，355 kg，DN200 进 / DN150 出，22 kW 4 极，350 m³/h @ 15.0 m BEP 相似律 `(flow, speed)` H-Q-η-P2 `.lib` 表              |
| `carrier-30xv-500t-air-chiller` | Carrier AquaForce 30XV 500冷吨风冷螺杆冷机  | Carrier 30XV 500T 公开 IOM 与选型手册（13.40×2.26×2.52 m）              | 13400×2260×2520 mm，15,800 kg，1,760 kW（500 RT），20 只顶置轴流风机 + 双变频螺杆 + 15–45 °C 环温降容 `.lib` 表                        |
| `vertiv-liebert-cw-300kw-crah`  | Vertiv Liebert CW 300 kW 大型冷冻水 CRAH    | Vertiv Liebert CW 公开选型手册（2960×1120×2540 mm）                     | 2960×1120×2540 mm，1,260 kg，300 kW 显冷 @ 14 °C 冷水、39,500 CFM，3×EC 风机立方律与水流量 `.lib` 表                                   |

### 三、 供配电与备电层（MV / LV / Standby）

| 模块目录                               | 设备名称                                            | 公开资料出处                                                                               | 关键标定参数                                                                                                                    |
| :------------------------------------- | :-------------------------------------------------- | :----------------------------------------------------------------------------------------- | :------------------------------------------------------------------------------------------------------------------------------ |
| `schneider-galaxy-vl-500kw-ups`        | Schneider Electric Galaxy VL 500 kW 模块化 UPS      | Schneider Electric Galaxy VL 公开规格书 & ENERGY STAR 认证数据                             | 850×925×1970 mm，778 kg，Live Swap，双变换认证效率 96.3/97.1/97.2/97.2%、eConversion 98.9–99.5%                                 |
| `schneider-trihal-2500kva-transformer` | Schneider Electric Trihal 2500 kVA 浇注式干式变压器 | Schneider Electric Trihal 目录 & EU Regulation 2019/1783（EcoDesign Tier 2, IEC 60076-11） | IP31 2550×1500×2750 mm，6,200 kg，Dyn11，uk=6%，Tier 2 法定上限 P0=2,790 W / Pk(120 °C)=19,000 W 精确解析 `.lib` 表             |
| `schneider-canalis-ktc1600-busway`     | Schneider Electric Canalis KTC 1600A 铜导体母线槽   | Schneider Electric Canalis KTC 技术目录（DEBU024EN, 3L+N+PE）                              | 3000×244×164 mm（3 m 段），35 kg/m，R1(35 °C)=0.029 / X1=0.015 mΩ/m，Icw(1s)=65 kA / Ipk=143 kA，单位米压降与焦耳损耗 `.lib` 表 |
| `cummins-c2750d5-genset`               | Cummins C2750 D5 备用柴油发电机组（50 Hz）          | Cummins Power Generation C2750 D5 50 Hz 公开规格书                                         | 开架 5670×2305×2708 mm，干/湿重 18,549/19,145 kg，备用 2,750 kVA / 2,200 kW（QSK78-G9），25–100% 油耗 163/284/404/524 L/h       |
| `cat-3516e-3000kw-genset`              | Caterpillar 3516E 集装箱式柴油机组（60 Hz）         | Caterpillar 3516E 60 Hz 3,000 ekW 公开规格与 40ft 高箱尺寸                                 | 12192×2438×3950 mm，湿重 36,800 kg，备用 3,000 kW（60 Hz），底置油箱 + 顶置双消声器，25–100% 油耗 222–785 L/h                   |
| `solar-smt130-mobile-turbine`          | Solar Turbines SMT-130 移动燃气轮机（16.5 MW）      | Solar Turbines SMT-130 公开双挂车尺寸与 Titan 130 规格                                     | 27740×3050×5750 mm，总重 108,500 kg，16,500 kW 连续出力（60 Hz 天然气），40–100% 热耗与尾气温度 `.lib` 表                       |
| `tesla-megapack-2xl-bess`              | Tesla Megapack 2 XL 电网级储能系统（3.9 MWh）       | Tesla Megapack 2 XL 公开工程规格书（2h 构型）                                              | 8800×1650×2790 mm，38,100 kg，3.9 MWh / 1,927 kW，92.0% 往返效率，15–45 °C 环境热降容与辅冷 `.lib` 表                           |

## 与 `ocp-pdk` 的继承与定制边界

- **基于 `@ocp-pdk` 重建的单元**：`nvidia-gb300-nvl72-rack`（复合组合 `@ocp-pdk` 的 ORv3 HPR 机框、48V 母排、8×33 kW 电源框、BMQC 液冷歧管与 18×1OU 液冷托盘；NVLink 9× 交换托盘保留定制）、`nvidia-gb300-dual-su-pod`（经由机柜继承 OCP 底座）、`vertiv-liebert-xdu1350-cdu`（继承 `ocp-cdu-inrow-1mw`）、`schneider-canalis-ktc1600-busway`（继承 `ocp-busway-tap-ac`）。
- **保持厂商定制的单元**：非 OCP 机柜级规范的中压/冷源/交换器件（`york-yz-600rt-chiller`、`bac-fxv-1218-cooling-tower`、`grundfos-nk150-250-pump`、`schneider-galaxy-vl-500kw-ups`、`schneider-trihal-2500kva-transformer`、`cummins-c2750d5-genset`、`nvidia-sn5610-switch`、`nvidia-sn2201-oob-switch`）。

## 校验与检视入口

```bash
uv run --locked texsys check -p packages/aidc-vendor-pdk
uv run --locked texsys sysda pdk-inspect packages/aidc-vendor-pdk/src/library/modules/york-yz-600rt-chiller
uv run --locked texsys sysda pdk-inspect packages/aidc-vendor-pdk/src/library/modules/schneider-galaxy-vl-500kw-ups
uv run --locked texsys sysda pdk-inspect packages/aidc-vendor-pdk/src/library/modules/schneider-trihal-2500kva-transformer
uv run --locked texsys sysda pdk-inspect packages/aidc-vendor-pdk/src/library/modules/schneider-canalis-ktc1600-busway
uv run --locked texsys sysda pdk-inspect packages/aidc-vendor-pdk/src/library/modules/cummins-c2750d5-genset
uv run --locked python packages/aidc-vendor-pdk/tools/compile_scad_pdk.py
```

## 高精度 OpenSCAD 参数化 CAD 与 PBR 管线

- 共享机械 CAD 图元库位于 [cad/lib/](cad/lib/aidc_cad_primitives.scad)，包含倒角机箱、波纹集装箱壁板、倾角百叶、5 叶轴流风机+线网护罩、ANSI 法兰与蝶阀、无滴漏 UQD 快接头、半挂拖车轮轴与 H 型钢截面；
- 13 个核心算力/网络/液冷/供配电单元已在 `assets/model.scad` 中提供按 `PART` 材质分区的水密 Manifold OpenSCAD 源码，可通过 [compile_scad_pdk.py](tools/compile_scad_pdk.py) 一键经 `openscad --backend=Manifold` + Blender 5.1 编织为多材质 PBR GLB 资产（缓存至 `build/cad-cache/`）并用于 Cycles Metal GPU 渲染。

## 适用边界

- 所有多维 `.lib` 性能表均标注 `state = "calibrated-reference"` 与不确定度包络；查询超出厂商公开温度、功率因数或负载范围时默认返回 `indeterminate`，禁止静默外推。
- 本库参数取自厂商公开资料与公开国际标准（AHRI 550/590、ENERGY STAR、EU 2019/1783、IEC 60076-11），不替代中标厂商项目选型单、施工图复核或现场实测验收。
