"""Tests for obstacle-aware AIDC floorplan placement and orthogonal A* 3D routing (P&R)."""

from __future__ import annotations


def test_obstacle_aware_pnr_places_shaoguan_407_real_4_columns_with_zero_collisions():
  from texsys_datacenter.pnr import (
    parse_obstacles,
    place_and_route_hall,
    render_pnr_solution_usda,
  )

  # Exact 4 structural concrete columns from Shaoguan 407 (4FZ7) hall
  obstacles = parse_obstacles([
    {"id": "COL-01", "kind": "column", "origin_m": [7.5, 6.01, 0.0], "size_m": [0.6, 0.58, 4.5], "clearance_m": 0.15},
    {"id": "COL-02", "kind": "column", "origin_m": [16.1, 6.01, 0.0], "size_m": [0.6, 0.58, 4.5], "clearance_m": 0.15},
    {"id": "COL-03", "kind": "column", "origin_m": [7.5, 13.81, 0.0], "size_m": [0.6, 0.58, 4.5], "clearance_m": 0.15},
    {"id": "COL-04", "kind": "column", "origin_m": [16.1, 13.81, 0.0], "size_m": [0.6, 0.58, 4.5], "clearance_m": 0.15},
  ])
  sol = place_and_route_hall(
    hall_length_m=24.4,
    hall_width_m=22.8,
    liquid_rack_count=72,
    air_rack_count=52,
    rack_width_m=0.6,
    rack_depth_m=1.2,
    row_count=6,
    aisle_width_m=1.4,
    cdu_total=6,
    cdu_topology="in-row-distributed",
    tcs_header_dn_mm=200,
    obstacles=obstacles,
    enable_astar_routing=True,
  )
  assert sol.drc_violations == ()
  assert sol.obstacle_collision_count == 0
  assert sol.unit_collision_count == 0
  assert sol.liquid_racks_placed == 72
  assert sol.air_racks_placed == 52
  assert sol.cdus_placed == 6
  assert sol.tcs_total_length_m > 100.0
  assert sol.tcs_total_bends >= 12
  assert sol.busway_total_length_m > 80.0

  pex_payload = sol.to_pex_routing_payload("shaoguan-407")
  assert len(pex_payload["routes"]) == 18  # 6 rows x (SUP + RET) + 6 busway rows
  usda = render_pnr_solution_usda("shaoguan-407", "CAND-TEST", sol, buffer_tank_m3=40.0)
  assert 'def Cube "COL_01"' in usda
  assert 'def Xform "RoutedNetworks"' in usda


def test_obstacle_aware_pnr_rejects_impossible_over_constrained_hall():
  from texsys_datacenter.pnr import SiteObstacle, place_and_route_hall

  # Huge central shaft blocks almost all floor area -> must fail DRC with unplaced racks, never overlap!
  giant_shaft = (
    SiteObstacle("SHAFT-CENTRAL", "shaft", x_min=3.0, y_min=2.0, x_max=15.0, y_max=10.0, clearance_m=0.2),
  )
  sol = place_and_route_hall(
    hall_length_m=18.0,
    hall_width_m=12.0,
    liquid_rack_count=48,
    air_rack_count=0,
    rack_width_m=0.6,
    rack_depth_m=1.2,
    row_count=4,
    aisle_width_m=1.4,
    cdu_total=4,
    cdu_topology="end-of-row",
    obstacles=giant_shaft,
    enable_astar_routing=True,
  )
  assert sol.obstacle_collision_count == 0
  assert sol.unit_collision_count == 0
  assert any("pnr-unplaced-liquid-racks" in v for v in sol.drc_violations)
