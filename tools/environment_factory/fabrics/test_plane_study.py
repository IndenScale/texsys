"""A paired physical loss defeats nominal capacity and individual logical-end checks."""

from itertools import product
from pathlib import Path
from random import Random
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import plane_study as p  # noqa:E402
from traced import lib  # noqa:E402


def rule(*rows, kind="panel"):
  return p.recipe(dict(kind=kind, classes=list(rows)))


def assess(r, v):
  rows, q = p.kernel.assess(r, list(v))
  score = p.proof.calculate(r, dict(plan=list(v)))
  assert (None if q is None else q["value"]) == score
  return {c["rule"] for c in rows if c["status"] != "pass"}, score


def test_correlated_loss_requires_distinct_blocks():
  # Removing only one child leaves 100 Gb/s. Removing their shared parent leaves none.
  r = rule([[100, 100], 5])
  assert assess(r, [1, 1]) == ({"A/after_loss_1", "B/after_loss_1"}, None)
  assert assess(r, [2, 1]) == ({"B/after_loss_1"}, None)
  assert assess(r, [2, 2]) == (set(), 1600)
  assert assess(r, [3, 3]) == ({"inventory_1"}, None)
  assert assess(rule([[100], 4], kind="interface"), [2, 2]) == (set(), 800)
  with pytest.raises(lib.Outside):
    rule([[100, 100], 5], kind="interface")
  m, t, a = p.solve(r)
  assert m["value"] == p.proof.prove(r, t) == 1600 and m["next"] == 2000
  assert a["reference"]["plan"] == [2, 2]
  assert assess(r, a["alternative"]["plan"]) == (set(), 2000)


def test_caps_exact_rates_and_stock():
  r = rule([[10], 64])
  assert assess(r, [24, 20]) == (set(), 44 * 110)
  assert assess(r, [19, 20]) == ({"A/nominal"}, None)
  assert p.solve(r)[0]["value"] == 4400
  assert p.signature(r) == p.signature(rule([[10], 48]))
  assert p.signature(r) != p.signature(rule([[10], 47]))
  assert assess(rule([[10] * 13, 6]), [2, 2]) == ({"A/ends", "B/ends"}, None)
  assert assess(rule([[10] * 12, 6]), [2, 2]) == (set(), 48 * 110)
  assert assess(rule([[100], 2], [[400], 4]), [0, 2, 1, 1]) == ({"A/after_loss_2"}, None)
  with pytest.raises(lib.Outside, match="insufficient"):
    p.solve(rule([[800], 3]))
  with pytest.raises(lib.Outside, match="no_quality"):
    p.solve(rule([[100], 4]))


@pytest.mark.parametrize(
  "bad", [[], [[0], 1], [[True], 5], [[100], False], [[100], 1.0], [[100], 4097], [[100, 25], 3], [[10] * 33, 1]]
)
def test_bad_observation(bad):
  with pytest.raises(lib.Outside):
    rule(bad)


def test_unsupported_candidate_or_reused_certificate():
  r = rule([[200], 12])
  _, t, _ = p.solve(r)
  for z in ([True, 2], [2, 2.0], [25, 2], [-1, 2], [2], ["2", 2], None):
    with pytest.raises(lib.qualified.Rejected):
      p.kernel.assess(r, z)
    assert p.proof.calculate(r, dict(plan=z)) is None
  with pytest.raises(ValueError):
    p.proof.prove(rule([[100], 12]), t)
  with pytest.raises(ValueError):
    p.proof.prove(r, dict(t, value=800))
  with pytest.raises(lib.Outside):
    p.kernel.validate(dict(r, study=dict(r["study"], after_loss_gbps=0)))


def test_caps_with_mixed_children_and_inert_stock():
  r = rule([[25, 100], 2], [[200], 8], [[10] * 32, 5])
  m, t, _ = p.solve(r)
  assert m["value"] == p.proof.prove(r, t)
  assert assess(r, [1, 1, 1, 1, 0, 0]) == (set(), 1250)
  assert assess(r, [1, 1, 1, 1, 1, 0])[1] is None


def test_brute_force_and_asymmetric_allocations():
  rng = Random(9409)
  types = [[10], [25], [40], [50], [100], [50, 50], [25, 100], [200], [100, 100], [400]]
  changed = set()
  for j in range(30):
    links = sorted(rng.sample(types, 2), key=lambda x: (sum(x), len(x), x))
    a, b = rng.randint(1, 6), rng.randint(1, 6)
    r = rule([links[0], a], [links[1], b])
    values = set()
    for v in product(range(a + 1), range(a + 1), range(b + 1), range(b + 1)):
      _, score = assess(r, v)
      if score is not None:
        values.add(score)
        assert assess(r, [v[1], v[0], v[3], v[2]])[1] == score
    truth = sorted(values) + [None, None]
    oracle = p.independent(p.inventory(r))
    assert p.proof.solve(r)[0]["value"] == oracle[0] == truth[0]
    changed.add(min(len(values), 2))
    if values:
      assert p.independent(p.inventory(r), truth[0])[0] == truth[1]
  assert {0, 2} <= changed
