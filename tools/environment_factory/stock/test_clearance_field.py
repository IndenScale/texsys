from pathlib import Path
import sys

import numpy as np
import pytest
import shapely as sh
from shapely.affinity import rotate, translate

sys.path.insert(0, str(Path(__file__).resolve().parent))
import clearance_field as f  # noqa:E402
from flat_paths import Outside  # noqa:E402


def direct(raw, mask):
  return f.project([raw] * 3, mask)


def occupied(reg, q, x, y):
  return any(
    a <= y <= b and any(lo <= x <= hi for lo, hi in zip(xs[::2], xs[1::2], strict=True))
    for a, b, *xs in reg["forbidden"][q]
  )


def test_box_has_analytic_exclusions_and_rounding():
  shape = sh.box(-6.5, -4, 6.5, 4)
  facts, audit = direct(shape, ["f"] * 3)
  assert facts["frame"] == [4, 3]
  assert facts["inset_um"] == [3499, 3499]
  assert audit["tested"] > 0
  for q in range(4):
    a, b = (4, 3) if not q % 2 else (3, 4)
    for x in range(-5, 6):
      for y in range(-5, 6):
        dx = 5 * x + (a - 4) * 2.5
        dy = 5 * y + (b - 3) * 2.5
        horizontal = max(0, abs(dx) - (13 if a == 4 else 10.5))
        vertical = max(0, abs(dy) - (8 if b == 3 else 10.5))
        assert occupied(facts, q, x, y) == (horizontal**2 + vertical**2 < 2.102**2)


def test_concavity_and_independent_pairwise_measurement():
  # The two extremities share a coarse cell at displacements which remain geometrically viable.
  raw = sh.Polygon([(-11.35, -11.35), (11.35, -11.35), (11.35, -7), (-7, -7), (-7, 11.35), (-11.35, 11.35)])
  mask = ["3f", "3f", "3", "3", "3", "3"]
  facts, audit = direct(raw, mask)
  assert sum(t["released"] for t in audit["orientations"]) > 0
  for q in range(4):
    for x in range(-7, 8):
      for y in range(-7, 8):
        pair = translate(rotate(raw, 90 * q, origin=(0, 0)), 5 * x, 5 * y)
        assert occupied(facts, q, x, y) == (sh.distance(raw, pair) < 2.102)


def test_fringe_both_backends_and_cross_view_dependence():
  stages = []
  for gap in (2.090, 2.100, 2.101, 2.105, 2.120):
    half = (15 - gap) / 2
    solid = sh.box(-half, -4, half, 4)
    r, stats = direct(solid, ["f"] * 3)
    stages.append(occupied(r, 0, 3, 0))
    if gap == 2.101:
      assert stats["orientations"][0]["near"] > 0
  assert stages == [True, True, True, False, False]
  # A second witness shifted a little to the right consumes the available gap.
  a = sh.box(-6.44, -4, 6.44, 4)
  r, _ = f.project([a, a, translate(a, 0.03, 0)], ["f"] * 3)
  assert occupied(r, 0, 3, 0)


def test_missing_uncovered_and_invalid():
  raw = sh.box(-6.5, -4, 6.5, 4)
  with pytest.raises(Outside):
    f.project([raw], ["f"] * 3)
  with pytest.raises(Outside):
    direct(raw, ["7"] * 3)
  with pytest.raises(Outside):
    direct(raw, ["f", "e", "f"])
  with pytest.raises(Outside):
    direct(raw, ["ffff"] * 6)
  with pytest.raises(Outside):
    direct(sh.Polygon([(0, 0), (1, 1), (1, 0), (0, 1)]), ["1"])


def test_random_integer_scanlines_against_direct_enumeration():
  rng = np.random.default_rng(9001)
  for _ in range(16):
    a, b = (rng.random(tuple(rng.integers(1, 18, 2))) < 0.2 for i in range(2))
    actual = f.correlation(a, b)
    expected = np.zeros_like(actual)
    for j, i in np.argwhere(a):
      for y, x in np.argwhere(b):
        expected[j - y + b.shape[0] - 1, i - x + b.shape[1] - 1] = True
    np.testing.assert_array_equal(actual, expected)
