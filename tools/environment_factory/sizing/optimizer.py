"""Deterministic compilation of bounded integer rows and conditional rows to OR-Tools CP-SAT."""

from __future__ import annotations
from math import ceil
from ortools.sat.python import cp_model


def solve(problem, *, lower=0, loose=False, work=1.5, timeout=40, exclude=()):
  obj = cp_model.CpModel()
  upper = problem.maximum
  cells = [obj.new_int_var(0, u, str(i)) for i, u in enumerate(upper)]
  if exclude:
    obj.add_forbidden_assignments(cells, [problem.flatten(plan) for plan in exclude])
  for row in problem.rows:
    expression = sum(cells[i] * a for i, a in row.terms)
    if row.op == "=":
      condition = obj.add(expression == row.bound)
    elif row.op == "<=":
      condition = obj.add(expression <= row.bound)
    else:
      condition = obj.add(expression >= row.bound)
    if row.trigger:
      active = obj.new_bool_var("")
      load = sum(cells[i] for i in row.trigger)
      obj.add(load >= 1).only_enforce_if(active)
      obj.add(load == 0).only_enforce_if(active.Not())
      condition.only_enforce_if(active)
  maximum = max(g.value(upper) for g in problem.goals)
  if lower > maximum:
    return dict(status="fail", basis="algebraic_bound")
  score = obj.new_int_var(lower, maximum, "worst")
  for g in problem.goals:
    obj.add(sum(cells[i] * a for i, a in g.terms) <= score * g.denominator)
  if not loose:
    obj.minimize(score)
  worker = cp_model.CpSolver()
  worker.parameters.num_search_workers = 1
  worker.parameters.random_seed = 0
  worker.parameters.max_deterministic_time = work
  worker.parameters.max_time_in_seconds = timeout
  error = obj.validate()
  if error:
    raise ValueError("Invalid solver model " + error[:140])
  status = worker.solve(obj)
  if status == cp_model.INFEASIBLE:
    return dict(status="fail", basis="proved_infeasible")
  if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
    return dict(status="indeterminate", basis="search_limit")
  vector = [int(worker.value(x)) for x in cells]
  proposal = problem.partition(vector)
  _, quality = problem.check(proposal)
  if not quality:
    raise ValueError("Solver violated hard constraints")
  bound = max(lower, ceil(worker.best_objective_bound - 1e-7) if not loose else 0)
  if quality["value"] < bound:
    raise ValueError("Objective contradiction")
  return dict(
    status="pass",
    plan=proposal,
    value=quality["value"],
    optimal=(not loose and status == cp_model.OPTIMAL),
    solver_lower=bound,
  )
