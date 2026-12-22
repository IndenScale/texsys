"""Exact coverage of several decision classes by one to three common designs. No source or model features."""

from __future__ import annotations
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from itertools import combinations
from typing import TypeAlias

from ortools.sat.python import cp_model

Action: TypeAlias = tuple[int, ...]
Tables: TypeAlias = Mapping[str, Mapping[Action, int]]


def require(ok, msg):
  if not ok:
    raise ValueError(msg)


@dataclass(frozen=True)
class Column:
  price: int
  plan: Action
  passes: int
  optimum: int


def compress(tables: Tables):
  require(isinstance(tables, Mapping) and 0 < len(tables) <= 512, "Missing or excessive decision classes")
  require(
    all(type(k) is str and k and isinstance(v, Mapping) and v for k, v in tables.items()),
    "Every class needs a finite nonempty feasible set",
  )
  labels = sorted(tables)
  prices = {}
  passed = {}
  optimal = {}
  size = None
  for pos, k in enumerate(labels):
    d = tables[k]
    require(all(type(c) is int and c > 0 for c in d.values()), "Expected positive integer costs")
    target = min(d.values())
    for a, v in d.items():
      require(type(a) is tuple and a and all(type(n) is int and n >= 0 for n in a), "Invalid design vector")
      if size is None:
        size = len(a)
      require(len(a) == size and prices.setdefault(a, v) == v, "Incompatible coordinates or varying price")
      passed[a] = passed.get(a, 0) | (1 << pos)
      optimal[a] = optimal.get(a, 0) | ((1 << pos) if v == target else 0)
  representatives = {}
  for a in sorted(prices, key=lambda x: (prices[x], x)):
    mask = (passed[a], optimal[a])
    representatives.setdefault(mask, Column(prices[a], a, *mask))
  result = tuple(representatives.values())
  require(len(result) <= 340, "Compressed action space exceeds exact budget")
  return labels, result, len(prices)


def cpsat(tables: Tables, labels, weights, columns, role, budget=None):
  """Build incidence directly from each feasible set. Never use bit counts to obtain this result."""
  prob = cp_model.CpModel()
  use = {c.plan: prob.new_bool_var("") for c in columns}
  p = []
  o = []
  for idx, k in enumerate(labels):
    d = tables[k]
    target = min(d.values())
    ordinary = [x for a, x in use.items() if a in d]
    best = [x for a, x in use.items() if d.get(a) == target]
    require(ordinary and best, "Missing witness")
    if budget is None:
      prob.add(sum(ordinary if role == "pass" else best) >= 1)
    else:
      y, z = prob.new_bool_var(""), prob.new_bool_var("")
      prob.add_max_equality(y, ordinary)
      prob.add_max_equality(z, best)
      p.append(weights[idx] * y)
      o.append(weights[idx] * z)
  count = sum(use.values())
  if budget is None:
    prob.minimize(count)
  else:
    prob.add(count <= budget)
    if role == "optimum":
      p, o = o, p
    prob.maximize(((sum(weights) + 1) * sum(p) + sum(o)) * 4 - count)
  solver = cp_model.CpSolver()
  solver.parameters.num_workers = 1
  solver.parameters.random_seed = 0
  solver.parameters.max_time_in_seconds = 30.0
  status = solver.solve(prob)
  require(status == cp_model.OPTIMAL, "No optimality certificate")
  result = tuple(a for a, v in use.items() if solver.value(v))
  return int(round(solver.objective_value)), result


def cover(cols, n, kind):
  """Independent minimum cover by eliminating strict subsets and branching on the rarest uncovered class."""
  universe = (1 << n) - 1
  first = {}
  for i, c in enumerate(cols):
    mask = c.passes if kind == "pass" else c.optimum
    if mask:
      first.setdefault(mask, i)
  choices = tuple(a for a in first if not any(a != b and a & b == a for b in first))
  options = {1 << i: tuple(mask for mask in choices if mask & (1 << i)) for i in range(n)}
  require(all(options.values()), "Uncovered class")

  @cache
  def solve(left):
    if not left:
      return ()
    candidates = min((v for k, v in options.items() if k & left), key=len)
    picks = (tuple(sorted((first[m], *solve(left & ~m)))) for m in candidates)
    return min(picks, key=lambda ids: (len(ids), ids))

  return solve(universe)


def plan(tables: Tables, multipliers: Mapping[str, int]):
  labels, cols, actions = compress(tables)
  require(
    isinstance(multipliers, Mapping)
    and multipliers.keys() == tables.keys()
    and all(type(n) is int and 1 <= n <= 1_000_000 for n in multipliers.values())
    and sum(multipliers.values()) <= 10_000_000,
    "Missing or invalid class weights",
  )
  weights = tuple(multipliers[k] for k in labels)
  scale = sum(weights) + 1

  @cache
  def value(mask):
    if not mask:
      return 0
    return weights[(mask & -mask).bit_length() - 1] + value(mask & (mask - 1))

  def score(selected):
    m = o = 0
    for i in selected:
      m |= cols[i].passes
      o |= cols[i].optimum
    return value(m), value(o)

  roles = ("pass", "optimum")
  front = {k: [] for k in roles}
  winners = {}
  for budget in (1, 2, 3):
    for ids in combinations(range(len(cols)), budget):
      p, o = score(ids)
      for role, s in (("pass", p * scale + o), ("optimum", o * scale + p)):
        key = 4 * s - budget
        if role not in winners or key > winners[role][0]:
          winners[role] = (key, ids, p, o)
    for role in roles:
      key, ids, p, o = winners[role]
      optimum, _ = cpsat(tables, labels, weights, cols, role, budget)
      require(key == optimum, "Exhaustive and CP-SAT scores differ")
      front[role].append(dict(budget=budget, plans=[list(cols[i].plan) for i in ids], passed=p, optimal=o))
  lower = {}
  for role in roles:
    ids = cover(cols, len(labels), role)
    minimum, independent = cpsat(tables, labels, weights, cols, role)
    p, o = score(ids)
    require(
      minimum == len(independent) == len(ids) and (p if role == "pass" else o) == scale - 1, "Different minimum cover"
    )
    lower[role] = dict(size=minimum, plans=[list(cols[i].plan) for i in ids])
  return dict(
    total=scale - 1,
    classes=len(labels),
    feasible_actions=actions,
    distinct_columns=len(cols),
    frontier=front,
    minimum_cover=lower,
  )
