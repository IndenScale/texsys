"""Maximize three-attempt blind acceptance, ignoring the observations and even the evaluator's feedback."""

from __future__ import annotations

from collections import Counter
from hashlib import sha256
from itertools import combinations
from math import comb

from ortools.sat.python import cp_model


def check(ok, message):
  if not ok:
    raise ValueError(message)


def maximal(columns, n):
  """Keep one deterministic plan per acceptance set, discarding strict subsets."""
  index = {}
  for action, mask in columns.items():
    check(type(mask) is int and 0 <= mask < (1 << n), "Outside population")
    if mask and (mask not in index or action < index[mask]):
      index[mask] = action
  winners = {}
  ordered = sorted(index, key=lambda k: (-k.bit_count(), index[k]))
  for mask in ordered:
    if not any(mask & ref == mask for ref in winners):
      winners[mask] = index[mask]
  check(winners and all(any((1 << i) & m for m in winners) for i in range(n)), "Missing class")
  return winners, len(index)


def objective(plans, weights):
  mask = 0
  for m in plans:
    mask |= m
  return mask.bit_count(), sum(w for j, w in enumerate(weights) if mask & (1 << j))


def independent(winners, weights, budget):
  model = cp_model.CpModel()
  use = [model.new_bool_var("") for _ in winners]
  goals = []
  for i, v in enumerate(weights):
    hits = [z for z, m in zip(use, winners, strict=True) if m & (1 << i)]
    y = model.new_bool_var("")
    model.add_max_equality(y, hits)
    goals.append((sum(weights) + 1 + v) * y)
  model.add(sum(use) <= budget)
  model.maximize(4 * sum(goals) - sum(use))
  opt = cp_model.CpSolver()
  opt.parameters.num_workers = 1
  opt.parameters.random_seed = 0
  opt.parameters.max_time_in_seconds = 60.0
  code = opt.solve(model)
  check(code == cp_model.OPTIMAL, "Uncertified maximum")
  return round(opt.objective_value)


def optimize(columns, weights):
  check(weights and all(type(n) is int and n > 0 for n in weights), "Unknown multiplicities")
  winners, distinct = maximal(columns, len(weights))
  check(len(winners) <= 650, "Use another search for this frontier")
  # One class has priority over every possible tie-break by record count.
  factor = sum(weights) + 1
  fixed = len(set(weights)) == 1
  best = None
  out = []
  entries = 0
  extra = {}
  for size in (1, 2, 3):
    for selected in combinations(winners, size):
      entries += 1
      m = selected[0]
      if size >= 2:
        m |= selected[1]
      if size == 3:
        m |= selected[2]
      n = m.bit_count()
      if best and n < best[1]:
        continue
      if fixed:
        raw = n * weights[0]
      elif m in extra:
        raw = extra[m]
      else:
        raw = objective((m,), weights)[1]
        if len(extra) < 20000:
          extra[m] = raw
      value = (n * factor + raw) * 4 - size
      if not best or value > best[0]:
        best = value, n, raw, selected
    optimum = independent(winners, weights, size)
    check(best[0] == optimum, "Enumeration and integer solver disagree")
    out.append(
      dict(
        attempts=size, classes=best[1], records=best[2], plans=[list(winners[m]) for m in best[3]], certified=optimum
      )
    )
  check(entries == sum(comb(len(winners), k) for k in (1, 2, 3)), "Incomplete combinations")
  digest = sha256()
  for m in sorted(winners):
    digest.update(str((m, winners[m])).encode("ascii") + b"\n")
  return dict(
    coverage_patterns=distinct, frontier=len(winners), trials=entries, seal="sha256:" + digest.hexdigest(), choices=out
  )


def build(study, items, incidence):
  reps = {}
  weights = Counter()
  for item in items:
    form = item["form"]
    reps.setdefault(form, item)
    weights[form] += 1
  keys = sorted(reps)
  inputs = [reps[k] for k in keys]
  feasible, best, summary = incidence(study, inputs)
  return dict(
    classes=len(keys),
    records=len(items),
    counts=summary,
    goals={k: optimize(columns, [weights[i] for i in keys]) for k, columns in (("pass", feasible), ("optimal", best))},
  )


def evaluate(study, items, proposals, prior=()):
  previous = set(prior)
  groups = {}
  for goal, receipt in proposals["goals"].items():
    stats = []
    for case in receipt["choices"]:
      marks = {}
      hits = Counter()
      for item in items:
        form = item["form"]
        rule = item["rule"]
        values = []
        for p in case["plans"]:
          price = study.proof.calculate(rule, dict(plan=p))
          checks, q = study.kernel.assess(rule, p)
          check(
            (q is not None) == all(x["status"] == "pass" for x in checks) and price == (q["value"] if q else None),
            "Untrusted blind assessment",
          )
          if price is not None:
            check(price >= item["value"], "Improved reference bound")
            values.append(price)
        pair = (bool(values), min(values) == item["value"] if values else False)
        check(marks.setdefault(form, pair) == pair, "Mismatched equivalence")
        hits["pass"] += int(pair[0])
        hits["optimal"] += int(pair[1])

      def subset(labels):
        return dict(
          total=len(labels), passed=sum(marks[k][0] for k in labels), optimal=sum(marks[k][1] for k in labels)
        )

      stats.append(
        dict(
          attempts=case["attempts"],
          all_classes=subset(marks),
          novel=subset(marks.keys() - previous),
          records=dict(total=len(items), passed=hits["pass"], optimal=hits["optimal"]),
        )
      )
    groups[goal] = stats
  return groups
