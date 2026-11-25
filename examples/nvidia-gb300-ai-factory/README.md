# NVIDIA GB300 NVL72 AI Factory 全链路厂商 PDK 装配与双循环综合示例

本示例消费独立厂商公开资料能力包 [aidc-vendor-pdk](../../packages/aidc-vendor-pdk/README.md)，贯通 **12 个**公开标定多视图 PDK 标准单元，演示两条端到端可执行链路：

1. **全链路锁定依赖的 SDL 系统装配**（`src/system.sdl.json`）：以 `Cummins C2750 D5` 备用柴发 → `Schneider Trihal 2500 kVA` 干式变 → `Schneider Galaxy VL 500 kW` 模块化 UPS → `Schneider Canalis KTC 1600A` 铜母线槽 + `BAC FXV-1218` 闭式冷却塔 → `Grundfos NK 150-250` 变频水泵 → `YORK YZ 600 RT` 磁悬浮冷机 → `Vertiv Liebert XDU 1350` CDU → 4 组 `nvidia-gb300-dual-su-pod`（8 台 GB300 NVL72 / 576 GPUs）与 4 台 Spine `SN5610` 构成端到端 AI Factory 拓扑，通过 `texsys lock → sync → check` 校验依赖完整性与全部 60 条系统级端口连接契约。
2. **四角色全厂商 `.lib` + 带立柱真实障碍 P&R 驱动的快/慢双循环综合**（`src/aidc.intent.json`）：针对含 4 根混凝土立柱（`COL-A1..B2`）的 32×26 m 场地与 32 台 142 kW GB300 NVL72（2,304 颗 GPU，90% 液冷）集群，绑定 `rack`/`cdu`/`chiller`/`ups` 四套厂商 `.lib` 曲线，运行避柱零碰撞布局与正交 A\* 三维管线/母排路由，输出 `recommended-layout.usda` 与 `recommended-routing.json`。

## 运行方式

```bash
uv run --locked texsys lock -p examples/nvidia-gb300-ai-factory
uv run --locked texsys sync -p examples/nvidia-gb300-ai-factory
uv run --locked texsys check -p examples/nvidia-gb300-ai-factory
uv run --locked texsys sysda synthesize examples/nvidia-gb300-ai-factory/src/aidc.intent.json --top-k 8
```
