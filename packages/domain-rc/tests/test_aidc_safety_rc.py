from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

from texsys_domain_rc.aidc_safety_rc import aidc_safety_study


def _sample_safety_input():
  return {
    "schema_version": 1,
    "kind": "aidc-safety-input",
    "domain": "multi",
    "scope": "aidc-hall-safety",
    "baseline": "AIDC-R2",
    "frame": "Hall1",
    "complete": True,
    "liquid_zones": [
      {
        "id": "POD-A-TCS",
        "leak_rate_lpm": 4.0,
        "shutoff_delay_min": 1.5,
        "uqd_disconnect_residual_l": 0.4,
        "drip_tray_usable_l": 12.0,
        "wet_over_dry_surveyed": True,
        "over_electrical_equipment": True,
        "continuous_drip_shield_with_drain": True,
      },
    ],
    "isolated_liquid_segments": [
      {
        "id": "CDU-LOOP-ISO",
        "has_relief_or_expansion": True,
        "relief_set_pressure_kpa_g": 400.0,
        "relief_discharge_path_verified": True,
        "relief_capacity_verified": True,
        "weakest_component_max_kpa_g": 450.0,
      },
    ],
    "electrical_nodes": [
      {
        "id": "BUSWAY-48V",
        "current_kind": "dc",
        "dc_arc_method": "Stokes-Oppenlander-DC-2024",
        "incident_energy_cal_cm2": 3.2,
        "ppe_rating_cal_cm2": 8.0,
        "max_system_voltage_v": 51.0,
        "dc_rated_voltage_v": 60.0,
        "prospective_isc_ka": 22.0,
        "dc_interrupt_ka": 35.0,
        "pole_arrangement_qualified": True,
        "polarity_qualified": True,
        "inductance_mh": 0.04,
        "resistance_mohm": 10.0,
        "rated_tau_ms": 10.0,
        "upstream_min_time_s": 0.25,
        "downstream_max_clear_s": 0.05,
        "min_selectivity_margin_s": 0.12,
      },
    ],
    "battery_zones": [
      {
        "id": "BBU-ROOM-1",
        "ul9540a_test_ref": "UL9540A-TEST-2026-01",
        "offgas_rate_m3_h": 1.2,
        "exhaust_flow_m3_h": 2400.0,
        "lel_fraction": 0.04,
      },
    ],
    "gas_suppression_zones": [
      {
        "id": "STORAGE-POD-1",
        "peak_discharge_m3_s": 1.5,
        "orifice_cd": 0.62,
        "gas_density_kg_m3": 1.4,
        "max_enclosure_overpressure_pa": 1200.0,
        "installed_vent_area_m2": 0.15,
        "contains_spinning_hdd": True,
        "nozzle_spl_db": 98.0,
        "hdd_max_spl_db": 105.0,
      },
    ],
    "heavy_rack_transits": [
      {
        "id": "NVL72-WET-TRANSIT",
        "packaged_width_m": 0.90,
        "packaged_depth_m": 1.40,
        "packaged_height_m": 2.35,
        "min_clear_width_m": 1.20,
        "min_clear_depth_m": 2.00,
        "min_clear_height_m": 2.50,
        "wet_mass_kg": 1800.0,
        "elevator_rated_kg": 3000.0,
        "max_ramp_deg": 2.0,
        "allowed_tilt_deg": 5.0,
        "wheel_count": 4,
        "dynamic_factor": 1.2,
        "uneven_sharing_factor": 1.35,
        "raised_floor_point_limit_kn": 8.0,
        "slab_punching_limit_kn": 15.0,
      },
    ],
  }


def test_aidc_safety_pass_baseline():
  res = aidc_safety_study(_sample_safety_input())
  assert res["status"] == "pass"
  assert res["violations"] == []
  assert res["unresolved"] == []
  assert res["checks"]["electrical_arc_dc"]["BUSWAY-48V"]["tau_ms"] == 4.0


def test_aidc_safety_dc_unit_regression_and_si_equivalence():
  # Regression for the 1000x unit bug: 0.04 mH / 0.01 mOhm = 4000.0 ms > 10.0 ms rating -> FAIL
  legacy_buggy = _sample_safety_input()
  legacy_buggy["electrical_nodes"][0]["resistance_mohm"] = 0.01
  res_bug = aidc_safety_study(legacy_buggy)
  assert res_bug["status"] == "fail"
  assert res_bug["checks"]["electrical_arc_dc"]["BUSWAY-48V"]["tau_ms"] == 4000.0
  assert any(v["rule"] == "EEO-DCINT-002" and v.get("tau_ms") == 4000.0 for v in res_bug["violations"])

  # Metamorphic SI equivalence: 0.04 mH / 10 mOhm == 4e-5 H / 0.01 Ohm == 4.0 ms
  si_equiv = _sample_safety_input()
  node = si_equiv["electrical_nodes"][0]
  del node["inductance_mh"]
  del node["resistance_mohm"]
  node["inductance_h"] = 4.0e-5
  node["resistance_ohm"] = 0.01
  res_si = aidc_safety_study(si_equiv)
  assert res_si["status"] == "pass"
  assert res_si["checks"]["electrical_arc_dc"]["BUSWAY-48V"]["tau_ms"] == 4.0


def test_aidc_safety_empty_inventory_relief_and_iec60947_gates():
  empty_study = {
    "schema_version": 1,
    "kind": "aidc-safety-input",
    "domain": "multi",
    "scope": "empty",
    "baseline": "AIDC-R2",
    "frame": "Hall1",
    "complete": True,
  }
  res_empty = aidc_safety_study(empty_study)
  assert res_empty["status"] == "indeterminate"
  assert any(u["reason"] == "empty-safety-inventory" for u in res_empty["unresolved"])

  blocked_relief = _sample_safety_input()
  blocked_relief["isolated_liquid_segments"][0]["relief_discharge_path_verified"] = False
  res_rel = aidc_safety_study(blocked_relief)
  assert res_rel["status"] == "fail"
  assert any(v["rule"] == "FRC-THERMEXP-002" for v in res_rel["violations"])

  bad_dc_qual = _sample_safety_input()
  bad_dc_qual["electrical_nodes"][0]["pole_arrangement_qualified"] = False
  bad_dc_qual["electrical_nodes"][0]["dc_rated_voltage_v"] = 48.0
  res_qual = aidc_safety_study(bad_dc_qual)
  assert res_qual["status"] == "fail"
  assert sum(1 for v in res_qual["violations"] if v["rule"] == "EEO-DCINT-002") >= 2

  ics_missing = _sample_safety_input()
  ics_missing["electrical_nodes"][0]["require_service_breaking"] = True
  res_ics = aidc_safety_study(ics_missing)
  assert res_ics["status"] == "indeterminate"
  assert any(u["reason"] == "missing-dc-ics-rating" for u in res_ics["unresolved"])

  ac_oos = _sample_safety_input()
  ac_oos["electrical_nodes"] = [
    {
      "id": "MV-SWGR",
      "current_kind": "ac",
      "ac_voltage_v": 20000.0,
      "incident_energy_cal_cm2": 4.0,
      "ppe_rating_cal_cm2": 8.0,
    }
  ]
  res_ac = aidc_safety_study(ac_oos)
  assert res_ac["status"] == "indeterminate"
  assert any(u["reason"] == "ieee1584-voltage-out-of-scope" for u in res_ac["unresolved"])

  # Regression: IEEE 1584 inside dc_arc_method triggers EEO-ARC-001 fail
  dc_1584 = _sample_safety_input()
  dc_1584["electrical_nodes"][0]["dc_arc_method"] = "IEEE 1584-2018"
  res_1584 = aidc_safety_study(dc_1584)
  assert res_1584["status"] == "fail"
  assert any(v["rule"] == "EEO-ARC-001" for v in res_1584["violations"])

  # Regression: missing current_kind, missing AC voltage, or missing DC max_system_voltage -> indeterminate
  no_kind = _sample_safety_input()
  del no_kind["electrical_nodes"][0]["current_kind"]
  assert any(u["reason"] == "missing-current-kind" for u in aidc_safety_study(no_kind)["unresolved"])

  no_ac_v = _sample_safety_input()
  no_ac_v["electrical_nodes"] = [{"id": "AC-1", "current_kind": "ac", "incident_energy_cal_cm2": 3.0, "ppe_rating_cal_cm2": 8.0}]
  assert any(u["reason"] == "missing-ac-voltage" for u in aidc_safety_study(no_ac_v)["unresolved"])

  no_sys_v = _sample_safety_input()
  del no_sys_v["electrical_nodes"][0]["max_system_voltage_v"]
  assert any(u["reason"] == "missing-dc-voltage-rating" for u in aidc_safety_study(no_sys_v)["unresolved"])

  # Regression: ultimate duty (require_service_breaking=False) checks dc_icu rather than dc_ics
  icu_fail = _sample_safety_input()
  del icu_fail["electrical_nodes"][0]["dc_interrupt_ka"]
  icu_fail["electrical_nodes"][0]["dc_rated_voltage_v"] = 60.0
  icu_fail["electrical_nodes"][0]["dc_ics_ka"] = 200.0
  icu_fail["electrical_nodes"][0]["dc_icu_ka"] = 20.0
  assert any(v["rule"] == "EEO-DCINT-002" for v in aidc_safety_study(icu_fail)["violations"])


def test_aidc_safety_all_red_team_failures():
  bad = _sample_safety_input()
  bad["liquid_zones"][0]["drip_tray_usable_l"] = 3.0
  bad["liquid_zones"][0]["continuous_drip_shield_with_drain"] = False
  bad["isolated_liquid_segments"][0] = {
    "id": "CDU-LOOP-ISO",
    "has_relief_or_expansion": False,
    "initial_pressure_kpa_g": 200.0,
    "beta_1_k": 4.0e-4,
    "delta_t_k": 25.0,
    "effective_compressibility_1_kpa": 5.0e-6,
    "weakest_component_max_kpa_g": 450.0,
  }
  bad["electrical_nodes"][0]["incident_energy_cal_cm2"] = 12.0
  bad["electrical_nodes"][0]["inductance_mh"] = 0.2
  bad["electrical_nodes"][0]["upstream_min_time_s"] = 0.08
  bad["battery_zones"][0]["exhaust_flow_m3_h"] = 100.0
  bad["gas_suppression_zones"][0]["installed_vent_area_m2"] = 0.02
  bad["gas_suppression_zones"][0]["nozzle_spl_db"] = 122.0
  bad["heavy_rack_transits"][0]["packaged_height_m"] = 2.65
  bad["heavy_rack_transits"][0]["raised_floor_point_limit_kn"] = 5.0

  res = aidc_safety_study(bad)
  assert res["status"] == "fail"
  rules = {v["rule"] for v in res["violations"]}
  assert {
    "FRC-LEAK-001",
    "FRC-THERMEXP-002",
    "EEO-ARC-001",
    "EEO-DCINT-002",
    "FIRE-BAT-001",
    "FIRE-ROOM-002",
    "GRC-TRANSIT-001",
    "SRC-WHEEL-002",
  } <= rules


def test_aidc_safety_indeterminate_disciplines():
  missing_dc = _sample_safety_input()
  missing_dc["electrical_nodes"][0]["dc_interrupt_ka"] = None
  res_dc = aidc_safety_study(missing_dc)
  assert res_dc["status"] == "indeterminate"
  assert any(u["reason"] == "missing-dc-interrupt-rating" for u in res_dc["unresolved"])

  missing_ul = _sample_safety_input()
  missing_ul["battery_zones"][0]["ul9540a_test_ref"] = ""
  res_ul = aidc_safety_study(missing_ul)
  assert res_ul["status"] == "indeterminate"
  assert any(u["reason"] == "missing-ul9540a-evidence" for u in res_ul["unresolved"])


def test_aidc_safety_build_target_integration(tmp_path: Path):
  study = _sample_safety_input()
  repo_pkg = Path(__file__).resolve().parents[1]
  project = tmp_path / "safety-proj"
  (project / "src").mkdir(parents=True)
  (project / "assets").mkdir()
  (project / "src" / "safety.json").write_text(json.dumps(study, indent=2), encoding="utf-8")
  (project / "texsys.toml").write_text(
    f'schema_version = 1\n\n[project]\nname = "safety-proj"\n\n[layout]\nsource = "src"\nassets = "assets"\nbuild = "build"\n\n'
    f'[dependencies.domain-rc]\npath = "{repo_pkg.as_posix()}"\n\n'
    f'[build]\ndefault_targets = ["safety-check"]\n\n'
    f'[build.targets.safety-check]\nusing = "domain-rc:aidc-safety-study"\n'
    f'scope = {{ study = "src/safety.json" }}\n'
    f'output = "build/rc/safety.json"\n',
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
  report = json.loads((project / "build" / "rc" / "safety.json").read_text(encoding="utf-8"))
  assert report["status"] == "pass"

  bad = deepcopy(study)
  bad["liquid_zones"][0]["drip_tray_usable_l"] = 1.0
  (project / "src" / "safety.json").write_text(json.dumps(bad, indent=2), encoding="utf-8")
  assert _cli("build").returncode == 1
