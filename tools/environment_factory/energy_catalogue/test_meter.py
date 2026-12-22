"""Minimum reproducible failures and small independent exhaustive validation."""

from itertools import permutations, product
from pathlib import Path
from random import Random
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import meter_study as s  # noqa:E402
from traced import lib  # noqa:E402


def make(rows):
  return s.recipe(dict(series="idle", input_mw=rows, limits_mw=s.kernel.allowances(rows)))


def check(r, v):
  data, score = s.kernel.assess(r, v)
  independent = s.proof.calculate(r, dict(plan=v))
  assert (score["value"] if score else None) == independent
  return {item["rule"] for item in data if item["status"] == "fail"}, independent


BALANCED = [0, 1, 0, 2, 1, 0, 1, 2, 2, 0, 2, 1]


def test_planned_isolation_only():
  r = make([[8, 10, 16]] * 6)
  assert r["observed"]["limits_mw"] == [30, 38, 60]
  assert check(r, BALANCED) == (set(), 102)
  # Nominal assignments and all other isolations stay unchanged. Only one backup moves.
  problems, cost = check(r, [0, 2, *BALANCED[2:]])
  assert cost is None and problems == {f"offline0/section2/{phase}" for phase in ("low", "typical", "high")}
  assert check(r, [0, 0, *BALANCED[2:]])[1] is None
  with pytest.raises(lib.Outside, match="no_quality"):
    s.solve(r)
  with pytest.raises(lib.Outside, match="insufficient"):
    s.solve(make([[100] * 3] * 3 + [[1] * 3] * 3))


def test_exact_bound_and_changed_input():
  # At isolation the highest loaded section is exactly at its three limits.
  r = make([[10, 10, 10], [10, 10, 10], [5, 5, 5], [6, 6, 6], [5, 5, 5], [4, 4, 4]])
  assert r["observed"]["limits_mw"] == [25, 25, 25]
  assert check(r, BALANCED) == (set(), 75)
  changed = make([[10, 11, 10], [10, 10, 10], [5, 4, 5], [6, 6, 6], [5, 5, 5], [4, 4, 4]])
  assert check(changed, BALANCED) == ({"offline2/section0/typical"}, None)
  _, cert, _ = s.solve(r)
  with pytest.raises(ValueError):
    s.proof.prove(changed, cert)
  with pytest.raises(ValueError):
    s.proof.prove(r, dict(cert, value=1))
  with pytest.raises(lib.Outside):
    s.kernel.validate(dict(r, study=dict(r["study"], isolation_channels=6)))
  with pytest.raises(lib.Outside):
    s.recipe(dict(r["observed"], limits_mw=[99] * 3))


def test_malformed_rows_and_actions():
  r = make([[8, 10, 16]] * 6)
  for v in [[False, *BALANCED[1:]], [0.0, *BALANCED[1:]], None, BALANCED[:3], [-1, *BALANCED[1:]], [3, *BALANCED[1:]]]:
    with pytest.raises(lib.qualified.Rejected):
      s.kernel.assess(r, v)
    assert s.proof.calculate(r, dict(plan=v)) is None
  for first in [[1, True, 3], [0, 1, 1], [], [3.5, 3, 5], [1, 2, 10**10 + 1], None]:
    with pytest.raises(lib.Outside):
      s.recipe(dict(r["observed"], input_mw=[first] + [[8, 10, 16]] * 5))
  for n in (5, 9):
    with pytest.raises(lib.Outside):
      make([[8, 10, 16]] * n)


def test_all_46656_labelled_six_position_plans():
  rows = [[8, 9, 11], [6, 11, 13], [11, 8, 9], [13, 6, 7], [7, 11, 8], [7, 9, 8]]
  r = make(rows)
  values = []
  for pairs in product(tuple(permutations(range(3), 2)), repeat=6):
    v = [x for pair in pairs for x in pair]
    cost = s.proof.calculate(r, dict(plan=v))
    if cost is not None:
      values.append(cost)
  m, t, a = s.solve(r)
  assert m["value"] == min(values) < max(values) == m["worst"]
  assert t["assignments"] * 6 == len(values)
  for key, v in a.items():
    if key in ("reference", "alternative", "conservation"):
      assert check(r, v["plan"])[1] == (m["worst"] if key == "alternative" else m["value"])
    else:
      assert s.proof.calculate(r, v) is None


@pytest.mark.parametrize("size", [6, 7, 8])
def test_independent_integer_program_and_metamorphic_invariants(size):
  rng = Random(611 + size)
  for _ in range(3):
    rows = [[rng.randint(80, 160) for _ in range(3)] for _ in range(size)]
    r = make(rows)
    m, t, _ = s.solve(r)
    assert m["value"] == s.proof.prove(r, t) == check(r, m["confirm"])[1] == check(r, m["plan"])[1]
    other = make([row[::-1] for row in rows[::-1]])
    assert s.signature(r) == s.signature(other)
    assert s.proof.solve(other)[0]["value"] == m["value"]
    assert check(r, [(x + 1) % 3 for x in m["plan"]])[1] == m["value"]
    for _ in range(35):
      check(r, [rng.randrange(3) for j in range(2 * size)])
