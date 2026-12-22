"""Replayable finite lower bound. The second layout must meet both componentwise residual demands."""

from functools import lru_cache
from texsys.evidence import canonical_json_digest as pin


def calculate(rule, choice):
  if type(choice) is not dict or set(choice) != {"plan"}:
    return None
  f, t = rule["observed"], rule["study"]
  v = choice["plan"]
  if type(v) is not list or len(v) != 6 or any(type(n) is not int or n < 0 for n in v):
    return None
  items = []
  for n, x, y in (v[:3], v[3:]):
    if n == 0 or n > t["max_copies"] or not 1 <= x + y <= t["outlets"]:
      return None
    if sum(k * w for k, w in zip([x, y], f["draw_w"], strict=True)) > f["budget_w"]:
      return None
    items.extend([(x, y)] * n)
  for values, target in zip(zip(*items, strict=True), t["after_loss"], strict=True):
    if sum(values) - max(values) < target:
      return None
  return len(items)


def parameters(rule):
  t, f = rule["study"], rule["observed"]
  return (f["budget_w"], *f["draw_w"], *t["after_loss"], t["outlets"], t["max_copies"])


def div(n, d):
  return max(0, (n + d - 1) // d)


def residual(qty, capacity, first, other):
  # Remove one copy of either layout, imposing the tighter remaining lower bound.
  x = div(qty - (first - 1) * capacity, other)
  if other == 1:
    return x if first * capacity >= qty else None
  return max(x, div(qty - first * capacity, other - 1))


@lru_cache(maxsize=1024)
def optimum(w, p, q, a, b, outlets, limit):
  if w < max(p, q):
    return None, None, None, 0
  first = 1 + max(div(a * p + b * q, w), div(a + b, outlets))
  examined = 0
  # Identical cabinets within a layout. Raising one population never damages service under loss.
  frontier = [(x, min(outlets - x, (w - p * x) // q)) for x in range(min(outlets, w // p) + 1)]
  for k in range(first, 2 * limit + 1):
    for n in range(max(1, k - limit), k // 2 + 1):
      m = k - n
      for x, y in frontier:
        if x + y == 0:
          continue
        examined += 1
        u = residual(a, x, n, m)
        v = residual(b, y, n, m)
        if u is None or v is None:
          continue
        if not u + v:
          v = 1
        if u + v <= outlets and u * p + v * q <= w:
          return k, (n, x, y, m, u, v), first, examined
  return None, None, first, examined


def solve(rule):
  best, row, start, trials = optimum(*parameters(rule))
  candidate = dict(plan=list(row)) if row else None
  return dict(rule=pin(rule), value=best, start=start, trials=trials, witness=pin(candidate)), candidate


def prove(rule, certificate):
  truth, choice = solve(rule)
  if not choice or pin(truth) != pin(certificate) or calculate(rule, choice) != truth["value"]:
    raise ValueError("Unconfirmed cabinet bound")
  return truth["value"]
