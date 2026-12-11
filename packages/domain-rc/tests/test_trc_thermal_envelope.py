"""Tests for TRC thermal envelope: JEDEC Psi_JT rejection, two-phase CHF, ASHRAE altitude/plume, energy balance."""

from __future__ import annotations

import pytest

from texsys_domain_rc.trc_thermal_envelope import trc_thermal_envelope_study


def _sample_trc_input():
  return {
    "schema_version": 1,
    "kind": "trc-thermal-envelope-input",
    "domain": "trc",
    "scope": "hall1-trc",
    "baseline": "AIDC-R1",
    "frame": "Hall1",
    "complete": True,
    "hotspot_devices": [
      {
        "id": "GPU-1",
        "kind": "silicon",
        "metric_kind": "r_theta_jc",
        "heat_load_w": 1800.0,
        "local_fluid_temp_c": 42.0,
        "r_jc_k_w": 0.012,
        "r_tim_k_w": 0.005,
        "r_plate_k_w": 0.006,
        "tj_max_c": 95.0,
      },
      {
        "id": "OPT-1",
        "kind": "transceiver",
        "case_temp_c": 58.0,
        "max_case_temp_c": 70.0,
      },
    ],
    "two_phase_plates": [
      {
        "id": "EVAP-1",
        "chf_map_covered": True,
        "heat_flux_w_cm2": 95.0,
        "qualified_chf_w_cm2": 140.0,
        "required_reserve_fraction": 0.20,
        "enthalpy_kj_kg": 210.0,
        "sat_liquid_enthalpy_kj_kg": 180.0,
        "latent_heat_kj_kg": 150.0,
        "max_exit_quality": 0.70,
      }
    ],
    "thermal_zones": [
      {
        "id": "HALL-A1",
        "ashrae_air_class": "A1",
        "ashrae_w_class": "W32",
        "elevation_m": 450.0,
        "it_inlet_air_c": 23.0,
        "plume_recirculation_rise_c": 2.0,
        "fws_supply_c": 26.0,
        "shi": 0.12,
        "rhi": 0.88,
        "max_shi": 0.20,
        "inlet_uncertainty_c": 1.0,
        "cfd_surface_field_attached": True,
      }
    ],
    "energy_boundaries": [
      {
        "id": "RACK-120KW",
        "electrical_input_kw": 120.0,
        "liquid_heat_kw": 108.0,
        "air_heat_kw": 12.0,
        "exported_heat_kw": 0.0,
        "storage_rate_kw": 0.0,
        "tolerance_kw": 0.5,
      }
    ],
  }


def test_trc_nominal_passes():
  res = trc_thermal_envelope_study(_sample_trc_input())
  assert res["status"] == "pass"


def test_trc_rejects_jedec_psi_jt_as_series_resistance():
  bad = _sample_trc_input()
  bad["hotspot_devices"][0]["metric_kind"] = "psi_jt"
  res = trc_thermal_envelope_study(bad)
  assert res["status"] == "fail"
  assert any(v["rule"] == "TRC-HOTSPOT-001" for v in res["violations"])


def test_trc_twophase_chf_map_quality_and_ceiling():
  unmapped = _sample_trc_input()
  unmapped["two_phase_plates"][0]["chf_map_covered"] = False
  res = trc_thermal_envelope_study(unmapped)
  assert res["status"] == "indeterminate"
  assert any(u["reason"] == "missing-twophase-chf-map" for u in res["unresolved"])

  dryout = _sample_trc_input()
  dryout["two_phase_plates"][0]["heat_flux_w_cm2"] = 120.0  # > 140 * (1 - 0.20) = 112 W/cm2
  assert any(v["rule"] == "TRC-TWOPHASE-CHF-001" for v in trc_thermal_envelope_study(dryout)["violations"])


def test_trc_altitude_derating_uncertainty_cfd_and_energy_double_count():
  # At 2100m, A1 ceiling drops from 32C by (2100-900)/300 = 4C -> 28C
  # With it_inlet=25 + plume=2 = 27 <= 28, but + uncertainty 2 = 29 > 28 without CFD -> indeterminate
  unc = _sample_trc_input()
  unc["thermal_zones"][0].update({
    "elevation_m": 2100.0,
    "it_inlet_air_c": 25.0,
    "plume_recirculation_rise_c": 2.0,
    "inlet_uncertainty_c": 2.0,
    "cfd_surface_field_attached": False,
  })
  res_unc = trc_thermal_envelope_study(unc)
  assert res_unc["status"] == "indeterminate"
  assert res_unc["checks"]["altitude_and_ashrae"]["HALL-A1"]["derated_air_ceiling_c"] == pytest.approx(28.0)

  # Double-counting 2 kW internal optics breaks 120 kW rack conservation (even with extra tolerance or deficit)
  dbl = _sample_trc_input()
  dbl["energy_boundaries"][0]["added_internal_optics_kw"] = 2.0
  res_dbl = trc_thermal_envelope_study(dbl)
  assert res_dbl["status"] == "fail"
  v = next(x for x in res_dbl["violations"] if x["rule"] == "TRC-ENERGY-BALANCE-001")
  assert v["rule"] == "TRC-ENERGY-BALANCE-001"

  # A4 class slope 125 m/degC at 2100 m: 45 - (2100-900)/125 = 35.4 degC; tolerance_kw=0 preserved
  a4 = _sample_trc_input()
  a4["thermal_zones"][0]["ashrae_air_class"] = "A4"
  a4["thermal_zones"][0]["elevation_m"] = 2100.0
  a4["energy_boundaries"][0]["tolerance_kw"] = 0.0
  res_a4 = trc_thermal_envelope_study(a4)
  assert res_a4["checks"]["altitude_and_ashrae"]["HALL-A1"]["derated_air_ceiling_c"] == pytest.approx(35.4)

  # Cross-domain frc_study coupling propagates branch deficit into energy boundary automatically
  import importlib.util
  from pathlib import Path

  from texsys_domain_rc.frc_liquid_cooling import frc_liquid_cooling_study

  _frc_test_path = Path(__file__).with_name("test_frc_liquid_cooling.py")
  _frc_spec = importlib.util.spec_from_file_location("_domain_rc_test_frc", _frc_test_path)
  assert _frc_spec is not None and _frc_spec.loader is not None
  _frc_mod = importlib.util.module_from_spec(_frc_spec)
  _frc_spec.loader.exec_module(_frc_mod)
  frc_17 = _frc_mod._sample_frc_input()
  frc_17["branch_manifolds"][0]["isolated_branches"] = 1
  frc_report = frc_liquid_cooling_study(frc_17)
  coupled = _sample_trc_input()
  coupled["energy_boundaries"][0]["frc_manifold_id"] = "RACK01-BMQC"
  res_cpl = trc_thermal_envelope_study(coupled, frc_study=frc_report)
  assert res_cpl["status"] == "fail"
  assert res_cpl["checks"]["energy_balance"]["RACK-120KW"]["residual_kw"] == pytest.approx(3.96)
