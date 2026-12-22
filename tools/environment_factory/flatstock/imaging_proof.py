"""Protected solver. Construct the feasible stopping sets, then prove the minimum cycle time."""

from functools import lru_cache
from texsys.evidence import canonical_json_digest as fingerprint


def inside(box, p, o):
  # Check the four bounds against the intersection of all shifted usable rectangles.
  for i in (0, 1):
    lower = 2 * (p[i] + o["offset_um"] + o["border_um"]) - o["field_um"][i]
    upper = 2 * (p[i] - o["offset_um"] - o["border_um"]) + o["field_um"][i]
    if not lower <= 2 * box[i] < 2 * box[i + 2] <= upper:
      return False
  return True


def choices(r):
  o = r["study"]
  return [tuple(i for i, p in enumerate(o["stops_um"]) if inside(b, p, o)) for b in r["observed"]["boxes"]]


def axis(d, o):
  # Binary search the first integer time for which the maximum reachable distance suffices.
  if not d:
    return 0
  a, v = o["accel_um_s2"], o["speed_um_s"]

  def possible(t):
    if a * t <= 2000 * v:
      return a * t * t >= 4000000 * d
    return a * v * t >= 1000 * (a * d + v * v)

  low, high = 0, 1
  while not possible(high):
    high *= 2
  while high - low > 1:
    pivot = (low + high) // 2
    if possible(pivot):
      high = pivot
    else:
      low = pivot
  return high


def costs(o):
  pts = [*o["stops_um"], o["home_um"]]

  @lru_cache(None)
  def elapsed(d):
    return axis(d, o)

  result = [[max(elapsed(abs(x - u)), elapsed(abs(y - v))) for x, y in pts] for u, v in pts]
  for k, via in enumerate(result):
    for row in result:
      if any(d > row[k] + via[j] for j, d in enumerate(row)):
        raise ValueError("Shortcuts unavailable")
  return result


def calculate(r, doc):
  if type(doc) is not dict or set(doc) != {"plan"}:
    return None
  ids = doc["plan"]
  o = r["study"]
  if (
    type(ids) is not list
    or not 1 <= len(ids) <= o["capacity"]
    or any(type(n) is not int or n not in range(len(o["stops_um"])) for n in ids)
    or len(set(ids)) != len(ids)
  ):
    return None
  if any(set(ids).isdisjoint(options) for options in choices(r)):
    return None
  t = costs(o)
  return sum(t[a][b] for a, b in zip([-1, *ids], [*ids, -1], strict=True)) + o["exposure_ms"] * len(ids)


def simplify(groups):
  required = []
  for targets in sorted(set(map(frozenset, groups)), key=lambda t: (len(t), sorted(t))):
    if not any(existing <= targets for existing in required):
      required.append(targets)
  return [sorted(v) for v in required]


def bits(indices):
  return sum(1 << i for i in indices)


def expand(mask):
  return tuple(j for j in range(mask.bit_length()) if mask >> j & 1)


def covers(r):
  # After each target retain precisely the inclusion-minimal covers for the prefix.
  values = {0}
  limit = r["study"]["capacity"]
  for c in simplify(choices(r)):
    m = bits(c)
    next_values = set()
    for x in values:
      if m & x:
        next_values.add(x)
      elif x.bit_count() < limit:
        next_values.update(x | (1 << j) for j in c)
    values = set()
    for x in sorted(next_values, key=int.bit_count):
      y = x
      while y:
        y = (y - 1) & x
        if y in values:
          break
      if y not in values:
        values.add(x)
    if not values:
      break
  return sorted(values)


def solve(r):
  o = r["study"]
  t = costs(o)
  sets = covers(r)
  if not sets:
    return None, None

  @lru_cache(None)
  def best(mask, last):
    if not mask:
      return t[-1][last], (last,)
    return min(
      (prefix + t[k][last], order + (last,)) for k in expand(mask) for prefix, order in [best(mask ^ (1 << k), k)]
    )

  tours = []
  for mask in sets:
    ends = []
    for end in expand(mask):
      cost, plan = best(mask ^ (1 << end), end)
      ends.append((cost + t[end][-1] + len(plan) * o["exposure_ms"], plan))
    tours.append(min(ends))
  value, plan = min(tours)
  receipt = dict(
    value=value,
    sets=len(sets),
    smallest=min(v.bit_count() for v in sets),
    largest=max(v.bit_count() for v in sets),
    solutions=fingerprint(sets),
    timing=fingerprint(t),
    objectives=fingerprint([z for z, _ in tours]),
  )
  return receipt, dict(plan=list(plan))


def prove(recipe, proof):
  fresh, _ = solve(recipe)
  if fresh is None or fingerprint(fresh) != fingerprint(proof):
    raise ValueError("Stale feasibility or cycle proof")
  return fresh["value"]
