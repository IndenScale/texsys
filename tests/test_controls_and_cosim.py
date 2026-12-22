"""Tests for closed-loop PID, staging state machine, and AIDC multi-grey-box dynamic co-simulation."""

from __future__ import annotations

import math
from pathlib import Path
import sys
import pytest

from texsys.fmi import build_reference_thermal_lag_fmu
from texsys.pdk import load_pdk_module
from texsys_controls.pid import (
  DiscretePidController,
  PidTuning,
  StagingConfig,
  StagingStateMachine,
  analyze_oscillation,
)


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module", autouse=True)
def _isolate_ambient_domain_modules():
  before = set(sys.modules)
  yield
  for name in list(sys.modules):
    if name not in before and name.startswith("texsys_"):
      sys.modules.pop(name, None)


def _cosim():
  from texsys_datacenter import cosim
  return cosim


def test_controls_library_modules_are_valid_pdk_modules():
  pid_mod = load_pdk_module(ROOT / "packages/controls/src/library/modules/pid-controller")
  stg_mod = load_pdk_module(ROOT / "packages/controls/src/library/modules/staging-controller")
  assert pid_mod.views["symbol"] and pid_mod.views["behavior"]
  assert stg_mod.views["symbol"] and stg_mod.views["behavior"]


def test_pid_controller_deadtime_slew_rate_and_sensor_fault_failsafe():
  tuning = PidTuning(
    kp=0.2,
    ki=0.05,
    kd=0.0,
    output_min=0.2,
    output_max=1.0,
    deadband=0.1,
    max_rate_per_s=0.1,
    dead_time_s=2.0,
    fail_safe_output=1.0,
  )
  pid = DiscretePidController(tuning, initial_output=0.5)
  # First 2 seconds see delayed measurement 32.0 (at setpoint), so output holds at 0.5
  u0 = pid.step(0.0, 32.0, 32.0, 1.0)
  u1 = pid.step(1.0, 36.0, 32.0, 1.0)
  assert math.isclose(u0, 0.5, abs_tol=1e-6)
  assert math.isclose(u1, 0.5, abs_tol=1e-6)
  # By t=3.0s, the +4K jump at t=1.0s exits the 2.0s dead-time buffer -> ramps at max_rate_per_s=0.1
  pid.step(2.0, 36.0, 32.0, 1.0)
  u3 = pid.step(3.0, 36.0, 32.0, 1.0)
  assert u3 > 0.55 and u3 <= 0.6 + 1e-6

  # Sensor quality failure ("bad") drives fail-safe cooling ramp toward 1.0 after delay
  for step_t in range(4, 15):
    u = pid.step(float(step_t), 36.0, 32.0, 1.0, quality="bad")
  assert math.isclose(u, 1.0, abs_tol=1e-6)
  assert any(item["mode"] == "fail-safe" for item in pid.trace)


def test_staging_state_machine_prevents_short_cycling():
  cfg = StagingConfig(
    total_units=3,
    min_active=1,
    stage_up_load_ratio=0.85,
    stage_down_load_ratio=0.45,
    stage_up_delay_s=10.0,
    stage_down_delay_s=20.0,
    min_on_s=60.0,
    min_off_s=60.0,
  )
  fsm = StagingStateMachine(cfg, initial_active=1)
  # Brief 5s spike above 85% must NOT stage up (debounce = 10s)
  for t in range(0, 6):
    assert fsm.step(float(t), 900.0, 1000.0) == 1
  # Drop back to 70% clears pending timer
  assert fsm.step(6.0, 700.0, 1000.0) == 1
  # Sustained high load for >= 10s stages up to 2
  for t in range(10, 22):
    active = fsm.step(float(t), 920.0, 1000.0)
  assert active == 2
  # Immediate load drop to 40% must wait min_on_s (60s) before staging down
  for t in range(25, 70):
    assert fsm.step(float(t), 700.0, 1000.0) == 2
  # After dwell + delay, stages back down cleanly
  for t in range(70, 110):
    active = fsm.step(float(t), 700.0, 1000.0)
  assert active == 1
  assert fsm.stage_transitions == 2


def test_oscillation_detector_separates_stable_from_hunting():
  times = [float(t) for t in range(241)]
  # Damped exponential settles cleanly
  stable_vals = [32.0 + 3.0 * math.exp(-t / 25.0) * math.sin(t / 6.0) for t in times]
  res_ok = analyze_oscillation(times, stable_vals, setpoint=32.0, analysis_start_s=60.0, tail_window_s=100.0)
  assert res_ok["classification"] in {"stable", "damped"}

  # Sustained limit-cycle hunting
  hunting_vals = [32.0 + 1.8 * math.sin(2.0 * math.pi * t / 24.0) for t in times]
  res_bad = analyze_oscillation(times, hunting_vals, setpoint=32.0, analysis_start_s=60.0, tail_window_s=100.0)
  assert res_bad["classification"] == "oscillating_fail"
  assert res_bad["tail_peak_to_peak"] > 3.0
  assert res_bad["estimated_period_s"] is not None and 20.0 <= res_bad["estimated_period_s"] <= 28.0


def test_aidc_slow_loop_matrix_positive_pass_with_calibrated_liberty():
  cosim = _cosim()
  libs = cosim.load_official_pdk_liberties(ROOT / "examples/aidc-sysda-synthesis")
  plant = cosim.AidcPlantConfig(
    name="aidc-baseline-2.4mw-liquid",
    design_it_liquid_kw=1500.0,
    tcs_supply_setpoint_c=32.0,
    fws_supply_setpoint_c=18.0,
    max_tcs_supply_c=40.0,
    max_rack_c=65.0,
    buffer_tank_volume_m3=55.0,
    pex_tcs_holdup_volume_m3=1.8,
    pex_fws_holdup_volume_m3=3.2,
    chiller_unit_kw=1200.0,
    chiller_count=3,
    cdus=(cosim.CduGreyBoxSpec("CDU-1"), cosim.CduGreyBoxSpec("CDU-2"), cosim.CduGreyBoxSpec("CDU-3")),
    chiller_liberty=libs["chiller"],
    cdu_liberty=libs["cdu"],
  )
  report = cosim.run_slow_loop_matrix(plant)
  assert report["status"] == "pass", f"Unexpected failures: {[s['failures'] for s in report['scenarios']]}"
  assert report["passed_count"] == 3
  for sc in report["scenarios"]:
    assert sc["energy_conservation"]["relative_error_pct"] < 0.05


def test_aidc_undersized_buffer_fails_utility_outage_ride_through():
  cosim = _cosim()
  libs = cosim.load_official_pdk_liberties(ROOT / "examples/aidc-sysda-synthesis")
  undersized = cosim.AidcPlantConfig(
    name="aidc-undersized-buffer",
    design_it_liquid_kw=1600.0,
    tcs_supply_setpoint_c=32.0,
    fws_supply_setpoint_c=24.0,
    max_tcs_supply_c=38.0,
    max_rack_c=60.0,
    buffer_tank_volume_m3=5.0,  # Far too small for 70s zero-chiller ride-through!
    chiller_unit_kw=1200.0,
    chiller_count=3,
    cdus=(cosim.CduGreyBoxSpec("CDU-1"), cosim.CduGreyBoxSpec("CDU-2"), cosim.CduGreyBoxSpec("CDU-3")),
    chiller_liberty=libs["chiller"],
    cdu_liberty=libs["cdu"],
  )
  outage = cosim.DynamicScenario(
    name="utility_outage_ride_through",
    description="10s 市电闪断 + 柴发冷机重启穿越反例",
    duration_s=420.0,
    step_s=1.0,
    initial_load_fraction=1.0,
    outage_start_s=20.0,
    outage_duration_s=10.0,
    genset_sync_s=20.0,
    chiller_restart_delay_s=120.0,
    chiller_ramp_s=120.0,
  )
  res = cosim.run_aidc_cosim_scenario(undersized, outage)
  assert res["status"] == "fail"
  assert any("overtemp" in f for f in res["failures"])
  assert res["thermal_limits"]["first_tcs_exceed_s"] is not None


def test_aidc_aggressive_parallel_pid_triggers_oscillation_fail():
  cosim = _cosim()
  # Aggressive PID gain + long sensor dead-time + slight setpoint mismatch on shared manifold -> limit cycle!
  aggressive_pid = PidTuning(
    kp=1.6,
    ki=0.32,
    kd=0.0,
    output_min=0.20,
    output_max=1.0,
    deadband=0.0,
    max_rate_per_s=0.80,
    dead_time_s=7.0,
  )
  hunting_plant = cosim.AidcPlantConfig(
    name="aidc-pid-hunting-counterexample",
    design_it_liquid_kw=1200.0,
    tcs_supply_setpoint_c=32.0,
    fws_supply_setpoint_c=18.0,
    tcs_base_volume_m3=2.0,
    manifold_resistance_kpa_per_kg2_s2=0.045,
    cdus=(
      cosim.CduGreyBoxSpec("CDU-1", pid=aggressive_pid, setpoint_offset_c=-0.4),
      cosim.CduGreyBoxSpec("CDU-2", pid=aggressive_pid, setpoint_offset_c=+0.4),
    ),
  )
  sc = cosim.DynamicScenario(
    name="hunting_audit",
    description="多灰盒 PID 滞后与共管网耦合振荡反例",
    duration_s=280.0,
    step_s=1.0,
    initial_load_fraction=0.65,
    step_load_at_s=20.0,
    step_load_ramp_s=5.0,
    target_load_fraction=0.90,
    analysis_start_s=80.0,
    tail_window_s=140.0,
    max_tcs_tail_p2p_c=0.8,
    max_cdu_flow_spread_p2p_kg_s=2.5,
  )
  res = cosim.run_aidc_cosim_scenario(hunting_plant, sc)
  assert res["status"] == "fail"
  assert any("oscillation" in f or "hunting" in f for f in res["failures"]), res["failures"]


def test_aidc_cosim_returns_indeterminate_when_outside_liberty_envelope():
  cosim = _cosim()
  libs = cosim.load_official_pdk_liberties(ROOT / "examples/aidc-sysda-synthesis")
  plant = cosim.AidcPlantConfig(
    name="aidc-out-of-envelope",
    design_it_liquid_kw=1200.0,
    wet_bulb_c=42.0,  # Exceeds chiller Liberty max wet_bulb_c=28.0 C!
    chiller_liberty=libs["chiller"],
  )
  sc = cosim.DynamicScenario(name="envelope_check", description="超出 .lib 湿球边界测试", duration_s=60.0)
  res = cosim.run_aidc_cosim_scenario(plant, sc)
  assert res["status"] == "indeterminate"
  assert "out-of-envelope" in res["reason"]


def test_aidc_cosim_executes_native_binary_fmi2_cdu_greybox(tmp_path: Path):
  cosim = _cosim()
  fmu_path = build_reference_thermal_lag_fmu(
    tmp_path / "vendor_cdu_greybox.fmu",
    include_source=False,
  )
  plant = cosim.AidcPlantConfig(
    name="aidc-with-native-fmu-cdu",
    design_it_liquid_kw=1200.0,
    buffer_tank_volume_m3=50.0,
    cdus=(
      cosim.CduGreyBoxSpec("CDU-1", fmu_path=fmu_path),
      cosim.CduGreyBoxSpec("CDU-2"),
      cosim.CduGreyBoxSpec("CDU-3"),
    ),
  )
  sc = cosim.DynamicScenario(
    name="fmu_step_load",
    description="接入原生二进制 FMI 2.0 CDU 灰盒的算力阶跃验证",
    duration_s=180.0,
    step_s=1.0,
    initial_load_fraction=0.5,
    step_load_at_s=20.0,
    target_load_fraction=0.95,
    analysis_start_s=70.0,
    tail_window_s=80.0,
  )
  res = cosim.run_aidc_cosim_scenario(plant, sc)
  assert res["native_fmus_used"] == ["CDU-1"]
  assert res["energy_conservation"]["relative_error_pct"] < 0.05
