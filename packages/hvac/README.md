# 暖通工程能力包（`hvac`）

本包按 [ADR-0044](../../docs/adr/0025-package-component-ide-boundaries.md) 将暖通专业的静态规则、格式化、设计校核、目标 BOM、TypeScript/React 工程图元、系统图／原理图投影以及准稳态水力与集总热动态求解收敛为单一能力包（`kind = "capability"`）。暖通标准器件族与三维几何保留在独立部件包 `hvac-equipment`（`kind = "component"`）中，遵守 [ADR-0025](../../docs/adr/0025-package-component-ide-boundaries.md) 的部件包与能力包分离边界。

## 子模块与构建目标

- **静态检查与格式化（`texsys_hvac.linter` / `texsys_hvac.formatter`）**：检查 `src/hvac.json` 结构与引用一致性，提供确定性格式化及 `hvac:equipment-projection` 目标。
- **设计校核与冻结资料审查（`texsys_hvac.checks`）**：提供 `hvac:design-checks` 构建目标（容量余量、通风温升、露点余量）与 `hvac:reference-capacity` 工程变更适配器；缺少真实性能证据时保持 `indeterminate`。
- **目标物料清单（`texsys_hvac.bom`）**：与通用 `bom` 内核组合提供 `hvac:equipment-bom`、`hvac:equipment-bom-diff` 及 `hvac-check-bom` 校验入口。
- **工程图元与系统图／原理图（`texsys_hvac.graphics` / `texsys_hvac.diagram`）**：维护 TypeScript 参数化暖通图元与通用 `diagram` 投影契约，提供 `hvac:system-schematic` 与 `hvac:system-topology` 目标，输出自包含 SVG、离线交互 HTML、draw.io XML 与检查报告。
- **水力与集总热动态（`texsys_hvac.dynamics`）**：提供 `hvac:physical-model` 目标、`hvac:capacity-change` 工程变更适配器及 `scipy`／`openmodelica` 双后端动态工况求解，支持设施水（FWS）、技术冷却水（TCS）、风道阻力与机房热穿越模型。

## 适用范围与运行边界

SciPy 为显式声明的 Python 运行依赖。原理图构建使用 Bun。在源码根目录执行 `bun --bun install --frozen-lockfile --ignore-scripts`。程序只从本工作区读取摘要匹配的 React、Scheduler 和 ELK，文案与图元均在本包内。OpenModelica 后端依赖外部 `omc` 二进制配置，包同步不自动安装上述外部运行工具。冷机定 COP、泵定效率与等效冷却塔 UA 等近似假设不因安装本包而升级为厂家实测依据。

## 发布与包内参考测试

`tests/test_reference_checks.py` 与 `tests/test_reference_physics.py` 随发布归档一同分发，覆盖容量／通风／露点正反例、泵—阻力解析平衡、Poiseuille 极限、反向流动、全闭阀及集总冷却指数解析解。

```bash
uv run --locked texsys package publish packages/hvac --registry build/package-registry
uv run --locked texsys package test hvac -p examples/hvac-dynamic-station
```

包测试通过仅验证能力实现本身，不替代消费项目的工况校核与工程责任签核。
