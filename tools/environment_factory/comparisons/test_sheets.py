"""Evidence consistency for quantities, units, action identity and eligibility."""

from __future__ import annotations
from pathlib import Path
from copy import deepcopy
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sheets  # noqa:E402
import stress  # noqa:E402
import neighbors  # noqa:E402


def keyboard():
  keys = [[i, j, 8 * j + 4, 8 * i + 4, 8, 8] for i in range(3) for j in range(6)]
  return sheets.indexed.recipe(dict(matrix=[3, 6], ticks_per_u=8, variants=[keys])), [8, 8, 8, [0, 14, 6, 20, 18, 3]]


def route():
  scale = dict(units=1, nodes=31, gpus=248, leaves=8, spines=4)
  return sheets.corridors.recipe(dict(scale=scale, populations=[["compute_ufm", 252], ["leaf_spine", 256]])), [
    [3, 3, 0],
    [126, 126, 0],
    [128, 128, 0],
  ]


def wave():
  d = sheets.electric
  x = d.meters.complete([i * 1000 for i in range(79)], [100000000 + 10000 * (i % 7) for i in range(79)], "node", {})
  metrics, _ = d.project.session({x.shift: x})
  return d.recipe(metrics), [9, 0, 1, 1, 1, 1, 1, 1]


@pytest.mark.parametrize("factory", [keyboard, route, wave])
def test_report_mutations(factory):
  r, plan = factory()
  table = sheets.project(r, plan)
  assert not stress.interpret(table)
  assert sheets.check_sheet(r, plan, stress.encode(table)) == "pass"
  assert table["figures"]["resources"]["value"] == sheets.issued(r).proof.calculate(r, dict(plan=plan))
  for name, raw in stress.poison(table):
    assert sheets.check_sheet(r, plan, raw) == {
      "syntax": "error",
      "repeated_field": "error",
      "missing": "indeterminate",
    }.get(name, "fail")
  assert sheets.check_sheet(r, plan, b" " * 1048577) == "fail"
  assert sheets.check_sheet(r, plan, b"\xff") == "error"


@pytest.mark.parametrize(
  "factory,other,rule",
  [
    (keyboard, [8, 8, 8, [0, 3, 14, 6, 20, 18]], "cycle_budget"),
    (route, [[3, 3, 0], [127, 125, 0], [127, 129, 0]], "retained_after_loss"),
    (wave, [3, 0, 0, 0, 0, 0, 0, 0], "instantaneous"),
  ],
)
def test_changed_design(factory, other, rule):
  facts, initial = factory()
  old = sheets.project(facts, initial)
  fresh = sheets.project(facts, other)
  assert rule in stress.interpret(fresh)
  assert old["action"] != fresh["action"] and old["requirements"] == fresh["requirements"]
  assert sheets.check_sheet(facts, other, stress.encode(old)) == "fail"
  assert sheets.check_sheet(facts, other, stress.encode(fresh)) == "pass"
  assert sheets.check_sheet(facts, initial, stress.encode(dict(old, figures=fresh["figures"]))) == "fail"


def test_changed_basis():
  r, plan = route()
  changed = deepcopy(r)
  changed["observed"]["populations"][0][1] += 1
  old = sheets.project(r, plan)
  assert sheets.check_sheet(changed, plan, stress.encode(old)) == "fail"
  assert "inventory_count" in stress.interpret(sheets.project(changed, plan))
  changed["study"]["retained"] = [1, 5]
  assert sheets.check_sheet(changed, plan, stress.encode(old)) == "error"


@pytest.mark.parametrize("n", [True, 4.0, -1, 10000000])
def test_boundaries(n):
  rule, plan = route()
  book = sheets.project(rule, plan)
  plan[0][1] = n
  assert sheets.check_sheet(rule, plan, stress.encode(book)) == "error"


def test_controlled_exchange():
  policy, plan = route()
  action, alternative = next(neighbors.ways(policy, plan))
  assert action == "exchange"
  assert [sum(row) for row in plan] == [sum(row) for row in alternative]
  assert list(map(sum, zip(*plan))) == list(map(sum, zip(*alternative)))
  delta = stress.interpret(sheets.project(policy, alternative))
  assert set(delta) == {"retained_after_loss"}


def test_alternative_order():
  a = dict(state="pass", value=14)
  b = dict(state="pass", value=18)
  f = dict(state="fail", value=None)
  assert sheets.rank(a, b) == sheets.rank(b, f) == 0
  assert sheets.rank(b, a) == sheets.rank(f, a) == 1
  for q in (dict(state="indeterminate"), dict(state="error"), a):
    with pytest.raises(ValueError):
      sheets.rank(q, a)
  with pytest.raises(ValueError):
    sheets.rank(f, f)
