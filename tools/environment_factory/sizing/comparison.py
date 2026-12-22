"""Independent inventory and contingency calculations. Does not import TexSys, its linear rows or OR-Tools."""

from __future__ import annotations
from fractions import Fraction
from itertools import product
from math import ceil, gcd, prod


def calculate(r, candidate):
  if type(candidate) is not dict or set(candidate) != {"plan"}:
    return None
  plan = candidate["plan"]
  if type(plan) is not list or any(
    type(row) is not list or any(type(k) is not int or k < 0 for k in row) for row in plan
  ):
    return None
  f, o = r["observed"], r["study"]
  if r["family"] == "recovery":
    catalog = f["equipment"]
    if len(plan) != 1 or len(plan[0]) != len(catalog) or max(plan[0]) > o["max_per_type"]:
      return None
    installed = [s for n, s in zip(plan[0], catalog, strict=True) for _ in range(n)]
    if len(installed) < 2:
      return None
    watts = [device["kw"] * 1000 for device in installed]
    # Lose the largest installed contribution. Check using Wh against the exact target.
    delivered = (sum(watts) - max(watts)) * o["concurrent_hours"]
    required = Fraction(1000 * f["target_kj"], 3600)
    if delivered < required:
      return None
    return sum(x["depth_mm"] * x["width_mm"] for x in installed)
  if r["family"] != "reserve":
    raise ValueError("Unsupported model")
  ratings = [entry["va"] for entry in f["ups"] for _ in range(entry["count"])]
  sizes = [v["w"] for v in f["racks"]]
  labels = [v["count"] for v in f["racks"]]
  n = len(sizes)
  if len(plan) != len(ratings) or any(len(row) != 2 * n for row in plan):
    return None
  if any(any(row[:n]) and any(row[n:]) for row in plan):
    return None
  if list(map(sum, zip(*plan, strict=True))) != 2 * labels:
    return None
  highest = 0
  for i, row in enumerate(plan):
    power = sum(v * w for v, w in zip(row, sizes * 2, strict=True))
    apparent = Fraction(power * 100, o["load_pf_pct"])
    active_limit = Fraction(ratings[i] * o["rating_ratio_pct"], 100)
    if apparent > ratings[i] or power > active_limit:
      return None
    highest = max(highest, power / active_limit, apparent / ratings[i])
  return ceil(highest * o["parts"])


def frontier(r):
  bounds = [range(r["study"]["max_per_type"] + 1)] * len(r["observed"]["equipment"])
  if prod(map(len, bounds)) > 100000:
    raise ValueError("Enumeration limit")
  return [(list(x), cost) for x in product(*bounds) if (cost := calculate(r, {"plan": [list(x)]})) is not None]


def limits(r):
  """Every subset of tiers must fit twice. Per-UPS load is a multiple of that subset's watt gcd."""
  f, o = r["observed"], r["study"]
  racks = f["racks"]
  cases = []
  for selector in product((True, False), repeat=len(racks)):
    if not any(selector):
      continue
    tiers = [a for a, b in zip(racks, selector, strict=True) if b]
    quantum = gcd(*(v["w"] for v in tiers))
    demand = 2 * sum(x["w"] * x["count"] for x in tiers)

    def available(z, q=quantum):
      return sum(
        u["count"] * q * (u["va"] * min(o["rating_ratio_pct"], o["load_pf_pct"]) * z // (100 * q * o["parts"]))
        for u in f["ups"]
      )

    lo, hi = 0, o["parts"] + 1
    while hi - lo > 1:
      mid = (lo + hi) // 2
      if available(mid) >= demand:
        hi = mid
      else:
        lo = mid
    cases.append(
      dict(
        lower=hi,
        tiers=[i for i, b in enumerate(selector) if b],
        step_w=quantum,
        demand_w=demand,
        at_previous_w=available(lo),
      )
    )
  return max(cases, key=lambda a: a["lower"])
