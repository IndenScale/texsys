# ADR-0044：工程能力包拓扑收敛与标准单元归位

- 状态：已接受
- 日期：2026-12-09
- 取代：无
- 被取代：无
- 关联交互决策：无
- 受影响规范：`packages/README.md`、`docs/package-management.md`、`spec/build/03-system-schematic.md`

## 背景

早期阶段为逐项验证能力包锁定、原理图投影、ELK 布局后端、图框组合及暖通动态求解，仓库按实现切片在 `packages/` 下拆分出 27 个子包。随着运行时公共契约按 [ADR-0043](0043-canonical-runtime-contracts.md) 收口、主线按 [ADR-0039](0039-industrial-complex-sysda-paradigm-and-short-term-aidc-focus.md) 聚焦 AIDC 跨专业工程闭环，原有包粒度暴露出三类结构性摩擦：

1. **同一专业与同一投影底座过度切碎。** 通用二维绘图被拆为 `diagram`、`diagram-elk` 与 `sheet` 三个包；暖通专业除部件包 `hvac-equipment` 外，又按内部职责拆为 `hvac-linter`、`hvac-formatter`、`hvac-checks`、`hvac-bom`、`hvac-diagram`、`hvac-graphics` 与 `hvac-dynamics` 七个微型能力包（部分包不足百行代码）。消费项目在 `texsys.toml` 中需重复声明并锁定同一专业的多个碎片包。
2. **通用标准单元滞留在下游参考设计包。** 具备公开参考 `.lib` 性能表的通用标准单元 `water-cooled-chiller` 与 `ups-module` 存放在 `datacenter-reference` 包内，导致未声明依赖 `datacenter-reference` 的上游 `datacenter` 协同仿真通过仓库相对路径跨包读取参考设计资产，违背 [ADR-0025](0025-package-component-ide-boundaries.md) 的显式依赖闭包原则。
3. **工作区清单与目录索引漂移。** 根 `pyproject.toml` 的开发依赖组、`[tool.uv.sources]` 与 `packages/README.md` 未完整覆盖全部工作区包，容易在同进程测试或全新环境同步时引发隐式偏差。

## 决策

1. **坚守三条既有架构红线。**
   - `src/texsys` 核心继续保持领域中立，不吸纳专业对象、物理公式或专业图元（[ADR-0039](0039-industrial-complex-sysda-paradigm-and-short-term-aidc-focus.md)）。
   - Tex Studio 界面扩展（`studio-hvac`、`studio-rack-planner`）继续通过 `texsys.studio` 独立加载，不进入项目工程依赖闭包（[ADR-0025](0025-package-component-ide-boundaries.md)）。
   - 声明 `package.exports.components` 的部件包（`kind = "component"`）与纯规则／求解／投影能力包（`kind = "capability"`）保持分离，确保仅导入能力包时不向部件库注入额外器件节点（[ADR-0025](0025-package-component-ide-boundaries.md)）。
2. **通用二维投影与图页底座三合一为 `diagram`。**
   - 将 `diagram`、`diagram-elk` 与 `sheet` 合并为单一通用能力包 `diagram`（分发名 `texsys-diagram`，Python 模块 `texsys_diagram`）。
   - 原 ELK 布局适配与锁定校验归入 `texsys_diagram.elk`，原图框、标题栏与工程图页编译器归入 `texsys_diagram.sheet`，继续暴露 `sheet:compose` 命名构建目标。移除独立包 `diagram-elk` 与 `sheet`，不保留空壳转发包。
3. **暖通七个能力包合一为 `hvac`，保留独立部件包 `hvac-equipment`。**
   - 将 `hvac-linter`、`hvac-formatter`、`hvac-checks`、`hvac-bom`、`hvac-diagram`、`hvac-graphics` 与 `hvac-dynamics` 合并为单一暖通能力包 `hvac`（分发名 `texsys-hvac`，Python 模块 `texsys_hvac`，`kind = "capability"`）。
   - 合并后的 `hvac` 统一注册 `hvac:equipment-projection`、`hvac:design-checks`、`hvac:equipment-bom`、`hvac:equipment-bom-diff`、`hvac:physical-model`、`hvac:system-schematic` 与 `hvac:system-topology` 构建目标，以及既有工程变更适配器和动态工况 `evaluate` 入口。移除上述七个旧目录，不保留旧包名兼容层。
4. **通用标定标准单元归位至上游专业部件包。**
   - 将通用水冷冷水机组标准单元 `water-cooled-chiller` 迁入 `hvac-equipment`（`@hvac-equipment/library/modules/water-cooled-chiller/...`），将通用双变换模块化 UPS 标准单元 `ups-module` 迁入 `electrical`（`@electrical/library/modules/ups-module/...`）。
   - `datacenter` 与 `datacenter-reference` 均通过已声明的上游专业部件包引用上述标准单元，消除跨包越界路径读取。
5. **工作区包清单与索引强一致。**
   - 收敛后 `packages/` 共保留 19 个工作区包（17 个工程设计／能力包与 2 个 Studio 界面插件），全部在根 `pyproject.toml` 与 `packages/README.md` 中完整登记，并由自动化测试守护清单一致性。

## 备选方案

- **将 `hvac-equipment` 一并并入 `hvac`（8 合 1）。** 未采用。并入后 `hvac` 必须变为 `kind = "component"`，仅需水力求解或设计校核而无需暖通标准器件族的消费项目将被迫导入部件导出，违背 ADR-0025 关于能力包与部件包显式区分的验收约束。
- **保留旧微型包作为转发兼容壳。** 未采用。转发壳会继续膨胀依赖锁文件、注册表发布产物与模块所有权映射，违背仓库“直接迁移并更新消费锁、不留僵尸兼容层”的一贯纪律。
- **将 `spatial`、`architecture`、`structure`、`electrical`、`plumbing`、`fire-protection` 全部合并为单一大包。** 未采用。上述目录对应真实工程专业分工及 `@<package>/library/...` 标准引用命名空间，当前体量适中且依赖有向无环；过度揉合会模糊跨专业接口边界。

## 后果

- **收益：** `packages/` 减少 8 个碎片化分发包；暖通与出图示例的 `texsys.toml` 依赖声明大幅简化；消除了 `datacenter` 对 `datacenter-reference` 的隐式越界读取；工作区包索引与锁文件维护成本显著下降。
- **代价与迁移：** 仓库内引用旧包名的示例、锁文件、注册表发布脚本、TypeScript 检查路径与文档需一次性同步更新并重新执行 `texsys lock`。已接受的历史 ADR 原文保持不变，仅通过索引注明包边界由本 ADR 收敛。

## 验证与复审

- 所有公开示例与内置包通过 `texsys lock --check`、`texsys check`、`texsys format --check` 及目标构建回归。
- 包平台发布与双消费项目隔离脚本 `tools/verify_package_platform.py`、只读注册表发布脚本、TypeScript 严格类型检查、Studio 构建打包及全量 `pytest` 全部通过。
- 新增自动化契约断言：校验 `packages/*` 目录、根 `pyproject.toml` 工作区依赖与 `packages/README.md` 登记项一致。
- 若未来某专业包内部求解器引入重型可选外部运行库导致轻量规则消费者受阻，再按真实运行环境边界评估是否拆分独立求解器适配包。

## 参考资料

- [ADR-0016](0016-compose-bom-from-neutral-kernel-and-discipline-contracts.md)
- [ADR-0017](0017-schematic-projection-symbol-resolution-and-rendering.md)
- [ADR-0020](0020-python-physics-and-typescript-engineering-graphics.md)
- [ADR-0025](0025-package-component-ide-boundaries.md)
- [ADR-0030](0030-independent-sheet-components-and-content.md)
- [ADR-0039](0039-industrial-complex-sysda-paradigm-and-short-term-aidc-focus.md)
- [ADR-0043](0043-canonical-runtime-contracts.md)
