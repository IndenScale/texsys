"""Service cuts, independently solved integer choices, malformed bindings and change invalidation."""

from copy import deepcopy
from itertools import product
from pathlib import Path
from random import Random
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import coupled_study as joint  # noqa:E402
import operating_points as op  # noqa:E402
import transfer_flow as flow  # noqa:E402
from coupled_study import proof, kernel, fingerprint, traced  # noqa:E402


def load(n):
  return dict(kind="facility", rated_w=[n, 1], half_step_w=[500, 1], stress_w=n + 500)


def pair(n):
  f = load(n)
  return [
    dict(
      version=traced.VERSION,
      scope=kind + "/" + "sha256:" + "b" * 64,
      source="sha256:" + "a" * 64,
      extractor="sha256:" + "c" * 64,
      trace="sha256:" + "b" * 64,
      facts=op.routing.bind(kind, f),
      family=model.SCOPE["family"],
    )
    for kind, model in op.BOTH.items()
  ]


@pytest.mark.parametrize("key", ("source", "extractor", "trace", "scope", "facts", "family", "version"))
def test_missing_or_swapped(key):
  a, b = pair(2750000)
  assert op.joined(a, b)["load"] == a["facts"]
  y = deepcopy(b)
  y.pop(key)
  with pytest.raises(ValueError):
    op.joined(a, y)
  if key == "facts":
    b[key] = pair(2750001)[1][key]
  elif key == "trace":
    b[key] = "sha256:" + "d" * 64
    b["scope"] = "central/" + b[key]
  elif key in {"source", "extractor"}:
    b[key] = "sha256:" + "d" * 64
  else:
    b[key] = "other"
  with pytest.raises(ValueError):
    op.joined(a, b)


def test_assignment_lower_bound_and_permutation():
  opts = ((275000 * 30, 830), (550000 * 30, 1440))
  for stress, aux in [(540000, 10000), (540001, 10000), (675000, 275001)]:
    for limited in [opts, opts[::-1]]:
      price, choice = proof.cheapest(limited, stress, aux * 30)
      assert price
      # Enumerate all configurations that could tie or beat the witness, with no lower-bound pruning.
      domain = [(i + 1, n) for i, t in enumerate(limited) for n in range(1, price // t[1] + 1)]
      ratings = [((v // 30 * 20 + 18) // 19, v // 30, m * 1000) for v, m in limited]
      passed = []
      for picks in product(domain, repeat=3):
        cost = sum(limited[k - 1][1] * n for k, n in picks)
        if cost > price:
          continue
        plan = [x for z in picks for x in z]
        for wire in range(3):
          if flow.inspect(stress, ratings, plan, aux, wire)["pass_all"]:
            passed.append(cost)
      assert min(passed) == price and flow.inspect(stress, ratings, list(choice[1:]), aux, choice[0] - 1)["pass_all"]


def test_no_capacity_and_single_cabinet():
  ratings = [(300000, 275000, 830000)]
  q = [1, 4] * 3
  assert not flow.inspect(100000, ratings, q, 275001, 1)["pass_all"]
  assert flow.inspect(100000, ratings, q, 275001, 1, split=True)["pass_all"]
  assert proof.cheapest(((275000 * 30, 830),), 100000, 275001 * 30) == (None, None)


def test_directed_and_random_closure():
  f = joint.operating.compose(load(3250000))
  rule = joint.recipe(f)
  stats, ticket, ctl = joint.solve(rule)
  ref = ctl["reference"]["plan"]
  assert stats["value"] == proof.prove(rule, ticket) == proof.calculate(rule, ctl["conservation"])
  with pytest.raises(ValueError):
    proof.prove(rule, dict(ticket, value=1))
  assert kernel.assess(rule, ref)[1]["value"] == stats["value"]
  rng = Random(2081)
  for _ in range(400):
    y = [rng.randrange(1, len(f["coolers"]) + 1), rng.randrange(1, 4)] + [
      w for j in range(3) for w in (rng.randrange(1, 5), rng.randrange(1, 7))
    ]
    val = kernel.assess(rule, y)[1]
    pay = proof.calculate(rule, dict(plan=y))
    verified = flow.inspect(f["stress_w"], rule["study"]["options"], y[2:], f["coolers"][y[0] - 1][3], y[1] - 1)
    assert (val is not None) == verified["pass_all"] == (pay is not None)
    if val:
      assert val["value"] == pay >= stats["value"]


@pytest.mark.parametrize(
  "key", ("pump", "cost", "choice", "duplicate", "parents", "reference", "precision", "bool", "wrong_kind")
)
def test_stale_or_untrusted_table(key):
  old = joint.operating.compose(load(2100000))
  f = deepcopy(old)
  if key == "pump":
    f["coolers"][0][3] -= 1
  if key == "cost":
    f["coolers"][0][-1] += 1
  if key == "choice":
    f["coolers"].pop()
  if key == "duplicate":
    f["coolers"].append(f["coolers"][0])
  if key == "parents":
    f["parents"].reverse()
  if key == "reference":
    f["reference"][0] += 1
  if key == "precision":
    f["half_step_w"] = [50, 1]
  if key == "bool":
    f["coolers"][0][2] = False
  if key == "wrong_kind":
    f["pass"] = True
  with pytest.raises((ValueError, traced.lib.Outside)):
    joint.recipe(f)
  new = joint.operating.compose(load(2100001))
  assert new["parents"] != old["parents"] and fingerprint(old) != fingerprint(new)
  assert joint.recipe(new)["observed"] == new


def test_degenerate_unavailable():
  with pytest.raises(traced.lib.Outside):
    joint.operating.compose(load(499990000))
