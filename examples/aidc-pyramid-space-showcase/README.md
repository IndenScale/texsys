# AIDC 双排候选方案与投影复核

本例用于检验候选切换、近似计算和工程证据的边界。两排各 12 柜，每柜 135 kW。详见[现行规范](../../spec/engineering/13-candidate-projections.md)。[单排扩容](../aidc-row-study/README.md)另行验证。

三个候选均不满足必要条件。按清单计算，液冷承担 2851.2 kW，两台 CDU 合计 2700 kW，退出一台后只剩 1350 kW。每排 1620 kW IT 也超过 415 V、1580 A 三相母线的理想有功功率上界。另有排水出口与 1% 坡度相差 2 mm、送风管与平行次梁空间冲突。候选 C 的断电代理、水锤和短路筛查可以分别通过，不能据此签发图纸。

## 复算与回读

从仓库根运行。工具将计算和导出写入独立的 `build` 目录。最后一步退出码为 1，对应本例的工程失败，重放完整性见输出的 `replay`。

```bash
project=examples/aidc-pyramid-space-showcase
dest=build/pyramid-study
trace="$dest/candidates.pyrtrace.json"
uv run --locked texsys sysda explore "$project" --out "$trace" --json
uv run --locked texsys export cad-sheet "$project" --kind mep-plan --candidate cand_c_pareto_star --out "$dest/plan.svg"
uv run --locked texsys simready export-space "$trace" --project "$project" --out "$dest/space.usda"
uv run --locked texsys trace compile-fields "$trace" --project "$project" --out "$dest/fields.bin"
uv run --locked texsys harbor analyze-trace "$trace" --project "$project" --report "$dest/report.md"
uv run --locked texsys trace verify "$trace" --project "$project" --fields "$dest/fields.bin" --json
```

## 输入与适用范围

- [试算意图](src/aidc_pyramid.intent.json)给出条件。[设备与候选](src/pyramid-layout.json)给出安装清单和各候选的参数。保留历史候选标识以便比较。局部 [SDL 样例](src/aidc_pyramid.sdl.json)仍供身份反查，不提供本例容量证明。
- [本地钢厅源](src/steel-hall.spec.json)取自[钢厅示例的原始规格](../steel-hall-simready-shell/src/steel-hall.spec.json)。构建仅使用本项目锁和源，本例不读取其他项目的构建目录。
- 通过 `--outage-s 18` 或 `--beam-depth-m 0.77` 可以生成独立试算。输出到不同目录，保留原始记录。修改输入后须重新生成轨迹。
- 尚缺设备实测、可闭合的电液网络、冷板和母排同工况专项、真实流体域及结构签核。示意美术、压降代理和训练历史不能填补这些缺口。
