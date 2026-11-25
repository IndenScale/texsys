"""Six-scenario engineering & fault-injection matrix for Compute Tray Hot-Swap."""

from __future__ import annotations

from dataclasses import dataclass

from .multiphysics_solver import OpsProcedure


@dataclass(frozen=True)
class HotSwapScenario:
  id: str
  name: str
  category: str  # "nominal" | "water-hammer" | "ops-violation" | "multi-tray" | "control-loop" | "fault"
  description: str
  expected_status: str  # "pass" | "fail"
  ops: OpsProcedure


SCENARIOS: tuple[HotSwapScenario, ...] = (
  HotSwapScenario(
    id="S1-nominal-hotswap",
    name="S1 标准规范热插拔 (基准)",
    category="nominal",
    description="运维按 SOP 优雅降载 Drain -> 220ms 平稳拔出 Tray-09 -> 冷态备件推入 -> 自检恢复满载，CDU 均衡 PID 稳压。",
    expected_status="pass",
    ops=OpsProcedure(
      target_trays=(9,),
      extract_valve_time_s=0.22,
      insert_valve_time_s=0.22,
      cdu_pid_profile="balanced",
    ),
  ),
  HotSwapScenario(
    id="S2-slam-pull-waterhammer",
    name="S2 暴力快拔/猛插水锤工况",
    category="water-hammer",
    description="运维以 18ms 极速暴力拉出 Tray-09，BMQC 阀芯瞬态截断引发高压 Joukowsky 水锤波沿歧管上下传播并击穿 450 kPa 动态耐压限值。",
    expected_status="fail",
    ops=OpsProcedure(
      target_trays=(9,),
      extract_valve_time_s=0.018,
      insert_valve_time_s=0.025,
      cdu_pid_profile="balanced",
    ),
  ),
  HotSwapScenario(
    id="S3-illegal-hot-pull",
    name="S3 违规带载强拔 (安全联锁拦截)",
    category="ops-violation",
    description="跳过 BMC 优雅降载直接解锁强拔满载 6.5kW 托盘：验证防拔出安全联锁触发、紧急断电与芯片残余热容温升。",
    expected_status="fail",
    ops=OpsProcedure(
      target_trays=(9,),
      skip_drain=True,
      extract_valve_time_s=0.14,
      insert_valve_time_s=0.20,
      cdu_pid_profile="balanced",
    ),
  ),
  HotSwapScenario(
    id="S4-dual-tray-concurrent",
    name="S4 双托盘并发热插拔",
    category="multi-tray",
    description="同时热拔出相邻的 Tray-09 与 Tray-10，叠加双支路水锤波与管网总流阻跃变，校核其余 16 个满载托盘流量与 GPU 结温。",
    expected_status="pass",
    ops=OpsProcedure(
      target_trays=(9, 10),
      extract_valve_time_s=0.18,
      insert_valve_time_s=0.18,
      cdu_pid_profile="balanced",
    ),
  ),
  HotSwapScenario(
    id="S5-aggressive-cdu-pid",
    name="S5 CDU 激进 PID 压差振荡",
    category="control-loop",
    description="CDU 定压差控制环路采用过激增益与传感滞后，在 Tray-09 拔出扰动后诱发歧管压差持续振荡 (Hunting)。",
    expected_status="fail",
    ops=OpsProcedure(
      target_trays=(9,),
      extract_valve_time_s=0.18,
      insert_valve_time_s=0.18,
      cdu_pid_profile="aggressive",
    ),
  ),
  HotSwapScenario(
    id="S6-leak-and-air-entrainment",
    name="S6 快接头微漏 + 排气不良气蚀",
    category="fault",
    description="系统含微气泡 (波速显著下降) 且新托盘插入后在 t=10.2s 触发 BMQC 微漏 -> 漏液检测绳触发硬联锁切断支路并锁定禁止上电。",
    expected_status="fail",
    ops=OpsProcedure(
      target_trays=(9,),
      extract_valve_time_s=0.16,
      insert_valve_time_s=0.16,
      inject_leak_at_s=10.2,
      leak_tray=9,
      gas_fraction_override=0.0025,
      cdu_pid_profile="balanced",
    ),
  ),
)
