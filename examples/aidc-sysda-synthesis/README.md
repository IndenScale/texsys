# AIDC 双循环综合与灰盒动态签核示例

本示例演示面向 100 kW 级液冷智算集群的 **SysDA 快/慢双循环综合与签核链路**：

1. **RTL 顶层意图**（`src/aidc.intent.json`）：声明 48 台 100 kW 液冷超节点机柜、8 柜超节点互连拓扑、4.8 m 铜缆直连时延/距离红线、用地红线、承重上限与目标 PUE。
2. **快循环综合与帕累托 P&R**：自动遍历行布局、通道宽、端部/列间 CDU 布置、TCS 管径、蓄冷罐容积与 FWS 供水温度组合，结合铜缆超距换光模块成本、液冷与母排 PEX 寄生提取及官方多维 `.lib` 标定性能表，秒级筛出三维帕累托前沿（CAPEX / PUE / 占地）。
3. **慢循环灰盒动态签核**：将帕累托前沿 Top-K 方案连同 PEX 提取储水量与管网阻力自动注入多灰盒动态联合仿真，执行算力阶跃、10 s 市电闪断穿越及单台 CDU 退出抗振荡验证，自动剔除“静态帕累托最优但动态故障穿越失守”的脆弱方案。

## 运行方式

```bash
uv run --locked texsys sysda synthesize examples/aidc-sysda-synthesis/src/aidc.intent.json
```

构建产物输出至 `examples/aidc-sysda-synthesis/build/sysda/`，包含 `dual-loop-report.json`、`dual-loop-report.md`、`pareto-and-signoff.svg` 与 `recommended-layout.usda`。
