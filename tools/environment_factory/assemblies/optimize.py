"""Witness generation for equal-duration operations with a shared budget and exclusive equipment."""

from __future__ import annotations
from collections import defaultdict
from math import gcd
from ortools.sat.python import cp_model as cp
from window import minimum, recipe


def incumbent(facts, study):
  """Stable first fit, strictly as a hint. Its energy and resource occupancy are never trusted."""
  ordered = sorted(range(len(facts["weights"])), key=lambda i: (-facts["weights"][i], -len(facts["exclusive"][i]), i))
  plan = [None] * len(ordered)
  used = []
  free = []
  for i in ordered:
    w = facts["weights"][i]
    req = facts["exclusive"][i]
    for t, (resources, cap) in enumerate(zip(used, free, strict=True)):
      if not resources.intersection(req) and cap >= w:
        break
    else:
      t = len(free)
      free.append(study["capacity"])
      used.append(set())
    free[t] -= w
    used[t].update(req)
    plan[i] = t
  return plan


def solve(facts, study, *, limit=8.0):
  recipe(facts, study)
  lower = minimum(facts, study)
  cap = study["capacity"]
  weights = facts["weights"]
  if max(weights) > cap or lower > study["windows"]:
    return dict(status="infeasible", basis="single_job_or_necessary_bound", lower=lower)
  hint = incumbent(facts, study)
  n = len(weights)
  upper = min(study["windows"], 1 + max(hint))
  if upper < lower:
    raise ValueError("Bound exceeds first-fit construction")
  model = cp.CpModel()
  positions = range(upper)
  jobs = range(n)
  x = {(i, j): model.new_bool_var(f"x{i}_{j}") for i in jobs for j in positions}
  columns = []
  active = []
  conflicts = defaultdict(list)
  for i in jobs:
    model.add_exactly_one([x[i, j] for j in positions])
    for r in facts["exclusive"][i]:
      conflicts[r].append(i)
  divisor = gcd(cap, *weights)
  for j in positions:
    for jobset in conflicts.values():
      if len(jobset) > 1:
        model.add_at_most_one([x[i, j] for i in jobset])
    load = model.new_int_var(0, cap // divisor, f"load{j}")
    model.add(load == sum((weights[i] // divisor) * x[i, j] for i in jobs))
    columns.append(load)
    enabled = model.new_bool_var(f"used{j}")
    model.add(load <= (cap // divisor) * enabled)
    model.add(load >= enabled)
    active.append(enabled)
    if j:
      model.add(columns[j - 1] >= load)
  model.add(sum(active) >= lower)
  model.minimize(sum(active))
  if max(hint) < upper:
    order = sorted(positions, key=lambda j: -sum(weights[i] for i in jobs if hint[i] == j))
    for i in jobs:
      for j, old in enumerate(order):
        model.add_hint(x[i, j], int(hint[i] == old))
  solver = cp.CpSolver()
  solver.parameters.num_search_workers = 1
  solver.parameters.random_seed = 741
  solver.parameters.max_deterministic_time = limit
  status = solver.solve(model)
  if status == cp.INFEASIBLE:
    return dict(status="infeasible", basis="cp_sat", lower=lower)
  if status == cp.UNKNOWN:
    return dict(status="indeterminate", basis="deterministic_search_limit", lower=lower)
  if status not in (cp.OPTIMAL, cp.FEASIBLE):
    raise ValueError("No valid CP-SAT model")
  design = [next(j for j in positions if solver.value(x[i, j])) for i in jobs]
  count = len(set(design))
  return dict(
    status="pass",
    basis="cp_sat",
    optimal=status == cp.OPTIMAL,
    lower=lower,
    certified_lower=round(solver.best_objective_bound),
    windows=count,
    plan=design,
  )
