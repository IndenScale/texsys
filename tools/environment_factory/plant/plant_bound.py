"""Private exhaustive certificate of the finite two-bank reserve study, using integer products only."""

from __future__ import annotations

from functools import lru_cache
from hashlib import sha256
from struct import Struct
from texsys.evidence import canonical_json_digest as pin

PACK = Struct("<5BQ")


def dispatch(load, item, n):
  if n <= 0:
    return None
  _, water, reject, a, b, c, *points = item
  loop = (water * 160 + 685) // 686
  sink = (reject * 120 + 685) // 686
  q = load + loop * n
  if 1000 * q > n * water * 4160 * 11:
    return None
  draws = []
  for headroom, (lo, hi, p) in zip((1311, 756), (points[:3], points[3:]), strict=True):
    d = n * hi
    if q > d or n * (lo - (water * 1600) // 7007) > load:
      return None
    numerator = n * p * ((q * c + d * b) * q + a * d * d)
    drive = -(-numerator // ((10000 * d) ** 2))
    watt = drive + n * (loop + sink)
    if drive <= 0 or (load + watt) * 100000 > n * reject * 4160 * headroom:
      return None
    draws.append(watt)
  return tuple(draws)


@lru_cache(maxsize=256)
def bank(load, pool):
  if load == 0:
    return {(0, 0): ((0, 0), (0, 0), 0)}
  accepted = {}
  for i, t in enumerate(pool, 1):
    loss = None
    for n in range(1, 49):
      healthy = dispatch(load, t, n)
      if healthy is not None:
        accepted[i, n] = (healthy, loss, 50000 + t[0] // 5)
      loss = healthy
  return accepted


def price(a, b, na, nb, ma, mb, reserve, limit):
  if reserve not in (0, 1, 2, 3, 4) or (reserve == 4 and (ma == 0 or ma != mb)):
    return None
  guard = 3 if reserve == 4 else reserve
  spare_a, spare_b = guard & 1, guard >> 1
  if (not ma and spare_a) or (not mb and spare_b):
    return None
  run_a, loss_a, cost_a = a
  run_b, loss_b, cost_b = b
  if spare_a:
    loss_a = run_a
  if spare_b:
    loss_b = run_b
  if loss_a is None or loss_b is None:
    return None
  peak = max(
    run_a[0] + max(run_b[0], loss_b[0]),
    run_a[1] + max(run_b[1], loss_b[1]),
    loss_a[0] + run_b[0],
    loss_a[1] + run_b[1],
  )
  if peak > limit:
    return None
  return peak * 3 + cost_a * (na + spare_a) + cost_b * (nb + spare_b - (reserve == 4))


def inputs(rule):
  return tuple(1000 * x for x in rule["observed"]["design_kw"]), tuple(map(tuple, rule["study"]["options"]))


def calculate(rule, candidate):
  if type(candidate) is not dict or candidate.keys() != {"plan"}:
    return None
  p = candidate["plan"]
  if type(p) is not list or len(p) != 5 or any(type(n) is not int for n in p):
    return None
  i, n, j, m, r = p
  (x, y), pool = inputs(rule)
  a, b = bank(x, pool).get((i, n)), bank(y, pool).get((j, m))
  if a is None or b is None:
    return None
  return price(a, b, n, m, i, j, r, 27 * (x + y) // 100)


def feasible(duty, pool):
  x, y = duty
  cap = 27 * (x + y) // 100
  left, right = bank(x, pool), bank(y, pool)
  for (i, n), a in left.items():
    for (j, m), b in right.items():
      for r in range(5 if i == j else 4):
        v = price(a, b, n, m, i, j, r, cap)
        if v is not None:
          yield (i, n, j, m, r), v


@lru_cache(maxsize=256)
def optimum(duty, pool):
  seal = sha256()
  count = 0
  ties = 0
  best = None
  witness = None
  for choice, value in feasible(duty, pool):
    seal.update(PACK.pack(*choice, value))
    count += 1
    if best is None or value < best:
      best = value
      witness = choice
      ties = 1
    elif best == value:
      ties += 1
  return best, witness, count, ties, "sha256:" + seal.hexdigest()


def solve(rule):
  value, p, count, ties, form = optimum(*inputs(rule))
  answer = None if p is None else dict(plan=list(p))
  return dict(value=value, choices=count, ties=ties, form=form, witness=pin(answer), contract=pin(rule)), answer


def prove(rule, ticket):
  truth, answer = solve(rule)
  if not answer or pin(ticket) != pin(truth) or calculate(rule, answer) != truth["value"]:
    raise ValueError("Unattained plant index or changed evidence")
  return truth["value"]
