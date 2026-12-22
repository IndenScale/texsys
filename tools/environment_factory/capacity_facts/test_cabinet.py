"""Cheap exact checks of the placement evaluator, reduced frontier and adverse submissions."""

from itertools import product
from pathlib import Path
from random import Random
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cabinet_study as cabinet  # noqa:E402
from texsys.environments.contracts import Outside  # noqa:E402
from texsys.environments.verify import Rejected  # noqa:E402


def rule(kw=8600):
  d = 50 if kw % 1000 else 500
  return cabinet.recipe(dict(draw_w=[1804, 852], ceiling_w=kw, half_step_w=[d, 1], budget_w=kw - d))


def examine(r, v):
  records, q = cabinet.kernel.assess(r, v)
  value = cabinet.proof.calculate(r, dict(plan=v))
  assert (q["value"] if q else None) == value
  return {z["rule"] for z in records if z["status"] != "pass"}, value


def test_nominal_is_not_redundant():
  r = rule()
  m, ticket, s = cabinet.solve(r)
  assert m["value"] == 23 and m["unprotected"] == 21
  errors, quality = examine(r, s["nominal"]["plan"])
  assert errors and all("/after_loss_" in k for k in errors) and quality is None
  assert examine(r, m["plan"]) == (set(), 23)
  assert examine(r, s["alternative"]["plan"]) == (set(), 24)
  with pytest.raises(ValueError):
    cabinet.proof.prove(r, dict(ticket, value=22))
  with pytest.raises(ValueError):
    cabinet.proof.prove(rule(10000), ticket)


def test_residual_inclusive_and_nonfungible():
  r = rule(20000)
  # Total installed peak is below the aggregate cap. Only the first layout is overloaded.
  v = [4, 11, 0, 12, 1, 10]
  assert sum(x * (1804 * y + 852 * z) for x, y, z in (v[:3], v[3:])) <= r["observed"]["budget_w"] * (v[0] + v[3])
  assert examine(r, v) == ({"peak_1", "A/after_loss_1"}, None)
  assert examine(r, [3, 3, 16, 8, 6, 10]) == (set(), 11)
  assert examine(r, [2, 3, 16, 8, 6, 10]) == (set(), 10)
  assert examine(r, [8, 6, 10, 2, 3, 16]) == (set(), 10)
  assert examine(r, [0, 1, 0, 64, 1, 2])[1] is None
  assert examine(r, [4, 48, 1, 4, 48, 1])[1] is None


def test_missing_rounded_and_bad_plan():
  r = rule(1000)
  with pytest.raises(Outside):
    cabinet.solve(r)
  for key, v in [
    ("ceiling_w", 1100),
    ("half_step_w", [2, 0]),
    ("budget_w", 1000),
    ("draw_w", [True, 1]),
    ("draw_w", []),
  ]:
    with pytest.raises(Outside):
      cabinet.recipe({**r["observed"], key: v})
  with pytest.raises(Outside):
    cabinet.recipe({})
  for v in ([-1] * 6, [1] * 5, None, [True] * 6, [1.0] * 6, [129, 1, 1, 1, 1, 1]):
    with pytest.raises(Rejected):
      cabinet.kernel.assess(r, v)
    assert cabinet.proof.calculate(r, dict(plan=v)) is None


def enumerate_tiny(w, p, q, a, b, outlets, limit):
  # All ordered pairs of patterns including nonmaximal local loads. Remove each physical cabinet.
  layouts = [(x, y) for x, y in product(range(outlets + 1), repeat=2) if 0 < x + y <= outlets and x * p + y * q <= w]
  answers = []
  for left, right in product(layouts, repeat=2):
    for n, m in product(range(1, limit + 1), repeat=2):
      cabinets = [left] * n + [right] * m
      if all(
        all(sum(z[j] for z in cabinets[:k] + cabinets[k + 1 :]) >= goal for j, goal in enumerate((a, b)))
        for k in range(n + m)
      ):
        answers.append(n + m)
  return min(answers, default=None)


def test_frontier_has_no_missing_design():
  rng = Random(45123)
  for _ in range(96):
    args = tuple(rng.randint(1, v) for v in (16, 8, 8, 8, 8, 4, 4))
    assert cabinet.proof.optimum(*args)[0] == enumerate_tiny(*args)


def test_cost_monotone_and_physical_predicates():
  rng = Random(92)
  before = 999
  commitments = set()
  for v in (3000, 5000, 8600, 10000, 15000, 20000, 25000, 30000, 40000, 50000, 55000, 80000, 120000):
    r = rule(v)
    m, t, c = cabinet.solve(r)
    assert cabinet.proof.prove(r, t) == m["value"] <= before
    assert examine(r, m["confirm"])[1] == m["value"]
    before = m["value"]
    commitments.add(m["form"])
    for _ in range(40):
      move = [rng.randrange(limit) for limit in [129, 49, 49, 129, 49, 49]]
      _, v = examine(r, move)
      assert examine(r, move[3:] + move[:3])[1] == v
      if v:
        assert v >= m["value"]
  assert len(commitments) == 13 and cabinet.shape(rule(55000)) != cabinet.shape(rule(50000))
  # Above 48 simultaneous peak draws, only the connector cap can still bind.
  assert cabinet.shape(rule(100000)) == cabinet.shape(rule(120000))
