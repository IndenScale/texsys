"""Regression tests for 3g transport shock, seismic spectrum, NVH, and NGSolve 3D L3 corner-casting FEM."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import pytest

from texsys_structure.seismic_nvh_fem import (
  check_seismic_response_spectrum,
  check_transport_shock_3g,
  check_vibration_and_acoustic_nvh,
  evaluate_seismic_nvh_suite,
  get_seismic_nvh_provider,
  run_corner_casting_l3_fem,
  solver_available,
)


def _passing_shock_params() -> dict[str, Any]:
  # 24 t 40ft AIDC container module, 8 x M30 Grade 10.9 tie-down bolts (As=561 mm^2, fy=900 MPa)
  return {
    "gross_mass_kg": 24000.0,
    "cg_height_m": 1.45,
    "length_m": 12.192,
    "width_m": 2.438,
    "ax_g": 2.0,
    "ay_g": 1.0,
    "az_g": 3.0,
    "bolt_count": 8,
    "bolt_stress_area_mm2": 561.0,
    "bolt_yield_mpa": 900.0,
    "friction_coeff": 0.25,
    "racking_capacity_kn": 150.0,
  }


def _passing_seismic_params() -> dict[str, Any]:
  # 8-degree (0.20g) frequent earthquake (alpha_max=0.16), site Tg=0.40 s, stiff steel container module
  return {
    "fortification_intensity": 8,
    "design_level": "frequent",
    "tg_s": 0.40,
    "damping_ratio": 0.04,
    "period_t1_s": 0.25,
    "seismic_weight_kn": 240.0,
    "frame_height_m": 2.896,
    "lateral_stiffness_kn_m": 18000.0,
    "drift_limit_ratio": 1.0 / 250.0,
    "base_shear_capacity_kn": 120.0,
    "anchor_capacity_kn": 120.0,
    "anchor_span_m": 2.438,
  }


def _passing_nvh_params() -> dict[str, Any]:
  # 1480 RPM pump on spring isolators with 25 mm static deflection (fn ~= 3.15 Hz, r ~= 7.82, eta > 95%)
  # Two 82 dB(A) units inside acoustic enclosure (18 dB IL) at 25 m from Class 2 night boundary (50 dB(A))
  return {
    "operating_rpm": 1480.0,
    "static_deflection_mm": 25.0,
    "damping_ratio": 0.05,
    "min_isolation_efficiency": 0.80,
    "sound_power_levels_dba": [82.0, 82.0],
    "insertion_loss_db": 18.0,
    "boundary_distance_m": 25.0,
    "gb12348_class": 2,
    "period": "night",
  }


def _passing_fem_params() -> dict[str, Any]:
  return {
    "lifting_load_kn": 150.0,
    "lateral_load_kn": 15.0,
    "youngs_modulus_gpa": 205.0,
    "poissons_ratio": 0.29,
    "yield_strength_mpa": 275.0,
    "min_safety_factor": 1.0,
    "maxh_m": 0.035,
  }


def _rule_status(result: dict[str, Any]) -> dict[str, str]:
  return {r["rule"]: r["status"] for r in result["rules"]}


# ---------------------------------------------------------------------------
# 1. Positive passing cases
# ---------------------------------------------------------------------------


def test_transport_shock_3g_pass() -> None:
  res = check_transport_shock_3g(_passing_shock_params())
  assert res["status"] == "pass"
  assert res["violations"] == []
  assert _rule_status(res) == {
    "SHOCK-3G-BOLT-UTIL": "pass",
    "SHOCK-3G-RACKING": "pass",
    "SHOCK-3G-OVERTURN": "pass",
  }
  assert res["metrics"]["racking_force_kn"] < 150.0
  assert res["metrics"]["bolt_utilization"] < 0.85
  assert res["metrics"]["anchored_overturn_sf_min"] >= 1.5


def test_seismic_response_spectrum_pass_and_branches() -> None:
  res = check_seismic_response_spectrum(_passing_seismic_params())
  assert res["status"] == "pass"
  assert res["violations"] == []
  assert _rule_status(res) == {
    "SEIS-BASE-SHEAR": "pass",
    "SEIS-DRIFT-LIMIT": "pass",
    "SEIS-ANCHOR-UTIL": "pass",
  }
  assert res["metrics"]["alpha_max"] == pytest.approx(0.16, rel=1e-4)
  assert res["metrics"]["spectrum_branch"] == "plateau"

  # Verify all 4 GB 50011 branches execute cleanly
  for period, expected_branch in (
    (0.05, "linear_rise"),
    (0.25, "plateau"),
    (1.00, "power_decay"),
    (2.50, "tail_decay"),
  ):
    p = _passing_seismic_params()
    p["period_t1_s"] = period
    r = check_seismic_response_spectrum(p)
    assert r["status"] == "pass"
    assert r["metrics"]["spectrum_branch"] == expected_branch


def test_nvh_vibration_and_acoustic_pass() -> None:
  res = check_vibration_and_acoustic_nvh(_passing_nvh_params())
  assert res["status"] == "pass"
  assert res["violations"] == []
  assert _rule_status(res) == {
    "NVH-RESONANCE-BAND": "pass",
    "NVH-ISOLATION-EFF": "pass",
    "NVH-BOUNDARY-SPL": "pass",
  }
  assert res["metrics"]["frequency_ratio"] > math.sqrt(2.0)
  assert res["metrics"]["isolation_efficiency"] >= 0.80
  assert res["metrics"]["boundary_spl_dba"] <= 50.0


@pytest.mark.skipif(not solver_available(), reason="NGSolve not available in environment")
def test_corner_casting_l3_fem_pass_and_vtu_export(tmp_path: Path) -> None:
  res = run_corner_casting_l3_fem(_passing_fem_params(), output_dir=tmp_path)
  assert res["status"] == "pass"
  assert res["violations"] == []
  assert _rule_status(res) == {"FEM-CORNER-CASTING-VM": "pass"}
  assert res["solver"] == "NGSolve"
  assert res["mesh_elements"] > 100
  assert res["dofs"] > 500
  assert res["metrics"]["peak_von_mises_mpa"] > 5.0
  assert res["metrics"]["peak_von_mises_mpa"] < 275.0
  assert res["metrics"]["safety_factor"] > 1.0
  assert res["metrics"]["peak_disp_mm"] > 0.0

  # Verify VTU artifact is written, non-empty, valid XML with raw AppendedData
  assert res["vtu_verified"] is True
  assert res["vtk_field_file"] is not None
  vtu_path = Path(res["vtk_field_file"])
  assert vtu_path.exists()
  raw = vtu_path.read_bytes()
  assert len(raw) > 1024
  assert b'<AppendedData encoding="raw">' in raw
  assert b'Name="von_mises_mpa"' in raw
  assert b'Name="disp_mm"' in raw


@pytest.mark.skipif(not solver_available(), reason="NGSolve not available in environment")
def test_integrated_suite_and_provider(tmp_path: Path) -> None:
  provider = get_seismic_nvh_provider()
  study = {
    "transport_shock_3g": _passing_shock_params(),
    "seismic_spectrum": _passing_seismic_params(),
    "vibration_acoustic_nvh": _passing_nvh_params(),
    "corner_casting_l3_fem": _passing_fem_params(),
  }
  suite = provider.evaluate_seismic_nvh_suite(study, output_dir=tmp_path, run_l3_fem=True)
  assert suite["status"] == "pass"
  assert suite["violations"] == []
  rule_ids = {r["rule"] for r in suite["rules"]}
  assert rule_ids == {
    "SHOCK-3G-BOLT-UTIL",
    "SHOCK-3G-RACKING",
    "SHOCK-3G-OVERTURN",
    "SEIS-BASE-SHEAR",
    "SEIS-DRIFT-LIMIT",
    "SEIS-ANCHOR-UTIL",
    "NVH-RESONANCE-BAND",
    "NVH-ISOLATION-EFF",
    "NVH-BOUNDARY-SPL",
    "FEM-CORNER-CASTING-VM",
  }


# ---------------------------------------------------------------------------
# 2. Negative failing cases for every rule
# ---------------------------------------------------------------------------


def test_shock_bolt_util_fail() -> None:
  p = _passing_shock_params()
  p["bolt_count"] = 4
  p["bolt_stress_area_mm2"] = 84.3  # M12 bolts far too small for 24t 2g/1g shock
  p["bolt_yield_mpa"] = 300.0
  res = check_transport_shock_3g(p)
  assert res["status"] == "fail"
  assert _rule_status(res)["SHOCK-3G-BOLT-UTIL"] == "fail"


def test_shock_racking_fail() -> None:
  p = _passing_shock_params()
  p["gross_mass_kg"] = 38000.0  # 38t * 1.0g / 2 frames = 186.3 kN > 150 kN
  res = check_transport_shock_3g(p)
  assert res["status"] == "fail"
  assert _rule_status(res)["SHOCK-3G-RACKING"] == "fail"


def test_shock_overturn_fail() -> None:
  p = _passing_shock_params()
  p["cg_height_m"] = 5.5
  p["width_m"] = 1.0
  p["ay_g"] = 2.0
  p["bolt_count"] = 4
  p["bolt_stress_area_mm2"] = 50.0
  p["bolt_yield_mpa"] = 240.0
  res = check_transport_shock_3g(p)
  assert res["status"] == "fail"
  assert _rule_status(res)["SHOCK-3G-OVERTURN"] == "fail"


def test_seismic_base_shear_fail() -> None:
  p = _passing_seismic_params()
  p["design_level"] = "rare"  # alpha_max = 0.90 -> large base shear
  p["base_shear_capacity_kn"] = 100.0
  p["anchor_capacity_kn"] = 500.0
  p["lateral_stiffness_kn_m"] = 200000.0
  res = check_seismic_response_spectrum(p)
  assert res["status"] == "fail"
  assert _rule_status(res)["SEIS-BASE-SHEAR"] == "fail"


def test_seismic_drift_limit_fail() -> None:
  p = _passing_seismic_params()
  p["lateral_stiffness_kn_m"] = 1500.0  # soft frame -> drift > 1/250
  res = check_seismic_response_spectrum(p)
  assert res["status"] == "fail"
  assert _rule_status(res)["SEIS-DRIFT-LIMIT"] == "fail"


def test_seismic_anchor_util_fail() -> None:
  p = _passing_seismic_params()
  p["anchor_capacity_kn"] = 30.0
  p["base_shear_capacity_kn"] = 200.0
  res = check_seismic_response_spectrum(p)
  assert res["status"] == "fail"
  assert _rule_status(res)["SEIS-ANCHOR-UTIL"] == "fail"


def test_nvh_resonance_band_fail() -> None:
  p = _passing_nvh_params()
  # 600 RPM -> f = 10 Hz; delta_st = 2.48 mm -> fn ~= 10.0 Hz -> r ~= 1.0 (resonance!)
  p["operating_rpm"] = 600.0
  p["static_deflection_mm"] = 2.48
  res = check_vibration_and_acoustic_nvh(p)
  assert res["status"] == "fail"
  assert 0.9 <= res["metrics"]["frequency_ratio"] <= 1.1
  assert _rule_status(res)["NVH-RESONANCE-BAND"] == "fail"
  assert _rule_status(res)["NVH-ISOLATION-EFF"] == "fail"


def test_nvh_isolation_efficiency_fail_outside_resonance() -> None:
  p = _passing_nvh_params()
  # 1480 RPM -> f = 24.67 Hz; delta_st = 1.5 mm -> fn ~= 12.86 Hz -> r ~= 1.92 > sqrt(2),
  # so resonance band passes, but T ~= 0.37 -> eta ~= 63% < 80% fails!
  p["operating_rpm"] = 1480.0
  p["static_deflection_mm"] = 1.5
  res = check_vibration_and_acoustic_nvh(p)
  assert res["status"] == "fail"
  assert _rule_status(res)["NVH-RESONANCE-BAND"] == "pass"
  assert _rule_status(res)["NVH-ISOLATION-EFF"] == "fail"


def test_nvh_boundary_spl_fail() -> None:
  p = _passing_nvh_params()
  p["sound_power_levels_dba"] = [98.0, 98.0, 98.0]
  p["insertion_loss_db"] = 5.0
  p["boundary_distance_m"] = 10.0
  res = check_vibration_and_acoustic_nvh(p)
  assert res["status"] == "fail"
  assert _rule_status(res)["NVH-BOUNDARY-SPL"] == "fail"


@pytest.mark.skipif(not solver_available(), reason="NGSolve not available in environment")
def test_corner_casting_l3_fem_overload_fail() -> None:
  p = _passing_fem_params()
  p["lifting_load_kn"] = 1400.0  # Extreme overload -> von Mises > 275 MPa
  res = run_corner_casting_l3_fem(p)
  assert res["status"] == "fail"
  assert _rule_status(res)["FEM-CORNER-CASTING-VM"] == "fail"
  assert res["metrics"]["peak_von_mises_mpa"] > 275.0
  assert res["metrics"]["safety_factor"] < 1.0


# ---------------------------------------------------------------------------
# 3. Missing / out-of-bounds inputs -> honest "indeterminate"
# ---------------------------------------------------------------------------


def test_indeterminate_on_missing_or_out_of_bounds_inputs() -> None:
  # Shock missing required fields & negative mass
  r1 = check_transport_shock_3g({"gross_mass_kg": -100.0})
  assert r1["status"] == "indeterminate"
  assert any(d["code"] == "OUT_OF_BOUNDS" for d in r1["diagnostics"])
  assert any(d["code"] == "MISSING_INPUT" for d in r1["diagnostics"])

  # Seismic missing hazard & invalid damping
  r2 = check_seismic_response_spectrum({"tg_s": 0.4, "damping_ratio": 1.5})
  assert r2["status"] == "indeterminate"
  assert any(d["code"] == "MISSING_INPUT" for d in r2["diagnostics"])
  assert any(d["code"] == "OUT_OF_BOUNDS" for d in r2["diagnostics"])

  # NVH empty sound power list & zero RPM
  r3 = check_vibration_and_acoustic_nvh(
    {"operating_rpm": 0.0, "static_deflection_mm": 10.0, "sound_power_levels_dba": [], "boundary_distance_m": 20.0}
  )
  assert r3["status"] == "indeterminate"
  assert len(r3["diagnostics"]) >= 2

  # L3 FEM invalid Poisson's ratio & infeasible wall thickness
  r4 = run_corner_casting_l3_fem({"poissons_ratio": 0.55, "wall_thickness_m": 0.09})
  assert r4["status"] == "indeterminate"
  assert any(d["field"] == "poissons_ratio" for d in r4["diagnostics"])
  assert any(d["field"] == "wall_thickness_m" for d in r4["diagnostics"])

  # Integrated suite propagates indeterminate when no sub-solver fails
  suite = evaluate_seismic_nvh_suite({"transport_shock_3g": {}}, run_l3_fem=False)
  assert suite["status"] == "indeterminate"


# ---------------------------------------------------------------------------
# 4. Deterministic input_digest & mutation sensitivity
# ---------------------------------------------------------------------------


def test_input_digest_determinism_and_mutation() -> None:
  p1 = _passing_shock_params()
  p2 = dict(p1)
  r1 = check_transport_shock_3g(p1)
  r2 = check_transport_shock_3g(p2)
  assert r1["input_digest"] == r2["input_digest"]
  assert len(r1["input_digest"]) == 64

  p2["gross_mass_kg"] = 24500.0
  r3 = check_transport_shock_3g(p2)
  assert r3["input_digest"] != r1["input_digest"]

  # Suite digest changes when any sub-study input mutates
  study_a = {
    "transport_shock_3g": _passing_shock_params(),
    "seismic_spectrum": _passing_seismic_params(),
    "vibration_acoustic_nvh": _passing_nvh_params(),
  }
  study_b = {
    "transport_shock_3g": _passing_shock_params(),
    "seismic_spectrum": {**_passing_seismic_params(), "tg_s": 0.45},
    "vibration_acoustic_nvh": _passing_nvh_params(),
  }
  sa = evaluate_seismic_nvh_suite(study_a, run_l3_fem=False)
  sb = evaluate_seismic_nvh_suite(study_b, run_l3_fem=False)
  assert sa["input_digest"] != sb["input_digest"]
