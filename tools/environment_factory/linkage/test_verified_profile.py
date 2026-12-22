from pathlib import Path
import sys
import pytest

import shapely as sh
from shapely.affinity import translate, rotate

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verified_profile as verify  # noqa:E402
from shape_fixtures import shapes  # noqa:E402


def test_topology_controls():
  count = 0
  for r in shapes():
    count += 1
    if r["valid"]:
      result = verify.topology(r["rings"], 1)
      assert result.area == r["area"] and result.is_valid
    else:
      with pytest.raises(verify.Outside):
        verify.topology(r["rings"], 1)
  assert count == 256


def test_enclosure_preserves_material_under_motion():
  angled = sh.Polygon([(0, 0), (73, 0), (73, 16), (18, 16), (18, 66), (0, 66)])
  first, meta = verify.envelope([angled])
  box = verify.envelope([angled.envelope])[0]
  assert first != box
  for d in [0, 90, 180, 270]:
    for offset in (-256.72, 0, 138.02):
      shape = translate(rotate(angled, d, origin=(0, 0)), offset, offset + 1.6785)
      facts, rec = verify.envelope([shape])
      assert facts == first and rec["occupied"] == meta["occupied"] and rec["verified_shell_nm"] >= 1100000
  assert verify.envelope([sh.Polygon(angled.exterior, [sh.box(2, 3, 8, 9).exterior])])[0] == first


def test_changed_cutout_does_not_hide_in_equal_area():
  base = sh.box(0, 0, 80, 130)
  left = base.difference(sh.box(16, 28, 25, 53))
  moved = base.difference(sh.box(18, 28, 27, 53))
  assert left.bounds == moved.bounds and left.area == moved.area
  a = verify.as_shape(left)
  verify.compare(a, a, 0.05)
  with pytest.raises(verify.Outside):
    verify.compare(a, verify.as_shape(moved), 0.05)
  with pytest.raises(verify.Outside):
    verify.compare(a, verify.as_shape(base), 0.05)


def test_grid_limits_excess_and_boundary():
  for width in [3, 700]:
    with pytest.raises(verify.Outside):
      verify.envelope([sh.box(0, 0, width, 20)])
  p = sh.box(0, 0, 38, 38)
  v, measurement = verify.envelope([p])
  assert measurement["verified_shell_nm"] >= 1100000 and v["cols"] >= 9
  with pytest.raises(verify.Outside):
    verify.exact_cover([p], verify.np.ones((8, 8), dtype=bool), 0, 0)
  with pytest.raises(verify.Outside):
    verify.exact_cover([p], verify.np.ones((8, 8), dtype=bool), 1, 0)


def test_unlinked_plot_does_not_supply_implicit_units():
  with pytest.raises(verify.Outside, match="unwitnessed"):
    verify.compute({"status": "pass", "projected": "unknown"}, b"arbitrary")
  with pytest.raises(verify.Outside, match="unwitnessed"):
    verify.compute({"status": "indeterminate"}, b"")
