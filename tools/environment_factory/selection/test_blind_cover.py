"""Whole-cohort rewards and selection must be independent of the order and occurrence names of raw projects."""

from itertools import combinations
from pathlib import Path
from random import Random
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blind_cover import plan  # noqa:E402

TABLES = {"a": {(0,): 1, (3,): 5}, "b": {(1,): 1, (3,): 5}, "c": {(2,): 1, (3,): 5}}
ONES = {k: 1 for k in TABLES}


def test_pass_is_not_best():
  q = plan(TABLES, ONES)
  assert (q["minimum_cover"]["pass"]["size"], q["minimum_cover"]["optimum"]["size"]) == (1, 3)
  assert [(x["passed"], x["optimal"]) for x in q["frontier"]["pass"]] == [(3, 0), (3, 1), (3, 3)]
  assert [(x["passed"], x["optimal"]) for x in q["frontier"]["optimum"]] == [(1, 1), (2, 2), (3, 3)]


def test_weights_order_and_invalidation():
  reverse = {k: dict(reversed(list(TABLES[k].items()))) for k in reversed(list(TABLES))}
  assert plan(TABLES, ONES) == plan(reverse, ONES)
  assert plan(TABLES, ONES)["frontier"]["optimum"][0]["plans"] == [[0]]
  assert plan(TABLES, dict(ONES, c=4))["frontier"]["optimum"][0]["plans"] == [[2]]
  assert plan(dict(TABLES, c={(2,): 1}), ONES)["minimum_cover"]["pass"]["size"] == 2
  assert plan({"a": {(4,): 2, (5,): 2}}, {"a": 1})["distinct_columns"] == 1


def test_full_coverage_implies_one_fixed_plan_or_more():
  test = {str(j): {(j, 0): 10, (j, 1): 20} for j in range(6)}
  result = plan(test, dict.fromkeys(test, 1))
  assert result["minimum_cover"]["pass"]["size"] == 6
  assert result["frontier"]["pass"][2]["passed"] == 3


@pytest.mark.parametrize(
  ("tables", "w"),
  [
    ({}, {}),
    ({"a": {}}, {"a": 1}),
    ({"a": {(True,): 1}}, {"a": 1}),
    ({"a": {(0,): 1.0}}, {"a": 1}),
    (TABLES, dict(ONES, b=True)),
    (TABLES, dict(ONES, a=0)),
    (TABLES, {"a": 1}),
    (dict(TABLES, c={(0,): 2}), ONES),
    (dict(TABLES, c={(1, 3): 2}), ONES),
    (dict(TABLES, c={(0,): -1}), ONES),
  ],
)
def test_unsupported(tables, w):
  with pytest.raises(ValueError):
    plan(tables, w)


def test_equivalent_to_original_uncompressed_action_space():
  random = Random(799)
  for _ in range(20):
    acts = [(j,) for j in range(6)]
    cost = {a: random.randint(1, 5) for a in acts}
    t = {str(j): {a: cost[a] for a in random.sample(acts, random.randint(1, 6))} for j in range(random.randint(1, 7))}
    w = {k: random.randint(1, 5) for k in t}
    answer = plan(t, w)
    for role in ("pass", "optimum"):
      for step in answer["frontier"][role]:
        goals = []
        for n in range(1, step["budget"] + 1):
          for designs in combinations(acts, n):
            p = sum(w[k] for k, d in t.items() if set(d) & set(designs))
            o = sum(w[k] for k, d in t.items() if any(d.get(a) == min(d.values()) for a in designs))
            goals.append((p, o, -n) if role == "pass" else (o, p, -n))
        actual = (step["passed"], step["optimal"])
        assert (*(actual if role == "pass" else actual[::-1]), -len(step["plans"])) == max(goals)
