"""Tests for Fire Suppression, Lightning SPD Coordination, and Grounding Grid domain solver."""

from __future__ import annotations

import copy
import json
from pathlib import Path

from texsys_fire_protection.fire_lightning_domain import (
  GasSuppressionSpec,
  GroundingGridSpec,
  SpdCoordinationSpec,
  SpdStageSpec,
  evaluate_fire_lightning_project,
  evaluate_fire_lightning_study,
  evaluate_gas_suppression,
  evaluate_grounding_grid,
  evaluate_spd_coordination,
  get_fire_lightning_provider,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_DIR = REPO_ROOT / "examples" / "aidc-fire-lightning"


def _base_hfc227ea_spec() -> dict:
  return {
    "zone_id": "gpu-hall-a",
    "agent": "HFC-227ea",
    "occupied": True,
    "net_volume_m3": 600.0,
    "ambient_temp_c": 22.0,
    "altitude_m": 50.0,
    "extinguishing_conc_pct": 6.25,
    "safety_factor": 1.2,
    "design_conc_pct": 8.0,
    "loss_factor": 1.05,
    "installed_agent_mass_kg": 420.0,
    "discharge_time_s": 8.0,
    "max_discharge_time_s": 10.0,
    "allowable_overpressure_pa": 1200.0,
    "vent_discharge_coeff": 0.65,
    "peak_flow_factor": 1.25,
    "provided_vent_area_m2": 0.45,
  }


def _base_spd_spec() -> dict:
  return {
    "lpl": "I",
    "up_margin_factor": 0.8,
    "cable_inductance_uh_per_m": 1.0,
    "stages": [
      {
        "stage_id": "msb-t1",
        "spd_type": "T1",
        "location": "MSB",
        "i_imp_ka": 25.0,
        "up_kv": 1.5,
        "lead_length_m": 0.5,
        "equipment_uw_kv": 4.0,
        "cable_to_next_m": 15.0,
        "decoupling_inductor_uh": 0.0,
      },
      {
        "stage_id": "pdu-t2",
        "spd_type": "T2",
        "location": "UPS-PDU",
        "i_max_ka": 60.0,
        "i_n_ka": 30.0,
        "up_kv": 1.2,
        "lead_length_m": 0.4,
        "equipment_uw_kv": 2.5,
        "cable_to_next_m": 8.0,
        "decoupling_inductor_uh": 0.0,
      },
      {
        "stage_id": "rack-t3",
        "spd_type": "T3",
        "location": "GPU-Rack",
        "i_max_ka": 20.0,
        "i_n_ka": 10.0,
        "up_kv": 0.8,
        "lead_length_m": 0.3,
        "equipment_uw_kv": 1.5,
      },
    ],
  }


def _base_grounding_spec() -> dict:
  return {
    "grid_id": "aidc-grid-a",
    "soil_resistivity_ohm_m": 50.0,
    "surface_resistivity_ohm_m": 2500.0,
    "surface_layer_thickness_m": 0.15,
    "grid_length_x_m": 60.0,
    "grid_length_y_m": 40.0,
    "mesh_spacing_m": 5.0,
    "grid_depth_m": 0.8,
    "conductor_diameter_m": 0.014,
    "num_ground_rods": 20,
    "ground_rod_length_m": 3.0,
    "grid_fault_current_a": 1500.0,
    "fault_duration_s": 0.5,
    "body_weight_kg": 50,
    "max_grid_resistance_ohm": 1.0,
  }


def _rule_ids(report: dict) -> set[str]:
  return {v["rule"] for v in report.get("violations", [])}


# ---------------------------------------------------------------------------
# Positive passing tests
# ---------------------------------------------------------------------------


def test_gas_suppression_hfc227ea_pass() -> None:
  spec = GasSuppressionSpec(**_base_hfc227ea_spec())
  res = evaluate_gas_suppression(spec)
  assert res["status"] == "pass"
  assert res["violations"] == []
  assert res["unresolved"] == []
  assert res["input_digest"].startswith("sha256:")
  m = res["metrics"]
  assert m["agent"] == "HFC-227ea"
  assert m["molar_mass_g_mol"] == 170.03
  assert m["installed_agent_mass_kg"] >= m["min_agent_mass_kg"]
  assert m["provided_vent_area_m2"] >= m["required_vent_area_m2"]


def test_gas_suppression_fk5112_pass() -> None:
  spec = {
    "zone_id": "battery-room",
    "agent": "FK-5-1-12",
    "occupied": True,
    "net_volume_m3": 400.0,
    "ambient_temp_c": 20.0,
    "altitude_m": 1000.0,
    "extinguishing_conc_pct": 3.5,
    "safety_factor": 1.35,
    "design_conc_pct": 5.2,
    "loss_factor": 1.05,
    "installed_agent_mass_kg": 310.0,
    "discharge_time_s": 9.0,
    "provided_vent_area_m2": 0.30,
  }
  res = evaluate_gas_suppression(spec)
  assert res["status"] == "pass"
  assert res["metrics"]["molar_mass_g_mol"] == 316.04
  # Altitude correction factor at 1000 m should be ~0.887
  assert 0.88 < res["metrics"]["altitude_correction_factor"] < 0.90


def test_spd_coordination_pass_and_decoupling_inductor() -> None:
  spec = SpdCoordinationSpec(
    lpl="I",
    stages=(
      SpdStageSpec(
        stage_id="msb-t1",
        spd_type="T1",
        location="MSB",
        i_imp_ka=25.0,
        up_kv=1.5,
        equipment_uw_kv=4.0,
        cable_to_next_m=3.0,
        decoupling_inductor_uh=8.0,  # 3 + 8 = 11 uH >= 10 uH
      ),
      SpdStageSpec(
        stage_id="pdu-t2",
        spd_type="T2",
        location="PDU",
        i_max_ka=40.0,
        i_n_ka=20.0,
        up_kv=1.2,
        equipment_uw_kv=2.5,
        cable_to_next_m=6.0,
      ),
      SpdStageSpec(
        stage_id="rack-t3",
        spd_type="T3",
        location="Rack",
        i_max_ka=10.0,
        i_n_ka=5.0,
        up_kv=0.7,
        equipment_uw_kv=1.5,
      ),
    ),
  )
  res = evaluate_spd_coordination(spec)
  assert res["status"] == "pass"
  assert res["violations"] == []
  assert res["metrics"]["interstage_links"][0]["effective_inductance_uh"] == 11.0


def test_grounding_grid_pass_50kg_and_70kg() -> None:
  res50 = evaluate_grounding_grid(GroundingGridSpec(**_base_grounding_spec()))
  assert res50["status"] == "pass"
  assert res50["metrics"]["grid_resistance_ohm"] < 1.0
  assert res50["metrics"]["calculated_mesh_voltage_v"] < res50["metrics"]["allowable_touch_voltage_v"]
  assert res50["metrics"]["calculated_step_voltage_v"] < res50["metrics"]["allowable_step_voltage_v"]

  spec70 = _base_grounding_spec()
  spec70["body_weight_kg"] = 70
  res70 = evaluate_grounding_grid(spec70)
  assert res70["status"] == "pass"
  assert res70["metrics"]["allowable_touch_voltage_v"] > res50["metrics"]["allowable_touch_voltage_v"]


def test_example_aidc_fire_lightning_project_pass() -> None:
  provider = get_fire_lightning_provider()
  report = provider.evaluate_fire_lightning_project(EXAMPLE_DIR)
  assert report["status"] == "pass"
  assert report["engineering_gate_status"] == "pass"
  assert report["project_name"] == "aidc-fire-lightning"
  assert report["study_file"] == "src/fire_lightning.json"
  assert report["violations"] == []
  assert report["unresolved"] == []
  assert report["summary"]["gas_suppression_status"] == "pass"
  assert report["summary"]["spd_coordination_status"] == "pass"
  assert report["summary"]["grounding_grid_status"] == "pass"
  # Ensure report is JSON-serializable
  encoded = json.dumps(report, ensure_ascii=False)
  assert "aidc-fire-lightning" in encoded


# ---------------------------------------------------------------------------
# Negative failing cases for every rule
# ---------------------------------------------------------------------------


def test_gas_suppression_failures() -> None:
  # FIRE-GAS-CONC: design_conc_pct < C_ext * SF (6.25 * 1.2 = 7.5%)
  low_conc = _base_hfc227ea_spec()
  low_conc["design_conc_pct"] = 7.0
  res = evaluate_gas_suppression(low_conc)
  assert res["status"] == "fail"
  assert "FIRE-GAS-CONC" in _rule_ids(res)

  # FIRE-GAS-NOAEL: occupied room with 9.5% > 9.0% NOAEL
  high_noael = _base_hfc227ea_spec()
  high_noael["design_conc_pct"] = 9.5
  high_noael["installed_agent_mass_kg"] = 600.0
  high_noael["provided_vent_area_m2"] = 1.0
  res = evaluate_gas_suppression(high_noael)
  assert res["status"] == "fail"
  assert "FIRE-GAS-NOAEL" in _rule_ids(res)

  # Same 9.5% passes when unoccupied (<= 10.5% LOAEL), but 11.0% fails LOAEL
  high_noael["occupied"] = False
  assert evaluate_gas_suppression(high_noael)["status"] == "pass"
  high_noael["design_conc_pct"] = 11.0
  high_noael["installed_agent_mass_kg"] = 800.0
  res_loael = evaluate_gas_suppression(high_noael)
  assert res_loael["status"] == "fail"
  assert "FIRE-GAS-NOAEL" in _rule_ids(res_loael)

  # FIRE-GAS-MASS: insufficient installed agent mass
  low_mass = _base_hfc227ea_spec()
  low_mass["installed_agent_mass_kg"] = 250.0
  res = evaluate_gas_suppression(low_mass)
  assert res["status"] == "fail"
  assert "FIRE-GAS-MASS" in _rule_ids(res)

  # FIRE-GAS-DISCHARGE: discharge time > 10 s
  slow_discharge = _base_hfc227ea_spec()
  slow_discharge["discharge_time_s"] = 12.5
  res = evaluate_gas_suppression(slow_discharge)
  assert res["status"] == "fail"
  assert "FIRE-GAS-DISCHARGE" in _rule_ids(res)

  # FIRE-GAS-VENT: undersized pressure-relief vent area
  small_vent = _base_hfc227ea_spec()
  small_vent["provided_vent_area_m2"] = 0.05
  res = evaluate_gas_suppression(small_vent)
  assert res["status"] == "fail"
  assert "FIRE-GAS-VENT" in _rule_ids(res)


def test_spd_coordination_failures() -> None:
  # LGT-SPD-RATING: T1 I_imp below 25 kA for LPL I
  bad_rating = _base_spd_spec()
  bad_rating["stages"][0]["i_imp_ka"] = 12.5
  res = evaluate_spd_coordination(bad_rating)
  assert res["status"] == "fail"
  assert "LGT-SPD-RATING" in _rule_ids(res)

  # LGT-SPD-DECOUPLE: T1->T2 cable < 10 m with no decoupling inductor
  bad_decouple = _base_spd_spec()
  bad_decouple["stages"][0]["cable_to_next_m"] = 4.0
  res = evaluate_spd_coordination(bad_decouple)
  assert res["status"] == "fail"
  assert "LGT-SPD-DECOUPLE" in _rule_ids(res)

  # LGT-SPD-UP-MARGIN: U_p,eff > 0.8 * U_w (0.8 + 0.8 = 1.6 kV > 0.8 * 1.5 = 1.2 kV)
  bad_up = _base_spd_spec()
  bad_up["stages"][2]["lead_length_m"] = 0.8
  res = evaluate_spd_coordination(bad_up)
  assert res["status"] == "fail"
  assert "LGT-SPD-UP-MARGIN" in _rule_ids(res)


def test_grounding_grid_failures() -> None:
  # GND-GRID-RG: high soil resistivity -> R_g > 1.0 ohm
  high_rg = _base_grounding_spec()
  high_rg["soil_resistivity_ohm_m"] = 200.0
  res = evaluate_grounding_grid(high_rg)
  assert res["status"] == "fail"
  assert "GND-GRID-RG" in _rule_ids(res)

  # GND-TOUCH-VOLTAGE and GND-STEP-VOLTAGE: high fault current + no crushed stone surface
  high_volt = _base_grounding_spec()
  high_volt["soil_resistivity_ohm_m"] = 120.0
  high_volt["surface_resistivity_ohm_m"] = 120.0
  high_volt["surface_layer_thickness_m"] = 0.0
  high_volt["mesh_spacing_m"] = 15.0
  high_volt["num_ground_rods"] = 0
  high_volt["ground_rod_length_m"] = 0.0
  high_volt["grid_fault_current_a"] = 12000.0
  res = evaluate_grounding_grid(high_volt)
  assert res["status"] == "fail"
  rules = _rule_ids(res)
  assert "GND-TOUCH-VOLTAGE" in rules
  assert "GND-STEP-VOLTAGE" in rules


# ---------------------------------------------------------------------------
# Indeterminate (missing / out-of-bounds) cases
# ---------------------------------------------------------------------------


def test_indeterminate_on_missing_or_out_of_bounds_inputs(tmp_path: Path) -> None:
  # Missing / unknown gas agent & negative volume
  bad_gas = _base_hfc227ea_spec()
  bad_gas["agent"] = "UNKNOWN-GAS"
  bad_gas["net_volume_m3"] = -10.0
  res_gas = evaluate_gas_suppression(bad_gas)
  assert res_gas["status"] == "indeterminate"
  assert len(res_gas["unresolved"]) >= 2

  # Missing SPD stages & invalid LPL
  res_spd = evaluate_spd_coordination({"lpl": "IV", "stages": []})
  assert res_spd["status"] == "indeterminate"
  assert res_spd["unresolved"]

  # Out-of-bounds grounding grid (invalid body weight & negative depth)
  bad_gnd = _base_grounding_spec()
  bad_gnd["body_weight_kg"] = 99
  bad_gnd["grid_depth_m"] = -0.5
  res_gnd = evaluate_grounding_grid(bad_gnd)
  assert res_gnd["status"] == "indeterminate"
  assert len(res_gnd["unresolved"]) >= 2

  # Missing project study file -> indeterminate
  res_missing = evaluate_fire_lightning_project(tmp_path)
  assert res_missing["status"] == "indeterminate"
  assert res_missing["unresolved"][0]["reason"] == "missing-study-file"

  # Corrupt JSON study file -> indeterminate
  (tmp_path / "fire_lightning.json").write_text("{not valid json", encoding="utf-8")
  res_corrupt = evaluate_fire_lightning_project(tmp_path)
  assert res_corrupt["status"] == "indeterminate"
  assert res_corrupt["unresolved"][0]["reason"] == "invalid-json"


# ---------------------------------------------------------------------------
# Input mutation & SHA-256 invalidation
# ---------------------------------------------------------------------------


def test_input_mutation_invalidates_digest() -> None:
  study_a = {
    "project_name": "invalidation-check",
    "gas_suppression": _base_hfc227ea_spec(),
    "spd_coordination": _base_spd_spec(),
    "grounding_grid": _base_grounding_spec(),
  }
  study_b = copy.deepcopy(study_a)
  study_b["gas_suppression"]["net_volume_m3"] = 610.0

  rep_a = evaluate_fire_lightning_study(study_a)
  rep_a_repeat = evaluate_fire_lightning_study(study_a)
  rep_b = evaluate_fire_lightning_study(study_b)

  assert rep_a["input_digest"] == rep_a_repeat["input_digest"]
  assert rep_a["input_digest"] != rep_b["input_digest"]
  assert rep_a["checks"]["gas_suppression"]["input_digest"] != rep_b["checks"]["gas_suppression"]["input_digest"]
  assert rep_a["checks"]["spd_coordination"]["input_digest"] == rep_b["checks"]["spd_coordination"]["input_digest"]
  assert rep_a["checks"]["grounding_grid"]["input_digest"] == rep_b["checks"]["grounding_grid"]["input_digest"]
