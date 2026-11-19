# 领域规则检查

五个 Python 模块分别提供正交几何净宽、电源质量、水路连通性、热量守恒及蓄冷、新风量及夏季换气计算。领域算法使用显式工程单位。规范条号、适用条件、限值、引用及签核状态由使用方绑定。

## 构建入口

在项目中锁定 domain-rc 后，用命名目标声明 scope、上游依赖和输出。源文件位于项目源或资产目录；消费构建结果时显式写入 dependencies。示例在[机柜液冷接管](../../examples/domain-rc/texsys.toml)。

| 目标                           | scope 输入                                                               | 结果                                                     |
| ------------------------------ | ------------------------------------------------------------------------ | -------------------------------------------------------- |
| domain-rc:schematic-netlist    | schematic，领域原理接续 JSON                                             | 原理网表                                                 |
| domain-rc:diagram-netlist      | drawing，Texsys 原理图 JSON；selection，模型摘要、专业接口种类映射及范围 | 原理图中所选端口的网表                                   |
| domain-rc:physical-netlist     | layout，端口布置 JSON 或展平的静态米制 USD                               | 物理网表、来源摘要和未决端点                             |
| domain-rc:lvs                  | schematic_netlist、physical_netlist                                      | 缺接、多接、端口身份差异和无法判定项                     |
| domain-rc:rack-heat-allocation | power，逐设备运行功率表；rejection，逐设备散热分配表                     | 同一工况下各设备的功率、空气侧与液侧等散热量、残差和缺项 |

端口交换格式见[JSON Schema](assets/netlist-contract.json)。USD 适配器从默认 Prim 读取 schema_version、scope、domain、baseline、frame、complete。端口 Prim 使用 rcRole=port、identity、instance 和 interface；其局部原点经过世界变换后给出配接点。路由采用一条 linear BasisCurves，并标记 rcRole=route 和 identity。每端可使用 startPort / endPort 显式端接，或使用带 start / end 前缀的 Joint、Interface、ToleranceM 声明点配接。多个候选保留为未决。[输入场景](../../examples/domain-rc/assets/hydraulic.usda)

规则配置的 rc.conditions 按条列出 left、relation、right 和可选 tolerance。fact 引用本次已校核来源的观测量，parameter 引用同一规则的参数。支持 minimum、maximum、above、below、within 和 equals。缺观测量为无法判定，缺配置参数为输入错误。已知违例优先，on_violation 可指定无法判定，例如共路证据不足以证明物理独立。

从主仓根目录运行：

```bash
uv run --locked texsys lock -p examples/domain-rc --check
uv run --locked texsys build -p examples/domain-rc
uv run --locked texsys package test domain-rc -p examples/domain-rc
```
