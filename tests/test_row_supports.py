"""独立刚度法、支点脱空及锁内试配反例。"""

from copy import deepcopy
from fractions import Fraction
import json
import math
from pathlib import Path
import sys

import pytest

from texsys.locked_assets import locked_package_roots

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
  sys.path.insert(0, str(ROOT))

from tools.aidc_families import assess_assembly  # noqa: E402
from tools.row_beam import continuous  # noqa: E402
from tools.row_supports import _top, support_review  # noqa: E402

PROJECT = ROOT / "examples/aidc-row-study"


def stiffness(stations, active):
  """单位长、单位刚度、单位荷载，用有理数装配两节点 Euler-Bernoulli 单元与一致节点力。"""
  n = 2 * len(stations)
  F = [Fraction(0)] * n
  K = [[Fraction(0)] * n for _ in F]
  for k, (a, b) in enumerate(zip(stations, stations[1:])):
    h = Fraction(str(b)) - Fraction(str(a))
    local = [
      [12, 6 * h, -12, 6 * h],
      [6 * h, 4 * h * h, -6 * h, 2 * h * h],
      [-12, -6 * h, 12, -6 * h],
      [6 * h, 2 * h * h, -6 * h, 4 * h * h],
    ]
    for i, load in enumerate((h / 2, h * h / 12, h / 2, -h * h / 12)):
      F[2 * k + i] += load
      for j in range(4):
        K[2 * k + i][2 * k + j] += local[i][j] / h**3
  free = [i for i in range(n) if i % 2 or i // 2 not in active]
  U = [Fraction(0)] * n
  # 正定约束矩阵，使用独立的 LDLᵀ 分解。
  L = [[Fraction(0)] * n for _ in F]
  D, Y = U.copy(), U.copy()
  for i in free:
    for j in free:
      if j >= i:
        break
      L[i][j] = (K[i][j] - sum(L[i][m] * L[j][m] * D[m] for m in free if m < j)) / D[j]
    D[i] = K[i][i] - sum(L[i][m] ** 2 * D[m] for m in free if m < i)
    assert D[i] > 0
    Y[i] = F[i] - sum(L[i][m] * Y[m] for m in free if m < i)
  for i in reversed(free):
    U[i] = Y[i] / D[i] - sum(L[m][i] * U[m] for m in free if m > i)
  return [F[i] - sum(K[i][j] * U[j] for j in free) for i in range(0, n, 2)], U[::2]


@pytest.mark.parametrize("lost", [None, 0, 1, 2, 3, 4])
def test_continuous_pipe_against_exact_stiffness(lost):
  stations = [0, 0.25, 0.5, 0.75, 1]
  R, D = stiffness(stations, [i for i in range(5) if i != lost])
  assert min(R) >= 0
  result = continuous(stations, 21, 6520, lost)
  assert result["reactions_n"] == pytest.approx([float(x) * 6520 for x in R], abs=1e-8)
  assert result["normalized_deflections"] == pytest.approx([float(x) for x in D], abs=1e-12)
  if lost is None:
    assert R == [Fraction(x, 112) for x in (11, 32, 26, 32, 11)]
    assert result["moment_extrema"]["min"]["moment_nm"] == pytest.approx(-3 / 448 * 6520 * 21)


def test_single_span_two_span_lift_off_and_unstable():
  assert continuous([0, 1], 6, 800)["moment_extrema"]["max"] == {"station_m": 3, "moment_nm": 600}
  assert continuous([0, 0.5, 1], 4, 800)["reactions_n"] == pytest.approx([150, 500, 150])
  x = [0, 0.1, 0.5, 0.9, 1]
  result = continuous(x, 2, 1)
  assert result["bilateral_reactions_n"][0] < 0
  assert result["lifted_indices"] == [0, 4]
  r, d = stiffness(x, [1, 2, 3])
  assert d[0] < 0 and d[-1] < 0
  assert result["reactions_n"] == pytest.approx([float(v) for v in r])
  assert continuous([0, 0.5, 1], 4, 800, 0)["status"] == "fail"


@pytest.mark.parametrize("bad", [[0, 0, 1], [0, 0.2], [0, True, 1], [0, math.nan, 1], [0, 0.00001, 1], []])
def test_invalid_support_grid(bad):
  with pytest.raises(ValueError):
    continuous(bad, 2, 10)


@pytest.fixture(scope="module")
def inputs():
  design, assembly = [
    json.loads((PROJECT / "src" / name).read_text()) for name in ("derived-design.json", "assembly.json")
  ]
  roots = locked_package_roots(PROJECT)
  return design, assembly, assess_assembly(design, roots, assembly), roots


def test_present_load_path_and_geometry(inputs):
  r = support_review(*inputs)
  assert r["status"] == "fail" and not r["engineering_release"]
  checks = r["interfaces"]
  assert checks["hanger.left_rod"]["status"] == checks["hanger.service_seat"]["status"] == "pass"
  assert checks["hanger.right_rod"]["signed_gap_mm"] == pytest.approx(130)
  assert checks["hanger.right_rod"]["status"] == "fail"
  assert checks["rod.top_anchor→anchor.bracket_load"]["outward_z"] == [1, 1]
  assert checks["anchor.both_ends"]["allowed_z_signs"] == []
  assert r["locations"]["TCS-RING-N-H1"]["rod_tops_m"][0] == pytest.approx([3, 2.2, 4.87])
  cases = r["cases"]
  assert len(cases) == 6
  assert cases["intact"]["peak_each_rod_n"] > r["simple_span_peak_each_rod_n"]
  assert cases["seat-out:TCS-RING-N-H1"]["critical_stations"] == ["TCS-RING-N-H2"]
  assert cases["seat-out:TCS-RING-N-H1"]["stations"]["TCS-RING-N-H1"]["fluid_to_shoe_n"] == 0
  for case in cases.values():
    assert case["host_demand_n"] == pytest.approx(inputs[2]["geometry"]["support"]["known_gravity_n"])
    assert abs(case["residuals"]["host_moment_nm"]) < 1e-6
  assert r["host_capacity"] == "indeterminate"


def test_only_axis_contact_with_engineering_geometry():
  centre = [0.1, 0.2, 0.3]
  part = {"shape": "box", "size_m": [0.2, 0.4, 0.3], "origin_m": [0, 0, 0], "id": "fixture"}
  geom = {"representation": "engineering_brep", "parts": [part]}
  assert _top(geom, centre)["status"] == "pass"
  part["size_m"][2] += 0.001
  assert _top(geom, centre)["signed_gap_mm"] == pytest.approx(-1)
  with pytest.raises(ValueError, match="nonengineering"):
    _top({**geom, "representation": "visual"}, centre)


@pytest.mark.parametrize("fault", ["port", "geometry", "bom", "stale", "mass", "reaction", "family", "basis"])
def test_stale_missing_and_unbound(fault, inputs):
  design, ass, sel, roots = deepcopy(inputs)
  if fault == "port":
    ass["trial_connections"]["support"].pop()
  if fault == "geometry":
    design["pipe_segments_3d"][0]["representation"] = "visual"
  if fault == "bom":
    next(x for x in sel["bom"] if x["role"] == "rod")["quantity"] -= 1
  if fault == "stale":
    design["hydraulic_network"]["fluid"]["density_kg_m3"] += 1
  if fault == "mass":
    del sel["geometry"]["support"]["fluid_mass_kg"]
  if fault == "reaction":
    sel["geometry"]["support"]["support_reactions"][0]["per_rod_top_n"] = 0
  if fault == "family":
    sel["sources"]["rod"]["version"] = "0"
  if fault == "basis":
    del ass["support_trial"]["continuity_test"]
  result = support_review(design, ass, sel, roots)
  assert result["status"] == "indeterminate", result.get("reason")
  assert "cases" not in result


def test_bore_and_station_change_propagate(inputs):
  design, assembly, selection, roots = deepcopy(inputs)
  intact = support_review(*inputs)
  hdr = next(p for p in design["hydraulic_network"]["pipes"] if p["id"] == "HDR-N")
  hdr["diameter_mm"] /= 2
  new = assess_assembly(design, roots, assembly)
  narrow = support_review(design, assembly, new, roots)
  assert narrow["input_digest"] != intact["input_digest"]
  assert narrow["parameters"]["fluid_mass_kg"] == pytest.approx(intact["parameters"]["fluid_mass_kg"] / 4)
  assert narrow["cases"]["intact"]["peak_each_rod_n"] < intact["cases"]["intact"]["peak_each_rod_n"]
  assembly["support_trial"]["support_fractions"] = [0, 0.1, 0.5, 0.9, 1]
  moved = support_review(design, assembly, assess_assembly(design, roots, assembly), roots)
  assert moved["input_digest"] != narrow["input_digest"]
  assert moved["cases"]["intact"]["lifted_indices"] == [0, 4]
  assert moved["cases"]["intact"]["host_demand_n"] == pytest.approx(narrow["cases"]["intact"]["host_demand_n"])
