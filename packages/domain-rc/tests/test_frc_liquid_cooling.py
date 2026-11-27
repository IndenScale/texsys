"""Tests for FRC liquid cooling: chemistry, filtration, flushing, boiling/NPSH, BMQC/UQD04 branch isolation, dew."""

from __future__ import annotations

import pytest

from texsys_domain_rc.frc_liquid_cooling import frc_liquid_cooling_study


def _sample_frc_input():
  return {
    "schema_version": 1,
    "kind": "frc-liquid-cooling-input",
    "domain": "frc",
    "scope": "hall1-tcs",
    "baseline": "AIDC-R1",
    "frame": "Hall1",
    "complete": True,
    "coolant_loops": [
      {
        "id": "TCS-LOOP-A",
        "fluid_kind": "pg25",
        "wetted_metals": ["copper", "stainless_steel"],
        "elastomers": ["epdm"],
        "ph": 8.9,
        "chloride_ppm": 8.0,
        "conductivity_us_cm": 950.0,
        "reserve_alkalinity_ratio": 0.92,
        "pg_vol_pct": 26.5,
        "microchannel_width_um": 120.0,
        "filter_rating_um": 25.0,
        "filter_rating_kind": "absolute",
        "filter_beta_ratio": 500.0,
        "fouled_filter_dp_kpa": 32.0,
        "max_filter_dp_kpa": 50.0,
        "flush_circulation_volumes": 12.0,
        "flush_turbidity_ntu": 1.8,
        "flush_sample_epoch_s": 1764001000,
        "last_pipe_rework_epoch_s": 1763900000,
        "passivation_verified": True,
      }
    ],
    "coldplates_and_pumps": [
      {
        "id": "RACK01-CP",
        "plate_outlet_temp_c": 52.0,
        "plate_abs_pressure_kpa": 240.0,
        "min_subcooling_k": 15.0,
        "pg_boiling_elevation_k": 2.0,
        "pump_suction_abs_kpa": 160.0,
        "pump_fluid_temp_c": 42.0,
        "fluid_density_kg_m3": 1020.0,
        "suction_velocity_m_s": 1.8,
        "npsh_r_m": 4.2,
        "npsh_margin_m": 0.5,
      }
    ],
    "branch_manifolds": [
      {
        "id": "RACK01-BMQC",
        "coupler_family": "orv3-bmqc",
        "mate_qualified": True,
        "total_branches": 18,
        "isolated_branches": 0,
        "liquid_heat_kw": 108.0,
        "cp_kj_kg_k": 4.0,
        "rho_kg_l": 1.02,
        "delta_t_k": 10.0,
        "operating_pressure_kpa_g": 210.0,
      }
    ],
    "exposed_surfaces": [
      {
        "id": "RETURN-HDR",
        "surface_temp_c": 26.0,
        "room_air_temp_c": 24.0,
        "room_rh_pct": 50.0,
        "required_dew_margin_k": 3.0,
      }
    ],
  }


def test_frc_nominal_passes():
  res = frc_liquid_cooling_study(_sample_frc_input())
  assert res["status"] == "pass"
  assert res["cross_domain_exports"]["trc_branch_heat_deficits"]["RACK01-BMQC"]["heat_deficit_kw"] == 0.0


def test_frc_materials_galvanic_elastomer_and_chloride_boundary():
  galv = _sample_frc_input()
  galv["coolant_loops"][0]["wetted_metals"] = ["bare_aluminum", "copper"]
  assert any(v["rule"] == "FRC-MATCOMP-001" for v in frc_liquid_cooling_study(galv)["violations"])

  epdm_oil = _sample_frc_input()
  epdm_oil["coolant_loops"][0]["fluid_kind"] = "dielectric-oil"
  assert any(v["rule"] == "FRC-MATCOMP-001" for v in frc_liquid_cooling_study(epdm_oil)["violations"])


@pytest.mark.parametrize(
  ("cl_ppm", "expected_status"),
  [(24.9, "pass"), (25.0, "fail"), (25.1, "fail")],
)
def test_frc_chloride_exact_boundary(cl_ppm: float, expected_status: str):
  doc = _sample_frc_input()
  doc["coolant_loops"][0]["chloride_ppm"] = cl_ppm
  res = frc_liquid_cooling_study(doc)
  assert res["status"] == expected_status
  if expected_status == "fail":
    assert any(v["rule"] == "FRC-MATCOMP-001" for v in res["violations"])


def test_frc_filtration_beta_and_stale_flush_after_rework():
  nom = _sample_frc_input()
  nom["coolant_loops"][0]["filter_rating_kind"] = "nominal"
  res_nom = frc_liquid_cooling_study(nom)
  assert res_nom["status"] == "indeterminate"
  assert any(u["reason"] == "unqualified-microchannel-filtration" for u in res_nom["unresolved"])

  stale = _sample_frc_input()
  stale["coolant_loops"][0]["flush_sample_epoch_s"] = stale["coolant_loops"][0]["last_pipe_rework_epoch_s"]
  res_stale = frc_liquid_cooling_study(stale)
  assert res_stale["status"] == "indeterminate"
  assert any(u["reason"] == "stale-flush-sample-after-rework" for u in res_stale["unresolved"])


def test_frc_subcooling_npsh_and_condensation_fail():
  hot = _sample_frc_input()
  hot["coldplates_and_pumps"][0]["plate_outlet_temp_c"] = 120.0
  assert any(v["rule"] == "FRC-BOIL-002" for v in frc_liquid_cooling_study(hot)["violations"])

  cav = _sample_frc_input()
  cav["coldplates_and_pumps"][0]["pump_suction_abs_kpa"] = 45.0
  assert any(v["rule"] == "FRC-NPSH-001" for v in frc_liquid_cooling_study(cav)["violations"])

  dew = _sample_frc_input()
  dew["exposed_surfaces"][0]["surface_temp_c"] = 14.0
  assert any(v["rule"] == "FRC-TRC-DEW-001" for v in frc_liquid_cooling_study(dew)["violations"])


@pytest.mark.parametrize(
  ("lpm_target", "expected_status"),
  [(8.99, "pass"), (9.00, "pass"), (9.01, "fail")],
)
def test_frc_bmqc_exact_flow_boundary(lpm_target: float, expected_status: str):
  # Single branch: m_dot = (lpm / 60) * rho; q = m_dot * cp * dT
  doc = _sample_frc_input()
  mf = doc["branch_manifolds"][0]
  mf["total_branches"] = 1
  mf["isolated_branches"] = 0
  mf["liquid_heat_kw"] = round((lpm_target / 60.0) * mf["rho_kg_l"] * mf["cp_kj_kg_k"] * mf["delta_t_k"], 6)
  res = frc_liquid_cooling_study(doc)
  assert res["status"] == expected_status
  if expected_status == "fail":
    assert any(v["rule"] == "FRC-COUPLER-BRANCH-001" for v in res["violations"])


def test_frc_18_to_17_branch_isolation_3_96kw_deficit():
  doc = _sample_frc_input()
  doc["branch_manifolds"][0]["isolated_branches"] = 1
  res = frc_liquid_cooling_study(doc)
  assert res["status"] == "fail"
  v = next(x for x in res["violations"] if x["rule"] == "FRC-COUPLER-BRANCH-001")
  assert v["active_branches"] == 17
  assert v["capped_heat_kw"] == pytest.approx(104.04)
  assert v["heat_deficit_kw"] == pytest.approx(3.96)
  assert res["cross_domain_exports"]["trc_branch_heat_deficits"]["RACK01-BMQC"]["heat_deficit_kw"] == pytest.approx(3.96)


def test_frc_validation_and_unrounded_boundary_guards():
  # Incomplete coldplates_and_pumps entry must yield indeterminate
  inc = _sample_frc_input()
  inc["coldplates_and_pumps"] = [{"id": "PUMP-EMPTY"}]
  assert frc_liquid_cooling_study(inc)["status"] == "indeterminate"

  # Unrounded 9.00004 L/min exceeds 9.0 L/min BMQC limit
  tiny = _sample_frc_input()
  mf = tiny["branch_manifolds"][0]
  mf["total_branches"] = 1
  mf["isolated_branches"] = 0
  mf["liquid_heat_kw"] = (9.00004 / 60.0) * mf["rho_kg_l"] * mf["cp_kj_kg_k"] * mf["delta_t_k"]
  assert any(v["rule"] == "FRC-COUPLER-BRANCH-001" for v in frc_liquid_cooling_study(tiny)["violations"])

  # Invalid RH (> 100%) and malformed list items raise ValueError
  bad_rh = _sample_frc_input()
  bad_rh["exposed_surfaces"][0]["room_rh_pct"] = 105.0
  with pytest.raises(ValueError):
    frc_liquid_cooling_study(bad_rh)

  bad_item = _sample_frc_input()
  bad_item["coolant_loops"] = [42]
  with pytest.raises(ValueError):
    frc_liquid_cooling_study(bad_item)
