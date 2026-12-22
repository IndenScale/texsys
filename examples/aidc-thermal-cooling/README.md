# AIDC 风液混合传热与液冷全链路示例 (`aidc-thermal-cooling`)

本示例贯通从直接芯片微通道冷板、盲插快换 UQD/BMQC、18 支路并联机柜歧管、25 μm 精密滤网、2 MW 板换 CDU、预制绝热管网与蓄冷缓冲罐，到绝热干冷器、闭式冷却塔、磁悬浮冷机与机房末端 CRAH 的全链路风液耦合工程闭环（L0–L2 `CoolProp` + `pandapipes` + 水锤 MOC + `IFC4X3`/OCCT，L3 `NGSolve` 冷板共轭传热/热应力 + `OpenFOAM` 3D 机房气流组织 CFD）。

## 常用命令

```bash
uv run --locked texsys check -p examples/aidc-thermal-cooling
uv run --locked texsys thermal check examples/aidc-thermal-cooling --l3-cfd
uv run --locked texsys thermal build examples/aidc-thermal-cooling --output build/thermal
```
