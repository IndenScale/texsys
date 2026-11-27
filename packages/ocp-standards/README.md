# `ocp-standards`：OCP 可执行规范库与合规校核规则包

本能力包将 **OCP（Open Compute Project）** 核心工程约束数字化为带条款编号与定量限值的可执行规则集，与国标 `texsys-gb50174-2017` 并行接入消费工程。

## 规则域覆盖（26 条可执行规则）

1. **ORv3 机械与净距（`orv3_rack_mechanical`）**：`OCP-ORV3-MECH-001..004`（600 mm 宽、21 英寸 / 48 mm OU 模数、1600/1800 kg 静载与楼板荷载、前后 1.2 m 与顶部 0.6 m 净距）。
2. **ORv3 电源框与直流母排（`orv3_power_shelf_busbar`）**：`OCP-ORV3-PWR-001..004`（48–51 V DC 及 `OCP-ORv3-HPR-54V` 54 V 母排窗口、电源框 N+1 冗余、母线压降 ≤ 2.5%、BBU 续航 ≥ 90 s）。
3. **ORv3 HPR V2、Mt. Diablo ±400V/800V DC 与 EDPp（`orv3_hpr_v2_and_hvdc`）**：`OCP-HPRV2-PWR-001`（稳态阻性负载 + 差分探头 + ≥ 20 MHz 限带宽条件下严格 `< 500 mVpp` 纹波）、`OCP-MTDIABLO-001..002`（Mt. Diablo v1.0.0 Table 4 空载 ±410 V / 满载 ±400 V 严格 ±0.5% 窗口、接地与 ≤ 3.0 ms 暂态整定）、`OCP-NV-EDPP-001`（NVIDIA EDPp 母线裕度与功率平滑）。
4. **OCP ACS 直接液冷与两相冷却（`acs_liquid_cooling`）**：`OCP-LC-THM-001..002`、`OCP-LC-HYD-001..002`、`OCP-LC-CDU-001..002`、`OCP-LC-COUPLER-001`、`OCP-LC-CHEM-001`、`OCP-LC-FLUSH-001`、`OCP-LC-TWOPHASE-001`（区分工作流量需求与厂商最大流量能力、分离 UQD04 v2 `6.44 L/min` / `689 kPa(g)` 与 ORv3 BMQC `9.0 L/min` / `344.7 kPa(g)`、水化学与氯离子 `< 25 ppm`、返工后 ≥ 8 倍容积冲洗与 `< 5 NTU`、两相流 CHF 裕度）。
5. **OCP DCF 互操作与来源治理（`dcf_facility_readiness`）**：`OCP-DCF-001..004`（衍生厂商单元对 `@ocp-pdk` 的端口兼容性、PUE 与 OCP Ready 门禁/计量边界、缺失依据或未举证的 `compliance_profiles` 返回 `indeterminate`）。

## 使用入口

```bash
uv run --locked texsys check -p examples/nvidia-gb300-ai-factory
uv run --locked texsys build --target ocp:compliance-report -p examples/nvidia-gb300-ai-factory
uv run --locked texsys check -p examples/aidc-6domain-signoff
```
