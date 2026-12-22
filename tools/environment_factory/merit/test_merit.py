"""Exhaustive checks of admission, objective ordering, integral certificates and supplementary stock."""

from copy import deepcopy
from itertools import product
from pathlib import Path
from random import Random
import sys

import pytest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[2] / "benchmarks/transfer/declarations")]
import regrade  # noqa: E402
from edition import check_one, TRANSPORT, certify  # noqa: E402
from quality_grade import decision, lower_bound  # noqa: E402
from assessment import bind  # noqa: E402
import procurement  # noqa: E402
from capacity_proof import profit, verify, weighted  # noqa: E402
from comparison import calculate  # noqa: E402
from restock import purchases, price  # noqa: E402
from patterns import choices, tight, OverBudget  # noqa: E402
from contradictions import assess, DOUBLE, stress  # noqa: E402
from challenge_scopes import execute  # noqa: E402
from consistency import read, scope_check  # noqa: E402
from declarations import supplement  # noqa: E402
from brief import text_lines  # noqa: E402
from texsys.environments.contracts import Outside  # noqa: E402


def schedule(nums, limits):
  f = dict(
    racks=[dict(count=n, w=w, cooling=c) for (n, w), c in zip(nums, ("air", "liquid", "air"))],
    ups=[dict(count=n, va=u) for n, u in limits],
    total_w=sum(n * w for n, w in nums),
  )
  return dict(field="capacity", family="reserve", study=deepcopy(regrade.sizing.CHOICES["reserve"]), observed=f)


def proof_source(r):
  seal = "sha256:" + "d" * 64
  return dict(seal=seal, origin="urn:" + seal, evidence="e", facts=regrade.fingerprint(r["observed"]), extractor="t")


def test_residual_quantities_and_competing_scope():
  assert assess(read)["counts"] == dict(accepted=93, withheld=384)
  assert execute(read)["counts"] == dict(accept=108, withhold=704)
  raw = (stress.TITLE + DOUBLE).encode()
  first = read(raw)
  assert first["claims"]["reserve"]["observed"] == stress.EXPECTED["reserve"]
  for value in ("负荷改为13000kW", "项目机柜100千伏安", "全年电力额定负荷10kW", "一台UPS未安装"):
    shifted = raw + ("\n" + value).encode()
    assert read(shifted)["claims"]["reserve"]["status"] == "indeterminate"
  paired = supplement(raw)[0]["claims"]["reserve"]
  old = text_lines(raw)[1]
  paired["evidence"]["prose"][0]["normalized_span"][1] += 1
  with pytest.raises(Outside):
    scope_check(old, "reserve", paired)
  for doc in (
    DOUBLE.replace("3个10千瓦", "4个10千瓦"),
    DOUBLE.splitlines()[0],
    DOUBLE.replace("5个20", "约5个20"),
    DOUBLE.replace("10千瓦风", "10kWh风"),
    DOUBLE.replace("4台UPS", "3至4台UPS"),
  ):
    assert read((stress.TITLE + doc).encode())["claims"]["reserve"]["status"] == "indeterminate"


def test_integral_packing_vs_exhaustive():
  rng = Random(198115)
  for _ in range(200):
    n = rng.randint(1, 5)
    weights = [rng.randrange(1, 12) * 5 for _ in range(n)]
    counts = [rng.randrange(1, 5) for _ in range(n)]
    scores = [rng.randrange(6) for _ in range(n)]
    cap = rng.randrange(99)
    possible = [
      items for items in product(*(range(c + 1) for c in counts)) if sum(w * a for w, a in zip(weights, items)) <= cap
    ]
    optimum = max(sum(a * b for a, b in zip(row, scores)) for row in possible)
    assert profit(cap, weights, counts, scores) == optimum
    maximal = choices(weights, counts, cap)
    assert set(maximal) <= set(possible)
    assert all(any(all(i <= j for i, j in zip(row, t)) for t in maximal) for row in possible)
  with pytest.raises(ValueError):
    profit(200001, [1], [1], [1])
  with pytest.raises(OverBudget):
    choices([1, 2], [100, 100], 100, 1)


def test_tight_vs_slot_enumeration():
  rng = Random(272182)
  outcomes = set()
  for _ in range(54):
    demand = [(1, rng.randrange(1, 10) * 1000), (1, rng.randrange(1, 10) * 1000)]
    units = [(1, rng.randrange(4, 18) * 1000) for _ in range(4)]
    r = schedule(demand, units)
    r["study"].update(load_pf_pct=rng.randrange(70, 101), rating_ratio_pct=rng.randrange(70, 101))
    valid = []
    for owner in product(range(4), repeat=4):
      candidate = dict(plan=[[int(i == v) for v in owner] for i in range(4)])
      score = calculate(r, candidate)
      if score is not None:
        valid.append(score)
    sol = tight(r)
    outcomes.add(sol["status"])
    if sol["certificate"]:
      assert verify(r, sol["certificate"]) == sol["lower"]
    if valid:
      assert sol["status"] == "pass" and sol["lower"] <= min(valid) <= sol["value"]
      assert calculate(r, dict(plan=sol["plan"])) == sol["value"]
      assert sol["value"] == min(valid)
    else:
      assert sol["status"] != "pass"
  assert {"pass", "fail"} <= outcomes


def test_stock_and_credential_tampering():
  r = schedule([(2, 30000)], [(3, 50000)])
  f = tight(r)
  assert f["status"] == "fail"
  witness = f["certificate"]
  assert verify(r, witness) > r["study"]["parts"]
  extension = purchases(r, witness)
  assert extension["exact"] and extension["value"] == 50000
  q = extension["recipe"]
  assert len(extension["plan"]) == 5
  assert r["observed"] == q["observed"] and "each_spare_limit" not in r["study"]
  assert price(q, dict(plan=extension["plan"])) == 50000
  assert price(q, dict(plan=extension["plan"][:3] + [[0, 0], [0, 0]])) is None
  contract = procurement.bind(q, proof_source(q))
  cert = certify(contract, "stock_deficit", 50000, dict(cut=witness))
  hard, merit = check_one(contract, cert, dict(plan=extension["plan"]))
  assert merit["rewards"] == dict(reward=1, at_bound=1, efficiency=1)
  for changed in (
    dict(cert, lower=1),
    dict(cert, engine="x"),
    certify(contract, "stock_deficit", 40000, dict(cut=witness)),
  ):
    with pytest.raises(ValueError):
      lower_bound(contract, changed, TRANSPORT)
  for update in (dict(available=0), dict(required=1), dict(prices=[True]), dict(at=2_000_000)):
    with pytest.raises(ValueError):
      verify(r, dict(witness, **update))
  for mutation in ({"product_release": True}, {"reward": 0}, {"quality": None}, {"digest": "fake"}):
    with pytest.raises(ValueError):
      decision(contract, cert, dict(hard, **mutation), TRANSPORT)


def test_retained_quality_order_and_admission():
  r = schedule([(2, 10000)], [(4, 50000)])
  origin = proof_source(r)
  p = bind(r, origin)
  x = tight(r)
  cert = certify(p, "integer_stock", x["lower"], dict(base=x["base"], cut=x["certificate"]))
  _, a = check_one(p, cert, dict(plan=x["plan"]))
  _, b = check_one(p, cert, dict(plan=[[2, 0], [0, 2], [0, 0], [0, 0]]))
  assert a["exact_ratio"] == [1, 1] and 0 < b["rewards"]["efficiency"] < 1 and b["gap"] > 0
  for unqualified in [None, {}, [], dict(plan=x["plan"], reward=1), {"plan": [[0, 0]] * 4}]:
    hard, info = check_one(p, cert, unqualified)
    assert not hard["reward"] and not info["quality_available"]
    assert info["exact_ratio"] is None and info["rewards"] == dict(reward=0, efficiency=0, at_bound=0)
  mod = deepcopy(r)
  mod["study"]["load_pf_pct"] = 75
  with pytest.raises(ValueError):
    lower_bound(bind(mod, origin), cert, TRANSPORT)
  with pytest.raises(ValueError):
    verify(r, weighted(r, r["study"]["parts"], [1]))
