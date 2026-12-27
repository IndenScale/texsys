"""Off-design checks for finite-envelope routing, branch PEX, duty matching and thermal transport."""

import math
from dataclasses import replace

import pytest

from texsys_datacenter.service_routes import Box, Link, Path3D, Port, route_3d, route_bundle, verify_route
from texsys_datacenter.series_branch import match_flow, phase_series, thermal_pulse, water_series

A = Box("A", (-1, -1, 0), (1, 1, 1))
B = Box("B", (9, -1, 0), (11, 1, 1))
AB = Link("AB", Port("A", "output", (0, 0, 1)), Port("B", "input", (10, 0, 1)), (2,), 0.12, 0.4)
WIRE = dict(
  area_mm2=10,
  metal_c=20,
  rho20_ohm_m=1.72e-8,
  alpha_per_k=0.004,
  ac_multiplier=1,
  x_ohm_m=0.00008,
  terminal_r_ohm=0.001,
)
WATER = dict(inside_m=0.1, k_equipment=2, k_elbow=0.75)


def test_finite_clearance_detour_replayed_on_continuous_segments():
  flat = route_3d(AB, [A, B], [], [], 0.2)
  assert flat.points == ((0, 0, 1), (0, 0, 2), (10, 0, 2), (10, 0, 1))
  assert (flat.length, flat.bends) == (12, 2)
  # Centre line does not intersect this obstacle. Its swept envelope does, between two rails.
  blocked = [A, B, Box("beam", (5.1, 0.31, 1.8), (5.15, 1, 2.5))]
  with pytest.raises(ValueError, match="blocked"):
    verify_route(AB, flat, blocked, 0.2)
  with pytest.raises(ValueError, match="no connected"):
    route_3d(AB, blocked, [], [], 0.2)
  path = route_3d(AB, blocked, [2, 7], [-1, 2], 0.2)
  assert path == route_3d(AB, list(reversed(blocked)), [7, 2], [2, -1], 0.2)
  assert (path.length, path.bends) == (14, 4)
  assert water_series((path,), **WATER).length_m == 14
  assert phase_series((path,), **WIRE).wire_r_ohm > phase_series((flat,), **WIRE).wire_r_ohm


def test_rise_passes_through_real_opening_only():
  upper = Box("B", (9, -1, 4), (11, 1, 5))
  link = replace(AB, end=Port("B", "in", (10, 0, 5)), levels=(2, 6))
  slabs = [Box("left", (-10, -4, 3), (4, 4, 3.5)), Box("right", (6, -4, 3), (20, 4, 3.5))]
  route = route_3d(link, [A, upper, *slabs], [4, 5, 6], [], 0.15)
  assert route.points[2:4] == ((5, 0, 2), (5, 0, 6))
  seal = Box("seal", (4, -4, 3), (6, 4, 3.5))
  with pytest.raises(ValueError, match="no connected"):
    route_3d(link, [A, upper, *slabs, seal], [4, 5, 6], [], 0.15)
  with pytest.raises(ValueError, match="nonzero elevation"):
    water_series((route,), **WATER)
  assert water_series((route,), **WATER, closed=False).static_rise_m == 4
  reverse = Path3D("return", tuple(reversed(route.points)))
  pair = water_series((route, reverse), **WATER)
  assert pair.static_rise_m == 0
  assert pair.length_m == 2 * route.length


def test_pending_risers_must_be_reserved_before_shortest_path():
  c = Box("C", (4, -0.9, 0), (6, 0.9, 1))
  d = Box("D", (4, 4, 0), (6, 6, 1))
  cd = Link("CD", Port("C", "o", (5, 0, 1)), Port("D", "i", (5, 5, 1)), (2,), 0.15, 1)
  paths = route_bundle([AB, cd], [A, B, c, d], [3, 5, 7], [-1, 0, 2], 0.15)
  assert paths["AB"].length == 14
  assert paths["CD"].length == 7
  with pytest.raises(ValueError, match="duplicate service port"):
    route_bundle([AB, replace(AB, net="other")], [A, B], [], [], 0.15)
  with pytest.raises(ValueError, match="duplicate net"):
    route_bundle([AB, AB], [A, B], [], [], 0.15)


@pytest.mark.parametrize(
  "failure", ["lead", "face", "missing", "duplicate", "rail", "level", "gap", "port", "degenerate"]
)
def test_invalid_routes_fail_closed(failure):
  units = [A, B]
  link = AB
  rails = []
  gap = 0.2
  with pytest.raises(ValueError):
    if failure == "lead":
      units.append(Box("cap", (-1, -1, 1.2), (1, 1, 1.3)))
    elif failure == "missing":
      units.pop()
    elif failure == "duplicate":
      units.append(A)
    elif failure == "face":
      link = replace(AB, start=Port("A", "o", (0.95, 0, 1)))
    elif failure == "level":
      link = replace(AB, levels=(1,))
    elif failure == "port":
      link = replace(AB, end=Port("B", "", (10, 0, 1)))
    elif failure == "gap":
      gap = -0.01
    elif failure == "rail":
      rails = [math.nan]
    else:
      Box("empty", (0, 1, 2), (1, 1, 3))
    route_3d(link, units, rails, [], gap)


@pytest.mark.parametrize(
  "points",
  [
    ((0, 0, 1), (0, 0, 2), (10, 0, 2), (10, 0, 1.1)),
    ((0, 0, 1), (0, 0, 2), (0, 0, 2), (10, 0, 2), (10, 0, 1)),
    ((0, 0, 1), (0, 0, 3), (10, 0, 3), (10, 0, 1)),
    ((0, 0, 1), (0, 0, 2), (5, 0, 2), (3, 0, 2), (10, 0, 2), (10, 0, 1)),
    ((0, 0, 1), (0, 0, 2), (8, 1, 2), (10, 0, 2), (10, 0, 1)),
    ((0, 0, 1), (0, 0, 2), (7, 0, 2), (7, 2, 2), (4, 2, 2), (4, -1, 2), (10, -1, 2), (10, 0, 2), (10, 0, 1)),
  ],
)
def test_verify_routes_detects_stale_or_disconnected_geometry(points):
  with pytest.raises(ValueError):
    verify_route(AB, Path3D("AB", points), [A, B], 0.2)


def test_series_parameters_one_way_and_once_only():
  route = route_3d(AB, [A, B], [], [], 0.2)
  w = water_series((route,), **WATER)
  assert w.parameters() == dict(length_m=12, diameter_mm=100, k_minor=3.5)
  assert w.volume_m3 == pytest.approx(0.03 * math.pi)
  phase = phase_series((route,), **WIRE)
  assert phase.parameters() == pytest.approx(dict(r_ohm=0.02164, x_ohm=0.00096))
  hot = phase_series((route,), **(WIRE | {"metal_c": 70}))
  assert hot.wire_r_ohm / phase.wire_r_ohm == pytest.approx(1.2)
  for problem in [
    (),
    (route, route),
    (Path3D("x", ((0, 0, 0), (1, 1, 1))),),
    (Path3D("x", ((0, 0, 0), (1, 0, 0), (0, 0, 0))),),
  ]:
    with pytest.raises(ValueError):
      phase_series(problem, **WIRE)
  with pytest.raises(ValueError):
    water_series((route,), **(WATER | {"k_equipment": -2}))
  for bad in [
    dict(metal_c=-300),
    dict(area_mm2=True),
    dict(terminal_r_ohm=-1),
    dict(ac_multiplier=0.9),
    dict(x_ohm_m=math.inf),
  ]:
    with pytest.raises(ValueError):
      phase_series((route,), **(WIRE | bad))


def test_flow_bracket_recompute_and_reject_unreachable_or_discontinuous_duty():
  interval = dict(target=40, lower=0.5, upper=1)
  x, points = match_flow(lambda t: 64 * t * t, **interval)
  assert x == pytest.approx(math.sqrt(0.625))
  assert len(points) > 5
  for curve in (
    lambda t: 30 * t,
    lambda t: 90 * t,
    lambda t: math.nan,
    lambda t: 60 if t > 0.8 else 20,
    lambda t: 60 * t if t != 0.75 else 70,
  ):
    with pytest.raises(ValueError):
      match_flow(curve, **interval)


@pytest.mark.parametrize("courant", [0.5, 0.8, 1])
def test_conservative_pulse_has_the_correct_first_moment(courant):
  spec = dict(
    length_m=20,
    inside_m=0.2,
    flow_m3_s=0.03,
    density_kg_m3=998,
    cp_j_kgk=4180,
    initial_c=15,
    pulse_kw=50,
    duration_s=19.7,
    cells=96,
    courant=courant,
  )
  r = thermal_pulse(**spec)
  assert r["input_kj"] == 985
  assert r["imbalance_kj"] == pytest.approx(0, abs=1e-8)
  assert r["centroid_delay_s"] == pytest.approx(20 * math.pi * 0.01 / 0.03, abs=0.001)
  for t, _, out, export, stored in r["history"]:
    assert 15 - 1e-9 <= out <= 15 + 50 / 125.1492 + 1e-6
    assert stored + export == pytest.approx(50 * min(t, 19.7))
  longer = thermal_pulse(**(spec | {"length_m": 40}))
  assert longer["residence_s"] == pytest.approx(2 * r["residence_s"])
  for bad in ({"courant": 1.0001}, {"cells": 3}, {"flow_m3_s": 0}, {"duration_s": math.nan}):
    with pytest.raises(ValueError):
      thermal_pulse(**(spec | bad))


def test_arc_lengths_tangent_endpoints_and_extra_keepout():
  link = replace(AB, bend_radius_m=0.35)
  route = route_3d(link, [A, B], [], [], 0.12)
  parts = route.pieces
  assert len(parts) == 5
  assert all(u.end == v.start for u, v in zip(parts, parts[1:]))
  assert parts[0].start == link.start.point and parts[-1].end == link.end.point
  assert route.polyline_length == 12
  assert route.length == pytest.approx(12 - 4 * 0.35 + math.pi * 0.35)
  assert parts[1].centre == pytest.approx((0.35, 0, 1.65))
  assert link.planning_radius == pytest.approx(0.12 + 0.35 * (1 - 1 / math.sqrt(2)))
  assert phase_series((route,), **WIRE).wire_r_ohm == pytest.approx(1.72e-8 * route.length / 1e-5)
  with pytest.raises(ValueError, match="insufficient straight"):
    Path3D("short", ((0, 0, 0), (0, 0, 2), (0.4, 0, 2), (0.4, 0, 0)), 0.3).pieces
  with pytest.raises(ValueError, match="invalid rail"):
    replace(AB, bend_radius_m=0.1)
  with pytest.raises(ValueError, match="disconnected"):
    verify_route(AB, route, [A, B], 0.12)
