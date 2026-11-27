"""Tests for EEO-RC Power Integrity, 800VDC Mt. Diablo, HPR V2 <500 mVpp ripple, and EOL bonding."""

from __future__ import annotations

from copy import deepcopy

import pytest

from texsys_domain_rc.eeo_power_integrity import eeo_power_integrity_study


def _sample_pi_input():
  return {
    "schema_version": 1,
    "kind": "eeo-power-integrity-input",
    "domain": "eeo",
    "scope": "hall1-pi",
    "baseline": "AIDC-R1",
    "frame": "Hall1",
    "complete": True,
    "pi_buses": [
      {
        "id": "BUS-48V",
        "v_nominal_v": 50.0,
        "v_min_allowed_v": 46.5,
        "branch_resistance_ohm": 0.0008,
        "branch_inductance_h": 1.5e-7,
        "step_current_a": 1200.0,
        "di_dt_a_per_s": 5.0e6,
        "pulse_deficit_w": 18000.0,
        "pulse_duration_s": 0.004,
        "cap_v_hi_v": 51.0,
        "cap_v_lo_v": 44.0,
        "discharge_efficiency": 0.92,
        "installed_capacitance_mf": 320.0,
        "aging_derating_pct": 10.0,
        "esr_ohm": 0.002,
      }
    ],
    "hvdc_800v_racks": [
      {
        "id": "MT-DIABLO-1",
        "no_load_pos_to_com_v": 410.0,
        "no_load_neg_to_com_v": -410.0,
        "full_load_pos_to_com_v": 400.0,
        "full_load_neg_to_com_v": -400.0,
        "settling_time_ms": 1.8,
        "source_grounding_scheme": "center-tapped-high-impedance",
        "load_grounding_scheme": "center-tapped-high-impedance",
      }
    ],
    "hprv2_shelves": [
      {
        "id": "HPRV2-72KW",
        "measured_ripple_mvpp": 420.0,
        "measurement_bandwidth_mhz": 20.0,
        "steady_resistive_load": True,
      }
    ],
    "bonding_paths": [
      {
        "id": "BOND-MANIFOLD",
        "fault_current_a": 250.0,
        "max_touch_voltage_v": 50.0,
        "z_bol_ohm": 0.08,
        "corrosion_growth_per_year": 0.05,
        "design_life_years": 10.0,
      }
    ],
  }


def test_eeo_pi_nominal_passes():
  res = eeo_power_integrity_study(_sample_pi_input())
  assert res["status"] == "pass"
  assert res["checks"]["hvdc_800v"]["MT-DIABLO-1"]["full_load_diff_v"] == 800.0


def test_eeo_pi_droop_and_cap_aging_esr_fail():
  bad_droop = _sample_pi_input()
  bad_droop["pi_buses"][0]["di_dt_a_per_s"] = 2.0e7  # 3.0V inductive + 0.96V R -> 46.04V < 46.5V
  res = eeo_power_integrity_study(bad_droop)
  assert res["status"] == "fail"
  assert any(v["rule"] == "EEO-PI-DROOP-001" for v in res["violations"])

  bad_cap = _sample_pi_input()
  bad_cap["pi_buses"][0]["aging_derating_pct"] = 40.0
  res_cap = eeo_power_integrity_study(bad_cap)
  assert res_cap["status"] == "fail"
  assert any(v["rule"] == "EEO-PI-DROOP-001" for v in res_cap["violations"])


def test_eeo_hvdc_800v_grounding_rails_and_settling():
  mismatch = _sample_pi_input()
  mismatch["hvdc_800v_racks"][0]["load_grounding_scheme"] = "solidly-grounded-neg"
  assert any(v["rule"] == "EEO-HVDC-800V-001" for v in eeo_power_integrity_study(mismatch)["violations"])

  slow = _sample_pi_input()
  slow["hvdc_800v_racks"][0]["settling_time_ms"] = 3.5
  assert any(v["rule"] == "EEO-HVDC-800V-001" for v in eeo_power_integrity_study(slow)["violations"])

  rail_oob = _sample_pi_input()
  rail_oob["hvdc_800v_racks"][0]["full_load_pos_to_com_v"] = 405.0
  rail_oob["hvdc_800v_racks"][0]["full_load_neg_to_com_v"] = -405.0
  assert any(v["rule"] == "EEO-HVDC-800V-001" for v in eeo_power_integrity_study(rail_oob)["violations"])


@pytest.mark.parametrize(
  ("ripple_mvpp", "expected_status"),
  [(499.0, "pass"), (500.0, "fail"), (501.0, "fail")],
)
def test_hprv2_ripple_exact_boundary_and_bandwidth_gating(ripple_mvpp: float, expected_status: str):
  doc = _sample_pi_input()
  doc["hprv2_shelves"][0]["measured_ripple_mvpp"] = ripple_mvpp
  res = eeo_power_integrity_study(doc)
  assert res["status"] == expected_status
  if expected_status == "fail":
    assert any(v["rule"] == "EEO-HPRV2-RIPPLE-001" for v in res["violations"])

  low_bw = _sample_pi_input()
  low_bw["hprv2_shelves"][0]["measurement_bandwidth_mhz"] = 10.0
  assert eeo_power_integrity_study(low_bw)["status"] == "indeterminate"

  dyn_load = _sample_pi_input()
  dyn_load["hprv2_shelves"][0]["steady_resistive_load"] = False
  assert eeo_power_integrity_study(dyn_load)["status"] == "indeterminate"

  non_diff = _sample_pi_input()
  non_diff["hprv2_shelves"][0]["differential_probe"] = False
  assert eeo_power_integrity_study(non_diff)["status"] == "indeterminate"


def test_eeo_bonding_eol_corrosion_growth_fails():
  # Z_eol = 0.12 * (1 + 0.12 * 10) = 0.264 Ohm -> 250 * 0.264 = 66V > 50V limit
  corroded = _sample_pi_input()
  corroded["bonding_paths"][0]["z_bol_ohm"] = 0.12
  corroded["bonding_paths"][0]["corrosion_growth_per_year"] = 0.12
  res = eeo_power_integrity_study(corroded)
  assert res["status"] == "fail"
  assert any(v["rule"] == "EEO-BONDAGE-002" for v in res["violations"])
  assert res["checks"]["bonding_eol"]["BOND-MANIFOLD"]["u_touch_v"] == pytest.approx(66.0)

  empty = deepcopy(_sample_pi_input())
  empty["pi_buses"] = []
  empty["hvdc_800v_racks"] = []
  empty["hprv2_shelves"] = []
  empty["bonding_paths"] = []
  assert eeo_power_integrity_study(empty)["status"] == "indeterminate"
