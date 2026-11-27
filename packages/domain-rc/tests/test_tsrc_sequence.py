from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

import pytest

from texsys_domain_rc.tsrc_sequence import tsrc_sequence_study


def _sample_inputs():
  header = {"schema_version": 1, "domain": "tsrc", "baseline": "AIDC-R2", "frame": "Hall1"}
  system = {
    **header,
    "kind": "tsrc-system",
    "buses": {
      "GEN-BUS": {"max_step_kw": 600.0, "max_total_kw": 2000.0},
    },
    "boot_nodes": [
      {"id": "GENSET", "prerequisites": [], "startup_s": 12.0, "peak_inrush_kw": 0.0, "steady_kw": 0.0, "power_bus": "GEN-BUS"},
      {"id": "CTRL-PLC", "prerequisites": ["GENSET"], "startup_s": 5.0, "peak_inrush_kw": 10.0, "steady_kw": 5.0, "power_bus": "GEN-BUS"},
      {"id": "CHW-PUMP", "prerequisites": ["CTRL-PLC"], "startup_s": 8.0, "peak_inrush_kw": 350.0, "steady_kw": 120.0, "power_bus": "GEN-BUS"},
      {"id": "CHILLER", "prerequisites": ["CHW-PUMP"], "startup_s": 30.0, "peak_inrush_kw": 500.0, "steady_kw": 400.0, "power_bus": "GEN-BUS"},
    ],
    "actuators": {
      "TCS-MAIN-VALVE": {"fail_position": "FO", "required_fail_positions": ["FO", "FL"]},
      "EGRESS-MAGLOCK": {"fail_position": "FO", "required_fail_positions": ["FO"]},
    },
    "forbidden_states": [
      {
        "id": "UNSYNC-BYPASS-PARALLEL",
        "match": {"utility_breaker": "closed", "bypass_breaker": "closed", "sync_verified": False},
        "message": "Utility and maintenance bypass closed without sync verification.",
      },
      {
        "id": "DUAL-FEED-LOSS",
        "match": {"feed_a": "open", "feed_b": "open"},
        "message": "Both A and B feeds open simultaneously.",
      },
    ],
  }
  procedures = {
    **header,
    "kind": "tsrc-procedures",
    "scope": "site-tsrc-suite",
    "complete": True,
    "max_cold_start_s": 70.0,
    "boot_batches": [
      {"id": "B1", "bus_id": "GEN-BUS", "nodes": ["CTRL-PLC"]},
      {"id": "B2", "bus_id": "GEN-BUS", "nodes": ["CHW-PUMP"]},
      {"id": "B3", "bus_id": "GEN-BUS", "nodes": ["CHILLER"]},
    ],
    "recovery_cases": [
      {
        "id": "UTILITY-OUTAGE-AND-FIRE",
        "hold_up_s": 120.0,
        "detection_s": 2.0,
        "isolation_switch_s": 15.0,
        "restart_lockout_s": 45.0,
        "ramp_to_service_s": 40.0,
        "min_margin_s": 10.0,
        "events": {"close_hvac_damper": 10.0, "release_clean_agent": 15.0},
        "ordering_rules": [{"before": "close_hvac_damper", "after": "release_clean_agent", "min_gap_s": 3.0}],
      },
    ],
    "op_sequences": [
      {
        "id": "TRAY-HOTSWAP-AND-BYPASS",
        "max_concurrency": 1,
        "initial_state": {
          "loto_engaged": False, "utility_breaker": "closed", "bypass_breaker": "open",
          "sync_verified": False, "feed_a": "closed", "feed_b": "closed",
        },
        "required_step_order": [
          ["close_isolation_valve", "depressurize_drain"],
          ["depressurize_drain", "unmate_uqd"],
          ["mate_uqd", "bleed_air"],
          ["bleed_air", "open_isolation_valve"],
        ],
        "steps": [
          {"id": "engage_loto", "set_state": {"loto_engaged": True}},
          {"id": "close_isolation_valve", "requires_loto": True, "active_concurrent_units": 1, "set_state": {"valve": "closed"}},
          {"id": "depressurize_drain", "requires_loto": True, "active_concurrent_units": 1, "set_state": {"drained": True}},
          {"id": "unmate_uqd", "requires_loto": True, "active_concurrent_units": 1, "set_state": {"tray": "removed"}},
          {"id": "mate_uqd", "requires_loto": True, "active_concurrent_units": 1, "set_state": {"tray": "inserted"}},
          {"id": "bleed_air", "requires_loto": True, "active_concurrent_units": 1, "set_state": {"air_bled": True}},
          {"id": "open_isolation_valve", "requires_loto": True, "active_concurrent_units": 1, "set_state": {"valve": "open"}},
          {"id": "verify_sync", "set_state": {"sync_verified": True}},
          {"id": "close_bypass", "set_state": {"bypass_breaker": "closed"}},
        ],
      },
    ],
  }
  return system, procedures


def test_tsrc_pass_baseline():
  system, procedures = _sample_inputs()
  res = tsrc_sequence_study(system, procedures)
  assert res["status"] == "pass"
  assert res["cold_start"]["total_ready_s"] == 55.0
  assert res["violations"] == []
  assert res["unresolved"] == []


def test_tsrc_cold_start_deadlock_deadline_and_inrush():
  system, procedures = _sample_inputs()
  cyc_sys = deepcopy(system)
  cyc_sys["boot_nodes"][0]["prerequisites"] = ["CHILLER"]
  res_cyc = tsrc_sequence_study(cyc_sys, procedures)
  assert res_cyc["status"] == "fail"
  assert any(v["rule"] == "TSRC-COLDSTART-DEADLOCK" for v in res_cyc["violations"])

  bad_proc = deepcopy(procedures)
  bad_proc["max_cold_start_s"] = 45.0
  bad_proc["boot_batches"] = [{"id": "B-BIG", "bus_id": "GEN-BUS", "nodes": ["CHW-PUMP", "CHILLER"]}]
  res_inrush = tsrc_sequence_study(system, bad_proc)
  rules = {v["rule"] for v in res_inrush["violations"]}
  assert {"TSRC-COLDSTART-DEADLINE", "TSRC-COLDSTART-INRUSH"} <= rules


def test_tsrc_fault_recovery_failsafe_and_interlock():
  system, procedures = _sample_inputs()
  bad_sys = deepcopy(system)
  bad_sys["actuators"]["TCS-MAIN-VALVE"]["fail_position"] = "FC"
  bad_proc = deepcopy(procedures)
  bad_proc["recovery_cases"][0]["hold_up_s"] = 90.0
  bad_proc["recovery_cases"][0]["events"]["release_clean_agent"] = 11.0
  res = tsrc_sequence_study(bad_sys, bad_proc)
  rules = {v["rule"] for v in res["violations"]}
  assert {"TSRC-FAILSAFE-MISCONFIG", "TSRC-RECOVERY-GAP", "TSRC-INTERLOCK-ORDER"} <= rules

  ind_sys = deepcopy(system)
  ind_sys["actuators"]["TCS-MAIN-VALVE"]["fail_position"] = None
  res_ind = tsrc_sequence_study(ind_sys, procedures)
  assert res_ind["status"] == "indeterminate"
  assert res_ind["unresolved"][0]["reason"] == "missing-fail-safe-position"


def test_tsrc_operations_loto_unsafe_state_concurrency_and_step_order():
  system, procedures = _sample_inputs()
  bad_proc = deepcopy(procedures)
  seq = bad_proc["op_sequences"][0]
  # Remove LOTO, swap bleed_air and open_isolation_valve, pull 2 trays concurrently, close bypass before sync
  seq["steps"] = [
    {"id": "close_isolation_valve", "requires_loto": True, "active_concurrent_units": 1, "set_state": {"valve": "closed"}},
    {"id": "depressurize_drain", "requires_loto": True, "active_concurrent_units": 1, "set_state": {"drained": True}},
    {"id": "unmate_uqd", "requires_loto": True, "active_concurrent_units": 2, "set_state": {"tray": "removed"}},
    {"id": "mate_uqd", "requires_loto": True, "active_concurrent_units": 1, "set_state": {"tray": "inserted"}},
    {"id": "open_isolation_valve", "requires_loto": True, "active_concurrent_units": 1, "set_state": {"valve": "open"}},
    {"id": "bleed_air", "requires_loto": True, "active_concurrent_units": 1, "set_state": {"air_bled": True}},
    {"id": "close_bypass", "set_state": {"bypass_breaker": "closed"}},
  ]
  res = tsrc_sequence_study(system, bad_proc)
  rules = {v["rule"] for v in res["violations"]}
  assert {
    "TSRC-LOTO-VIOLATION",
    "TSRC-OPS-CONCURRENCY",
    "TSRC-OPS-STEP-ORDER",
    "TSRC-OPS-UNSAFE-STATE",
  } <= rules


def test_tsrc_build_target_integration(tmp_path: Path):
  system, procedures = _sample_inputs()
  repo_pkg = Path(__file__).resolve().parents[1]
  project = tmp_path / "tsrc-proj"
  (project / "src").mkdir(parents=True)
  (project / "assets").mkdir()
  (project / "src" / "system.json").write_text(json.dumps(system, indent=2), encoding="utf-8")
  (project / "src" / "procedures.json").write_text(json.dumps(procedures, indent=2), encoding="utf-8")
  (project / "texsys.toml").write_text(
    f'schema_version = 1\n\n[project]\nname = "tsrc-proj"\n\n[layout]\nsource = "src"\nassets = "assets"\nbuild = "build"\n\n'
    f'[dependencies.domain-rc]\npath = "{repo_pkg.as_posix()}"\n\n'
    f'[build]\ndefault_targets = ["tsrc-check"]\n\n'
    f'[build.targets.tsrc-check]\nusing = "domain-rc:tsrc-sequence-study"\n'
    f'scope = {{ system = "src/system.json", procedures = "src/procedures.json" }}\n'
    f'output = "build/rc/tsrc.json"\n',
    encoding="utf-8",
  )

  def _cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
      [sys.executable, "-m", "texsys", *args, "-p", str(project)],
      capture_output=True, text=True, check=False,
    )

  assert _cli("lock").returncode == 0
  assert _cli("sync").returncode == 0
  assert _cli("build").returncode == 0
  report = json.loads((project / "build" / "rc" / "tsrc.json").read_text(encoding="utf-8"))
  assert report["status"] == "pass"

  system["actuators"]["TCS-MAIN-VALVE"]["fail_position"] = "FC"
  (project / "src" / "system.json").write_text(json.dumps(system, indent=2), encoding="utf-8")
  assert _cli("build").returncode == 1


def test_tsrc_empty_boot_graph_batch_precedence_clock_skew_genset_zero_energy_and_fl():
  system, procedures = _sample_inputs()

  # 1. Empty boot_nodes with max_cold_start_s set -> indeterminate empty-boot-graph
  empty_boot_sys = deepcopy(system)
  empty_boot_sys["boot_nodes"] = []
  empty_boot_proc = deepcopy(procedures)
  empty_boot_proc["boot_batches"] = []
  res_emp = tsrc_sequence_study(empty_boot_sys, empty_boot_proc)
  assert res_emp["status"] == "indeterminate"
  assert any(u["reason"] == "empty-boot-graph" for u in res_emp["unresolved"])

  # 2. Scheduled batch precedence violation + out-of-order sequential batches
  sched_proc = deepcopy(procedures)
  sched_proc["boot_batches"][1]["scheduled_start_s"] = 10.0  # CTRL-PLC not ready until 12+5=17s
  res_sched = tsrc_sequence_study(system, sched_proc)
  assert res_sched["status"] == "fail"
  assert any(v["rule"] == "TSRC-BATCH-PRECEDENCE" for v in res_sched["violations"])

  swapped_seq = deepcopy(procedures)
  swapped_seq["boot_batches"][0], swapped_seq["boot_batches"][1] = swapped_seq["boot_batches"][1], swapped_seq["boot_batches"][0]
  assert any(v["rule"] == "TSRC-BATCH-PRECEDENCE" for v in tsrc_sequence_study(system, swapped_seq)["violations"])

  # 3. Clock uncertainty ambiguity:
  # nominal gap = 15 - 10 = 5s >= min_gap 3s, u = 1.5s -> worst = 2.0s (0 <= 2.0 < 3.0) -> indeterminate
  skew_ind = deepcopy(procedures)
  skew_ind["recovery_cases"][0]["clock_uncertainty_s"] = 1.5
  res_skew_ind = tsrc_sequence_study(system, skew_ind)
  assert res_skew_ind["status"] == "indeterminate"
  assert any(u["reason"] == "TSRC-INTERLOCK-CLOCK-AMBIGUITY" for u in res_skew_ind["unresolved"])

  # u = 3.0s -> worst = (15-3) - (10+3) = -1.0s < 0 -> fail
  skew_fail = deepcopy(procedures)
  skew_fail["recovery_cases"][0]["clock_uncertainty_s"] = 3.0
  res_skew_fail = tsrc_sequence_study(system, skew_fail)
  assert res_skew_fail["status"] == "fail"
  assert any(v["rule"] == "TSRC-INTERLOCK-CLOCK-AMBIGUITY" for v in res_skew_fail["violations"])

  # 4. ISO 8528-5 Class G3 genset step violation
  gs_fail = deepcopy(procedures)
  gs_fail["genset_step_cases"] = [
    {
      "id": "GEN-STEP-1",
      "performance_class": "G3",
      "freq_drop_pct": 8.5,
      "freq_overshoot_pct": 6.0,
      "voltage_dip_pct": 12.0,
      "recovery_s": 2.5,
    }
  ]
  assert any(v["rule"] == "TSRC-GENSET-STEP-001" for v in tsrc_sequence_study(system, gs_fail)["violations"])

  # 5. LOTO zero_energy_verified=False -> fail; missing -> indeterminate
  zero_fail = deepcopy(procedures)
  zero_fail["op_sequences"][0]["require_zero_energy_check"] = True
  zero_fail["op_sequences"][0]["initial_state"]["zero_energy_verified"] = False
  assert any(v["rule"] == "TSRC-LOTO-VIOLATION" for v in tsrc_sequence_study(system, zero_fail)["violations"])

  zero_miss = deepcopy(procedures)
  zero_miss["op_sequences"][0]["require_zero_energy_check"] = True
  assert any(u["reason"] == "missing-zero-energy-verification" for u in tsrc_sequence_study(system, zero_miss)["unresolved"])

  # 6. Fail-last (FL) actuator missing or mismatched previous_position
  fl_miss = deepcopy(system)
  fl_miss["actuators"]["TCS-MAIN-VALVE"] = {"fail_position": "FL", "required_fail_positions": ["FO", "FL"]}
  assert any(u["reason"] == "missing-fl-previous-position" for u in tsrc_sequence_study(fl_miss, procedures)["unresolved"])

  fl_bad = deepcopy(system)
  fl_bad["actuators"]["TCS-MAIN-VALVE"] = {
    "fail_position": "FL",
    "previous_position": "closed",
    "expected_previous_position": "open",
    "required_fail_positions": ["FO", "FL"],
  }
  assert any(v["rule"] == "TSRC-FAILSAFE-MISCONFIG" for v in tsrc_sequence_study(fl_bad, procedures)["violations"])

  # 7. Step cannot weaken sequence-level require_zero_energy_check=True; string "false" rejected
  weak_step = deepcopy(procedures)
  weak_step["op_sequences"][0]["require_zero_energy_check"] = True
  weak_step["op_sequences"][0]["steps"][0]["require_zero_energy_check"] = False
  weak_step["op_sequences"][0]["initial_state"]["zero_energy_verified"] = False
  assert any(v["rule"] == "TSRC-LOTO-VIOLATION" for v in tsrc_sequence_study(system, weak_step)["violations"])

  bad_bool = deepcopy(procedures)
  bad_bool["op_sequences"][0]["steps"][0]["require_zero_energy_check"] = "false"
  with pytest.raises(ValueError):
    tsrc_sequence_study(system, bad_bool)

  # 8. scheduled_start_s propagates to downstream successor ready_s & cold-start deadline
  delayed_proc = deepcopy(procedures)
  delayed_proc["boot_batches"][1]["scheduled_start_s"] = 35.0  # CHW-PUMP (8s) -> 43s -> CHILLER (30s) -> 73s > 70s
  res_delayed = tsrc_sequence_study(system, delayed_proc)
  assert res_delayed["status"] == "fail"
  assert res_delayed["cold_start"]["total_ready_s"] == pytest.approx(73.0)
  assert any(v["rule"] == "TSRC-COLDSTART-DEADLINE" for v in res_delayed["violations"])

  # 9. Immutable ISO 8528-5 class limits cannot be loosened and freq/voltage recovery are independent
  loosen_gs = deepcopy(procedures)
  loosen_gs["genset_step_cases"] = [
    {
      "id": "GEN-LOOSEN",
      "performance_class": "G3",
      "freq_drop_pct": 8.5,
      "max_freq_drop_pct": 15.0,  # must still enforce Class G3 7.0% ceiling
      "freq_Overshoot_pct": 3.0,
      "freq_overshoot_pct": 3.0,
      "voltage_dip_pct": 12.0,
      "freq_recovery_s": 2.0,
      "voltage_recovery_s": 5.0,  # > G3 max_voltage_recovery_s 4.0s
    }
  ]
  del loosen_gs["genset_step_cases"][0]["freq_Overshoot_pct"]
  res_gs = tsrc_sequence_study(system, loosen_gs)
  assert res_gs["status"] == "fail"
  assert any(v["rule"] == "TSRC-GENSET-STEP-001" for v in res_gs["violations"])
