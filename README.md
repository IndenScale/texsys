# TexSys

[产品路线图](ROADMAP.md) · [工程证据](docs/engineering-poc.md) · [原生实验与复核](docs/native-eco.md) · [文档索引](MEMO.md)

**让复杂物理系统像软件一样被持续设计、验证和修改。** 当前从智算中心（AIDC）开始。工程师给出目标与边界，Agent 在 TexSys 中重建设计。设备、连接、工况和约束进入同一份工程源，每轮变更都要留下可审查的依据。

AIDC-Bench 与 AIDC-Gym 已[独立立项](ROADMAP.md)。评测批次、策略与可视化由同级项目维护，本仓保留物理模型、工程回归与环境接口。

## 设计品质与方案比较

TexSys 的核心目标是判断一份设计好在哪里、代价是什么、还能怎样改进。按[完整设计的评价方法](ROADMAP.md#设计品质评价)，在同一需求下比较可行方案的性能、可靠性、资源消耗和全生命周期成本。下面的扩容回放展示其中的跨专业约束检查。

[查看五份设计的实算回放](website/public/experiments/native-eco/index.html) · [查阅对应输入和工程边界](docs/native-eco.md)

## 用原生模型工作

1. **写要求。** 固定负荷、场地、冗余与允许调整的参数。资料可以不完整，未知值和设计假设必须可见。
2. **生成方案。** 用 [SDL](spec/sdl/00-overview.md) 和[工程能力包](packages/README.md)表达设备、端口、连接、布置和工况。工程师与 Agent 直接修改同一批文件，使用 Git 审查差异。
3. **寻找反例。** 运行水力、电力、热力和空间检查。对进入动态验证的候选施加失效，记录超限对象、首次失效时间、剩余裕量及不能判断的部分。
4. **修改后重算。** 追踪失效的证据，重新派生计算、图纸和材料表。评估器复核方案品质，工程师负责正式签发。下轮变更从已审查的原生源继续。

## 可运行的工程入口

[三维管线、回路参数与局部场复算](docs/engineering/service-study.md)涵盖布管布线、弯头与电缆参数提取、同流量调速、瞬态热输运、局部电热、管壁弹性和流体计算。

在已具备项目锁定依赖的工作区执行。初次环境准备和发行说明见[部署文档](docs/github-deployment.md)。

```bash
uv run --locked texsys check -p examples/minimal
uv run --locked tools/run_native_eco.py --output build/native-eco/cases.json
uv run --locked tools/run_fault_matrix.py --output build/native-eco/faults.json
```

| 要核对的问题           | 阅读入口                                                                                                                        |
| ---------------------- | ------------------------------------------------------------------------------------------------------------------------------- |
| 原生设计如何生成和验证 | [实例与布局](spec/sdl/05-layout-source.md) · [工程示例](examples/README.md)                                                     |
| 哪些物理结论有证据     | [范围](docs/scope.md) · [验证域](docs/pv-domains-roadmap.md) · [证据契约](spec/engineering/01-change-evidence.md)               |
| 如何评价智能体         | [Harbor 任务](benchmarks/harbor/README.md) · [评测规则](benchmarks/harbor/validate_tasks.py)                                    |
| 现有工具与开发约定     | [CLI 与工作台](spec/studio/01-workbench.md) · [开发约定](AGENTS.md) · [版本发布](https://github.com/IndenScale/texsys/releases) |

当前为工程研究与可执行样例。参考数据、仿真结果和任务得分均有适用边界。正式工程接受仍需要独立核查、适用依据与责任人审查。Tex Studio 保持冻结，近期研发集中在无界面引擎、原生案例和证据。
