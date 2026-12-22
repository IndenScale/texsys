"""Analytic and direct geometry controls for the independent boundary audit."""

from pathlib import Path
import sys
import numpy as np
import pytest
import shapely as sh

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cut_margin as audit  # noqa:E402


def test_reject_overstated_clearance():
  with pytest.raises(ValueError):
    audit.spans((-13.4999, -6.4, 13.4999, 6.4), 0, [6, 4], [3500, 1500], 0)


@pytest.mark.parametrize("q", range(4))
@pytest.mark.parametrize("step", [(-14, -11), (-12, 13), (13, 11), (11, -13)])
def test_oriented_support(q, step):
  faces = [sh.box(-13.45, -5.2, 12.2, 5.95), sh.box(-13.2, -5.7, 12.85, 5.9), sh.box(-13.0, -5.95, 12.81, 5.8)]
  frame = [6, 3]
  uv = [1549, 1549]
  shifts = [audit.spans(sh.total_bounds(faces), q, frame, uv, j)[0][step[j] + 116] for j in range(2)]
  for da, db in [(0, 0), (0, -1), (-1, 0)]:
    test = audit.audit.clearance(faces, 30, 15, uv, [q, *step, int(shifts[0]) + da, int(shifts[1]) + db])
    assert test["within_margin"] == (da == db == 0)


def test_integer_boundary_is_conservative():
  raw, nm, old = audit.spans((-14.45, -3, 14.45, 3), 0, [7, 2], [3049, 1999], 0)
  assert (raw <= nm).all() and (nm <= old).all() and np.any(raw < old)
