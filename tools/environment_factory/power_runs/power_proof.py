"""Independent cyclic interval inequalities. No solver or caller-supplied score is trusted."""

from __future__ import annotations
from functools import lru_cache
from itertools import product
from texsys.evidence import canonical_json_digest as fingerprint

BIT = tuple(product((0, 1), repeat=6))


def freeze_trajectory(wave):
  def expand(x):
    if type(x) is int:
      inc = max(x, 0)
      return (x, inc, inc, inc)
    return tuple(x)

  return (
    wave["quantum"],
    tuple((peak, tuple(tuple(expand(c) for c in options) for options in stage)) for peak, stage in wave["phases"]),
  )


def segment(phase, rate, setting, b):
  peak, rows = phase
  if 2 * peak > (2 * setting + b) * rate:
    return None
  curve = rows[setting - 1]
  return curve[b] if len(curve) > b else curve[-1]


def closed(parts, capacity):
  if None in parts:
    return False
  net = sum(i[0] for i in parts)
  if net > 0:
    return False
  # Every circular interval either lies inside one phase, or is a suffix
  # followed by zero or more complete phases and one prefix.
  for i, (_, _, head, inner) in enumerate(parts):
    if inner > capacity:
      return False
    for j in range(i - 1, i - 7, -1):
      before = parts[j]
      if before[1] + head > capacity:
        return False
      head += before[0]
  return True


def possible(pulses, n, b, settings, p, limit):
  for scale, period in pulses:
    parts = [segment(term, p, n - 2 + s, b) for term, s in zip(period, settings, strict=True)]
    if not closed(parts, limit * b // scale):
      return False
  return True


def calculate(r, candidate):
  if type(candidate) is not dict or set(candidate) != {"plan"}:
    return None
  x = candidate["plan"]
  if type(x) is not list or len(x) != 8 or any(type(i) is not int for i in x):
    return None
  n, b, *settings = x
  if n not in range(3, 10) or b not in range(9) or set(settings) - {0, 1}:
    return None
  o = r["study"]
  rating = o["rating_mw"]
  pulses = (freeze_trajectory(w) for w in r["observed"]["waves"])
  if not possible(pulses, n, b, settings, rating, 60000 * o["capacity_s"] * rating):
    return None
  return 110 * n + 18 * b + sum(v * f for v, f in zip(settings, o["hourly_cost"], strict=True))


@lru_cache(maxsize=48)
def allowed(pulses, p, duration, fees):
  masks = []
  feasible = []
  for n, b in product(range(3, 10), range(9)):
    choices = set(range(64))
    for scale, period in pulses:
      cap = 60000 * duration * p * b // scale
      options = [(segment(term, p, n - 2, b), segment(term, p, n - 1, b)) for term in period]
      choices = {i for i in choices if closed([term[t] for term, t in zip(options, BIT[i], strict=True)], cap)}
      if not choices:
        break
    mask = 0
    for k in choices:
      price = 110 * n + 18 * b + sum(charge for charge, on in zip(fees, BIT[k], strict=True) if on)
      feasible.append((price, n, b, *BIT[k]))
      mask |= 1 << k
    masks.append(format(mask, "016x"))
  return tuple(sorted(feasible)), tuple(masks)


def feasible(r):
  o = r["study"]
  curves = tuple(freeze_trajectory(wave) for wave in r["observed"]["waves"])
  return allowed(curves, o["rating_mw"], o["capacity_s"], tuple(o["hourly_cost"]))


def solve(r):
  rows, masks = feasible(r)
  if not rows:
    raise ValueError("No feasible schedule")
  cost = rows[0][0]
  return dict(value=cost, feasible=len(rows), optimal=sum(v[0] == cost for v in rows), masks=list(masks)), dict(
    plan=list(rows[0][1:])
  )


def prove(r, ticket):
  expected, witness = solve(r)
  if fingerprint(expected) != fingerprint(ticket) or calculate(r, witness) != expected["value"]:
    raise ValueError("Invalid optimality proof")
  return expected["value"]
