"""Self-tests for the ocp-standards capability package."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest


@pytest.fixture(scope="module", autouse=True)
def _isolate_ambient_domain_modules():
  before = set(sys.modules)
  yield
  for name in list(sys.modules):
    if name not in before and name.startswith("texsys_"):
      sys.modules.pop(name, None)


def test_ocp_ruleset_has_all_5_domains_and_26_clauses():
  from texsys_ocp_standards import load_ruleset

  rules, digest = load_ruleset()
  assert digest.startswith("sha256:")
  assert len(rules) == 26
  assert {
    "OCP-ORV3-MECH-001",
    "OCP-ORV3-PWR-001",
    "OCP-HPRV2-PWR-001",
    "OCP-MTDIABLO-001",
    "OCP-MTDIABLO-002",
    "OCP-NV-EDPP-001",
    "OCP-LC-THM-001",
    "OCP-LC-HYD-002",
    "OCP-LC-COUPLER-001",
    "OCP-LC-CHEM-001",
    "OCP-LC-FLUSH-001",
    "OCP-LC-TWOPHASE-001",
    "OCP-DCF-001",
    "OCP-DCF-003",
    "OCP-DCF-004",
  } <= set(rules)


MANIFEST = (
  'schema_version = 1\n'
  '[project]\nname = "{name}"\n'
  '[layout]\nsource = "src"\nassets = "assets"\nbuild = "build"\n'
)


def test_missing_basis_returns_indeterminate(tmp_path: Path):
  from texsys_ocp_standards import evaluate_project_ocp_compliance

  (tmp_path / "texsys.toml").write_text(MANIFEST.format(name="empty"), encoding="utf-8")
  (tmp_path / "src").mkdir()
  report = evaluate_project_ocp_compliance(tmp_path)
  assert report["status"] == "indeterminate"
  assert report["counts"]["indeterminate"] >= 1


def test_valid_ocp_basis_passes_and_bad_temp_fails(tmp_path: Path):
  from texsys_ocp_standards import evaluate_project_ocp_compliance

  (tmp_path / "texsys.toml").write_text(MANIFEST.format(name="ocp-demo"), encoding="utf-8")
  src = tmp_path / "src"
  src.mkdir()
  basis = {
    "schema_version": 1,
    "project_name": "ocp-demo",
    "liquid_rack_count": 16,
    "rack_power_kw": 100.0,
    "liquid_cooling_fraction": 0.9,
    "rack": {"width_m": 0.6, "depth_m": 1.2, "mass_kg": 1500.0},
    "site": {"max_floor_load_kpa": 18.0},
    "limits": {"max_pue": 1.2, "max_tcs_dp_kpa": 180.0, "max_busway_vdrop_pct": 2.0},
    "thermal": {"tcs_supply_setpoint_c": 35.0, "max_tcs_supply_c": 45.0, "cdu_rated_kw": 1000.0, "cdu_count": 3},
  }
  (src / "ocp-basis.json").write_text(json.dumps(basis), encoding="utf-8")
  ok_report = evaluate_project_ocp_compliance(tmp_path)
  assert ok_report["status"] == "pass", ok_report

  # Missing cdu_count must yield indeterminate (cannot assume calculated count is installed)
  missing_cdu = json.loads(json.dumps(basis))
  del missing_cdu["thermal"]["cdu_count"]
  (src / "ocp-basis.json").write_text(json.dumps(missing_cdu), encoding="utf-8")
  ind_cdu = evaluate_project_ocp_compliance(tmp_path)
  assert ind_cdu["status"] == "indeterminate"
  assert any(f["rule_id"] == "OCP-LC-CDU-001" and f["status"] == "indeterminate" for f in ind_cdu["findings"])

  # Insufficient cdu_count (2x1000 kW cannot survive N+1 for 1440 kW) -> fail
  low_cdu = json.loads(json.dumps(basis))
  low_cdu["thermal"]["cdu_count"] = 2
  (src / "ocp-basis.json").write_text(json.dumps(low_cdu), encoding="utf-8")
  fail_cdu = evaluate_project_ocp_compliance(tmp_path)
  assert fail_cdu["status"] == "fail"
  assert any(f["rule_id"] == "OCP-LC-CDU-001" and f["status"] == "fail" for f in fail_cdu["findings"])

  basis["thermal"]["max_tcs_supply_c"] = 50.0
  (src / "ocp-basis.json").write_text(json.dumps(basis), encoding="utf-8")
  bad_report = evaluate_project_ocp_compliance(tmp_path)
  assert bad_report["status"] == "fail"
  assert any(f["rule_id"] == "OCP-LC-THM-001" and f["status"] == "fail" for f in bad_report["findings"])


def test_extended_2026_ocp_and_nvidia_rules(tmp_path: Path):
  from texsys_ocp_standards import evaluate_project_ocp_compliance

  (tmp_path / "texsys.toml").write_text(MANIFEST.format(name="ocp-2026"), encoding="utf-8")
  src = tmp_path / "src"
  src.mkdir()
  basis = {
    "schema_version": 1,
    "project_name": "ocp-2026",
    "liquid_rack_count": 16,
    "rack_power_kw": 220.0,
    "liquid_cooling_fraction": 0.98,
    "rack": {"width_m": 0.6, "depth_m": 1.2, "mass_kg": 1680.0},
    "site": {"max_floor_load_kpa": 18.0},
    "limits": {"max_pue": 1.18, "max_tcs_dp_kpa": 200.0, "max_busway_vdrop_pct": 2.0},
    "thermal": {"tcs_supply_setpoint_c": 35.0, "max_tcs_supply_c": 45.0, "cdu_rated_kw": 1368.0, "cdu_count": 4},
    "power_shelf_hpr_v2": {
      "measured_ripple_mvpp": 499.0,
      "measurement_bandwidth_mhz": 20.0,
      "bw_limiter_20mhz_enabled": True,
      "differential_probe": True,
      "steady_resistive_load": True,
    },
    "mt_diablo_hvdc": {
      "no_load_rail_to_com_v": 410.0, "full_load_rail_to_com_v": 400.0,
      "no_load_diff_v": 820.0, "full_load_diff_v": 800.0,
      "grounding_scheme": "bipolar-midpoint-com-pe", "settling_time_ms": 2.8, "capacitive_holdup_ratio": 1.15,
    },
    "nvidia_edpp": {
      "peak_edpp_power_kw": 265.0, "busway_provision_kw": 300.0,
      "smoothing_firmware": "nv-fw-575.10", "observed_ramp_verified": True,
    },
    "couplers": [
      {"id": "UQD-1", "family": "uqd04-v2", "operating_flow_lpm": 6.44, "operating_pressure_kpa_g": 650.0, "mate_qualified": True},
      {"id": "BMQC-1", "family": "orv3-bmqc", "operating_flow_lpm": 9.0, "operating_pressure_kpa_g": 344.7, "mate_qualified": True},
    ],
    "coolant_chemistry": {"fluid": "pg25-water", "pg_vol_pct": 27.0, "ph": 9.1, "chloride_ppm": 24.9, "conductivity_us_cm": 850.0},
    "commissioning_flush": {"circulation_volumes": 8.5, "turbidity_ntu": 4.2, "sampled_after_last_rework": True},
    "two_phase_cooling": {"map_covered": True, "heat_flux_w_cm2": 79.0, "qualified_chf_w_cm2": 100.0, "required_reserve_fraction": 0.2},
    "ocp_ready": {"door_clear_height_m": 2.7, "door_clear_width_m": 1.4, "dock_capacity_kg": 3000.0, "meter_boundary_aligned": True},
  }
  (src / "ocp-basis.json").write_text(json.dumps(basis), encoding="utf-8")
  ok_rep = evaluate_project_ocp_compliance(tmp_path)
  assert ok_rep["status"] == "pass", ok_rep

  # Strict boundary failures: 500 mVpp ripple, 9.01 L/min BMQC, 25.0 ppm Cl-, 81 W/cm2 two-phase
  bad = json.loads(json.dumps(basis))
  bad["power_shelf_hpr_v2"]["measured_ripple_mvpp"] = 500.0
  bad["couplers"][1]["operating_flow_lpm"] = 9.01
  bad["coolant_chemistry"]["chloride_ppm"] = 25.0
  bad["two_phase_cooling"]["heat_flux_w_cm2"] = 81.0
  bad["commissioning_flush"]["turbidity_ntu"] = 5.0
  (src / "ocp-basis.json").write_text(json.dumps(bad), encoding="utf-8")
  fail_rep = evaluate_project_ocp_compliance(tmp_path)
  assert fail_rep["status"] == "fail"
  failed_ids = {f["rule_id"] for f in fail_rep["findings"] if f["status"] == "fail"}
  assert {"OCP-HPRV2-PWR-001", "OCP-LC-COUPLER-001", "OCP-LC-CHEM-001", "OCP-LC-TWOPHASE-001", "OCP-LC-FLUSH-001"} <= failed_ids

  # 1 Hz telemetry cannot verify 20 MHz HPR V2 ripple -> indeterminate
  ind = json.loads(json.dumps(basis))
  ind["power_shelf_hpr_v2"]["measurement_bandwidth_mhz"] = 0.001
  (src / "ocp-basis.json").write_text(json.dumps(ind), encoding="utf-8")
  ind_rep = evaluate_project_ocp_compliance(tmp_path)
  assert ind_rep["status"] == "indeterminate"

  # Disabling 20 MHz BW limiter or differential probe -> indeterminate
  for bad_flag in ("bw_limiter_20mhz_enabled", "differential_probe"):
    ind_flag = json.loads(json.dumps(basis))
    ind_flag["power_shelf_hpr_v2"][bad_flag] = False
    (src / "ocp-basis.json").write_text(json.dumps(ind_flag), encoding="utf-8")
    assert evaluate_project_ocp_compliance(tmp_path)["status"] == "indeterminate"

  # Mt. Diablo +405/-405 V (810 V diff) violates strict +/-0.5% Table 4 band -> fail
  md_oob = json.loads(json.dumps(basis))
  md_oob["mt_diablo_hvdc"]["full_load_rail_to_com_v"] = 405.0
  md_oob["mt_diablo_hvdc"]["full_load_diff_v"] = 810.0
  (src / "ocp-basis.json").write_text(json.dumps(md_oob), encoding="utf-8")
  md_rep = evaluate_project_ocp_compliance(tmp_path)
  assert md_rep["status"] == "fail"
  assert any(f["rule_id"] == "OCP-MTDIABLO-001" and f["status"] == "fail" for f in md_rep["findings"])


def test_compliance_profiles_and_pdk_module_governance(tmp_path: Path):
  from texsys_ocp_standards import evaluate_project_ocp_compliance

  # 1. Declaring compliance_profiles without backing evidence must yield indeterminate
  prof_proj = tmp_path / "missing-profiles"
  (prof_proj / "texsys.toml").parent.mkdir(parents=True)
  (prof_proj / "texsys.toml").write_text(MANIFEST.format(name="missing-profiles"), encoding="utf-8")
  src = prof_proj / "src"
  src.mkdir()
  (src / "ocp-basis.json").write_text(
    json.dumps({
      "schema_version": 1,
      "compliance_profiles": ["mt-diablo-hvdc", "orv3-hpr-v2"],
      "rack": {"width_m": 0.6, "depth_m": 1.2, "mass_kg": 1500.0},
      "site": {"max_floor_load_kpa": 18.0},
      "limits": {"max_pue": 1.2, "max_tcs_dp_kpa": 180.0},
      "thermal": {"tcs_supply_setpoint_c": 35.0, "max_tcs_supply_c": 45.0},
    }),
    encoding="utf-8",
  )
  miss_rep = evaluate_project_ocp_compliance(prof_proj)
  assert miss_rep["status"] == "indeterminate"
  ind_rules = {f["rule_id"] for f in miss_rep["findings"] if f["status"] == "indeterminate"}
  assert {"OCP-HPRV2-PWR-001", "OCP-MTDIABLO-001", "OCP-MTDIABLO-002"} <= ind_rules

  # 2. Standalone HPR V2 PDK module must not self-declare OCP-HPRV2-PWR-001 pass
  repo = Path(__file__).resolve().parents[3]
  hpr_rep = evaluate_project_ocp_compliance(repo / "packages/ocp-pdk/src/library/modules/orv3-hpr-v2-power-shelf-72kw")
  assert not any(
    f["rule_id"] == "OCP-HPRV2-PWR-001" and f["status"] == "pass"
    for f in hpr_rep["findings"]
  )

  # 3. UQD04 v2 module without project operating_pressure_kpa_g emits OCP-LC-HYD-002 indeterminate
  uqd_proj = tmp_path / "uqd-only"
  (uqd_proj / "texsys.toml").parent.mkdir(parents=True)
  (uqd_proj / "texsys.toml").write_text(MANIFEST.format(name="uqd-only"), encoding="utf-8")
  (uqd_proj / "src").mkdir()
  (uqd_proj / "src" / "ocp-basis.json").write_text(
    json.dumps({
      "schema_version": 1,
      "pdk": {"coupler": "packages/ocp-pdk/src/library/modules/ocp-uqd04-v2-coupler"},
    }),
    encoding="utf-8",
  )
  uqd_rep = evaluate_project_ocp_compliance(uqd_proj)
  assert uqd_rep["status"] == "indeterminate"
  assert any(f["rule_id"] == "OCP-LC-HYD-002" and f["status"] == "indeterminate" for f in uqd_rep["findings"])

  # 4. 6-domain example project passes and evaluates linked PDK modules + all declared profile rules
  six_rep = evaluate_project_ocp_compliance(repo / "examples/aidc-6domain-signoff")
  assert six_rep["status"] == "pass", six_rep
  assert {
    "nvidia-vera-rubin-nvl72-rack",
    "orv3-hpr-v2-power-shelf-72kw",
    "ocp-mt-diablo-power-rack-800vdc",
  } <= set(six_rep["evaluated_modules"])
  covered = {f["rule_id"] for f in six_rep["findings"] if f["status"] == "pass"}
  assert {
    "OCP-HPRV2-PWR-001",
    "OCP-MTDIABLO-001",
    "OCP-MTDIABLO-002",
    "OCP-NV-EDPP-001",
    "OCP-LC-COUPLER-001",
    "OCP-LC-CHEM-001",
    "OCP-LC-FLUSH-001",
    "OCP-LC-TWOPHASE-001",
    "OCP-DCF-004",
  } <= covered
