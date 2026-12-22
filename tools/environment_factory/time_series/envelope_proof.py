"""Private exact accepted-set proof. An hour is an affine increment with a reset floor and a peak."""

from itertools import product, accumulate
from functools import lru_cache
from texsys.evidence import canonical_json_digest as fingerprint


def calculate(r, candidate):
  if type(candidate) is not dict or candidate.keys() != {"plan"}:
    return None
  x = candidate["plan"]
  if type(x) is not list or len(x) != 8 or any(type(a) is not int for a in x):
    return None
  n, b, *modes = x
  if n not in range(3, 10) or b not in range(9) or not set(modes) <= {0, 1}:
    return None
  dt = r["observed"]["step_s"]
  p = r["study"]["rating_w"]
  for vector in r["observed"]["scenarios"]:
    v = [w - p * (n - 2 + modes[i * dt // 3600]) for i, w in enumerate(vector)]
    if 2 * max(v) > b * p:
      return None
    step = [max(10 * d, 9 * d, -9 * b * p // 2) * dt for d in v]
    if sum(step) > 0:
      return None
    lo = 0
    for level in accumulate(step + step):
      lo = min(lo, level)
      if level - lo > 9000 * b * p:
        return None
  return 110 * n + 18 * b + sum(a * c for a, c in zip(modes, r["study"]["hourly_cost"], strict=True))


def block(load, service, rate, dt):
  if max(load) > service + rate:
    return None
  # From initial charge x >= 0 the final state is max(floor,x+net) and the maximum
  # is max(inside,x+prefix). Hence all possible starts can be tested without guessing.
  stream = [dt * max(10 * (v - service), 9 * (v - service), -9 * rate) for v in load]
  prefix = list(accumulate(stream, initial=0))
  bottom = list(accumulate(prefix, min))
  net = prefix[-1]
  return net, net - bottom[-1], max(prefix), max(a - b for a, b in zip(prefix, bottom, strict=True))


def valid(route, storage):
  if any(q is None for q in route):
    return False
  net = sum(q[0] for q in route)
  if net > 0:
    return False
  # A cyclic profile starts at the largest nonnegative sum over any suffix.
  start = 0
  suffix = 0
  for delta, floor, _, _ in reversed(route):
    start = max(start, suffix + floor)
    suffix += delta
  level = start
  for delta, floor, peak, inside in route:
    if max(level + peak, inside) > storage:
      return False
    level = max(floor, level + delta)
  return level == start


@lru_cache(maxsize=32)
def population(vectors, seconds, p, fees):
  width = 3600 // seconds
  modes = list(product((0, 1), repeat=6))
  feasible = []
  masks = []
  for n, b in product(range(3, 10), range(9)):
    live = list(range(64))
    for wave in vectors:
      hourly = [
        [block(wave[h * width : (h + 1) * width], (n - 2 + s) * p, b * p // 2, seconds) for s in (0, 1)]
        for h in range(6)
      ]
      live = [k for k in live if valid([hourly[h][q] for h, q in enumerate(modes[k])], 9000 * b * p)]
      if not live:
        break
    mask = 0
    for k in live:
      price = 110 * n + 18 * b + sum(q for q, on in zip(fees, modes[k], strict=True) if on)
      feasible.append((price, n, b, *modes[k]))
      mask |= 1 << k
    masks.append(format(mask, "016x"))
  return tuple(sorted(feasible)), tuple(masks)


def feasible(r):
  f = r["observed"]
  return population(
    tuple(map(tuple, f["scenarios"])), f["step_s"], r["study"]["rating_w"], tuple(r["study"]["hourly_cost"])
  )


def solve(r):
  solutions, masks = feasible(r)
  if not solutions:
    raise ValueError("No common solution")
  best = solutions[0][0]
  return dict(
    value=best, feasible=len(solutions), optimal=sum(k[0] == best for k in solutions), masks=list(masks)
  ), dict(plan=list(solutions[0][1:]))


def prove(r, ticket):
  expected, witness = solve(r)
  if fingerprint(expected) != fingerprint(ticket) or calculate(r, witness) != ticket["value"]:
    raise ValueError("No proof of the common optimum")
  return expected["value"]
