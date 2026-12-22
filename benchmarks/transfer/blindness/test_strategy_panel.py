"""Exercise actual regressions using only the compressed witness data."""

from copy import deepcopy
from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import strategy_probes as cases  # noqa:E402
import strategy_freedom as flex  # noqa:E402
from strategy_replay import space  # noqa:E402

PIN = "sha256:5abc1c64b7a83aa8a7e5655efd379d1fea31d578cf2bf02dfda5a0c5479f0ab9"


@pytest.fixture(scope="module")
def doc():
  return cases.read(cases.STORE / "panel.json", PIN)


def test_roles_and_sole_violations(doc):
  expected = {"original_ignore_order": "station_order", "original_peak_optimum": "instantaneous"}
  for role, field in expected.items():
    item = next(t for c in doc["inventory"].values() for t in c["goals"] if t["signal"] == [role, "only", field])
    (name,) = item["covered"]
    assert item["count"] == 1 and cases.verify(doc, name)[name] > 1


def test_pareto_comparisons_and_exact_cover():
  def z(n):
    return dict(status="pass" if n else "absent", value=n, rejected=[])

  def pair(a, b):
    return cases.panel.contrasts(dict(x=z(a), y=z(b)), 2)

  choices = {"a": pair(2, 3), "b": pair(3, 2), "c": pair(None, 2), "d": pair(2, 3)}
  table = cases.panel.panel(choices)
  assert set(table["selected"]) == {"a", "b", "c"}
  assert ("x", "cheaper_than", "y") in choices["a"]
  assert ("y", "admitted_instead_of", "x") in choices["c"]
  with pytest.raises(ValueError):
    pair(1, 2)


def test_effects_differ_from_fixed_minima():
  # Each value in the first column reaches the same optimum, but switching it alone may fail.
  p = space.Problem.create("x", "abstract", ((3, (0, 0)), (4, (0, 1)), (5, (1, 0)), (3, (1, 1))), 0b1011)
  grid = flex.single_effect(p, (0b0101, 0b1010))
  assert grid == dict(eligibility=(0, 2), price=(1, 3))
  assert p.minimum(lambda v: v[0] == 0)[0] == p.minimum(lambda v: v[0] == 1)[0] == 3


@pytest.mark.parametrize("kind", ("missing", "price", "submission", "mask", "event", "witness"))
def test_no_borrowed_or_modified_evidence(doc, kind):
  payload = deepcopy(doc)
  key = payload["inventory"]["rig"]["selected"][0]
  row = payload["examples"][key]
  if kind == "missing":
    del payload["examples"][key]
  elif kind == "price":
    row["design"]["recipe"]["study"]["lever_fee"] += 1
  elif kind == "submission":
    row["actions"]["blind"]["choice"]["plan"][0] = 20
  elif kind == "mask":
    row["ticket"]["proof"]["masks"].pop()
  elif kind == "event":
    g = next(k for k in payload["inventory"]["rig"]["goals"] if key in k["covered"])
    g["covered"].remove(key)
  else:
    key, row = next((k, y) for k, y in payload["examples"].items() if y["single"])
    pair = next(iter(row["single"].values()))
    pair[1] = pair[0]
  with pytest.raises(ValueError):
    cases.verify(payload, key)


def test_representative_variation_is_not_a_confidence_interval():
  import strategy_sensitivity as s
  from fractions import Fraction as F

  summary = s.assess({"x": [F(1), None], "y": [F(3, 4)], "z": [F(1), F(1)]})
  assert summary["passed"] == dict(minimum=2, maximum=3, mean_rate=0.833333333)
  assert summary["optimal"] == dict(minimum=1, maximum=2, mean_rate=0.5)
  assert summary["conditional_on_always_pass"] == [0.875, 0.875]
  assert summary["changed"] == ["x"]
