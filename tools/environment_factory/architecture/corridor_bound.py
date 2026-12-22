"""Independent upper capacities and exact minimum via the three-bank transportation cuts."""

from __future__ import annotations
from decimal import Decimal
from functools import lru_cache
from itertools import product
from texsys.evidence import canonical_json_digest as digest


def choices(terms):
  area_rate = Decimal(terms["maximum_fill"][0]) / Decimal(terms["maximum_fill"][1])
  radius = Decimal(terms["diameter_um"] + terms["diameter_tolerance_um"]) / 2000
  face = Decimal("3.14159265358979323846264338") * radius**2
  result = [(0, 0)]
  for copies in terms["stacks"]:
    for width, height, rating, rate in terms["sections"]:
      by_mass = rating // terms["linear_mass_g_m"]
      by_area = int(area_rate * width * height / face)
      result.append((copies * min(by_mass, by_area), copies * rate))
  return result


def calculate(rule, candidate):
  if type(candidate) is not dict or set(candidate) != {"plan"}:
    return None
  plan = candidate["plan"]
  demands = rule["observed"]["populations"]
  options = choices(rule["study"])
  if (
    type(plan) is not list
    or len(plan) != len(demands) + 1
    or any(
      type(row) is not list or len(row) != 3 or any(type(n) is not int or n < 0 or n > 100000 for n in row)
      for row in plan
    )
  ):
    return None
  styles = plan[0]
  if max(styles) >= len(options):
    return None
  for (_, q), row in zip(demands, plan[1:], strict=True):
    if sum(row) != q or 2 * max(row) > q:
      return None
  total = 0
  for lane, cost, traces in zip(styles, rule["study"]["lengths_m"], zip(*plan[1:], strict=True), strict=True):
    volume = sum(traces)
    size, price = options[lane]
    if volume > size:
      return None
    total += cost * (price + volume * rule["study"]["cable_charge_per_m"])
  return total


def cheapest(items, limits, lengths, unit_price):
  # The subsets of three banks reduce to singleton and complement-of-singleton cuts.
  required = sum(items)
  low = sum(d % 2 for d in items)
  high = sum(d // 2 for d in items)
  caps = [min(high, x) for x in limits]
  if min(caps) < low or sum(caps) < required:
    return None
  quantity = [low] * 3
  remaining = required - 3 * low
  for i in sorted(range(3), key=lambda k: lengths[k]):
    take = min(caps[i] - low, remaining)
    quantity[i] += take
    remaining -= take
  if remaining:
    raise ValueError("Transportation bound")
  return sum(a * b * unit_price for a, b in zip(quantity, lengths, strict=True))


@lru_cache(maxsize=64)
def search(demands, lengths, options, unit_charge):
  best = 0
  ways = 0
  ties = 0
  for triple in product(options, repeat=3):
    capacities, fees = zip(*triple, strict=True)
    flow = cheapest(demands, capacities, lengths, unit_charge)
    if flow is None:
      continue
    ways += 1
    cost = flow + sum(a * b for a, b in zip(fees, lengths, strict=True))
    if not best or cost < best:
      best = cost
      ties = 1
    elif best == cost:
      ties += 1
  return best, ways, ties


def certificate(rule):
  terms = rule["study"]
  demand = tuple(q for _, q in rule["observed"]["populations"])
  limits = choices(terms)
  cost, count, ties = search(demand, tuple(terms["lengths_m"]), tuple(limits), terms["cable_charge_per_m"])
  return dict(
    value=cost,
    feasible_banks=count,
    best_banks=ties,
    considered=len(limits) ** 3,
    limits=digest(limits),
    lots=digest(demand),
  )


def prove(rule, proof):
  exact = certificate(rule)
  if exact["value"] <= 0 or digest(exact) != digest(proof):
    raise ValueError("Unsupported transportation lower bound")
  return exact["value"]
