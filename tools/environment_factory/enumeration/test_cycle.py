"""Exhaustion on tiny sequences, independent step simulation and a cancellation counterexample."""

from itertools import product
from pathlib import Path
import random
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cycle as ref  # noqa:E402


def brute(time, loads, rating, action, *, session=True):
  n, b, *flags = action
  limit = b * rating // 2
  scale = 6000 if session else 1
  allowed = (30 if session else 900) * b * rating * scale * 10
  if session and loads[0] > (n - 2 + flags[0]) * rating + limit:
    return False
  offset = 1 if session else 0
  length = time[-1]
  unit = 6 if session else 1
  intervals = list(zip(time, time[1:], loads[offset:]))
  deficit = 0
  for run in range(2):
    start = deficit
    for a, z, w in intervals:
      j = unit * a
      while j < unit * z:
        phase = j * 6 // (unit * length)
        end = min(unit * z, unit * length * (phase + 1) // 6)
        assert end > j
        mismatch = w - (n - 2 + flags[phase]) * rating
        if mismatch > limit:
          return False
        deficit = max(0, deficit + (end - j) * (10 * mismatch if mismatch > 0 else 9 * max(-limit, mismatch)))
        if run and deficit > allowed:
          return False
        j = end
  return start == deficit


def test_tiny_excursions_all_intervals():
  for n in range(1, 6):
    vectors = np.array(list(product(range(-2, 3), repeat=n)), dtype=np.int64)
    outcomes = ref.line(vectors)
    for s, (total, _, _, up, down) in zip(vectors.tolist(), outcomes.tolist(), strict=True):
      expected = max(sum((s + s)[a : a + b]) for a in range(n) for b in range(n + 1))
      assert expected == max(up, total + down)


def test_all_settings_and_point_only_peak():
  for t, w in [
    ([0, 42, 123, 250, 184920], [7, 4, 5, 10, 3]),
    ([0, 60000], [16, 1]),
    ([0, 20000, 41000, 154279], [3, 1, 13, 6]),
  ]:
    verdict, notes = ref.session(t, w, 2, explain=True)
    assert list(verdict[0]) == [brute(t, w, 2, x) for x in ref.ACTIONS]
    assert notes.shape == (1, 4032, 4)
  assert not ref.session([0, 60000], [16, 1], 2)[0, 0]
  assert ref.session([0, 60000], [2, 2], 2)[0, 0]
  assert not ref.session([0, 60000], [2, 3], 2)[0, 0]


def test_capacity_endpoint_and_cross_cycle_overload():
  i = ref.ACTIONS.index((3, 1, 0, 0, 0, 0, 0, 0))
  # 60 s at a 1 W deficit equals the 60 J cell. 1 ms longer is impossible.
  for ms, allowed in [(60000, True), (60001, False)]:
    t = [0, ms, 200000]
    w = [1, 3, 1]
    assert ref.session(t, w, 2)[0, i] == allowed
    assert brute(t, w, 2, ref.ACTIONS[i]) == allowed
  assert not ref.session([0, 40000, 200000, 230000], [1, 3, 1, 3], 2)[0, i]
  # Positive net drift makes even an arbitrarily short deficit infeasible at steady state.
  assert not ref.session([0, 1], [1, 3], 2)[0, i]


def test_native_fixed_and_fractional_order():
  rng = random.Random(4427)
  watts = np.asarray([rng.randint(1, 75) for _ in range(96)], dtype=np.int64)
  starts = [23, 0, 56, 19]
  out = ref.uniform(watts, starts, 600, 10)
  for i, start in enumerate(starts):
    loads = watts[start : start + 36].tolist()
    for trial in rng.sample(range(4032), 120):
      assert brute(list(range(0, 21601, 600)), loads, 10, ref.ACTIONS[trial], session=False) == out[i, trial]
  assert np.array_equal(ref.uniform(watts, list(reversed(starts)), 600, 10), out[::-1])
  assert np.array_equal(ref.uniform(watts * 1000, starts, 600, 10000), out)


def test_aggregate_cancellation():
  matrix = np.zeros((2, 4032), dtype=np.bool_)
  matrix[:, 3] = True
  matrix[0, 20] = matrix[1, 21] = True
  swapped = matrix[::-1].copy()
  assert ref.aggregate(matrix) == ref.aggregate(swapped)
  assert int((swapped & ~matrix).sum()) == int((matrix & ~swapped).sum()) == 2


@pytest.mark.parametrize(
  "t,w,r",
  [
    ([0, 0], [1, 1], 2),
    ([1, 2], [1, 1], 2),
    ([0, 1], [1], 2),
    ([0, 1], [1, 2], 3),
    ([0, 1], [1, 0], 2),
    ([0, 1], [1, 17], 2),
    ([0, 1, 0], [1, 1, 1], 2),
    ([0, 1], [1, 0.5], 2),
    ([0, 10**13], [1, 1], 2),
    ([0, 9999999], [1, 1], 10**12),
  ],
)
def test_not_supported(t, w, r):
  with pytest.raises(ValueError):
    ref.session(t, w, r)


def test_incomplete_grid():
  with pytest.raises(ValueError):
    ref.uniform(np.array([1, 2, 3], dtype=np.int64), [0], 3600, 2)
  with pytest.raises(ValueError):
    ref.uniform(np.ones(8, dtype=np.int64), [0], 777, 2)
  with pytest.raises(ValueError):
    ref.aggregate(np.zeros((1, 4031), dtype=np.bool_))
