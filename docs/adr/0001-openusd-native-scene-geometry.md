# ADR-0001：采用 OpenUSD 与 USD BRep 作为原生场景和几何技术栈

- 状态：提议（Proposed）。在下方"生效前置条件"全部满足后转为已接受。
- 日期：2026-11-03
- 取代：无
- 被取代：无

## 背景

texsys 需要连接 SDL 的工程语义、部件实例、空间布局、几何资产、场景生成和几何评价。如果分别自研场景图、几何内核和原生几何格式，将产生巨大的研发与验证成本，也会把资源从 SDL、SysDA 和设计闭环转移到成熟基础设施的重复建设上。

OpenUSD 已提供场景层级、资产引用、Layer、Variant、Payload 和场景合成能力。NVIDIA 于 2026 年 10 月以 Apache 2.0 许可公开 USD BRep，提供 SMLib 几何内核、C++／Python API，以及 OpenUSD 中的 `BrepArray` 精确 B-rep 表示，使场景合成与精确几何有机会进入同一个开放技术栈。

SDL 与场景几何仍有不同职责：SDL 表达设计意图、Port、Connection、Net、自由度、约束和证据语义；OpenUSD 表达解析后的场景与几何资产。前者不能因采用后者而失去独立的语言标准地位。

## 决策

1. **texsys 以 OpenUSD 作为原生场景与几何资产表示。** 场景组织与合成优先使用 USD Stage、Prim、Layer、Reference、Payload 和 Variant 等现有机制。
2. **texsys 以 USD BRep／SMLib 作为默认精确几何内核。** 精确 B-rep 使用 `omniSolid` Schema 定义的 `BrepArray` 表示，几何创建、编辑、验证、修复和三角化优先使用同一主链路。
3. **当前范围内不再自研平行的场景 IR、几何内核或私有原生几何格式。** 研发资源优先投入 SDL、SysDA、设计评价、自动化闭环和资产治理。
4. **SDL 保持为权威工程语义标准。** OpenUSD 是 SDL 编译、解析和驱动的原生场景与几何表示，不取代 SDL，也不要求把全部工程语义压入 USD 自定义属性。
5. **Mesh、Voxel、SDF 等表示继续受到支持。** 它们作为 USD 场景中的表示、派生资产或类型化外部资产接受统一管理；采用 B-rep 不意味着所有几何都必须转换为 B-rep。
6. **保留薄内核调用边界。** 该边界用于版本隔离、诊断、验证和回归测试，不要求同时维护多个场景或几何后端。

## 适用范围与生效前置条件

本决策当前只覆盖**暖通冷启动**所需的能力：原理图拓扑、设备粗粒度布置、散热／通风／结露的近似环境评价。不承诺制造级精确几何、大规模装配或跨专业协同。范围定义见 [当前范围](../../docs/scope.md)。

在以下条件全部满足前，本决策保持**提议**状态；满足后另提一份简短复审记录，再转为已接受：

1. 完成最小 spike 并留下可重跑用例：B-rep 创建、布尔、测量、三角化、USD 往返；
2. 记录每次操作的结果状态与失败原因，证明"返回成功"与"结果正确"可区分；
3. 给出 SDL 身份与 USD 路径的映射草案（见 [OQ-5](../../docs/open-questions.md)）；
4. 在目标开发平台上验证二进制分发与版本锁定可行。

若 spike 结果表明暖通精度下无法获得稳定度量，应重新评估是否需要在冷启动阶段引入精确 B-rep，而不是维持一个未经验证的默认内核。

## 备选方案

### 完全自研场景和几何层

不采用。研发和长期验证成本过高，并会形成与现有生态隔离的私有基础设施。

### OpenUSD 仅作为导出后端

不采用。只能获得交换能力，无法统一原生场景、精确几何、派生资产和增量更新。

### 以 OpenUSD 同时取代 SDL

不采用。通用场景图不能替代 SDL 的设计依据、连接网络、自由度、约束和证据语义。

### 维持多个等价场景与几何后端

当前不采用。项目早期不为抽象而维护多套实现；主链路统一为 OpenUSD＋USD BRep，薄适配边界仅承担工程隔离和验证职责。

## 后果

### 收益

- 避免重复建设场景合成和精确几何基础设施。
- 场景层级、实例、精确 B-rep 和派生几何可以进入统一资产体系。
- 利用 Apache 2.0 开源实现及 OpenUSD 生态。
- SDL 与几何场景之间形成明确的权威语义和原生表示分工。

### 代价与风险

- `BrepArray` 是 `omniSolid` Schema 扩展，不能假设所有 vanilla OpenUSD 工具都理解精确 B-rep。
- USD BRep 公开版本仍较早期，官方已知问题涉及几何修复、测量、三角化和格式转换；这些问题会影响 SysDA 的证据可信性。
- 上游目前不接受外部代码贡献，补丁、版本升级和长期治理需要持续评估。
- OpenUSD、Schema 插件和内核增加了二进制分发、平台兼容和版本锁定复杂度。
- SDL 身份与 USD Prim Path、Layout 与 Layer／Variant 之间需要明确且稳定的映射规范。

## 验证与复审

主链路必须建立覆盖以下能力的标准回归测试集：

- B-rep 创建、布尔、修复、测量和三角化；
- USD 导入、导出及往返转换；
- SDL 身份与 USD 场景对象的稳定映射；
- 多候选 Layout 和增量更新；
- 跨平台结果差异、确定性和失败状态；
- 几何结果验证，而不是仅检查操作是否返回成功。

锁文件与证据清单应记录 OpenUSD、Schema、内核、转换器版本以及关键容差和参数。对于可能静默产生无效结果的操作，必须执行独立几何验证。

本决策不要求因单个缺陷立即增加第二后端，但出现以下情况时应重新审议：

- 上游许可、治理或维护模式发生实质变化；
- 关键几何缺陷长期无法隔离或验证；
- 目标平台或分发形态无法得到支持；
- Schema 演化破坏资产长期可读性和迁移能力；
- 主链路无法满足关键工程任务的正确性或可复现性要求。

## 参考资料

- [NVIDIA-Omniverse/usd-brep](https://github.com/NVIDIA-Omniverse/usd-brep)
- [USD BRep 已知问题](https://github.com/NVIDIA-Omniverse/usd-brep/blob/main/KNOWN_ISSUES.md)
- [USD BRep 变更记录](https://github.com/NVIDIA-Omniverse/usd-brep/blob/main/CHANGELOG.md)

## Spike 复审记录（2026-12-11）

### 运行环境探测结论

本次复审在工作区执行 `probe_brep_runtime()` 实测：

- `pxr`（`usd-core`）可用，支持真实 `Usd.Stage`、`BrepArray` Prim、自定义属性、`VariantSet` 与 `SubLayer` 合成读写；
- 原生 `NVIDIA-Omniverse/usd-brep`（`usd_brep` / `smlib` / `omniSolid BrepArray` Schema 插件）当前尚未在本地或目标构建环境中安装注册；
- 因此，**生效前置条件第 4 条（目标开发平台二进制分发与版本锁定）尚未满足**，本 ADR 继续保持**提议（Proposed）**状态，不越级转为已接受。

### 已落地的薄适配边界与 Spike 验证证据

1. **薄适配边界与禁止静默回退**：在 [geometry.py](../../src/texsys/geometry.py) 与 [usd_brep.py](../../src/texsys/usd_brep.py) 建立 `BrepBackend`、`NativeUsdBrepBackend` 与 `ReferenceBrepBackend`。当原生 `usd_brep` 缺失时，`select_brep_backend()` 默认返回 `NativeUsdBrepBackend` 并以严格 4 态确定性返回 `status="indeterminate"` 与 `error_code="BREP-BACKEND-UNAVAILABLE"`，严禁静默回退为拉伸 `unit_brep_cube.usda`。
2. **宣传网格与工程精确 B-rep 隔离**：所有工程接口强制校验 `representation == "engineering_brep"`（USD 属性 `texsys:representation`）；遇到 OpenSCAD／Cycles 离散宣传网格（`representation="promo_mesh"`）一律拒绝并报告 `BREP-PROVENANCE-MISMATCH`（`status="error"`），未标记来源一律返回 `status="indeterminate"`。
3. **API 成功与几何拓扑合法显式分离**：`BrepOperationResult` 严格区分 `status`（`pass` / `fail` / `error` / `indeterminate`）、`api_ok` 与 `topology_valid`。`validate_brep_solid_topology()` 独立核验水密性、2-流形半边配对、法向一致绕序与严格正体积，并在 [test_usd_brep_spike.py](../../tests/test_usd_brep_spike.py) 中验证了开壳、反绕序、非流形边、空布尔交集及磁盘截断 `.usda` 等 `api_ok=True, topology_valid=False` 反例（`BREP-TOPOLOGY-INVALID`）。
4. **可重跑精确多面体 B-rep + OpenUSD 往返 Spike**：`ReferenceBrepBackend` 覆盖长方体／圆柱／开孔实体创建、3D BSP 布尔（并／差／交，含 T-junction 缝合）、精确体积与三维最小欧氏距离测量、水密三角化及真实 `pxr.Usd` `.usda` 往返导入导出。
5. **OQ-5 身份映射规范冻结**：实现 `SdlUsdIdentityMap`、`encode_sdl_token` / `decode_sdl_token`、`texsys:identity` 稳定锚点、`layoutCandidate` `VariantSet` 多候选切换以及 `author_override_sublayer()` 非破坏性 USD `SubLayer` 叠加，并在测试中证明 USD Prim 重命名与层级移动下 SDL 身份追溯不漂移，重复身份冲突报 `BREP-IDENTITY-DRIFT`。

### 后续转正门槛

待在目标开发平台完成 `usd_brep` / `smlib` 二进制构建、锁文件固化与原生端到端 Spike 实测通过后，再另附复审记录将本 ADR 状态更新为已接受。
