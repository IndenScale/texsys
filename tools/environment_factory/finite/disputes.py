"""Construct minimum-cost violations, holding other inequalities fixed. The solver cannot grant credit."""

from dataclasses import replace
from itertools import combinations
from choices import Limit, ensure


def failure(study, row):
  # Exact logical complement on the integer domain.
  inverse = Limit("violate/" + row.code, row.unit, tuple(-v for v in row.weights), -row.high - 1)
  return replace(study, limits=(*study.limits, inverse))


def hidden(actual, relaxed, target):
  row = next(r for r in actual.limits if r.code == target)
  price, plan = failure(relaxed, row).cheapest()
  if plan is None:
    return None
  ensure(relaxed.admits(plan) and not actual.admits(plan) and row.slack(plan) < 0, "Disputed violation")
  return dict(charged=price, plan=plan, miss=-row.slack(plan), unit=row.unit)


def individual(model):
  tests = {}
  for t in model.limits:
    relaxed = replace(model, limits=tuple(row for row in model.limits if row.code != t.code))
    tests[t.code] = hidden(model, relaxed, t.code)
  return tests


def repairs(model, groups, max_removed=2):
  ensure(model.cheapest() == (None, None), "Expected an infeasible instance")
  found = []
  for count in range(1, max_removed + 1):
    for subset in combinations(sorted(groups), count):
      cost, decision = model.omit(*subset).cheapest()
      if decision is not None:
        ensure(not model.admits(decision), "False conflict")
        found.append(dict(omitted=list(subset), plan=decision, value=cost))
    if found:
      break
  return found
