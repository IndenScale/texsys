from __future__ import annotations
from copy import deepcopy
from pathlib import Path
from fractions import Fraction as F
import sys

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import route_claims as r  # noqa:E402
import dualfeed_study as u  # noqa:E402
from texsys.environments.contracts import Outside  # noqa:E402
from texsys.environments.verify import Rejected  # noqa:E402


def duty(stress=500, kind="equipment"):
  return dict(kind=kind, rated_w=[stress - 1, 1], half_step_w=[1, 2], stress_w=stress)


def evaluate(rule, plan):
  checks, result = u.kernel.assess(rule, plan)
  val = u.proof.calculate(rule, dict(plan=plan))
  assert val == (result["value"] if result else None)
  assert (val is not None) == all(c["status"] == "pass" for c in checks)
  return {c["rule"] for c in checks if c["status"] == "fail"}, val


def test_forced_paths_block_an_aggregate_pass():
  rule = u.recipe(duty())
  assert u.kernel.envelope(rule) == ([12, 10, 8], [1, 2, 4, 5, 8])
  # An ideal pool sees 30, 30 and 44 clients. The loss of B forces 12 onto A which can serve only 8.
  faults, val = evaluate(rule, [1, 8, 2, 11, 2, 11])
  assert not val and "loss_B/forced_A" in faults
  assert evaluate(rule, [4, 3, 4, 3, 4, 3])[1] == 9 * 22800


def test_outlet_capacity_and_integer_clients():
  for load, expect in ((100, 8), (675, 8), (676, 7), (950, 5), (1800, 3), (1801, 2), (2185, 2), (2186, 0)):
    _, banks = u.kernel.envelope(u.recipe(duty(load)))
    assert banks[-1] == expect
  # 2 small 1000VA supplies cannot pool their last 450W to support a third 500W load.
  assert u.kernel.envelope(u.recipe(duty(500)))[1][0] == 1
  assert u.kernel.envelope(u.recipe(duty(476)))[1][0] == 1
  assert u.kernel.envelope(u.recipe(duty(475)))[1][0] == 2


def test_fractional_watts_and_zone_loss():
  cap = u.recipe(duty(5500000, "facility"))
  assert not evaluate(cap, [1, 7, 2, 8, 2, 8])[1]
  assert evaluate(cap, [2, 5, 2, 5, 2, 5])[1] == 21600000
  assert not evaluate(u.recipe(duty(5500001, "facility")), [2, 5, 2, 5, 2, 5])[1]


@pytest.mark.parametrize("x", [None, True, 0, 1.0, "1", 6, -3])
def test_domain(x):
  rule = u.recipe(duty())
  plan = [x, 3, 4, 3, 4, 3]
  with pytest.raises(Rejected):
    u.kernel.assess(rule, plan)
  assert u.proof.calculate(rule, dict(plan=plan)) is None


def test_minimum_and_alternative():
  for obs in (duty(), duty(1800), duty(43000000, "facility")):
    spec = u.recipe(obs)
    m, t, answers = u.solve(spec)
    assert u.proof.prove(spec, t) == m["value"]
    assert evaluate(spec, answers["alternative"]["plan"])[1] == m["ceiling"] > m["value"]
    assert evaluate(spec, answers["conservation"]["plan"])[1] == m["value"]
    assert u.equivalence(spec, m, t)
    for key in answers:
      if key.startswith("skip_"):
        assert evaluate(spec, answers[key]["plan"])[1] is None
    with pytest.raises(ValueError):
      u.proof.prove(spec, dict(t, ties=t["ties"] + 1))


def test_more_than_available():
  with pytest.raises(Outside):
    u.solve(u.recipe(duty(105600001, "facility")))
  with pytest.raises(Outside):
    u.solve(u.recipe(duty(3000)))
  assert u.proof.solve(u.recipe(duty(105600000, "facility")))[1]


def test_scope_and_terms():
  rule = u.recipe(duty())
  changed = deepcopy(rule)
  changed["study"]["options"][-1][-1] = 1
  with pytest.raises(Outside):
    u.kernel.validate(changed)
  for delta in [
    dict(stress_w=501),
    dict(rated_w=[998, 2]),
    dict(kind="site"),
    dict(half_step_w=None),
    dict(transfer="approved"),
  ]:
    with pytest.raises(Outside):
      u.recipe(dict(duty(), **delta))
  with pytest.raises(ValueError):
    r.bind("central", duty())
  assert r.cooling.kernel is r.cooling.original.kernel
  assert r.cooling.proof is r.cooling.original.proof
  v = r.bind("central", duty(8270001, "facility"))
  assert v["design_kw"] == [0, 8271] and v["shares_pct"] == [0, 100]
  assert r.cooling.recipe(v)["observed"] == v


def test_facts_share_inputs_without_sharing_a_verdict():
  def claim(n, number):
    return dict(
      kind="facility",
      status="pass",
      page=number,
      reason=None,
      unread=[],
      originals=["a", "b"],
      positions=[dict(primary={"text": "bound"}, secondary={"text": "bound"}, optical=dict(match=True, text="bound"))],
      values=dict(
        scope="printed",
        printed_w=[[n, 1], [n, 1]],
        half_step_w=[[1, 2], [1, 2]],
        upper_w=[2 * n + 1, 2],
        study_kw=1 + n // 1000,
      ),
    )

  a = claim(4700000, 1)
  row = dict(source="doc", status="pass", candidates=[a, claim(4700000, 2)])
  parts, views, held = r.route("x", dict(group="site", source="doc", canonical="x"), row, "method", "witness")
  assert set(parts["central"]) == set(parts["dualfeed"]) == views.keys() and len(views) == 1 and not held
  assert list(views.values())[0]["candidates"] == [0, 1]
  assert not r.select("equipment", row)[0]
  row["candidates"] = [a, claim(4600000, 1)]
  assert not r.select("reference", row)[0]
  row["candidates"] = [a]
  a["positions"][0]["optical"]["match"] = False
  with pytest.raises(ValueError):
    r.select("site", row)
  a["positions"][0]["optical"]["match"] = True
  a["values"]["upper_w"] = [271, 2]
  with pytest.raises(ValueError):
    r.select("site", row)


def test_observation_freshness_and_precision(tmp_path):
  first = duty(500)
  new = duty(501)
  methods = {"a": r.traced.material("dualfeed", "source", "AB", first, "reader", dict(original="tag"))}
  drive = r.traced.Driver(u, r.traced.approvals(methods))
  assert drive.observe(methods["a"])[0] == first
  few = dict(a=r.traced.material("dualfeed", "source", "AB", new, "reader", dict(original="tag")))
  with pytest.raises(Outside):
    drive.observe(few["a"])
  r.traced.stage(methods, tmp_path)
  with pytest.raises(ValueError):
    r.traced.stage(few, tmp_path)
  spec = u.recipe(first)
  ticket = u.proof.solve(spec)[0]
  changed = u.recipe(new)
  assert ticket["form"] == u.proof.solve(changed)[0]["form"]
  with pytest.raises(ValueError):
    u.proof.prove(changed, ticket)
  assert F(*r.bind("central", duty(100001, "facility"))["max_sum_w"]) == F(200001, 2)
