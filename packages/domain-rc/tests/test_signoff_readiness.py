"""Tests for Sign-Off readiness checks: VESDA, clean-agent pos/neg relief, IST coverage, Tier III/IV CCF."""

from __future__ import annotations

import pytest

from texsys_domain_rc.signoff_checks import signoff_readiness_study


def _sample_readiness():
  return {
    "schema_version": 1,
    "kind": "signoff-readiness-input",
    "domain": "multi",
    "scope": "hall1-readiness",
    "baseline": "AIDC-R1",
    "frame": "Hall1",
    "complete": True,
    "vesda_zones": [
      {
        "id": "VESDA-Z1",
        "nominal_sensitivity_obs_per_m": 0.02,
        "dilution_factor": 2.0,
        "max_effective_obs_per_m": 0.05,
        "transport_time_s": 40.0,
        "max_transport_time_s": 60.0,
        "witnessed_smoke_test_passed": True,
      }
    ],
    "clean_agent_enclosures": [
      {
        "id": "VAULT-1",
        "hold_time_min": 14.0,
        "min_hold_time_min": 10.0,
        "peak_positive_pressure_pa": 320.0,
        "max_positive_pressure_pa": 480.0,
        "peak_negative_pressure_pa": -240.0,
        "max_negative_pressure_mag_pa": 360.0,
        "structural_enclosure_rating_pa": 500.0,
      }
    ],
    "ist_matrices": [
      {
        "id": "IST-L5",
        "opr_ids": ["OPR-1"],
        "scenario_ids": ["steady", "edpp-step"],
        "measurement_point_ids": ["PT-1"],
        "mandatory_transient_scenarios": ["edpp-step"],
        "executed_cells": [
          {"opr_id": "OPR-1", "scenario_id": "steady", "point_id": "PT-1", "passed": True, "is_transient": False},
          {"opr_id": "OPR-1", "scenario_id": "edpp-step", "point_id": "PT-1", "passed": True, "is_transient": True},
        ],
      }
    ],
    "topology_redundancy": [
      {
        "id": "TIER-IV-2N",
        "target_tier": "IV",
        "sources": ["SRC-A", "SRC-B"],
        "critical_loads": [{"id": "RACK-1", "required_kw": 120.0}],
        "single_fault_nodes": ["BUS-A", "BUS-B"],
        "edges": [
          {"from": "SRC-A", "to": "BUS-A", "capacity_kw": 500.0, "control_power_source": "CTRL-A"},
          {"from": "BUS-A", "to": "RACK-1", "capacity_kw": 500.0, "control_power_source": "CTRL-A"},
          {"from": "SRC-B", "to": "BUS-B", "capacity_kw": 500.0, "control_power_source": "CTRL-B"},
          {"from": "BUS-B", "to": "RACK-1", "capacity_kw": 500.0, "control_power_source": "CTRL-B"},
        ],
      }
    ],
  }


def test_signoff_readiness_nominal_passes():
  assert signoff_readiness_study(_sample_readiness())["status"] == "pass"


def test_vesda_dilution_and_missing_witness_test():
  diluted = _sample_readiness()
  diluted["vesda_zones"][0]["dilution_factor"] = 3.5  # 0.02 * 3.5 = 0.07 > 0.05
  assert any(v["rule"] == "FIRE-VESDA-003" for v in signoff_readiness_study(diluted)["violations"])

  no_wit = _sample_readiness()
  no_wit["vesda_zones"][0]["witnessed_smoke_test_passed"] = None
  assert signoff_readiness_study(no_wit)["status"] == "indeterminate"


def test_clean_agent_negative_relief_and_hold_time():
  neg_miss = _sample_readiness()
  neg_miss["clean_agent_enclosures"][0]["peak_negative_pressure_pa"] = None
  res_miss = signoff_readiness_study(neg_miss)
  assert res_miss["status"] == "indeterminate"
  assert any(u["reason"] == "missing-negative-pressure-relief" for u in res_miss["unresolved"])

  neg_fail = _sample_readiness()
  neg_fail["clean_agent_enclosures"][0]["peak_negative_pressure_pa"] = -420.0
  assert any(v["rule"] == "FIRE-ROOM-NEG-002" for v in signoff_readiness_study(neg_fail)["violations"])


def test_ist_empty_denominator_and_steady_state_only_rejection():
  empty_den = _sample_readiness()
  empty_den["ist_matrices"][0]["opr_ids"] = []
  res_emp = signoff_readiness_study(empty_den)
  assert res_emp["status"] == "indeterminate"
  assert any(u["reason"] == "empty-ist-denominator" for u in res_emp["unresolved"])

  steady_only = _sample_readiness()
  steady_only["ist_matrices"][0]["executed_cells"][1]["is_transient"] = False
  assert any(v["rule"] == "IST-COVERAGE-002" for v in signoff_readiness_study(steady_only)["violations"])

  pending_cell = _sample_readiness()
  pending_cell["ist_matrices"][0]["executed_cells"][0]["passed"] = None
  assert any(u["reason"] == "pending-ist-cell-verdict" for u in signoff_readiness_study(pending_cell)["unresolved"])

  dup_cell = _sample_readiness()
  dup_cell["ist_matrices"][0]["executed_cells"].append(dup_cell["ist_matrices"][0]["executed_cells"][0])
  with pytest.raises(ValueError):
    signoff_readiness_study(dup_cell)

  missing_scenario = _sample_readiness()
  missing_scenario["ist_matrices"][0]["mandatory_transient_scenarios"] = ["black-start"]
  assert any(v["rule"] == "IST-COVERAGE-002" for v in signoff_readiness_study(missing_scenario)["violations"])


def test_tier4_catches_shared_control_power_ccf_across_ab_paths():
  ccf = _sample_readiness()
  # Both A and B breakers share CTRL-SHARED -> losing CTRL-SHARED trips both feeds simultaneously
  for edge in ccf["topology_redundancy"][0]["edges"]:
    edge["control_power_source"] = "CTRL-SHARED"
  res = signoff_readiness_study(ccf)
  assert res["status"] == "fail"
  v = next(x for x in res["violations"] if x["rule"] == "TOPO-AVAIL-001")
  assert any("shared_control_ccf:CTRL-SHARED" in f for f in v["failures"])

  # Simultaneous capacity check: two 80 kW loads on single 100 kW bottleneck -> fail (160 > 100)
  bottleneck = _sample_readiness()
  bottleneck["topology_redundancy"][0]["critical_loads"] = [
    {"id": "RACK-1", "required_kw": 80.0},
    {"id": "RACK-2", "required_kw": 80.0},
  ]
  bottleneck["topology_redundancy"][0]["edges"] = [
    {"from": "SRC-A", "to": "BUS-A", "capacity_kw": 100.0, "control_power_source": "CTRL-A"},
    {"from": "BUS-A", "to": "RACK-1", "capacity_kw": 90.0, "control_power_source": "CTRL-A"},
    {"from": "BUS-A", "to": "RACK-2", "capacity_kw": 90.0, "control_power_source": "CTRL-A"},
    {"from": "SRC-B", "to": "BUS-B", "capacity_kw": 100.0, "control_power_source": "CTRL-B"},
    {"from": "BUS-B", "to": "RACK-1", "capacity_kw": 90.0, "control_power_source": "CTRL-B"},
    {"from": "BUS-B", "to": "RACK-2", "capacity_kw": 90.0, "control_power_source": "CTRL-B"},
  ]
  res_bn = signoff_readiness_study(bottleneck)
  assert res_bn["status"] == "fail"
  assert any(v["rule"] == "TOPO-AVAIL-001" for v in res_bn["violations"])
