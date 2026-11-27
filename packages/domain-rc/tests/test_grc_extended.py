"""Tests for extended GRC: Menger curvature, tray fill, service envelopes, live expansion, rotated transit."""

from __future__ import annotations

from copy import deepcopy

from texsys_domain_rc.grc_extended import grc_routing_and_service_study


def _sample_grc_input():
  return {
    "schema_version": 1,
    "kind": "grc-routing-and-service-input",
    "domain": "grc",
    "scope": "hall1-row-a",
    "baseline": "AIDC-R1",
    "frame": "Hall1",
    "complete": True,
    "obstacles_complete": True,
    "cable_routes": [
      {
        "id": "OPT-TRUNK-1",
        "state": "installed",
        "min_bend_radius_installed_m": 0.10,
        "min_bend_radius_pulling_m": 0.25,
        "waypoints_m": [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [2.0, 0.4, 0.0]],
        "vertex_bend_radii_m": [0.15],
        "service_loop_radius_m": 0.14,
      }
    ],
    "pathway_trays": [
      {
        "id": "TRAY-1",
        "usable_area_mm2": 10000.0,
        "max_fill_ratio": 0.40,
        "min_bend_radius_m": 0.18,
        "cables": [{"count": 20, "outer_diameter_mm": 10.0}],
      }
    ],
    "eeo_pathway_bundles": {
      "TRAY-1": {"total_area_mm2": 1200.0, "min_bend_radius_m": 0.12},
    },
    "service_envelopes": [
      {
        "id": "CDU-PULL",
        "kind": "heat-exchanger-pull",
        "min_m": [1.0, 1.0, 0.0],
        "max_m": [2.0, 2.0, 2.0],
        "survey_tolerance_m": 0.02,
        "placement_tolerance_m": 0.02,
      }
    ],
    "obstacles": [
      {"id": "COL-1", "min_m": [2.5, 1.0, 0.0], "max_m": [3.0, 2.0, 3.0]},
    ],
    "live_expansion_zones": [
      {
        "id": "EXP-ROW-B",
        "dust_barrier_verified": True,
        "airtight_partition_sealed": True,
        "rigging_overlaps_energized_zone": False,
      }
    ],
    "rotated_transits": [
      {
        "id": "DOOR-1",
        "width_m": 0.60,
        "depth_m": 1.068,
        "rotation_angles_deg": [0.0, 20.0, 30.0],
        "opening_clear_width_m": 1.20,
      }
    ],
  }


def test_grc_extended_nominal_passes():
  res = grc_routing_and_service_study(_sample_grc_input())
  assert res["status"] == "pass"
  assert res["violations"] == []
  assert res["unresolved"] == []


def test_grc_bend_radius_pulling_vs_installed_and_menger_kink():
  # Same route passes installed (min 0.10m) but fails when state="pulling" (min 0.25m)
  pulling = _sample_grc_input()
  pulling["cable_routes"][0]["state"] = "pulling"
  res = grc_routing_and_service_study(pulling)
  assert res["status"] == "fail"
  assert any(v["rule"] == "GRC-CABLE-BEND-001" for v in res["violations"])

  # Tight 90-deg sharp polyline corner without explicit fillet triggers Menger kink
  kink = _sample_grc_input()
  kink["cable_routes"][0]["vertex_bend_radii_m"] = []
  kink["cable_routes"][0]["waypoints_m"] = [[0.0, 0.0, 0.0], [0.1, 0.0, 0.0], [0.1, 0.1, 0.0]]
  res_kink = grc_routing_and_service_study(kink)
  assert res_kink["status"] == "fail"
  assert res_kink["checks"]["cable_routing"]["OPT-TRUNK-1"]["min_observed_radius_m"] < 0.08


def test_grc_tray_fill_and_bundle_bend_conflict():
  overfill = _sample_grc_input()
  overfill["eeo_pathway_bundles"]["TRAY-1"]["total_area_mm2"] = 3000.0  # > 4000 usable limit
  res = grc_routing_and_service_study(overfill)
  assert res["status"] == "fail"
  assert any(v["rule"] == "GRC-TRAY-FILL-001" for v in res["violations"])

  bend_clash = _sample_grc_input()
  bend_clash["pathway_trays"][0]["min_bend_radius_m"] = 0.08
  res2 = grc_routing_and_service_study(bend_clash)
  assert res2["status"] == "fail"
  assert any(v["rule"] == "GRC-CABLE-BEND-001" for v in res2["violations"])


def test_grc_service_envelope_tolerance_collision_and_incomplete_obstacles():
  # Within 0.45m separation, 0.50m combined tolerance causes collision
  clash = _sample_grc_input()
  clash["obstacles"][0]["min_m"] = [2.40, 1.0, 0.0]
  clash["service_envelopes"][0]["survey_tolerance_m"] = 0.25
  clash["service_envelopes"][0]["placement_tolerance_m"] = 0.25
  res = grc_routing_and_service_study(clash)
  assert res["status"] == "fail"
  assert any(v["rule"] == "GRC-SERVICE-ENV-001" for v in res["violations"])

  inc = _sample_grc_input()
  inc["obstacles_complete"] = False
  res_inc = grc_routing_and_service_study(inc)
  assert res_inc["status"] == "indeterminate"
  assert any(u["reason"] == "incomplete-obstacle-inventory" for u in res_inc["unresolved"])


def test_grc_live_expansion_and_rotated_transit():
  exp_fail = _sample_grc_input()
  exp_fail["live_expansion_zones"][0]["rigging_overlaps_energized_zone"] = True
  assert any(v["rule"] == "GRC-LIVEEXP-003" for v in grc_routing_and_service_study(exp_fail)["violations"])

  exp_unk = _sample_grc_input()
  exp_unk["live_expansion_zones"][0]["dust_barrier_verified"] = None
  assert grc_routing_and_service_study(exp_unk)["status"] == "indeterminate"

  # 0.60*cos(45) + 1.068*sin(45) = 1.1795m vs clear width 1.15m -> fail
  rot_fail = _sample_grc_input()
  rot_fail["rotated_transits"] = [
    {
      "id": "DOOR-NARROW",
      "width_m": 0.60,
      "depth_m": 1.068,
      "continuous_sweep_max_deg": 45.0,
      "opening_clear_width_m": 1.15,
    }
  ]
  res_rot = grc_routing_and_service_study(rot_fail)
  assert res_rot["status"] == "fail"
  assert any(v["rule"] == "GRC-TRANSIT-ROT-002" for v in res_rot["violations"])


def test_grc_empty_or_incomplete_indeterminate():
  base = _sample_grc_input()
  inc = deepcopy(base)
  inc["complete"] = False
  assert grc_routing_and_service_study(inc)["status"] == "indeterminate"

  empty = deepcopy(base)
  empty["cable_routes"] = []
  empty["pathway_trays"] = []
  empty["service_envelopes"] = []
  empty["live_expansion_zones"] = []
  empty["rotated_transits"] = []
  res_empty = grc_routing_and_service_study(empty)
  assert res_empty["status"] == "indeterminate"
  assert any(u["reason"] == "empty-grc-inventory" for u in res_empty["unresolved"])

  # Regressions: omitted obstacles_complete, missing cable OD, and non-int count
  import pytest

  omitted_obs = deepcopy(base)
  del omitted_obs["obstacles_complete"]
  assert any(u["reason"] == "incomplete-obstacle-inventory" for u in grc_routing_and_service_study(omitted_obs)["unresolved"])

  no_od = deepcopy(base)
  del no_od["pathway_trays"][0]["cables"][0]["outer_diameter_mm"]
  assert any(u["reason"] == "missing-cable-od" for u in grc_routing_and_service_study(no_od)["unresolved"])

  bad_cnt = deepcopy(base)
  bad_cnt["pathway_trays"][0]["cables"][0]["count"] = 2.5
  with pytest.raises(ValueError):
    grc_routing_and_service_study(bad_cnt)
