"""Coupled AIDC multi-grey-box dynamic co-simulation, fault ride-through, and PID oscillation sign-off.

Integrates:
- Parallel grey-box CDUs with independent closed-loop PID controllers, sensor dead-times, and
  shared-manifold hydraulic cross-coupling (incorporating PEX parasitic resistance & holdup volume).
- Thermal buffer tank + FWS primary loop + chiller staging state machine (hysteresis & dwell timers).
- Utility outage -> UPS battery -> genset sync -> chiller restart/ramp fault ride-through.
- Optional native binary FMI 2.0 FMU grey-box execution for encrypted vendor thermal models.
- Quantitative oscillation & anti-phase hydraulic hunting detection with energy conservation audit.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import math
from pathlib import Path
from typing import Any

from texsys.evidence import canonical_digest
from texsys.fmi import NativeFmi2Instance
from texsys.fsm import DeclarativeFsmRuntime, FsmSpec, parse_fsm_spec, verify_fsm
from texsys.mpc import MpcSpec, RecedingHorizonMpc
from texsys.pdk import LibertyTable, load_pdk_module
from texsys_controls.pid import (
  DiscretePidController,
  PidTuning,
  StagingConfig,
  StagingStateMachine,
  analyze_oscillation,
)


WATER_RHO_KG_M3 = 995.0
WATER_CP_KJ_KG_K = 4.18
PG25_CP_KJ_KG_K = 3.92


@dataclass(frozen=True)
class CduGreyBoxSpec:
  cdu_id: str
  rated_kw: float = 800.0
  rated_flow_kg_s: float = 20.0
  shutoff_head_kpa: float = 280.0
  internal_resistance_kpa_per_kg2_s2: float = 0.25
  approach_k: float = 3.0
  pid: PidTuning = field(
    default_factory=lambda: PidTuning(
      kp=0.14,
      ki=0.012,
      kd=0.15,
      output_min=0.25,
      output_max=1.0,
      deadband=0.15,
      max_rate_per_s=0.12,
      dead_time_s=2.0,
      reverse_acting=False,
    )
  )
  setpoint_offset_c: float = 0.0
  fmu_path: Path | None = None


@dataclass(frozen=True)
class AidcPlantConfig:
  name: str
  design_it_liquid_kw: float
  tcs_supply_setpoint_c: float = 32.0
  fws_supply_setpoint_c: float = 24.0
  max_tcs_supply_c: float = 40.0
  max_rack_c: float = 65.0
  rack_thermal_capacity_kj_k: float = 18000.0
  tcs_base_volume_m3: float = 4.5
  pex_tcs_holdup_volume_m3: float = 0.0
  buffer_tank_volume_m3: float = 45.0
  pex_fws_holdup_volume_m3: float = 0.0
  manifold_resistance_kpa_per_kg2_s2: float = 0.018
  pex_manifold_extra_resistance_kpa_per_kg2_s2: float = 0.0
  chiller_unit_kw: float = 1800.0
  chiller_count: int = 3
  chiller_staging: StagingConfig = field(
    default_factory=lambda: StagingConfig(
      total_units=3,
      min_active=1,
      stage_up_load_ratio=0.82,
      stage_down_load_ratio=0.40,
      stage_up_delay_s=15.0,
      stage_down_delay_s=45.0,
      min_on_s=60.0,
      min_off_s=60.0,
    )
  )
  cdus: tuple[CduGreyBoxSpec, ...] = field(
    default_factory=lambda: (
      CduGreyBoxSpec("CDU-1"),
      CduGreyBoxSpec("CDU-2"),
      CduGreyBoxSpec("CDU-3"),
    )
  )
  wet_bulb_c: float = 24.0
  chiller_liberty: LibertyTable | None = None
  cdu_liberty: LibertyTable | None = None
  supervisory_mpc: MpcSpec | None = None
  # A declared chiller operating point opts into paired, strict performance curves.
  # Legacy reference studies retain their original lumped-loop approximation.
  chiller_curve_inputs: dict[str, float] | None = None


@dataclass(frozen=True)
class DynamicScenario:
  name: str
  description: str
  duration_s: float = 360.0
  step_s: float = 1.0
  initial_load_fraction: float = 0.75
  # Step load disturbance
  step_load_at_s: float | None = None
  step_load_ramp_s: float = 10.0
  target_load_fraction: float = 1.0
  # Utility outage / chiller trip disturbance
  outage_start_s: float | None = None
  outage_duration_s: float = 10.0
  genset_sync_s: float = 15.0
  chiller_restart_delay_s: float = 45.0
  chiller_ramp_s: float = 60.0
  # Single CDU trip disturbance
  cdu_trip_id: str | None = None
  cdu_trip_at_s: float | None = None
  # Acceptance limits
  max_tcs_tail_p2p_c: float = 0.8
  max_cdu_flow_spread_p2p_kg_s: float = 3.5
  max_staging_transitions: int = 6
  analysis_start_s: float = 120.0
  tail_window_s: float = 120.0


def _solve_parallel_manifold_flows(
  speeds: list[float],
  cdus: tuple[CduGreyBoxSpec, ...],
  active_mask: list[bool],
  r_manifold: float,
) -> tuple[list[float], float]:
  """Solve coupled parallel pump flows discharging into a shared manifold.

  For each active CDU i: H0_i * u_i^2 - k_int_i * m_i^2 = P_man, where
  P_man = r_manifold * (sum m_i)^2. Solved via exact monotonic bisection on P_man.
  """
  heads = [
    (c.shutoff_head_kpa * (u * u)) if act else 0.0
    for c, u, act in zip(cdus, speeds, active_mask, strict=True)
  ]
  h_max = max(heads, default=0.0)
  if h_max <= 1e-9:
    return [0.0] * len(cdus), 0.0

  def _flows_at_p(p_man: float) -> list[float]:
    flows: list[float] = []
    for c, h, act in zip(cdus, heads, active_mask, strict=True):
      if not act or h <= p_man:
        flows.append(0.0)
      else:
        flows.append(math.sqrt((h - p_man) / max(1e-6, c.internal_resistance_kpa_per_kg2_s2)))
    return flows

  lo, hi = 0.0, h_max
  for _ in range(42):
    mid = 0.5 * (lo + hi)
    q_sum = sum(_flows_at_p(mid))
    p_req = r_manifold * q_sum * q_sum
    if p_req > mid:
      lo = mid
    else:
      hi = mid
  p_eq = 0.5 * (lo + hi)
  return _flows_at_p(p_eq), p_eq


def _load_fraction_at(t: float, sc: DynamicScenario) -> float:
  if sc.step_load_at_s is None or t < sc.step_load_at_s:
    return sc.initial_load_fraction
  if sc.step_load_ramp_s <= 0.0:
    return sc.target_load_fraction
  frac = min(1.0, (t - sc.step_load_at_s) / sc.step_load_ramp_s)
  return sc.initial_load_fraction + (sc.target_load_fraction - sc.initial_load_fraction) * frac


def derive_scenario_from_tsrc(
  scenario: DynamicScenario,
  tsrc_report: dict[str, Any],
) -> tuple[DynamicScenario, dict[str, Any]]:
  """Propagate verified TSRC cold-start DAG timings and fail-safe findings into a DynamicScenario.

  Guarantees cosim outage delays are never optimistically shorter than the TSRC black-start schedule,
  and marks the outage FSM provenance as ``derived`` + ``safety_critical=True``.
  """
  cold_start = tsrc_report.get("cold_start") or {}
  genset_steps = tsrc_report.get("genset_steps") or {}
  fault_recovery = tsrc_report.get("fault_recovery") or {}
  tsrc_status = str(tsrc_report.get("status") or "indeterminate")
  tsrc_violations = list(tsrc_report.get("violations") or [])
  cycle_nodes = list(cold_start.get("cycle_nodes") or [])

  derived_genset_sync_s = scenario.genset_sync_s
  for g_rep in genset_steps.values():
    if isinstance(g_rep, dict):
      f_rec = g_rep.get("freq_recovery_s")
      v_rec = g_rep.get("voltage_recovery_s")
      if isinstance(f_rec, (int, float)) and isinstance(v_rec, (int, float)):
        derived_genset_sync_s = max(derived_genset_sync_s, float(max(f_rec, v_rec)))

  total_ready_s = cold_start.get("total_ready_s")
  derived_chiller_restart_s = scenario.chiller_restart_delay_s
  if isinstance(total_ready_s, (int, float)) and total_ready_s > 0:
    # Cold-start DAG total_ready_s covers genset sync + chiller restart lockout
    implied_restart_s = max(0.0, float(total_ready_s) - derived_genset_sync_s)
    derived_chiller_restart_s = max(derived_chiller_restart_s, implied_restart_s)

  for batch in cold_start.get("batches") or []:
    if isinstance(batch, dict):
      bid = str(batch.get("id") or "").lower()
      start_s = batch.get("scheduled_start_s")
      if ("chiller" in bid or "cooling" in bid) and isinstance(start_s, (int, float)):
        derived_chiller_restart_s = max(derived_chiller_restart_s, float(start_s))

  derived_failures: list[str] = []
  if cycle_nodes:
    derived_failures.append(f"tsrc-blackstart-cycle:{','.join(str(n) for n in cycle_nodes)}")
  if tsrc_status != "pass":
    for v in tsrc_violations:
      rule = v.get("rule", "TSRC-FAIL")
      target = v.get("target", "tsrc")
      derived_failures.append(f"tsrc-coupled-violation:{rule}:{target}")
    if not tsrc_violations:
      derived_failures.append(f"tsrc-not-passed:{tsrc_status}")

  updated = replace(
    scenario,
    genset_sync_s=round(derived_genset_sync_s, 3),
    chiller_restart_delay_s=round(derived_chiller_restart_s, 3),
  )
  provenance = {
    "coupled": True,
    "state": "known",
    "safety_critical": True,
    "fail_safe_state": "ups-battery-outage",
    "source": f"tsrc-sequence-study:{tsrc_report.get('scope', 'tsrc')}",
    "tsrc_status": tsrc_status,
    "tsrc_system_digest": tsrc_report.get("system_digest"),
    "tsrc_procedures_digest": tsrc_report.get("procedures_digest"),
    "derived_genset_sync_s": updated.genset_sync_s,
    "derived_chiller_restart_delay_s": updated.chiller_restart_delay_s,
    "cold_start_total_ready_s": total_ready_s,
    "actuator_count": len((fault_recovery.get("actuators") or {}) if isinstance(fault_recovery, dict) else {}),
    "failures": derived_failures,
  }
  return updated, provenance


def build_outage_recovery_fsm(
  scenario: DynamicScenario,
  *,
  tsrc_provenance: dict[str, Any] | None = None,
) -> FsmSpec:
  """Construct and verify a declarative outage-ride-through recovery FSM for a scenario."""
  param_state = str(tsrc_provenance.get("state", "known")) if tsrc_provenance else "assumed"
  param_source = str(tsrc_provenance.get("source", "tsrc-sequence-study")) if tsrc_provenance else "DynamicScenario"
  safety_critical = bool(tsrc_provenance.get("safety_critical", True)) if tsrc_provenance else False
  payload = {
    "schema_version": 1,
    "kind": "fsm",
    "model": f"aidc-outage-recovery-{scenario.name}",
    "state": param_state,
    "source": param_source if tsrc_provenance else "AIDC 市电闪断 -> UPS -> 柴发并机 -> 冷机锁定重启声明式恢复状态机",
    "safety_critical": safety_critical,
    **({"fail_safe_state": str(tsrc_provenance.get("fail_safe_state", "ups-battery-outage"))} if safety_critical else {}),
    "initial_state": "utility-normal",
    "inputs": [
      {"name": "outage_trip", "unit": "1", "type": "boolean", "default": False},
      {"name": "utility_restored", "unit": "1", "type": "boolean", "default": False},
    ],
    "outputs": [
      {"name": "chiller_permitted", "unit": "1", "type": "boolean", "default": True},
    ],
    "parameters": {
      "outage_duration_s": {"value": max(0.0, scenario.outage_duration_s), "unit": "s", "state": param_state, "source": param_source},
      "genset_sync_s": {"value": max(0.0, scenario.genset_sync_s), "unit": "s", "state": param_state, "source": param_source},
      "chiller_restart_delay_s": {"value": max(0.0, scenario.chiller_restart_delay_s), "unit": "s", "state": param_state, "source": param_source},
      "chiller_ramp_s": {"value": max(0.0, scenario.chiller_ramp_s), "unit": "s", "state": param_state, "source": param_source},
    },
    "states": {
      "utility-normal": {"index": 0, "outputs": {"chiller_permitted": True}},
      "ups-battery-outage": {"index": 1, "max_dwell_s": max(0.5, scenario.outage_duration_s), "outputs": {"chiller_permitted": False}},
      "genset-crank-sync": {"index": 2, "max_dwell_s": max(0.5, scenario.genset_sync_s), "outputs": {"chiller_permitted": False}},
      "chiller-restart-lockout": {"index": 3, "max_dwell_s": max(0.5, scenario.chiller_restart_delay_s), "outputs": {"chiller_permitted": False}},
      "chiller-ramping": {"index": 4, "max_dwell_s": max(0.5, scenario.chiller_ramp_s), "outputs": {"chiller_permitted": True}},
      "genset-recovered": {"index": 5, "outputs": {"chiller_permitted": True}},
    },
    "transitions": [
      {
        "id": "trip-to-ups",
        "from": ["utility-normal", "genset-recovered"],
        "to": "ups-battery-outage",
        "priority": 100,
        "preemptive": True,
        "guard": {"var": "outage_trip", "op": "==", "value": True},
        "reason": "Utility outage triggers UPS battery ride-through.",
      },
      {
        "id": "ups-to-genset-sync",
        "from": "ups-battery-outage",
        "to": "genset-crank-sync",
        "priority": 10,
        "after_s": "outage_duration_s",
        "reason": "Outage transfer / genset cranking started.",
      },
      {
        "id": "genset-sync-to-lockout",
        "from": "genset-crank-sync",
        "to": "chiller-restart-lockout",
        "priority": 10,
        "after_s": "genset_sync_s",
        "reason": "Genset synchronized; chiller restart timer running.",
      },
      {
        "id": "lockout-to-ramp",
        "from": "chiller-restart-lockout",
        "to": "chiller-ramping",
        "priority": 10,
        "after_s": "chiller_restart_delay_s",
        "reason": "Chiller restart lockout cleared.",
      },
      {
        "id": "ramp-to-recovered",
        "from": "chiller-ramping",
        "to": "genset-recovered",
        "priority": 10,
        "after_s": "chiller_ramp_s",
        "reason": "Chiller ramp complete.",
      },
      {
        "id": "genset-to-utility",
        "from": "genset-recovered",
        "to": "utility-normal",
        "priority": 5,
        "guard": {"var": "utility_restored", "op": "==", "value": True},
        "reason": "Utility power restored.",
      },
    ],
  }
  return parse_fsm_spec(payload)


def _chiller_availability_at(t: float, sc: DynamicScenario) -> tuple[float, str]:
  """Return (available_capacity_fraction, electrical_state) during utility outage & recovery."""
  if sc.outage_start_s is None or t < sc.outage_start_s:
    return 1.0, "utility-normal"
  elapsed = t - sc.outage_start_s
  if elapsed < sc.outage_duration_s:
    return 0.0, "ups-battery-outage"
  power_restored_elapsed = elapsed - sc.outage_duration_s
  if power_restored_elapsed < sc.genset_sync_s:
    return 0.0, "genset-crank-sync"
  restart_elapsed = power_restored_elapsed - sc.genset_sync_s
  if restart_elapsed < sc.chiller_restart_delay_s:
    return 0.0, "chiller-restart-lockout"
  ramp_elapsed = restart_elapsed - sc.chiller_restart_delay_s
  if sc.chiller_ramp_s <= 0.0 or ramp_elapsed >= sc.chiller_ramp_s:
    return 1.0, "genset-recovered"
  return min(1.0, ramp_elapsed / sc.chiller_ramp_s), "chiller-ramping"


def pump_basis_issue(table: LibertyTable, point) -> str | None:
  """Keep raw table points for audit, including contradictions with the declared ceiling."""
  limit = table.operating_envelope.get("dual_pump_max_kw")
  if limit is None:
    return None
  power = point.outputs.get("pump_power_kw")
  if not power or not isinstance(limit, (float, int)) or not math.isfinite(limit) or limit <= 0:
    return "missing-pump-power-basis"
  if power["value"] > limit:
    return "dual-pump-envelope-conflict"
  if power["upper"] > limit:
    return "dual-pump-uncertainty-crosses-limit"
  return None


def run_aidc_cosim_scenario(
  plant: AidcPlantConfig,
  scenario: DynamicScenario,
  *,
  tsrc_report: dict[str, Any] | None = None,
) -> dict[str, Any]:
  """Execute one coupled multi-grey-box dynamic scenario and return structured sign-off evidence."""
  tsrc_provenance: dict[str, Any] | None = None
  if tsrc_report is not None:
    scenario, tsrc_provenance = derive_scenario_from_tsrc(scenario, tsrc_report)

  if not plant.cdus or plant.design_it_liquid_kw <= 0 or scenario.step_s <= 0 or scenario.duration_s <= 0:
    return {
      "scenario": scenario.name,
      "status": "indeterminate",
      "reason": "invalid-or-incomplete-plant-or-scenario-inputs",
    }

  # Evaluate available capacity at full load. The FWS tank and CHW outlet are
  # distinct temperatures. Neither the reference COP nor any mixing bonus is
  # credited against the thermal balance.
  liberty_notes: list[str] = []
  strict_curves = plant.chiller_curve_inputs is not None
  curve_evidence: dict[str, Any] = {}
  chiller_kw = plant.chiller_unit_kw
  if strict_curves:
    if plant.chiller_liberty is None or plant.cdu_liberty is None:
      return {"scenario": scenario.name, "status": "indeterminate", "reason": "paired-liberty-tables-required"}
    ev = plant.chiller_liberty.evaluate({**plant.chiller_curve_inputs, "load_fraction": 1.0})
    curve_evidence["chiller"] = ev.as_dict()
    if ev.status == "indeterminate":
      return {
        "scenario": scenario.name, "status": "indeterminate",
        "reason": f"chiller-liberty-out-of-envelope:{ev.reason}",
        "liberty_evaluation": ev.as_dict(), "curve_evidence": curve_evidence,
      }
    if "capacity_factor" in ev.outputs:
      chiller_kw *= ev.value("capacity_factor")
    else:
      chiller_kw = min(chiller_kw, ev.value("cooling_capacity_kw"))
    curve_evidence["available_chiller_unit_kw"] = chiller_kw
    liberty_notes.append(f"chiller-liberty:{ev.model}({ev.status})")
    liberty_notes.append(f"cdu-liberty:{plant.cdu_liberty.model}({plant.cdu_liberty.state})")
  elif plant.chiller_liberty is not None:
    chw_query_c = min(plant.fws_supply_setpoint_c, plant.chiller_liberty.axes[2].maximum)
    ev = plant.chiller_liberty.evaluate({
      "load_fraction": max(0.25, min(1.0, scenario.initial_load_fraction)),
      "wet_bulb_c": plant.wet_bulb_c,
      "chw_supply_c": chw_query_c,
    })
    if ev.status == "indeterminate":
      return {
        "scenario": scenario.name,
        "status": "indeterminate",
        "reason": f"chiller-liberty-out-of-envelope:{ev.reason}",
        "liberty_evaluation": ev.as_dict(),
      }
    liberty_notes.append(f"chiller-liberty:{plant.chiller_liberty.model}({ev.status})")

  c_rack = plant.rack_thermal_capacity_kj_k
  tcs_vol = plant.tcs_base_volume_m3 + plant.pex_tcs_holdup_volume_m3
  buf_vol = plant.buffer_tank_volume_m3 + plant.pex_fws_holdup_volume_m3
  c_tcs = WATER_RHO_KG_M3 * PG25_CP_KJ_KG_K * tcs_vol
  c_buf = WATER_RHO_KG_M3 * WATER_CP_KJ_KG_K * buf_vol
  r_manifold = plant.manifold_resistance_kpa_per_kg2_s2 + plant.pex_manifold_extra_resistance_kpa_per_kg2_s2

  # Initial steady-state equilibrium
  q_it0 = plant.design_it_liquid_kw * scenario.initial_load_fraction
  t_buf = plant.fws_supply_setpoint_c
  t_tcs = plant.tcs_supply_setpoint_c
  ua_rack = plant.design_it_liquid_kw / 18.0  # nominal 18 K cold-plate delta-T at 100% IT load
  t_rack = t_tcs + q_it0 / ua_rack

  # Initialize per-CDU independent PID controllers & optional native binary FMUs.
  init_speed = max(0.35, min(0.95, 0.35 + 0.55 * scenario.initial_load_fraction))
  pids = [DiscretePidController(c.pid, initial_output=init_speed) for c in plant.cdus]
  native_fmus: dict[str, NativeFmi2Instance] = {}
  for c in plant.cdus:
    if c.fmu_path is not None:
      inst = NativeFmi2Instance(c.fmu_path, f"cosim_{c.cdu_id}")
      inst.initialize(start_time=0.0)
      native_fmus[c.cdu_id] = inst

  staging = StagingStateMachine(
    plant.chiller_staging,
    initial_active=max(1, min(plant.chiller_count, math.ceil(q_it0 / max(1.0, 0.75 * chiller_kw)))),
  )
  outage_fsm_spec = build_outage_recovery_fsm(scenario, tsrc_provenance=tsrc_provenance)
  outage_fsm_report = verify_fsm(outage_fsm_spec)
  outage_fsm = DeclarativeFsmRuntime(outage_fsm_spec)

  mpc_solver = RecedingHorizonMpc(plant.supervisory_mpc) if plant.supervisory_mpc is not None else None
  active_fws_setpoint_c = plant.fws_supply_setpoint_c
  next_mpc_t = 0.0
  mpc_setpoint_hist: list[float] = []

  times_s: list[float] = []
  t_rack_hist: list[float] = []
  t_tcs_hist: list[float] = []
  t_buf_hist: list[float] = []
  q_it_hist: list[float] = []
  q_cdu_total_hist: list[float] = []
  q_chiller_hist: list[float] = []
  p_man_hist: list[float] = []
  cdu_flow_hist: dict[str, list[float]] = {c.cdu_id: [] for c in plant.cdus}
  cdu_speed_hist: dict[str, list[float]] = {c.cdu_id: [] for c in plant.cdus}
  flow_spread_hist: list[float] = []
  active_chillers_hist: list[int] = []
  elec_state_transitions: list[dict[str, Any]] = []

  prev_elec_state = ""
  e_in_kj = 0.0
  e_out_kj = 0.0
  e_init_kj = c_rack * t_rack + c_tcs * t_tcs + c_buf * t_buf
  first_rack_exceed_s: float | None = None
  first_tcs_exceed_s: float | None = None
  cdu_local_temp = [t_tcs for _ in plant.cdus]

  dt = scenario.step_s
  substeps = max(1, math.ceil(dt / 0.25))
  dt_sub = dt / substeps
  num_steps = int(round(scenario.duration_s / dt))

  try:
    for step_idx in range(num_steps + 1):
      t = round(step_idx * dt, 6)
      load_frac = _load_fraction_at(t, scenario)
      q_it = plant.design_it_liquid_kw * load_frac
      chiller_avail, elec_state = _chiller_availability_at(t, scenario)
      trip_now = scenario.outage_start_s is not None and abs(t - scenario.outage_start_s) < 0.5 * dt
      outage_fsm.step(t, {"outage_trip": trip_now, "utility_restored": False})
      if elec_state != prev_elec_state:
        elec_state_transitions.append({"at_s": t, "state": elec_state, "fsm_state": outage_fsm.current_state})
        prev_elec_state = elec_state

      if mpc_solver is not None and t + 1e-9 >= next_mpc_t:
        horizon = mpc_solver.spec.prediction_horizon
        mpc_dt = mpc_solver.spec.sample_time_s
        d_forecast = [
          {
            d.name: (plant.design_it_liquid_kw * _load_fraction_at(t + k * mpc_dt, scenario) / 1000.0)
            if "mw" in d.name
            else (plant.design_it_liquid_kw * _load_fraction_at(t + k * mpc_dt, scenario))
            for d in mpc_solver.spec.disturbances
          }
          for k in range(horizon)
        ]
        x_map: dict[str, float] = {}
        for st in mpc_solver.spec.states:
          x_map[st.name] = t_tcs if "tcs" in st.name else t_buf
        mpc_res = mpc_solver.solve(t, x_map, disturbance_forecast=d_forecast)
        first_ctrl = mpc_solver.spec.controls[0].name
        active_fws_setpoint_c = min(plant.max_tcs_supply_c - 4.0, max(12.0, mpc_res.commands[first_ctrl]))
        next_mpc_t = round(next_mpc_t + mpc_dt, 9)
      if mpc_solver is not None:
        mpc_setpoint_hist.append(round(active_fws_setpoint_c, 4))

      active_cdu_mask = [
        not (scenario.cdu_trip_id == c.cdu_id and scenario.cdu_trip_at_s is not None and t >= scenario.cdu_trip_at_s)
        for c in plant.cdus
      ]

      # Each grey-box CDU runs its own independent PID controller on its local sensor reading.
      speeds: list[float] = []
      for i, (c, pid, act) in enumerate(zip(plant.cdus, pids, active_cdu_mask, strict=True)):
        if not act:
          speeds.append(0.0)
        else:
          u = pid.step(t, cdu_local_temp[i], plant.tcs_supply_setpoint_c + c.setpoint_offset_c, dt)
          speeds.append(u)

      flows, p_man = _solve_parallel_manifold_flows(speeds, plant.cdus, active_cdu_mask, r_manifold)
      active_flows = [f for f, act in zip(flows, active_cdu_mask, strict=True) if act]
      flow_spread = (max(active_flows) - min(active_flows)) if len(active_flows) >= 2 else 0.0

      # Compute heat removed by each CDU (coupled primary valve modulation + secondary flow + HX driving head).
      total_flow = sum(flows)
      q_cdu_each: list[float] = []
      for i, (c, m_dot, u, act) in enumerate(zip(plant.cdus, flows, speeds, active_cdu_mask, strict=True)):
        if not act or m_dot <= 1e-6:
          q_cdu_each.append(0.0)
          continue
        approach = c.approach_k
        cooling_limit_kw = c.rated_kw
        if strict_curves and plant.cdu_liberty is not None:
          # The valve requests u * rated_kw. Its normalized cooling duty is the
          # curve input; pump mass flow remains independent in the HX equation.
          ev_c = plant.cdu_liberty.evaluate({"load_fraction": u, "fws_supply_c": t_buf})
          if ev_c.status == "indeterminate":
            # A missing/out-of-domain starting point has no solution. A verified
            # in-domain trajectory that already left the declared equipment
            # operating range has failed ride-through, without extrapolating HX duty.
            fws_range = plant.cdu_liberty.operating_envelope.get("fws_supply_range_c")
            left_fws_range = (
              t > 0 and isinstance(fws_range, list) and len(fws_range) == 2
              and fws_range[0] <= plant.fws_supply_setpoint_c <= fws_range[1]
              and not fws_range[0] <= t_buf <= fws_range[1]
            )
            exceeded = (
              first_rack_exceed_s is not None or first_tcs_exceed_s is not None
              or t_rack > plant.max_rack_c or t_tcs > plant.max_tcs_supply_c or left_fws_range
            )
            return {
              "scenario": scenario.name, "status": "fail" if exceeded else "indeterminate",
              "reason": f"cdu-liberty-out-of-envelope:{c.cdu_id}@{t}s:{ev_c.reason}",
              "liberty_evaluation": ev_c.as_dict(),
              "curve_evidence": {**curve_evidence, "rejected_cdu": ev_c.as_dict()},
              "thermal_limits": {
                "first_rack_exceed_s": first_rack_exceed_s, "first_tcs_exceed_s": first_tcs_exceed_s,
                "rack_c": t_rack, "tcs_supply_c": t_tcs, "buffer_c": t_buf,
                "first_fws_envelope_exit_s": t if left_fws_range else None,
              },
            }
          issue = pump_basis_issue(plant.cdu_liberty, ev_c)
          if issue:
            return {"scenario": scenario.name, "status": "indeterminate", "reason": f"{issue}:{c.cdu_id}@{t}s",
                    "curve_evidence": {**curve_evidence, "rejected_cdu": ev_c.as_dict()}}
          if "cdu" not in curve_evidence:
            curve_evidence["cdu"] = ev_c.as_dict()
            curve_evidence["first_cdu_id"] = c.cdu_id
          approach = ev_c.value("approach_k")
          cooling_limit_kw = min(c.rated_kw, ev_c.value("max_cooling_kw"))
        elif plant.cdu_liberty is not None:
          lf = max(0.2, min(1.0, m_dot / max(1e-3, c.rated_flow_kg_s)))
          ev_c = plant.cdu_liberty.evaluate(
            {"load_fraction": lf, "fws_supply_c": max(18.0, min(30.0, t_buf))},
            allow_clamp=True,
          )
          if ev_c.status != "indeterminate":
            approach = ev_c.value("approach_k")

        # CDU heat transfer is bounded by:
        # 1) primary FWS control valve + VFD modulation command u_i * rated_kw
        # 2) Second-law counter-flow HX pinch floor: T_tcs_supply cannot be cooled below (T_buf + approach)
        t_floor = t_buf + approach
        driving_dt = max(0.0, t_tcs - t_floor)
        flow_ratio = min(1.25, m_dot / max(1e-3, c.rated_flow_kg_s))
        hx_ceiling_kw = (c.rated_kw / 4.5) * flow_ratio * driving_dt
        valve_cmd_kw = c.rated_kw * max(0.0, min(1.0, u))
        q_i = min(cooling_limit_kw, valve_cmd_kw, hx_ceiling_kw)
        if c.cdu_id in native_fmus:
          fmu = native_fmus[c.cdu_id]
          fmu.set_inputs({"t_in_c": t_buf + approach, "q_kw": q_i})
          fmu.do_step(t, dt)
          outs = fmu.get_outputs()
          if "t_out_c" in outs:
            cdu_local_temp[i] = outs["t_out_c"]
        else:
          mean_flow = total_flow / max(1, sum(active_cdu_mask))
          flow_imbalance_dt = 3.2 * (mean_flow - m_dot) / max(1.0, mean_flow)
          cdu_local_temp[i] = t_tcs + flow_imbalance_dt
        q_cdu_each.append(q_i)

      q_cdu_total = sum(q_cdu_each)

      # Chiller staging + capacity with utility outage / restart availability
      avail_chillers = plant.chiller_count if chiller_avail > 0.0 else 0
      staged = staging.step(t, q_cdu_total, chiller_kw, available_units=avail_chillers)
      q_chiller_max = staged * chiller_kw * chiller_avail
      # Proportional chiller capacity regulation to hold FWS buffer tank at (optionally MPC-supervised) setpoint
      q_chiller = min(q_chiller_max, max(0.0, 280.0 * (t_buf - active_fws_setpoint_c) + 0.85 * q_cdu_total * chiller_avail))

      # Record telemetry at step t before advancing to t + dt
      times_s.append(t)
      t_rack_hist.append(round(t_rack, 4))
      t_tcs_hist.append(round(t_tcs, 4))
      t_buf_hist.append(round(t_buf, 4))
      q_it_hist.append(round(q_it, 3))
      q_cdu_total_hist.append(round(q_cdu_total, 3))
      q_chiller_hist.append(round(q_chiller, 3))
      p_man_hist.append(round(p_man, 3))
      flow_spread_hist.append(round(flow_spread, 4))
      active_chillers_hist.append(staged)
      for c, m_dot, u in zip(plant.cdus, flows, speeds, strict=True):
        cdu_flow_hist[c.cdu_id].append(round(m_dot, 4))
        cdu_speed_hist[c.cdu_id].append(round(u, 4))

      if first_rack_exceed_s is None and t_rack > plant.max_rack_c:
        first_rack_exceed_s = t
      if first_tcs_exceed_s is None and t_tcs > plant.max_tcs_supply_c:
        first_tcs_exceed_s = t

      if step_idx == num_steps:
        break

      # Advance continuous thermal states with RK2 (midpoint) substeps for strict energy balance
      for _ in range(substeps):
        def _derivs(tr: float, tt: float, tb: float) -> tuple[float, float, float]:
          q_rack_to_tcs = ua_rack * (tr - tt)
          dtr = (q_it - q_rack_to_tcs) / c_rack
          dtt = (q_rack_to_tcs - q_cdu_total) / c_tcs
          dtb = (q_cdu_total - q_chiller) / c_buf
          return dtr, dtt, dtb

        k1 = _derivs(t_rack, t_tcs, t_buf)
        k2 = _derivs(
          t_rack + 0.5 * dt_sub * k1[0],
          t_tcs + 0.5 * dt_sub * k1[1],
          t_buf + 0.5 * dt_sub * k1[2],
        )
        t_rack += dt_sub * k2[0]
        t_tcs += dt_sub * k2[1]
        t_buf += dt_sub * k2[2]
        e_in_kj += q_it * dt_sub
        e_out_kj += q_chiller * dt_sub
  finally:
    for inst in native_fmus.values():
      inst.close()

  e_final_kj = c_rack * t_rack + c_tcs * t_tcs + c_buf * t_buf
  delta_e_kj = e_final_kj - e_init_kj
  energy_residual_kj = abs((e_in_kj - e_out_kj) - delta_e_kj)
  energy_error_pct = (100.0 * energy_residual_kj / max(1.0, e_in_kj))

  tcs_osc = analyze_oscillation(
    times_s,
    t_tcs_hist,
    setpoint=plant.tcs_supply_setpoint_c,
    analysis_start_s=scenario.analysis_start_s,
    tail_window_s=scenario.tail_window_s,
    max_tail_p2p=scenario.max_tcs_tail_p2p_c,
  )
  # Check per-CDU hydraulic hunting by analyzing individual CDU flow oscillation as well as spread.
  per_cdu_osc = {
    c.cdu_id: analyze_oscillation(
      times_s,
      cdu_flow_hist[c.cdu_id],
      analysis_start_s=scenario.analysis_start_s,
      tail_window_s=scenario.tail_window_s,
      max_tail_p2p=scenario.max_cdu_flow_spread_p2p_kg_s,
    )
    for c in plant.cdus
  }
  oscillating_cdus = [
    cid for cid, report in per_cdu_osc.items() if report["classification"] == "oscillating_fail"
  ]

  peak_rack_c = max(t_rack_hist)
  peak_tcs_c = max(t_tcs_hist)
  peak_buf_c = max(t_buf_hist)
  peak_flow_spread = max(flow_spread_hist)

  failures: list[str] = []
  if peak_rack_c > plant.max_rack_c:
    failures.append(f"rack-overtemp:{peak_rack_c:.2f}C>{plant.max_rack_c:.2f}C(at {first_rack_exceed_s}s)")
  if peak_tcs_c > plant.max_tcs_supply_c:
    failures.append(f"tcs-overtemp:{peak_tcs_c:.2f}C>{plant.max_tcs_supply_c:.2f}C(at {first_tcs_exceed_s}s)")
  if tcs_osc["classification"] == "oscillating_fail":
    failures.append(
      f"tcs-temp-oscillation:p2p={tcs_osc['tail_peak_to_peak']}K(period={tcs_osc['estimated_period_s']}s)"
    )
  if oscillating_cdus:
    failures.append(f"parallel-cdu-hydraulic-hunting:{','.join(oscillating_cdus)}")
  if staging.stage_transitions > scenario.max_staging_transitions:
    failures.append(f"chiller-short-cycling:{staging.stage_transitions}>{scenario.max_staging_transitions}")
  if energy_error_pct > 0.5:
    failures.append(f"energy-conservation-error:{energy_error_pct:.4f}%")
  if tsrc_provenance is not None and tsrc_provenance.get("failures"):
    failures.extend(tsrc_provenance["failures"])

  status = "fail" if failures else "pass"
  summary = {
    "schema_version": 1,
    "scenario": scenario.name,
    "description": scenario.description,
    "plant": plant.name,
    "status": status,
    "failures": failures,
    "thermal_limits": {
      "peak_rack_c": round(peak_rack_c, 3),
      "max_rack_c": plant.max_rack_c,
      "rack_margin_k": round(plant.max_rack_c - peak_rack_c, 3),
      "first_rack_exceed_s": first_rack_exceed_s,
      "peak_tcs_supply_c": round(peak_tcs_c, 3),
      "max_tcs_supply_c": plant.max_tcs_supply_c,
      "tcs_margin_k": round(plant.max_tcs_supply_c - peak_tcs_c, 3),
      "first_tcs_exceed_s": first_tcs_exceed_s,
      "peak_buffer_c": round(peak_buf_c, 3),
    },
    "control_stability": {
      "tcs_temperature_oscillation": tcs_osc,
      "per_cdu_flow_oscillation": per_cdu_osc,
      "oscillating_cdus": oscillating_cdus,
      "peak_cdu_flow_spread_kg_s": round(peak_flow_spread, 3),
      "staging_transitions": staging.stage_transitions,
      "staging_trace": staging.trace,
    },
    "electrical_transitions": elec_state_transitions,
    "outage_fsm": {
      "verification": outage_fsm_report.as_dict(),
      "final_state": outage_fsm.current_state,
      "transitions": outage_fsm.trace,
    },
    **({"tsrc_coupling": tsrc_provenance} if tsrc_provenance is not None else {}),
    **({
      "mpc_summary": {
        "model": mpc_solver.spec.model,
        "solve_count": mpc_solver.solve_count,
        "fallback_count": mpc_solver.fallback_count,
        "fws_setpoint_trajectory_c": mpc_setpoint_hist[::5],
        "trace": mpc_solver.trace,
      }
    } if mpc_solver is not None else {}),
    "energy_conservation": {
      "energy_in_kj": round(e_in_kj, 2),
      "energy_out_kj": round(e_out_kj, 2),
      "stored_delta_kj": round(delta_e_kj, 2),
      "residual_kj": round(energy_residual_kj, 4),
      "relative_error_pct": round(energy_error_pct, 6),
    },
    "pex_coupling": {
      "pex_tcs_holdup_volume_m3": plant.pex_tcs_holdup_volume_m3,
      "pex_fws_holdup_volume_m3": plant.pex_fws_holdup_volume_m3,
      "pex_manifold_extra_resistance_kpa_per_kg2_s2": plant.pex_manifold_extra_resistance_kpa_per_kg2_s2,
      "total_buffer_volume_m3": round(buf_vol, 3),
    },
    "liberty_notes": liberty_notes,
    **({"curve_evidence": curve_evidence} if strict_curves else {}),
    "native_fmus_used": sorted(native_fmus),
    "trajectories": {
      "times_s": times_s[::5],
      "rack_c": t_rack_hist[::5],
      "tcs_supply_c": t_tcs_hist[::5],
      "buffer_c": t_buf_hist[::5],
      "q_it_kw": q_it_hist[::5],
      "q_cdu_total_kw": q_cdu_total_hist[::5],
      "q_chiller_kw": q_chiller_hist[::5],
      "manifold_pressure_kpa": p_man_hist[::5],
      "cdu_flow_kg_s": {k: v[::5] for k, v in cdu_flow_hist.items()},
    },
  }
  summary["digest"] = canonical_digest({
    "scenario": scenario.name,
    "status": status,
    "thermal_limits": summary["thermal_limits"],
    **({"curve_evidence": curve_evidence} if strict_curves else {}),
    "failures": failures,
  })
  return summary


def default_slow_loop_scenarios() -> tuple[DynamicScenario, ...]:
  """Standard AIDC slow-loop dynamic verification matrix."""
  return (
    DynamicScenario(
      name="gpu_step_load",
      description="GPU 算力集群 40% -> 100% 阶跃负载（10 s 爬坡），验证 CDU 供液超调与闭环稳定",
      duration_s=300.0,
      step_s=1.0,
      initial_load_fraction=0.40,
      step_load_at_s=30.0,
      step_load_ramp_s=10.0,
      target_load_fraction=1.00,
      analysis_start_s=90.0,
      tail_window_s=120.0,
    ),
    DynamicScenario(
      name="utility_outage_ride_through",
      description="市电闪断 10 s -> UPS 切电池 -> 柴发并机 20 s -> 离心冷机重启 120 s + 爬坡 120 s，验证蓄冷罐热惯性穿越",
      duration_s=420.0,
      step_s=1.0,
      initial_load_fraction=1.00,
      outage_start_s=20.0,
      outage_duration_s=10.0,
      genset_sync_s=20.0,
      chiller_restart_delay_s=120.0,
      chiller_ramp_s=120.0,
      analysis_start_s=280.0,
      tail_window_s=120.0,
    ),
    DynamicScenario(
      name="single_cdu_trip_and_hunting",
      description="满载运行中单台 CDU 故障退出，验证剩余并联 CDU 切换承接及共管网 PID 抗振荡稳定性",
      duration_s=300.0,
      step_s=1.0,
      initial_load_fraction=0.90,
      cdu_trip_id="CDU-1",
      cdu_trip_at_s=40.0,
      analysis_start_s=100.0,
      tail_window_s=120.0,
    ),
  )


def run_slow_loop_matrix(
  plant: AidcPlantConfig,
  scenarios: tuple[DynamicScenario, ...] | None = None,
) -> dict[str, Any]:
  """Run the full slow-loop dynamic sign-off matrix against a candidate AIDC plant."""
  cases = scenarios if scenarios is not None else default_slow_loop_scenarios()
  results = [run_aidc_cosim_scenario(plant, sc) for sc in cases]
  statuses = {r["status"] for r in results}
  if "indeterminate" in statuses:
    overall = "indeterminate"
  elif "fail" in statuses:
    overall = "fail"
  else:
    overall = "pass"
  return {
    "schema_version": 1,
    "plant": plant.name,
    "status": overall,
    "passed_count": sum(1 for r in results if r["status"] == "pass"),
    "total_count": len(results),
    "scenarios": results,
    "digest": canonical_digest({
      "plant": plant.name,
      "status": overall,
      "scenario_digests": [r.get("digest") for r in results],
    }),
  }


def load_official_pdk_liberties(
  repo_root: Path,
  overrides: dict[str, str | Path] | None = None,
) -> dict[str, LibertyTable]:
  """Use only the specified project's verified package closure."""
  from texsys.locked_assets import locked_module, locked_package_roots

  roots = locked_package_roots(repo_root)
  refs = {
    "cdu": "@hvac-equipment/coolant-distribution-unit",
    "chiller": "@hvac-equipment/water-cooled-chiller",
    "ups": "@electrical/ups-module",
    **(overrides or {}),
  }
  paths = {role: locked_module(roots, str(ref)) for role, ref in refs.items()}
  loaded: dict[str, LibertyTable] = {}
  for role, mod_path in paths.items():
    mod = load_pdk_module(mod_path)
    if mod.liberty is None:
      raise ValueError(f"PDK module for role {role!r} has no Liberty (.lib) table: {mod_path}")
    loaded[role] = mod.liberty
  return loaded
