"""A protected lower-bound certificate using monotone cuts, with no dependency on the active kernel or CP solver."""

from __future__ import annotations
from bisect import bisect_left
from functools import lru_cache
from texsys.evidence import canonical_json_digest as digest


def capacity(va, w, g):
  return 30 * min(w, va * 19 // 20), g // 1000


def calculate(rule, candidate):
  if type(candidate) is not dict or candidate.keys() != {"plan"}:
    return None
  x = candidate["plan"]
  f = rule["observed"]
  options = rule["study"]["options"]
  if type(x) is not list or len(x) != 8 or any(type(a) is not int for a in x):
    return None
  if not (1 <= x[0] <= len(f["coolers"]) and 1 <= x[1] <= 3):
    return None
  m0, c0 = f["reference"]
  *_, watts, index = f["coolers"][x[0] - 1]
  mass = 0
  sizes = []
  banks = []
  for a, b in zip(x[2::2], x[3::2], strict=True):
    if not (1 <= a <= len(options) and 1 <= b <= 48):
      return None
    size, cost = capacity(*options[a - 1])
    sizes.append(size)
    banks.append(size * b)
    mass += cost * b
  demand = f["stress_w"]
  flow = [12 * demand, 10 * demand, 8 * demand]
  i = x[1] - 1
  j = (i + 1) % 3
  k = (i + 2) % 3
  u, v, z = banks[i], banks[j], banks[k]
  a, b, c = flow[i], flow[j], flow[k]
  # Necessary cuts for the three IT edge groups. The maximum pump transfer is the minimum of the residual cuts.
  if u < c or v < b or z < max(b, c):
    return None
  limit = min(sizes[i], sizes[j], min(u, v) - a, min(u + v, u + z, v + z) - sum(flow), max(u - c, v - b))
  if limit < 30 * watts:
    return None
  return mass * c0 + m0 * index


@lru_cache(maxsize=8)
def zone(options):
  choices = sorted(
    (n * mass, n * power, i, n, power) for i, (power, mass) in enumerate(options, 1) for n in range(1, 49)
  )
  by_capacity = sorted(choices, key=lambda x: x[1])
  suffix = []
  for entry in reversed(by_capacity):
    suffix.append(entry if not suffix else min(entry, suffix[-1]))
  return choices, [x[1] for x in by_capacity], suffix[::-1]


@lru_cache(maxsize=2048)
def cheapest(options, watts, transfer):
  choices, sizes, suffix = zone(options)
  best = None
  witness = None
  need = watts * 30 + transfer
  if need > 2 * sizes[-1]:
    return None, None
  demand = (watts * 12, watts * 10, watts * 8)
  for link in range(3):
    j = (link + 1) % 3
    k = (link + 2) % 3
    a, b, c = demand[link], demand[j], demand[k]
    floor_a = max(a + transfer, c, need - sizes[-1])
    floor_b = max(a + transfer, b, need - sizes[-1])
    low = max(b, c, need - sizes[-1])
    left = [v for v in choices if v[1] >= floor_a and v[4] >= transfer]
    right = [v for v in choices if v[1] >= floor_b and v[4] >= transfer]
    if not left or not right or low > sizes[-1]:
      continue
    least = suffix[bisect_left(sizes, low)][0]
    for x in left:
      px, u, ma, na, _ = x
      if best is not None and px + right[0][0] + least >= best:
        break
      ymin = max(need - u, b + transfer if u < c + transfer else 0)
      for y in right:
        py, v, mb, nb, _ = y
        if best is not None and px + py + least >= best:
          break
        if v < ymin:
          continue
        zmin = max(low, need - min(u, v))
        if zmin > sizes[-1]:
          continue
        pz, _, mc, nc, _ = suffix[bisect_left(sizes, zmin)]
        if best is None or px + py + pz < best:
          best = px + py + pz
          pairs = [None] * 3
          pairs[link] = (ma, na)
          pairs[j] = (mb, nb)
          pairs[k] = (mc, nc)
          witness = (link + 1, *(entry for pair in pairs for entry in pair))
  return best, witness


@lru_cache(maxsize=256)
def optimum(options, stress, rows, reference):
  electrical, cold = reference
  if cheapest(options, stress, 0)[0] != electrical or min(t[-1] for t in rows) != cold:
    raise ValueError("Invalid subsystem minimum")
  # A smaller auxiliary with no higher thermal index admits every electrical installation its dominated point admits.
  steps = sorted((p, c, i) for i, (_, _, _, p, c) in enumerate(rows, 1))
  prior = None
  result = None
  tested = 0
  for p, c, i in steps:
    if prior is not None and c >= prior:
      continue
    prior = c
    money, plan = cheapest(options, stress, 30 * p)
    tested += 1
    if money is None:
      break
    item = (electrical * c + cold * money, (i, *plan))
    if result is None or item < result:
      result = item
  return result, tested


def solve(rule):
  f = rule["observed"]
  options = tuple(capacity(*r) for r in rule["study"]["options"])
  opt, count = optimum(options, f["stress_w"], tuple(map(tuple, f["coolers"])), tuple(f["reference"]))
  candidate = None if opt is None else dict(plan=list(opt[1]))
  return dict(
    value=None if opt is None else opt[0], tested=count, witness=digest(candidate), contract=digest(rule)
  ), candidate


def prove(rule, ticket):
  ref, answer = solve(rule)
  if answer is None or digest(ticket) != digest(ref) or calculate(rule, answer) != ref["value"]:
    raise ValueError("Invalid common supply certificate")
  return ref["value"]
