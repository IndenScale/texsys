from copy import deepcopy
from pathlib import Path
import sys
from unittest.mock import patch
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import completion as c  # noqa:E402


def grid(n=5):
  return c.MODELS["declared"].recipe(
    dict(
      matrix=[n, 6], ticks_per_u=8, variants=[[[r, s, 4 + 8 * s, 4 + 8 * r, 8, 8] for r in range(n) for s in range(6)]]
    )
  )


def sheet(margin=1100):
  return c.MODELS["clearance"].recipe(
    dict(frame=[16, 16], inset_um=[margin, margin], forbidden=[[[-15, 15, -15, 15]] for _ in range(4)])
  )


@pytest.mark.parametrize(
  "wrong",
  [
    None,
    {},
    [8, 8, 0],
    {"plan": {}},
    {"plan": [8, 8]},
    {"plan": [8, 8, 0], "bonus": 1},
    {"plan": [8, 8, False]},
    {"plan": [8, 8, 0.0]},
    {"plan": [8, 8, 1]},
    {"plan": [24, 8, 2]},
    {"plan": [0, 0, 0]},
  ],
)
def test_no_guess(wrong):
  assert c.prefix("declared", grid(), wrong) is None


def test_scope_and_tail():
  rule = grid()
  assert c.prefix("paired", rule, dict(plan=[8, 8, 0, {}])) == (8, 8, 0)
  with pytest.raises(ValueError):
    c.solve("paired", rule, (8, 8, 0, 1))
  with pytest.raises(ValueError):
    c.solve("joint", rule, (1,))
  with pytest.raises(ValueError):
    c.solve("paired", rule, (8, 8, False))
  assert c.control("paired", rule) == c.control("declared", deepcopy(rule))
  assert c.control("paired", rule) == c.prefix("paired", rule, dict(plan=list(c.control("paired", rule))))


def test_fixture_savings_and_faults():
  rules = grid(), grid(6)
  ok, cost = [c.solve("declared", r, (8, 8, 0)) for r in rules]
  assert ok["conditional"] == 24 and cost["conditional"] == 28
  assert ok["rule"] != cost["rule"] and ok["plan"] != cost["plan"]
  v = c.solve("paired", rules[0], (8, 0, 0))
  assert v["conditional"] is None and v["evidence"]["slack"] == [-3]
  with patch.object(c.MODELS["paired"].indexed, "optimizer", return_value=(1, [])), pytest.raises(ValueError):
    c.solve("paired", rules[0], (8, 0, 0))


def test_minimum_and_bounds():
  r = sheet()
  for p, reason in [((2, 15, 0), "interference"), ((2, 116, 116), "size"), ((0, 0, 0), "interference")]:
    v = c.solve("clearance", r, p)
    assert v["conditional"] is None and v["evidence"]["obstacle"] == reason
  assert c.solve("clearance", r, (2, 16, 0))["conditional"] == 172 * 92
  assert c.solve("clearance", sheet(1550), (1, 0, -16))["conditional"] == 91 * 171
  for p in [(4, 0, 0), (0, -117, 0), (0, 0, 117), (0, 1, True)]:
    with pytest.raises(ValueError):
      c.solve("clearance", r, p)


def test_joint_restricted():
  s = c.MODELS["joint"]
  f = s.operating.compose(dict(kind="facility", rated_w=[3250000, 1], half_step_w=[500, 1], stress_w=3250500))
  rule = s.recipe(f)
  v, _, choices = s.solve(rule)
  key = c.prefix("joint", rule, choices["reference"])
  got = c.solve("joint", rule, key)
  assert got["conditional"] == v["value"] and tuple(got["plan"]["plan"][:1]) == key
  for n in [0, False, len(f["coolers"]) + 1]:
    assert c.prefix("joint", rule, dict(plan=[n])) is None
  last = (len(f["coolers"]),)
  tail = c.solve("joint", rule, last)
  assert tail["conditional"] is None or tail["conditional"] >= v["value"]
  with patch.object(s.proof, "cheapest", return_value=(None, None)), pytest.raises(ValueError):
    c.solve("joint", rule, key)
