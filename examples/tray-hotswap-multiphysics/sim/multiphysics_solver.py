"""Coupled 1D MOC Water-Hammer, 18-Tray Thermal Transient, Ops SOP, Safety Interlock FSM & CDU PID Solver.

Physics layers:
1. 1D Method-of-Characteristics (MOC) elastic wave propagation on vertical supply & return manifolds
   (22 spatial nodes, Courant=1.0, bottom closed-end reflection, top CDU whip-hose inertance).
2. 18 parallel compute-tray branches with BMQC/UQD nonlinear Cv(x) valve stroke mapped directly from
   mechanical tray slide displacement x(t), branch fluid inertance, and local UQD Joukowsky surge.
3. 3-node thermal transient per tray (GPU silicon Tj, cold plate metal Tcp, tray coolant Tfluid)
   with flow-dependent convection h(q).
4. Deterministic Ops SOP event injector, hard Safety Interlock Supervisor (drain-before-unlatch,
   leak-rope trip, overpressure/cavitation guard), and TexSys `DiscretePidController` for CDU dP control.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

import numpy as np
from texsys_controls.pid import DiscretePidController, PidTuning

from .pex_geometry import ExtractedRackPhysics


@dataclass(frozen=True)
class OpsProcedure:
  """Operator hot-swap procedure timing and intentional fault/violation injection."""

  target_trays: tuple[int, ...] = (9,)  # 1-based tray indices (1..18)
  t_total_s: float = 16.0
  t_drain_start_s: float = 1.0
  drain_duration_s: float = 2.0
  skip_drain: bool = False  # True -> illegal hot-pull under full load!
  t_extract_start_s: float = 3.5
  extract_valve_time_s: float = 0.22  # BMQC stroke closure time (s); 0.03s = violent slam pull
  extract_slide_time_s: float = 1.6  # Total mechanical slide-out time (s)
  t_insert_start_s: float = 8.0
  insert_slide_time_s: float = 1.6
  insert_valve_time_s: float = 0.22  # BMQC stroke opening time (s)
  t_ramp_start_s: float = 11.2
  ramp_duration_s: float = 2.5
  inject_leak_at_s: float | None = None
  leak_tray: int = 9
  cdu_pid_profile: str = "balanced"  # "balanced" | "aggressive"
  gas_fraction_override: float | None = None  # e.g., 0.0025 for poor purge / entrained air
  cold_replacement_temp_c: float = 24.0


@dataclass
class TrayFsmState:
  tray_index: int
  state: str = "ONLINE"
  latch_locked: bool = True
  power_fraction: float = 1.0
  slide_m: float = 0.0  # 0.0 = fully seated, 0.65 = fully extracted
  valve_open: float = 1.0  # 1.0 = fully engaged, 0.0 = disengaged
  interlock_blocked: bool = False
  emergency_trip: bool = False


def _bmqc_valve_opening(slide_m: float, engagement_offset_m: float, valve_stroke_m: float) -> float:
  """Map mechanical slide displacement x [m] to BMQC poppet opening alpha in [0, 1]."""
  if slide_m <= engagement_offset_m:
    return 1.0
  if slide_m >= engagement_offset_m + valve_stroke_m:
    return 0.0
  u = 1.0 - (slide_m - engagement_offset_m) / valve_stroke_m
  # Smooth S-curve poppet lift characteristic (equal-percentage-like near seat)
  return max(0.0, min(1.0, u * u * (3.0 - 2.0 * u)))


def _make_cdu_pid(profile: str) -> DiscretePidController:
  if profile == "aggressive":
    tuning = PidTuning(
      kp=0.055,
      ki=0.14,
      kd=0.008,
      output_min=0.30,
      output_max=1.00,
      deadband=0.2,
      max_rate_per_s=2.5,
      derivative_filter_s=0.05,
      dead_time_s=0.25,  # sensor/VFD lag induces hunting oscillation under aggressive gain
      reverse_acting=True,
      fail_safe_output=0.80,
    )
  else:
    tuning = PidTuning(
      kp=0.008,
      ki=0.015,
      kd=0.001,
      output_min=0.35,
      output_max=1.00,
      deadband=1.0,
      max_rate_per_s=0.35,
      derivative_filter_s=0.15,
      dead_time_s=0.05,
      reverse_acting=True,
      fail_safe_output=0.80,
    )
  return DiscretePidController(tuning, initial_output=0.72)


def run_hotswap_simulation(
  pex: ExtractedRackPhysics,
  ops: OpsProcedure,
  *,
  scenario_id: str,
  scenario_name: str,
) -> dict[str, Any]:
  """Run coupled multi-rate MOC water-hammer + thermal + interlock + CDU PID simulation."""
  raw = pex.raw
  rack = raw["rack"]
  tray_spec = rack["tray"]
  cp_spec = tray_spec["cold_plate"]
  bmqc = rack["bmqc"]
  cdu_spec = raw["cdu"]
  limits = raw["limits"]

  n_nodes = pex.manifold_nodes
  n_trays = 18
  tray_nodes = np.array([t.manifold_node_idx for t in pex.trays], dtype=int)

  # Hydraulic constants
  rho = pex.coolant_rho
  cp_fluid = pex.coolant_cp
  c_wave = pex.manifold_wave_speed_m_s
  z_c = rho * c_wave / pex.manifold_area_m2  # Pa*s/m^3 characteristic impedance
  dt_moc = pex.manifold_dz_m / c_wave  # Exact Courant=1 step (~0.15 - 0.55 ms)

  # Friction coefficient per unit length (Darcy-Weisbach turbulent approx f ~ 0.022)
  d_man = float(rack["manifold"]["inner_diameter_m"])
  rf_dz = 0.022 * pex.manifold_dz_m * rho / (2.0 * d_man * pex.manifold_area_m2 * pex.manifold_area_m2)

  # Branch resistance & inertance
  k_cp = pex.cold_plate_k_pa_s2_m6
  k_bmqc_open = pex.bmqc_open_k_pa_s2_m6
  i_branch = pex.branch_inertance_pa_s2_m3
  c_branch = float(bmqc["branch_hose_wave_speed_m_s"])
  a_uqd = pex.uqd_area_m2
  q_nom = float(tray_spec["nominal_flow_lpm"]) / 60000.0
  p_vap_g = (float(raw["coolant"]["vapor_pressure_kpa_abs"]) - float(raw["coolant"]["atmospheric_pressure_kpa_abs"])) * 1e3

  # CDU nominal boundary
  p_sup_nom = float(cdu_spec["nominal_supply_pressure_kpa_g"]) * 1e3
  p_ret_nom = float(cdu_spec["nominal_return_pressure_kpa_g"]) * 1e3
  dp_target_kpa = float(cdu_spec["target_dp_kpa"])
  t_sup_c = float(cdu_spec["nominal_supply_temp_c"])
  pump_tau = float(cdu_spec["pump_inertia_tau_s"])
  cdu_pid = _make_cdu_pid(ops.cdu_pid_profile)

  # Thermal constants
  q_it_rated_w = float(tray_spec["rated_it_kw"]) * 1000.0 * float(tray_spec["liquid_heat_fraction"])
  r_jc = float(cp_spec["r_jc_k_w"])
  h_nom = float(cp_spec["nominal_h_w_k"])
  c_si = pex.silicon_thermal_cap_j_k
  c_cp = pex.metal_thermal_cap_j_k
  c_fl = pex.fluid_thermal_cap_j_k

  # Initial steady-state hydraulic field
  q_tray = np.full(n_trays, q_nom, dtype=float)
  q_total_0 = float(np.sum(q_tray))
  p_s = np.full(n_nodes, p_sup_nom, dtype=float)
  p_r = np.full(n_nodes, p_ret_nom, dtype=float)
  q_s_l = np.zeros(n_nodes, dtype=float)
  q_s_r = np.zeros(n_nodes, dtype=float)
  q_r_l = np.zeros(n_nodes, dtype=float)
  q_r_r = np.zeros(n_nodes, dtype=float)

  # Populate initial cumulative manifold flows (top-fed supply flows downward Q<=0; return flows upward Q>=0)
  cum = 0.0
  for i in range(n_nodes):
    q_s_l[i] = -cum
    q_r_l[i] = cum
    for k in range(n_trays):
      if tray_nodes[k] == i:
        cum += q_tray[k]
    q_s_r[i] = -cum
    q_r_r[i] = cum
  q_whip_sup = q_total_0
  q_whip_ret = q_total_0

  # Initial steady-state thermal field
  dt_fl_0 = q_it_rated_w / (rho * cp_fluid * q_nom)
  t_fluid = np.full(n_trays, t_sup_c + dt_fl_0, dtype=float)
  t_cp = t_fluid + q_it_rated_w / h_nom
  t_j = t_cp + q_it_rated_w * r_jc

  # Pump speed state
  pump_cmd = 0.72
  pump_speed = 0.72
  # Calibrate CDU head gain so pump_speed=0.72 delivers p_sup_nom at q_total_0
  dp_whip_0 = pex.whip_resistance_pa_s2_m6 * q_total_0 * q_total_0
  p_cdu_sup_0 = p_sup_nom + dp_whip_0
  p_cdu_ret_0 = p_ret_nom - dp_whip_0
  cdu_head_0 = p_cdu_sup_0 - p_cdu_ret_0

  # FSM states for all 18 trays
  fsms = [TrayFsmState(tray_index=i + 1) for i in range(n_trays)]
  target_set = set(ops.target_trays)
  slide_stroke = float(tray_spec["slide_stroke_m"])
  bmqc_offset = float(bmqc["engagement_offset_m"])
  bmqc_stroke = float(bmqc["valve_stroke_m"])
  safe_drain_p_frac = float(limits["safe_drain_power_kw"]) / float(tray_spec["rated_it_kw"])

  # Event & interlock tracking
  events: list[dict[str, Any]] = []
  logged_flags: set[str] = set()
  leak_tripped = False
  leak_isolation_factor = 1.0  # 1.0 = open, drops to 0.05 on leak trip isolation valve
  interlock_flags = {
    "drain_verified": True,
    "latch_permitted": True,
    "leak_detected": False,
    "overpressure_alarm": False,
    "cavitation_alarm": False,
    "overtemp_alarm": False,
    "pid_oscillation_alarm": False,
  }

  def _log_event(t_s: float, kind: str, message: str, severity: str = "info", key: str | None = None) -> None:
    if key and key in logged_flags:
      return
    if key:
      logged_flags.add(key)
    events.append({"t_s": round(t_s, 4), "kind": kind, "severity": severity, "message": message})

  _log_event(0.0, "init", f"系统稳态初始化完成：18 托盘满载运行，波速 c = {c_wave:.1f} m/s", key="init")

  # KPI accumulators
  max_p_sup_kpa = p_sup_nom / 1e3
  max_uqd_surge_kpa = p_sup_nom / 1e3
  min_p_ret_kpa = p_ret_nom / 1e3
  max_neighbor_tj = float(np.max(t_j))
  max_target_tj = float(np.max(t_j))
  min_neighbor_flow_lpm = float(tray_spec["nominal_flow_lpm"])
  dp_history_post_extract: list[float] = []

  # Recording frames (adaptive: dense during water-hammer bursts, coarse during slow thermal phases)
  frames: list[dict[str, Any]] = []
  last_record_t = -1.0

  # Helper: determine if we are in a fast hydraulic transient window
  def _in_fast_window(t_s: float) -> bool:
    if abs(t_s - ops.t_extract_start_s) <= 0.15 or (
      ops.t_extract_start_s <= t_s <= ops.t_extract_start_s + ops.extract_valve_time_s + 0.55
    ):
      return True
    if (
      ops.t_insert_start_s + ops.insert_slide_time_s - ops.insert_valve_time_s - 0.10
      <= t_s
      <= ops.t_insert_start_s + ops.insert_slide_time_s + 0.55
    ):
      return True
    if ops.inject_leak_at_s is not None and ops.inject_leak_at_s <= t_s <= ops.inject_leak_at_s + 0.65:
      return True
    return False

  # Simulation loop
  t = 0.0
  t_end = ops.t_total_s
  last_pid_t = 0.0
  pid_dt = 0.05  # 20 Hz CDU PID loop
  uqd_port_p_kpa = np.full(n_trays, p_sup_nom / 1e3, dtype=float)
  swapped_cold = set()

  while t <= t_end + 1e-9:
    fast_mode = _in_fast_window(t)
    dt = dt_moc if fast_mode else 0.01  # 0.15-0.55ms in MOC window, 10ms in slow thermal/PID window

    # 1. Leak injection check
    if ops.inject_leak_at_s is not None and t >= ops.inject_leak_at_s and not leak_tripped:
      leak_tripped = True
      interlock_flags["leak_detected"] = True
      _log_event(
        t,
        "interlock",
        f"漏液检测绳触发 (Tray-{ops.leak_tray:02d} BMQC 接头微漏) -> 安全联锁紧急切断支路并告警",
        severity="error",
        key="leak_trip",
      )

    if leak_tripped:
      leak_isolation_factor = max(0.02, leak_isolation_factor - dt / 0.12)

    # 2. Update Ops SOP & Tray FSM for target trays
    for idx in sorted(target_set):
      fsm = fsms[idx - 1]
      # Phase A: Drain
      if not ops.skip_drain:
        if ops.t_drain_start_s <= t < ops.t_extract_start_s:
          frac = min(1.0, (t - ops.t_drain_start_s) / max(ops.drain_duration_s, 1e-3))
          fsm.power_fraction = max(0.04, 1.0 - 0.96 * frac)
          if fsm.state == "ONLINE":
            fsm.state = "DRAINING"
            _log_event(t, "ops", f"运维下发维护申请 -> Tray-{idx:02d} BMC 优雅降载排空算力", key=f"drain_{idx}")
          if fsm.power_fraction <= safe_drain_p_frac and t_cp[idx - 1] <= float(limits["safe_drain_temp_c"]) + 10.0:
            if fsm.state != "QUIESCED":
              fsm.state = "QUIESCED"
              fsm.latch_locked = False
              _log_event(t, "interlock", f"Tray-{idx:02d} 功率与温度满足安全阈值 -> 允许解锁机械手柄", key=f"quiesce_{idx}")
      else:
        # Illegal hot pull: skip drain!
        if t >= ops.t_extract_start_s - 0.15 and fsm.state == "ONLINE":
          interlock_flags["drain_verified"] = False
          interlock_flags["latch_permitted"] = False
          fsm.interlock_blocked = True
          _log_event(
            t,
            "interlock",
            f"违规操作拦截: Tray-{idx:02d} 未完成 Drain 满载 (6.5 kW) 尝试强行拉出 -> 触发带载防拔出联锁 & 紧急断电",
            severity="error",
            key=f"illegal_pull_{idx}",
          )

      # Phase B: Extract (BMQC closes during first extract_valve_time_s, then tray slides out)
      if ops.t_extract_start_s <= t < ops.t_insert_start_s:
        if ops.skip_drain and not fsm.emergency_trip:
          fsm.emergency_trip = True
          fsm.state = "EMERGENCY_TRIP"
          # Emergency power cut takes ~0.35s for PSU rail bleed + residual heat
        dt_ex = t - ops.t_extract_start_s
        if ops.skip_drain:
          fsm.power_fraction = max(0.0, 1.0 - dt_ex / 0.35)
        if dt_ex <= ops.extract_valve_time_s:
          # First part of pull: disengaging BMQC stroke
          u = dt_ex / max(ops.extract_valve_time_s, 1e-4)
          fsm.slide_m = bmqc_offset + u * bmqc_stroke
        else:
          u2 = min(1.0, (dt_ex - ops.extract_valve_time_s) / max(ops.extract_slide_time_s - ops.extract_valve_time_s, 0.1))
          fsm.slide_m = bmqc_offset + bmqc_stroke + u2 * (slide_stroke - bmqc_offset - bmqc_stroke)
        fsm.valve_open = _bmqc_valve_opening(fsm.slide_m, bmqc_offset, bmqc_stroke)
        if not ops.skip_drain:
          if fsm.slide_m < slide_stroke - 0.01:
            if fsm.state != "EXTRACTING":
              fsm.state = "EXTRACTING"
              _log_event(
                t,
                "ops",
                f"运维拉出 Tray-{idx:02d} (BMQC 关断时间 {ops.extract_valve_time_s * 1000:.0f} ms)",
                key=f"extract_{idx}",
              )
          else:
            fsm.state = "EXTRACTED"
            if idx not in swapped_cold:
              swapped_cold.add(idx)
              # Replace with cold spare tray at t_insert_start - 0.2
      # Swap in cold replacement tray right before insertion
      if t >= ops.t_insert_start_s - 0.1 and idx in swapped_cold and fsms[idx - 1].slide_m >= slide_stroke - 0.05:
        if f"cold_swap_{idx}" not in logged_flags:
          t_j[idx - 1] = ops.cold_replacement_temp_c
          t_cp[idx - 1] = ops.cold_replacement_temp_c
          t_fluid[idx - 1] = ops.cold_replacement_temp_c
          _log_event(t, "ops", f"Tray-{idx:02d} 已替换为新冷态备件 ({ops.cold_replacement_temp_c:.1f}°C)，准备推入", key=f"cold_swap_{idx}")

      # Phase C: Insert (slides in, last insert_valve_time_s engages BMQC)
      if ops.t_insert_start_s <= t < ops.t_ramp_start_s:
        dt_in = t - ops.t_insert_start_s
        pre_engage_t = max(0.1, ops.insert_slide_time_s - ops.insert_valve_time_s)
        if dt_in < pre_engage_t:
          u = dt_in / pre_engage_t
          fsm.slide_m = slide_stroke - u * (slide_stroke - (bmqc_offset + bmqc_stroke))
          if fsm.state != "INSERTING" and not fsm.emergency_trip:
            fsm.state = "INSERTING"
            _log_event(t, "ops", f"运维推入新 Tray-{idx:02d} 沿滑轨盲插对齐", key=f"insert_{idx}")
        elif dt_in <= ops.insert_slide_time_s:
          u2 = (dt_in - pre_engage_t) / max(ops.insert_valve_time_s, 1e-4)
          fsm.slide_m = (bmqc_offset + bmqc_stroke) * (1.0 - u2)
        else:
          fsm.slide_m = 0.0
          if not fsm.emergency_trip and fsm.state != "LEAK_CHECK":
            fsm.state = "LEAK_CHECK"
            fsm.latch_locked = True
            _log_event(t, "interlock", f"Tray-{idx:02d} 盲插到位锁紧 -> 执行检漏与压力稳态自检", key=f"leakchk_{idx}")
        fsm.valve_open = _bmqc_valve_opening(fsm.slide_m, bmqc_offset, bmqc_stroke)

      # Phase D: Power ramp back online (blocked if leak tripped or emergency trip)
      if t >= ops.t_ramp_start_s:
        if fsm.emergency_trip or leak_tripped:
          fsm.power_fraction = 0.0
          fsm.state = "FAULT_LOCKOUT"
        else:
          u = min(1.0, (t - ops.t_ramp_start_s) / max(ops.ramp_duration_s, 0.1))
          fsm.power_fraction = 0.04 + 0.96 * u
          if u < 1.0:
            if fsm.state != "RAMPING":
              fsm.state = "RAMPING"
              _log_event(t, "ops", f"自检通过 -> Tray-{idx:02d} 重新上电并爬坡恢复算力", key=f"ramp_{idx}")
          else:
            if fsm.state != "ONLINE":
              fsm.state = "ONLINE"
              _log_event(t, "ops", f"Tray-{idx:02d} 恢复满载 ONLINE 运行，热插拔闭环完成", key=f"online_{idx}")

    # 3. CDU PID differential pressure controller (20 Hz)
    if t - last_pid_t >= pid_dt - 1e-9:
      dp_meas_kpa = float((p_s[-1] - p_r[-1]) / 1e3)
      pump_cmd = cdu_pid.step(float(t), dp_meas_kpa, float(dp_target_kpa), float(pid_dt), quality="good")
      last_pid_t = t

    # First-order VFD + pump mechanical inertia
    pump_speed += (pump_cmd - pump_speed) * min(1.0, dt / pump_tau)
    # Pump head scales ~ speed^2, minus gentle parabolic droop
    q_tot_now = float(np.sum(q_tray))
    speed_ratio = pump_speed / 0.72
    p_cdu_sup = p_ret_nom + cdu_head_0 * (speed_ratio ** 2) - 0.08 * cdu_head_0 * ((q_tot_now / q_total_0) ** 2 - 1.0)
    p_cdu_ret = p_ret_nom

    # 4. Hydraulic update (Implicitly coupled 1D MOC + 18 parallel tray branches)
    q_prev = q_tray.copy()
    if fast_mode:
      # Compute MOC characteristics first so branch momentum couples implicitly with manifold impedance Z_c
      cp_s = np.empty(n_nodes, dtype=float)
      cm_s = np.empty(n_nodes, dtype=float)
      cp_r = np.empty(n_nodes, dtype=float)
      cm_r = np.empty(n_nodes, dtype=float)

      cp_s[1:] = p_s[:-1] + z_c * q_s_r[:-1] - rf_dz * np.abs(q_s_r[:-1]) * q_s_r[:-1]
      cm_s[:-1] = p_s[1:] - z_c * q_s_l[1:] + rf_dz * np.abs(q_s_l[1:]) * q_s_l[1:]

      cp_r[1:] = p_r[:-1] + z_c * q_r_r[:-1] - rf_dz * np.abs(q_r_r[:-1]) * q_r_r[:-1]
      cm_r[:-1] = p_r[1:] - z_c * q_r_l[1:] + rf_dz * np.abs(q_r_l[1:]) * q_r_l[1:]

      p_s_bar = 0.5 * (cp_s + cm_s)
      p_r_bar = 0.5 * (cp_r + cm_r)

      # Exact simultaneous Norton-equivalent solve per manifold node (exact even if multiple trays share a node)
      node_to_trays: dict[int, list[int]] = {}
      for k in range(n_trays):
        node_to_trays.setdefault(int(tray_nodes[k]), []).append(k)

      q_lat = np.zeros(n_nodes, dtype=float)
      for ni, t_list in node_to_trays.items():
        dp_bar = p_s_bar[ni] - p_r_bar[ni]
        g_list: list[float] = []
        q0_list: list[float] = []
        for k in t_list:
          alpha = fsms[k].valve_open
          if leak_tripped and (k + 1) == ops.leak_tray:
            alpha *= leak_isolation_factor
          if alpha <= 1e-4:
            g_list.append(0.0)
            q0_list.append(q_tray[k] * math.exp(-dt / 0.004))
          else:
            k_tot = k_cp + k_bmqc_open / (alpha * alpha)
            g_k = 1.0 / max(i_branch / dt + k_tot * abs(q_tray[k]), 1e-6)
            g_list.append(g_k)
            q0_list.append(g_k * (i_branch / dt) * q_tray[k])
        sum_g = sum(g_list)
        sum_q0 = sum(q0_list)
        q_lat_i = (sum_q0 + sum_g * dp_bar) / (1.0 + z_c * sum_g)
        dp_actual = dp_bar - z_c * q_lat_i
        actual_sum = 0.0
        for k, g_k, q0_k in zip(t_list, g_list, q0_list):
          q_new = max(0.0, q0_k + g_k * dp_actual)
          q_tray[k] = q_new
          actual_sum += q_new
        q_lat[ni] = actual_sum

      p_s_new = np.empty(n_nodes, dtype=float)
      p_r_new = np.empty(n_nodes, dtype=float)
      p_s_new[1:-1] = p_s_bar[1:-1] - 0.5 * z_c * q_lat[1:-1]
      p_r_new[1:-1] = p_r_bar[1:-1] + 0.5 * z_c * q_lat[1:-1]

      # Bottom closed dead-end (i=0): Q=0 full wave reflection
      p_s_new[0] = cm_s[0]
      p_r_new[0] = cm_r[0]

      # Top boundary (i=N-1): connected to CDU via whip hose (inertance + resistance)
      a_top = pex.whip_inertance_pa_s2_m3 / dt + pex.whip_resistance_pa_s2_m6 * abs(q_whip_sup) + z_c
      b_top = p_cdu_sup - cp_s[-1] + (pex.whip_inertance_pa_s2_m3 / dt) * q_whip_sup
      q_whip_sup = b_top / max(a_top, 1e-6)
      p_s_new[-1] = cp_s[-1] + z_c * q_whip_sup

      a_ret = pex.whip_inertance_pa_s2_m3 / dt + pex.whip_resistance_pa_s2_m6 * abs(q_whip_ret) + z_c
      b_ret = cp_r[-1] - p_cdu_ret + (pex.whip_inertance_pa_s2_m3 / dt) * q_whip_ret
      q_whip_ret = b_ret / max(a_ret, 1e-6)
      p_r_new[-1] = cp_r[-1] - z_c * q_whip_ret

      # Clamp cavitation floor (vapor pressure)
      p_s_new = np.maximum(p_s_new, p_vap_g)
      p_r_new = np.maximum(p_r_new, p_vap_g)

      # Reconstruct nodal flows
      q_s_l[0] = 0.0
      q_s_r[0] = 0.0
      q_s_l[1:-1] = (cp_s[1:-1] - p_s_new[1:-1]) / z_c
      q_s_r[1:-1] = (p_s_new[1:-1] - cm_s[1:-1]) / z_c
      q_s_l[-1] = -q_whip_sup
      q_s_r[-1] = -q_whip_sup

      q_r_l[0] = 0.0
      q_r_r[0] = 0.0
      q_r_l[1:-1] = (cp_r[1:-1] - p_r_new[1:-1]) / z_c
      q_r_r[1:-1] = (p_r_new[1:-1] - cm_r[1:-1]) / z_c
      q_r_l[-1] = q_whip_ret
      q_r_r[-1] = q_whip_ret

      p_s = p_s_new
      p_r = p_r_new
    else:
      # Quasi-steady manifold + branch balance during slow thermal phases
      for k in range(n_trays):
        ni = tray_nodes[k]
        alpha = fsms[k].valve_open
        if leak_tripped and (k + 1) == ops.leak_tray:
          alpha *= leak_isolation_factor
        dp_node = max(0.0, p_s[ni] - p_r[ni])
        if alpha <= 1e-4:
          q_tray[k] = 0.0
        else:
          k_tot = k_cp + k_bmqc_open / (alpha * alpha)
          q_ss = math.sqrt(dp_node / max(k_tot, 1e-6))
          q_tray[k] += (q_ss - q_tray[k]) * min(1.0, dt / 0.04)

      q_lat = np.zeros(n_nodes, dtype=float)
      for k in range(n_trays):
        q_lat[tray_nodes[k]] += q_tray[k]

      q_tot = float(np.sum(q_tray))
      q_whip_sup = q_tot
      q_whip_ret = q_tot
      p_top_s = p_cdu_sup - pex.whip_resistance_pa_s2_m6 * q_tot * abs(q_tot)
      p_top_r = p_cdu_ret + pex.whip_resistance_pa_s2_m6 * q_tot * abs(q_tot)
      cum = 0.0
      for i in range(n_nodes):
        q_s_l[i] = -cum
        q_r_l[i] = cum
        cum += q_lat[i]
        q_s_r[i] = -cum
        q_r_r[i] = cum
      p_s[-1] = p_top_s
      p_r[-1] = p_top_r
      for i in range(n_nodes - 2, -1, -1):
        p_s[i] = p_s[i + 1] - rf_dz * abs(q_s_r[i]) * q_s_r[i]
        p_r[i] = p_r[i + 1] + rf_dz * abs(q_r_r[i]) * q_r_r[i]

    # Local BMQC port Joukowsky hammer evaluation (depends on valve closure speed vs acoustic reflection time)
    for k in range(n_trays):
      ni = tray_nodes[k]
      alpha = fsms[k].valve_open
      dq_dt = (q_tray[k] - q_prev[k]) / max(dt, 1e-6)
      local_surge_pa = 0.0
      if fast_mode and alpha < 0.99 and dq_dt < -1e-6:
        # Allievi/Joukowsky closure surge inside BMQC bore + branch hose
        tau_sys = 2.0 * (float(rack["manifold"]["length_m"]) + float(cdu_spec["whip_hose"]["length_m"])) / c_wave
        v_uqd = abs(q_prev[k]) / a_uqd
        closure_factor = min(1.0, tau_sys / max(ops.extract_valve_time_s, 0.015))
        local_surge_pa = rho * c_branch * v_uqd * closure_factor * 0.45
      uqd_port_p_kpa[k] = (p_s[ni] + local_surge_pa) / 1e3

    # 5. Thermal transient update (3-node per tray)
    for k in range(n_trays):
      p_gpu_w = q_it_rated_w * fsms[k].power_fraction
      flow_ratio = max(0.0, q_tray[k] / q_nom)
      h_eff = h_nom * max(0.06, flow_ratio ** 0.65)
      q_jc = (t_j[k] - t_cp[k]) / r_jc
      q_conv = h_eff * (t_cp[k] - t_fluid[k])
      q_adv = rho * cp_fluid * q_tray[k] * (t_fluid[k] - t_sup_c)
      # Ambient air cooling when tray is extracted (~35 W/K)
      q_amb = 25.0 * (t_cp[k] - 24.0) if fsms[k].slide_m > 0.1 else 0.0
      t_j[k] += dt * (p_gpu_w - q_jc) / c_si
      t_cp[k] += dt * (q_jc - q_conv - q_amb) / c_cp
      t_fluid[k] += dt * (q_conv - q_adv) / c_fl

    # 6. Monitor KPIs & hard safety interlock alarms
    p_s_max_now = float(np.max(p_s)) / 1e3
    uqd_max_now = float(np.max(uqd_port_p_kpa))
    p_r_min_now = float(np.min(p_r)) / 1e3
    max_p_sup_kpa = max(max_p_sup_kpa, p_s_max_now)
    max_uqd_surge_kpa = max(max_uqd_surge_kpa, uqd_max_now)
    min_p_ret_kpa = min(min_p_ret_kpa, p_r_min_now)

    neighbor_mask = np.array([(i + 1) not in target_set for i in range(n_trays)], dtype=bool)
    max_neighbor_tj = max(max_neighbor_tj, float(np.max(t_j[neighbor_mask])))
    max_target_tj = max(max_target_tj, float(np.max(t_j[~neighbor_mask])))
    min_neighbor_flow_lpm = min(min_neighbor_flow_lpm, float(np.min(q_tray[neighbor_mask])) * 60000.0)

    if ops.t_extract_start_s + 0.6 <= t <= ops.t_insert_start_s - 0.2:
      dp_history_post_extract.append((p_s[-1] - p_r[-1]) / 1e3)

    if max(p_s_max_now, uqd_max_now) > float(limits["max_pressure_kpa_g"]):
      interlock_flags["overpressure_alarm"] = True
      _log_event(
        t,
        "alarm",
        f"水锤超压越限: 峰值压力 {max(p_s_max_now, uqd_max_now):.1f} kPa(g) > 限值 {limits['max_pressure_kpa_g']:.0f} kPa(g)",
        severity="error",
        key="overpressure",
      )
    if p_r_min_now < float(limits["min_pressure_kpa_g"]):
      interlock_flags["cavitation_alarm"] = True
      _log_event(
        t,
        "alarm",
        f"回液歧管负压/气蚀风险: 最低压力 {p_r_min_now:.1f} kPa(g) < 安全下限 {limits['min_pressure_kpa_g']:.0f} kPa(g)",
        severity="error",
        key="cavitation",
      )
    if float(np.max(t_j[neighbor_mask])) > float(limits["max_neighbor_gpu_tj_c"]) or float(np.max(t_j[~neighbor_mask])) > float(
      limits["max_extracted_gpu_tj_c"]
    ):
      interlock_flags["overtemp_alarm"] = True
      _log_event(
        t,
        "alarm",
        f"GPU 结温越限: 邻近最高 {float(np.max(t_j[neighbor_mask])):.1f}°C, 目标托盘最高 {float(np.max(t_j[~neighbor_mask])):.1f}°C",
        severity="error",
        key="overtemp",
      )

    # 7. Adaptive frame recording for smooth animation (dense in water-hammer bursts!)
    rec_interval = 0.008 if fast_mode else 0.12
    if t - last_record_t >= rec_interval - 1e-9 or t + dt > t_end:
      last_record_t = t
      primary_target = sorted(target_set)[0]
      neighbor_idx = primary_target + 1 if primary_target < 18 else primary_target - 1
      frames.append(
        {
          "t_s": round(t, 4),
          "fast_window": fast_mode,
          "manifold_p_sup_kpa": [round(float(v / 1e3), 2) for v in p_s],
          "manifold_p_ret_kpa": [round(float(v / 1e3), 2) for v in p_r],
          "tray_slide_m": [round(f.slide_m, 4) for f in fsms],
          "tray_valve_open": [round(f.valve_open, 3) for f in fsms],
          "tray_flow_lpm": [round(float(q * 60000.0), 3) for q in q_tray],
          "tray_tj_c": [round(float(v), 2) for v in t_j],
          "tray_tfluid_c": [round(float(v), 2) for v in t_fluid],
          "tray_state": [f.state for f in fsms],
          "uqd_peak_p_kpa": round(uqd_max_now, 2),
          "manifold_dp_kpa": round(float((p_s[-1] - p_r[-1]) / 1e3), 2),
          "cdu_pump_speed_pct": round(pump_speed * 100.0, 2),
          "total_flow_lpm": round(float(np.sum(q_tray) * 60000.0), 2),
          "target_tray_id": f"tray-{primary_target:02d}",
          "target_state": fsms[primary_target - 1].state,
          "target_tj_c": round(float(t_j[primary_target - 1]), 2),
          "neighbor_tray_id": f"tray-{neighbor_idx:02d}",
          "neighbor_flow_lpm": round(float(q_tray[neighbor_idx - 1] * 60000.0), 3),
          "neighbor_tj_c": round(float(t_j[neighbor_idx - 1]), 2),
          "interlocks": dict(interlock_flags),
        }
      )

    t += dt

  # Post-simulation PID oscillation check
  dp_osc_kpa = (max(dp_history_post_extract) - min(dp_history_post_extract)) if len(dp_history_post_extract) > 10 else 0.0
  if dp_osc_kpa > float(limits["max_dp_oscillation_kpa"]):
    interlock_flags["pid_oscillation_alarm"] = True
    _log_event(
      ops.t_insert_start_s - 0.5,
      "alarm",
      f"CDU 定压差 PID 振荡越限: 峰峰值波动 {dp_osc_kpa:.1f} kPa > 限值 {limits['max_dp_oscillation_kpa']:.0f} kPa",
      severity="error",
      key="pid_osc",
    )

  # Evaluate engineering sign-off checks
  peak_pressure_kpa = max(max_p_sup_kpa, max_uqd_surge_kpa)
  neighbor_flow_drop_pct = max(0.0, (1.0 - min_neighbor_flow_lpm / float(tray_spec["nominal_flow_lpm"])) * 100.0)
  checks = {
    "water_hammer_pressure": {
      "value": round(float(peak_pressure_kpa), 2),
      "limit": float(limits["max_pressure_kpa_g"]),
      "unit": "kPa(g)",
      "pass": bool(peak_pressure_kpa <= float(limits["max_pressure_kpa_g"])),
    },
    "min_return_pressure_cavitation": {
      "value": round(float(min_p_ret_kpa), 2),
      "limit": float(limits["min_pressure_kpa_g"]),
      "unit": "kPa(g)",
      "pass": bool(min_p_ret_kpa >= float(limits["min_pressure_kpa_g"])),
    },
    "neighbor_gpu_max_tj": {
      "value": round(float(max_neighbor_tj), 2),
      "limit": float(limits["max_neighbor_gpu_tj_c"]),
      "unit": "degC",
      "pass": bool(max_neighbor_tj <= float(limits["max_neighbor_gpu_tj_c"])),
    },
    "target_gpu_max_tj": {
      "value": round(float(max_target_tj), 2),
      "limit": float(limits["max_extracted_gpu_tj_c"]),
      "unit": "degC",
      "pass": bool(max_target_tj <= float(limits["max_extracted_gpu_tj_c"])),
    },
    "neighbor_flow_stability": {
      "value": round(float(neighbor_flow_drop_pct), 2),
      "limit": float(limits["max_neighbor_flow_drop_pct"]),
      "unit": "%",
      "pass": bool(neighbor_flow_drop_pct <= float(limits["max_neighbor_flow_drop_pct"])),
    },
    "cdu_dp_oscillation": {
      "value": round(float(dp_osc_kpa), 2),
      "limit": float(limits["max_dp_oscillation_kpa"]),
      "unit": "kPa",
      "pass": bool(dp_osc_kpa <= float(limits["max_dp_oscillation_kpa"])),
    },
    "safety_interlock_clean": {
      "value": 0 if (interlock_flags["drain_verified"] and not interlock_flags["leak_detected"]) else 1,
      "limit": 0,
      "unit": "violations",
      "pass": bool(interlock_flags["drain_verified"] and not interlock_flags["leak_detected"]),
    },
  }
  overall_pass = all(c["pass"] for c in checks.values())

  return {
    "scenario_id": scenario_id,
    "scenario_name": scenario_name,
    "status": "pass" if overall_pass else "fail",
    "target_trays": list(ops.target_trays),
    "wave_speed_m_s": round(c_wave, 1),
    "dt_moc_ms": round(dt_moc * 1000.0, 3),
    "checks": checks,
    "interlocks_final": interlock_flags,
    "events": events,
    "frame_count": len(frames),
    "frames": frames,
  }
