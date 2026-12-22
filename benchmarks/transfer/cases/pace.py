"""Test a batch takt time with an exact, data-blind best common route as adversary."""

from __future__ import annotations
from collections import defaultdict
from functools import lru_cache
from math import comb
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from policies import proof, kernel, survey, batches, local, load  # noqa: E402

LIMIT_MS = 5000


def routes(o):
  table = proof.costs(o)

  @lru_cache(None)
  def best(mask, t):
    if not mask:
      return (table[-1][t], (t,))
    return min((val + table[i][t], seq + (t,)) for i in proof.expand(mask) for val, seq in [best(mask ^ (1 << i), i)])

  for subset in range(1, 1 << len(o["stops_um"])):
    if subset.bit_count() > o["capacity"]:
      continue
    amount, order = min(
      (cost + table[j][-1], ids) for j in proof.expand(subset) for cost, ids in [best(subset ^ (1 << j), j)]
    )
    yield subset, (amount + o["exposure_ms"] * len(order), order)


def train(tasks):
  # On fixed control hardware all products incur exactly the same motion cost for a given path.
  o = kernel.STUDY
  fees = dict(routes(o))
  size = sum(comb(len(o["stops_um"]), k) for k in range(1, o["capacity"] + 1))
  batches.check(size == len(fees), "Partial machine enumeration")
  options = defaultdict(list)
  optima = {}
  rules = {}
  for k, recipe in tasks.items():
    batches.check(recipe["study"] == o, "Changed equipment")
    rules[k] = local.fingerprint(recipe)
    good = survey.combinations_count(recipe)
    for x in good:
      options[x].append(k)
    t = min(fees[n][0] for n in good)
    batches.check(t == proof.solve(recipe)[0]["value"], "Inconsistent takt benchmark")
    optima[k] = t
  policies = {}
  for key, limit in (("unbounded", None), ("production", LIMIT_MS)):
    eligible = [m for m in options if not limit or fees[m][0] <= limit]
    if not eligible:
      continue
    control = min(eligible, key=lambda k: (-len(options[k]), fees[k]))
    ms, plan = fees[control]
    policies[key] = dict(
      plan=list(plan),
      ms=ms,
      hits=len(options[control]),
      examples=len(tasks),
      limit_ms=limit,
      eligible_options=len(eligible),
    )
  for pct in (90, 95, 100):
    counts = {m: sum(optima[k] * 100 >= fees[m][0] * pct for k in keys) for m, keys in options.items()}
    control = min(counts, key=lambda m: (-counts[m], fees[m]))
    ms, plan = fees[control]
    policies["efficiency_" + str(pct)] = dict(
      plan=list(plan), ms=ms, hits=counts[control], examples=len(tasks), threshold_pct=pct
    )
  return dict(
    format="texsys.inspection.constant/1",
    tasks=rules,
    examined=size,
    feasible=len(options),
    optima=optima,
    policies=policies,
  )


def tasks(root):
  return {p.name: load(p / "tests/contract.json")["recipe"] for p in sorted((root / "harbor/primary/tasks").iterdir())}


def grade(status, cycle, certificate):
  # The stated time cap is a separate workload. Preserve the unconstrained physical verdict.
  if status != "pass":
    return dict(status=status, efficiency=None, reason="base")
  batches.check(
    type(cycle) is int and type(certificate) is int and 0 < certificate <= cycle, "Inconsistent timing proof"
  )
  return dict(
    status="pass" if cycle <= LIMIT_MS else "fail",
    efficiency=(certificate / cycle if cycle <= LIMIT_MS else None),
    reason="fits" if cycle <= LIMIT_MS else "cycle_time",
  )
