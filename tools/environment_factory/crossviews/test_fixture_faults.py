"""Compare the sparse sensor simulator with complete observation sequences on small fixtures."""

from __future__ import annotations
from itertools import combinations, product
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fixture_faults as rig  # noqa:E402


def full(strokes, n):
  seen = {tuple(frozenset(v) for v in strokes)}
  for i in range(n):
    trace = tuple(frozenset(u for u in v if u != i) for v in strokes)
    seen.add(trace)
  open_collisions = 1 + n - len(seen)
  prior = len(seen)
  for i, j in combinations(range(n), 2):
    remap = list(range(n))
    remap[i], remap[j] = j, i
    seen.add(tuple(frozenset(remap[u] for u in v) for v in strokes))
  return open_collisions, prior + n * (n - 1) // 2 - len(seen)


@pytest.mark.parametrize("n", [2, 3, 4, 5])
def test_all_short_schedules(n):
  events = [(i,) for i in range(n)] + list(combinations(range(n), 2))
  for strokes in product(events, repeat=3):
    result = rig.inject(strokes, n)
    assert (result["missed_opens"], result["collisions"]) == full(strokes, n)


def lot(n=6):
  return dict(variants=[[[i, i, 4 + i * 8, 4, 8, 8] for i in range(n)]], ticks_per_u=8)


def test_alternative_and_faulty():
  obs = lot()
  for row in ([0, 2, 6, 8], [8, 6, 2, 0]):
    replay = rig.simulate(obs, {"plan": [8, 0, 0, row]})
    assert replay["admitted"] and replay["cost"] == 4
    assert replay["layouts"][0]["faults"]["transpositions"] == 15
  defective = rig.simulate(obs, {"plan": [8, 0, 0, [0, 6, 8]]})
  assert not defective["admitted"] and defective["cost"] == 4
  assert defective["layouts"][0]["faults"]["example"] == (0, 1)
  changed = lot()
  changed["variants"][0][1][0] = 0
  assert rig.simulate(changed, {"plan": [8, 0, 0, [0, 2, 6, 8]]})["reason"] == "scan"
  assert rig.simulate(obs, {"plan": [8, 0, 0, [0, 2, 6, 8]]})["admitted"]


@pytest.mark.parametrize(
  "plan",
  [
    None,
    [],
    [8, 1, 0, []],
    [8, 0, 0, [1]],
    [8, 0, 0, [0, 0]],
    [8, 0, 0, [False]],
    [8, 0, 0, [200]],
    [9, 0, 0, [0]],
    [8, 0, 0, [10]],
  ],
)
def test_outside_scope(plan):
  assert not rig.simulate(lot(), dict(plan=plan))["admitted"]
