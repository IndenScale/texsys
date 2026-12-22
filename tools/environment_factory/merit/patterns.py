"""Generate interchangeable unit configurations. Accept bounds only after independent integral proof."""

from __future__ import annotations
from fractions import Fraction
from math import gcd, lcm
from scipy.optimize import linprog
from ortools.sat.python import cp_model
import numpy as np
from capacity_proof import resources, weighted, verify
from comparison import calculate, limits


class OverBudget(Exception):
  pass


def choices(loads, counts, available, cap=50000):
  """Every feasible assignment extends to a maximal vector. Excess racks may be removed afterwards."""
  n = len(counts)
  order = sorted(range(n), key=lambda i: -loads[i])
  current = [0] * n
  pool = []
  spent = 0

  def extend(at, free):
    nonlocal spent
    spent += 1
    if spent > cap * 5 or len(pool) > cap:
      raise OverBudget()
    i = order[at]
    most = min(free // loads[i], counts[i])
    if at + 1 == n:
      current[i] = most
      rest = free - most * loads[i]
      if all(rem == count or width > rest for rem, count, width in zip(current, counts, loads, strict=True)):
        pool.append(tuple(current))
      return
    for use in range(most, -1, -1):
      current[i] = use
      extend(at + 1, free - use * loads[i])

  extend(0, available)
  return pool


def price(r, z, catalog):
  amounts, loads, stock = resources(r)
  n = len(amounts)
  keys = sorted(stock)
  c = [-2 * x for x in amounts] + [stock[u] for u in keys]
  rows = []
  for i, u in enumerate(keys):
    tail = [0] * len(keys)
    tail[i] = -1
    rows.extend([*v, *tail] for v in catalog[u])
  matrix = np.asarray(rows)
  result = linprog(
    c, A_ub=matrix, b_ub=np.zeros(len(matrix)), bounds=[(0, 1)] * n + [(0, None)] * len(keys), method="highs"
  )
  if not result.success or result.fun >= -1e-7:
    return None
  weights = [Fraction(max(0, x)).limit_denominator(10000) for x in result.x[:n]]
  d = lcm(*(f.denominator for f in weights))
  scale = [int(f * d) for f in weights] if d <= 10**8 else [round(1e7 * x) for x in result.x[:n]]
  if not any(scale):
    return None
  g = gcd(*scale)
  certificate = weighted(r, z, [int(x // g) for x in scale])
  if certificate["required"] <= certificate["available"]:
    return None
  verify(r, certificate)
  return certificate


def assign(r, z, catalog, budget=0.4):
  counts, loads, stock = resources(r)
  size = len(counts)
  lines = [p["va"] for p in r["observed"]["ups"] for _ in range(p["count"])]
  indices = {u: [i for i, v in enumerate(lines) if v == u] for u in stock}
  m = cp_model.CpModel()
  decisions = {}
  if sum(map(len, catalog.values())) > 45000:
    raise OverBudget()
  for u, n in sorted(stock.items()):
    for b in range(2):
      decisions[b, u] = [m.new_int_var(0, n, "") for _ in catalog[u]]
    m.add(sum(decisions[0, u]) + sum(decisions[1, u]) <= n)
  # Equal path obligations allow swapping both path labels globally.
  first = min(stock)
  m.add(sum(decisions[0, first]) <= sum(decisions[1, first]))
  for b in range(2):
    for i, need in enumerate(counts):
      m.add(
        sum(k[i] * x for v in sorted(stock) for k, x in zip(catalog[v], decisions[b, v], strict=True) if k[i]) >= need
      )
  worker = cp_model.CpSolver()
  worker.parameters.max_deterministic_time = budget
  worker.parameters.max_time_in_seconds = 30
  worker.parameters.num_search_workers = 1
  worker.parameters.random_seed = 13
  status = worker.solve(m)
  if status not in (cp_model.FEASIBLE, cp_model.OPTIMAL):
    if status == cp_model.MODEL_INVALID:
      raise ValueError("Invalid configuration solver")
    return None, worker.status_name(status)
  plan = [[0] * (size * 2) for u in lines]
  for b in range(2):
    remaining = counts.copy()
    for u in sorted(stock):
      for k, x in zip(catalog[u], decisions[b, u], strict=True):
        for _ in range(int(worker.value(x))):
          slot = indices[u].pop(0)
          for i, cap in enumerate(k):
            place = min(cap, remaining[i])
            plan[slot][i + b * size] = place
            remaining[i] -= place
    if any(remaining):
      raise ValueError("Unassigned inventory")
  score = calculate(r, dict(plan=plan))
  if score is None or score > z:
    raise ValueError("Undeliverable configuration")
  return plan, "feasible"


def phase(r, z):
  counts, loads, stock = resources(r)
  o = r["study"]
  capacity = {u: (z * u * min(o["rating_ratio_pct"], o["load_pf_pct"])) // (o["parts"] * 100) for u in stock}
  patterns = {u: choices(loads, counts, capacity[u]) for u in stock}
  if sum(map(len, patterns.values())) > 50000:
    raise OverBudget()
  record = dict(limit=z, counts=[len(patterns[u]) for u in sorted(stock)])
  cert = price(r, z, patterns)
  if cert:
    return dict(record, state="excluded", proof=cert)
  candidate, reason = assign(r, z, patterns)
  if candidate is None:
    return dict(record, state="unresolved", reason=reason)
  return dict(record, state="pass", plan=candidate, value=calculate(r, dict(plan=candidate)))


def tight(r, initial=None):
  original = limits(r)
  target = r["study"]["parts"]
  lo = original["lower"]
  value = target + 1
  selected = None
  history = []
  proof = None
  if initial is not None:
    value = calculate(r, dict(plan=initial))
    if value is None:
      raise ValueError("Invalid initial point")
    selected = initial
  # Even when the aggregate cannot fit, expose a simple independently verifiable weighted cut.
  if lo > target:
    tags = set(original["tiers"])
    m = [k["w"] if i in tags else 0 for i, k in enumerate(r["observed"]["racks"])]
    step = original["step_w"]
    proof = weighted(r, target, [v // step for v in m])
    verify(r, proof)
  search = lo
  try:
    if lo <= target and selected is None:
      first = phase(r, target)
      history.append({k: v for k, v in first.items() if k not in ("plan", "proof")})
      if first["state"] == "pass":
        selected = first["plan"]
        value = first["value"]
      elif first["state"] == "excluded":
        proof = first["proof"]
        lo = verify(r, proof)
    while search < value and selected is not None:
      t = (search + value - 1) // 2
      item = phase(r, t)
      history.append({k: v for k, v in item.items() if k not in ("plan", "proof")})
      if item["state"] == "pass":
        selected = item["plan"]
        value = item["value"]
      else:
        search = t + 1
        if item["state"] == "excluded":
          proof = item["proof"]
          lo = verify(r, proof)
    if (
      selected is not None
      and value > lo
      and not any(x["limit"] == value - 1 and x["state"] == "unresolved" for x in history)
    ):
      trial = phase(r, value - 1)
      if trial["state"] == "excluded":
        proof = trial["proof"]
        lo = verify(r, proof)
  except OverBudget:
    history.append(dict(state="skipped", reason="pattern_limit"))
  if lo > value:
    raise ValueError("Proof contradicted a feasible configuration")
  return dict(
    status="pass" if selected is not None else "fail" if lo > target else "indeterminate",
    plan=selected,
    value=value if selected is not None else None,
    found=history,
    lower=lo,
    exact=selected is not None and value == lo,
    base=original,
    certificate=proof,
  )
