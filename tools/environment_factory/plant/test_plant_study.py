from copy import deepcopy
from fractions import Fraction
from pathlib import Path
from random import Random
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import plant_study as s  # noqa:E402
import quantities as q  # noqa:E402
from traced import lib, material, approvals, stage, Driver  # noqa:E402
from cells import Cell  # noqa:E402
from pdf_geometry import Incomplete  # noqa:E402


def duty(x, y):
  return dict(
    basis="block",
    halls=None,
    core=None,
    design_kw=[x, y],
    branch_upper_w=[[x * 1000, 1], [y * 1000, 1]],
    max_sum_w=[(x + y) * 1000, 1],
  )


def scored(r, p):
  rows, score = s.kernel.assess(r, p)
  expected = s.proof.calculate(r, dict(plan=p))
  assert expected == (score["value"] if score else None)
  return {c["rule"] for c in rows if c["status"] == "fail"}, expected


def test_lighter_pump_can_violate_unloading_and_not_other_checks():
  rule = s.recipe(duty(1971, 5012))
  design = [1, 38, 3, 7, 2]
  rows, value = s.kernel.assess(rule, design)
  assert not value
  failures, cost = scored(rule, design)
  assert failures == {"condition_0/" + k + "/air/unloading" for k in ("normal", "drop_liquid")} and cost is None
  first = next(k for k in rows if k["rule"] == "condition_0/normal/air/unloading")
  assert first["value"] == 1971000 + 38 * 2050 < first["minimum"] == 38 * 53929 < 1971000 + 38 * 2095
  assert not scored(s.recipe(duty(1972, 5012)), design)[0]


def test_outage_and_insufficient_feeder_separate_from_performance():
  r = s.recipe(duty(307, 957))
  report, t, variants = s.solve(r)
  assert report["count"] == 769 and report["plan"] == [4, 1, 4, 1, 4]
  assert s.proof.prove(r, t) == 1542777
  assert scored(r, [4, 1, 4, 1, 3]) == (set(), 1542777 + 50000 + 1023300 // 5)
  missing, _ = scored(r, [4, 1, 4, 1, 0])
  assert missing and all("drop_" in c and c.endswith("online") for c in missing)
  f, cost = scored(r, variants["feeder"]["plan"])
  assert not cost and f and all(key.endswith("feed") for key in f)
  lost, _ = scored(r, variants["outage"]["plan"])
  assert lost and all("drop_" in c for c in lost)
  assert scored(r, variants["alternative"]["plan"])[1] > report["value"]


def test_absent_sink_and_unachievable_scope():
  obs = dict(
    basis="it_as_heat",
    shares_pct=[0, 100],
    total_upper_w=[359000, 1],
    max_sum_w=[359000, 1],
    branch_upper_w=[[0, 1], [359000, 1]],
    design_kw=[0, 359],
  )
  v = s.recipe(obs)
  assert s.solve(v)[0]["plan"] == [0, 0, 2, 1, 2]
  assert scored(v, [0, 0, 2, 1, 2]) == (set(), 536649)
  for plan in ([1, 1, 2, 1, 3], [0, 0, 2, 1, 4], [1, 0, 2, 1, 2], [0, 0, 2, 0, 0]):
    assert s.proof.calculate(v, dict(plan=plan)) is None
  for x in (1, 500000):
    with pytest.raises(lib.Outside, match="no_steady_reserve"):
      s.solve(s.recipe(duty(x, x)))


@pytest.mark.parametrize(
  "patch",
  [
    {"max_sum_w": [1, 1]},
    {"basis": "unscoped"},
    {"halls": True, "core": True},
    {"halls": 1, "core": None},
    {"branch_upper_w": [[1000, 0], [1000, 1]]},
    {"design_kw": [3.0, 4]},
    {"max_sum_w": [True, 3]},
    {"design_kw": [4, 3]},
    {"part": 1},
  ],
)
def test_invalid_quantities(patch):
  with pytest.raises(lib.Outside):
    s.recipe(dict(duty(3, 4), **patch))


def test_simultaneous_cases_across_distinct_scales():
  rng = Random(104418)
  for x, y in [(320, 790), (3100, 4954), (13872, 147000), (300000, 230000)]:
    rule = s.recipe(duty(x, y))
    u, v = s.proof.solve(rule)
    calc = s.scan((x, y), tuple(map(tuple, rule["study"]["options"])))
    assert u["form"] == calc["form"] and u["choices"] == calc["count"]
    for _ in range(75):
      i, j = rng.randint(1, 14), rng.randint(1, 14)
      mode = rng.randint(0, 4)
      scored(rule, [i, rng.randint(1, 48), i if mode == 4 else j, rng.randint(1, 48), mode])
    if v:
      assert scored(rule, v["plan"]) == (set(), u["value"])


def test_units_and_provenance_do_not_follow_unverified_neighbor():
  assert q.pair("flow", "19,992lpm(5,821.3gpm)")["compatible"] is False
  assert q.pair("flow", "3785.41lpm(1000gpm)")["compatible"]
  assert q.pair("temperature", "12°c(53.6°f)")["compatible"]
  assert q.pair("power", "3517kw(1000tons)")["compatible"]
  values = {
    "it/total": "1.2mw",
    "it/label": "itload",
    "share/label": "coolingtopology",
    "share/air": "24%air",
    "share/liquid": "76%liquid",
    "unit/air": "3517kw(500tons)",
  }
  data = {k: Cell(v, (0, 0, 2, 2)) for k, v in values.items()}
  visible = {k: dict(match=True) for k in values}
  facts = q.read_scopes(data, visible)
  assert facts["blocked"] == {"unit/air": "paired_units_do_not_overlap"}
  assert facts["scopes"]["it"]["values"]["design_kw"] == [307, 957]
  visible["share/liquid"]["match"] = False
  assert q.read_scopes(data, visible)["scopes"]["it"]["status"] == "indeterminate"
  visible["share/liquid"]["match"] = True
  data["share/liquid"] = Cell("75%liquid", (0, 0, 2, 2))
  assert q.read_scopes(data, visible)["scopes"]["it"]["reason"] == "inconsistent_shares"


@pytest.mark.parametrize("text", ["1.0mw(0.3mwperpod)", "3kw/kw", "0mw", "1.2mva", "1,23kw", "2kw+"])
def test_qualified_or_inconsistent_total(text):
  with pytest.raises(Incomplete):
    q.total(text)
  assert q.displayed("1.00") == (1, Fraction(1, 200))


def test_invalidates_data_and_bound(tmp_path):
  left = s.recipe(duty(307, 957))
  right = s.recipe(duty(307, 1100))
  report, t, _ = s.solve(left)
  other, t2, _ = s.solve(right)
  assert report["form"] != other["form"] and scored(right, report["plan"])[0]
  for forged in (dict(t, choices=2), t2, dict(t, value=t["value"] + 1)):
    with pytest.raises(ValueError):
      s.proof.prove(left, forged)
  for k in ("options", "terms"):
    fake = deepcopy(left)
    if k == "options":
      fake["study"][k][0][9] += 1
    else:
      fake["study"][k]["density_kg_m3"] = 1001
    with pytest.raises(lib.Outside):
      s.kernel.validate(fake)

  def item(r):
    return material("coldreserve", lib.fingerprint(r), "block", r["observed"], "locked", {"scope": "dual"})

  a, b = item(left), item(right)
  d = Driver(s, approvals(dict(a=a, b=b)))
  with pytest.raises(lib.Outside):
    d.observe(a + b" ")
  first = tmp_path / "old"
  full = tmp_path / "full"
  stage(dict(a=a), first)
  stage(dict(a=a, b=b), full)
  token = s.traced.policy(d)
  prev = d.build(first, tmp_path / "initial", token)
  rerun = d.build(full, tmp_path / "reuse", token, (tmp_path / "initial", prev["content"]))
  cold = d.build(full, tmp_path / "rebuild", token)
  assert rerun["cached"] == 1 and rerun["content"] == cold["content"] != prev["content"] and rerun["records"] == 2
  with pytest.raises(ValueError):
    Driver(s, approvals(dict(a=a))).trusted(tmp_path / "reuse", rerun["content"])
