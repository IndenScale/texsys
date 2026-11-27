"""Tests for SRC vibration isolation, ASCE 7-22 seismic/anchors, ASME B31.3 thermal thrust, and FSI surge."""

from __future__ import annotations

import pytest

from texsys_domain_rc.src_dynamics_and_piping import src_dynamics_and_piping_study


def _sample_src_input():
  return {
    "schema_version": 1,
    "kind": "src-dynamics-piping-input",
    "domain": "src",
    "scope": "hall1-piping",
    "baseline": "AIDC-R1",
    "frame": "Hall1",
    "complete": True,
    "rotating_equipment": [
      {
        "id": "CDU-PUMP-1",
        "operating_freq_hz": 58.0,
        "isolator_natural_freq_hz": 8.0,
        "damping_ratio": 0.05,
        "max_transmissibility": 0.15,
        "floor_slab_freq_hz": 12.0,
        "startup_sweep_freqs_hz": [24.0, 36.0, 48.0, 58.0],
        "max_sweep_transmissibility": 0.35,
      }
    ],
    "seismic_anchors": [
      {
        "id": "RACK-ANCHOR-1",
        "sds_g": 0.85,
        "operating_weight_kn": 15.2,
        "hf": 1.0,
        "r_mu": 1.3,
        "c_ar": 1.0,
        "r_po": 1.5,
        "ip": 1.25,
        "anchor_tension_demand_kn": 8.0,
        "anchor_shear_demand_kn": 7.5,
        "anchor_tension_capacity_kn": 28.0,
        "anchor_shear_capacity_kn": 24.0,
        "overstrength_omega0": 1.5,
        "seismic_prequalified": True,
        "reaction_basis_verified": True,
      }
    ],
    "pipe_thermal_runs": [
      {
        "id": "TCS-HDR",
        "length_m": 25.0,
        "alpha_1_per_k": 1.2e-5,
        "delta_t_k": 20.0,
        "elastic_modulus_mpa": 195000.0,
        "wall_area_mm2": 4200.0,
        "pressure_kpa_g": 300.0,
        "internal_area_mm2": 32000.0,
        "restraint_factor": 0.10,
        "anchor_capacity_kn": 45.0,
        "allowed_growth_mm": 15.0,
      }
    ],
    "water_hammer_events": [
      {
        "id": "ESDV-CLOSE",
        "fluid_density_kg_m3": 1000.0,
        "wave_speed_m_s": 1150.0,
        "delta_v_m_s": 1.2,
        "pipe_cross_area_m2": 0.032,
        "elbow_factor": 1.414,
        "support_dynamic_rating_kn": 75.0,
      }
    ],
  }


def test_src_dynamics_nominal_passes():
  res = src_dynamics_and_piping_study(_sample_src_input())
  assert res["status"] == "pass"
  assert res["violations"] == []


def test_src_vibration_resonance_and_slab_exclusion():
  near_iso = _sample_src_input()
  near_iso["rotating_equipment"][0]["isolator_natural_freq_hz"] = 42.0  # r ~ 1.38 -> high amplification
  assert any(v["rule"] == "SRC-VIB-ISO-001" for v in src_dynamics_and_piping_study(near_iso)["violations"])

  slab_hit = _sample_src_input()
  slab_hit["rotating_equipment"][0]["floor_slab_freq_hz"] = 55.0  # 55/58 = 0.948 inside [0.80, 1.25]
  assert any(v["rule"] == "SRC-VIB-ISO-001" for v in src_dynamics_and_piping_study(slab_hit)["violations"])


def test_src_seismic_asce7_clamping_and_aci318_omega0():
  # Roof level with high rp -> checks Fp upper/lower clamp and omega0 interaction > 1.0
  doc = _sample_src_input()
  doc["seismic_anchors"][0]["anchor_tension_demand_kn"] = 14.0
  doc["seismic_anchors"][0]["anchor_shear_demand_kn"] = 12.0
  doc["seismic_anchors"][0]["overstrength_omega0"] = 1.5
  res = src_dynamics_and_piping_study(doc)
  assert res["status"] == "fail"
  assert any(v["rule"] == "SRC-SEISMIC-ANCHOR-001" for v in res["violations"])

  no_prequal = _sample_src_input()
  no_prequal["seismic_anchors"][0]["seismic_prequalified"] = False
  assert src_dynamics_and_piping_study(no_prequal)["status"] == "fail"

  missing_prequal = _sample_src_input()
  missing_prequal["seismic_anchors"][0]["seismic_prequalified"] = None
  assert src_dynamics_and_piping_study(missing_prequal)["status"] == "indeterminate"

  untraced = _sample_src_input()
  untraced["seismic_anchors"][0]["anchor_shear_demand_kn"] = 1.0
  untraced["seismic_anchors"][0]["reaction_basis_verified"] = False
  res_untraced = src_dynamics_and_piping_study(untraced)
  assert res_untraced["status"] == "indeterminate"
  assert any(u["reason"] == "untraced-seismic-anchor-demand" for u in res_untraced["unresolved"])

  legacy_16 = _sample_src_input()
  legacy_16["seismic_anchors"][0] = {
    "id": "LEG-7-16",
    "seismic_edition": "asce7-16",
    "sds_g": 0.85,
    "operating_weight_kn": 15.2,
    "ap": 1.0,
    "rp": 2.5,
    "z_over_h": 0.0,
    "ip": 1.25,
    "anchor_tension_demand_kn": 8.0,
    "anchor_shear_demand_kn": 7.5,
    "anchor_tension_capacity_kn": 28.0,
    "anchor_shear_capacity_kn": 24.0,
    "overstrength_omega0": 1.5,
    "seismic_prequalified": True,
    "reaction_basis_verified": True,
  }
  assert src_dynamics_and_piping_study(legacy_16)["checks"]["seismic_anchors"]["LEG-7-16"]["seismic_edition"] == "asce7-16"


def test_src_pipe_thermal_expansion_and_fsi_water_hammer():
  pipe_fail = _sample_src_input()
  pipe_fail["pipe_thermal_runs"][0]["restraint_factor"] = 0.50  # 107.94 kN thrust > 45 kN
  res = src_dynamics_and_piping_study(pipe_fail)
  assert res["status"] == "fail"
  assert any(v["rule"] == "SRC-THERMEXP-003" for v in res["violations"])

  fsi_fail = _sample_src_input()
  fsi_fail["water_hammer_events"][0]["delta_v_m_s"] = 2.5  # surge 2875 kPa -> FSI > 75 kN
  res2 = src_dynamics_and_piping_study(fsi_fail)
  assert res2["status"] == "fail"
  assert any(v["rule"] == "SRC-FSI-HAMMER-001" for v in res2["violations"])

  moc_pass = _sample_src_input()
  moc_pass["water_hammer_events"] = [
    {
      "id": "MOC-CASE",
      "moc_peak_surge_kpa": 900.0,
      "pipe_cross_area_m2": 0.032,
      "support_dynamic_rating_kn": 50.0,
    }
  ]
  res_moc = src_dynamics_and_piping_study(moc_pass)
  assert res_moc["status"] == "pass"
  assert res_moc["checks"]["pipe_thermal_expansion"]["TCS-HDR"]["check_scope"] == "axial-thrust-screen"
  assert res_moc["checks"]["fsi_water_hammer"]["MOC-CASE"]["surge_kpa"] == pytest.approx(900.0)

  no_flex = _sample_src_input()
  no_flex["pipe_thermal_runs"][0]["restraint_factor"] = None
  assert src_dynamics_and_piping_study(no_flex)["status"] == "indeterminate"
