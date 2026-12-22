"""Small standalone arithmetic proof checker for an impossible UPS loading threshold."""

from __future__ import annotations
from collections import Counter
from math import gcd


def resources(r):
  if r["family"] != "reserve":
    raise ValueError("Expected an independent feed study")
  f, o = r["observed"], r["study"]
  if o["branches"] != 2:
    raise ValueError("Expected two paths")
  amounts = [v["count"] for v in f["racks"]]
  loads = [v["w"] for v in f["racks"]]
  inventory = Counter()
  for t in f["ups"]:
    inventory[t["va"]] += t["count"]
  return amounts, loads, inventory


def actual_limit(o, va, ppm):
  return min(va * o[k] * ppm // (100 * o["parts"]) for k in ("load_pf_pct", "rating_ratio_pct"))


def profit(cap, loads, qty, cost):
  """Exact bounded knapsack via binary grouping. It is safe to leave some capacity unused."""
  divisor = gcd(*loads)
  space = cap // divisor
  if space > 200000:
    raise ValueError("Power resolution outside proof budget")
  table = [0] * (space + 1)
  for w, n, unit in zip(loads, qty, cost, strict=True):
    step = w // divisor
    take = 1
    while n:
      k = min(take, n)
      volume = step * k
      price = unit * k
      for x in range(space, volume - 1, -1):
        table[x] = max(table[x], table[x - volume] + price)
      n -= k
      take *= 2
  return table[space]


def weighted(r, trial, prices):
  quantities, loads, stock = resources(r)
  if type(trial) is not int or not 0 <= trial <= r["study"]["parts"]:
    raise ValueError("Invalid loading")
  if not (
    type(prices) is list
    and len(prices) == len(quantities)
    and all(type(y) is int and 0 <= y <= 10**9 for y in prices)
    and any(prices)
  ):
    raise ValueError("Invalid weights")
  demand = 2 * sum(a * b for a, b in zip(quantities, prices, strict=True))
  available = 0
  claims = []
  for va, n in sorted(stock.items()):
    cap = actual_limit(r["study"], va, trial)
    best = profit(cap, loads, quantities, prices)
    claims.append(dict(va=va, count=n, limit_w=cap, maximum=best))
    available += n * best
  return dict(at=trial, prices=prices, stock=claims, available=available, required=demand)


def verify(r, witness):
  fresh = weighted(r, witness["at"], witness["prices"])
  if fresh != witness or fresh["required"] <= fresh["available"]:
    raise ValueError("Insufficient or corrupted capacity certificate")
  return fresh["at"] + 1
