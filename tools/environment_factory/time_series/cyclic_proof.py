"""Finite proof via an associative summary of admissible contiguous increments, including the period seam."""

from functools import lru_cache
from itertools import product
from texsys.evidence import canonical_json_digest as fingerprint

# (sum, maximum prefix, maximum suffix, maximum subarray) with the empty interval allowed.
EMPTY = (0, 0, 0, 0)


def combine(a, b):
  t, p, s, m = a
  u, q, r, n = b
  return t + u, max(p, t + q), max(r, s + u), max(m, n, s + q)


def profile(duties, available, buffer, seconds):
  out = EMPTY
  maximum = 0
  for d in duties:
    v = d - available
    maximum = max(maximum, v)
    delta = seconds * max(10 * v, 9 * v, -9 * buffer)
    u = max(0, delta)
    out = combine(out, (delta, u, u, u))
  return out, maximum <= buffer


def judge(r, plan):
  if type(plan) is not list or len(plan) != 8 or any(type(k) is not int for k in plan):
    return None
  n, b, *states = plan
  if n not in range(3, 10) or b not in range(9) or any(s not in (0, 1) for s in states):
    return None
  s = r["study"]
  f = r["observed"]
  p = s["rating_w"]
  dt = f["step_s"]
  excess = []
  for i, duty in enumerate(f["duty_w"]):
    z = duty - p * (n - 2 + states[(i * dt) // 3600])
    if 2 * z > b * p:
      return None
    excess.append(dt * max(10 * z, 9 * z, -(9 * b * p // 2)))
  if sum(excess) > 0:
    return None
  # Cyclic maximum via prefix envelope of a doubled stream.
  prefix = 0
  low = 0
  for x in excess * 2:
    prefix += x
    low = min(low, prefix)
    if prefix - low > 9000 * p * b:
      return None
  return 110 * n + 18 * b + sum(q for q, on in zip(s["hourly_cost"], states, strict=True) if on)


def calculate(r, candidate):
  if type(candidate) is not dict or set(candidate) != {"plan"}:
    return None
  return judge(r, candidate["plan"])


@lru_cache(maxsize=32)
def grid(duty, dt, p, fees):
  width = 3600 // dt
  patterns = list(product(range(2), repeat=6))
  total = sum(duty)
  solutions = []
  classes = []
  omitted = dict(average=0, rate=0, seam=0, empty=0, loss=0, stock=0)
  witnesses = {}
  for n, b in product(range(3, 10), range(9)):
    table = {}
    for hour, on in product(range(6), range(2)):
      samples = duty[hour * width : (hour + 1) * width]
      v = (n - 2 + on) * p
      part, ok = profile(samples, v, b * p // 2, dt)
      ideal = sum(max(x - v, -b * p // 2) * dt * 10 for x in samples)
      table[hour, on] = part, ok, ideal
    feasible = 0
    for k, states in enumerate(patterns):
      period = EMPTY
      rate = True
      ideal = 0
      for hi, mode in enumerate(states):
        part, bounded, change = table[hi, mode]
        period = combine(period, part)
        rate &= bounded
        ideal += change
      cap = 9000 * p * b
      t, pre, suf, largest = period
      closed = t <= 0
      inside = largest <= cap
      seam = pre + suf <= cap
      price = 110 * n + 18 * b + sum(c for m, c in zip(states, fees, strict=True) if m)
      item = (price, n, b, *states)
      if closed and inside and seam and rate:
        feasible |= 1 << k
        solutions.append(item)
        continue
      errors = {
        "average": total <= width * (6 * (n - 2) + sum(states)) * p,
        "rate": closed and inside and seam and not rate,
        "seam": closed and inside and not seam and rate,
        "empty": inside and rate,
        "loss": not closed and ideal <= 0 and rate and inside,
        "stock": closed and rate,
      }
      for name, triggered in errors.items():
        if triggered:
          omitted[name] += 1
          witnesses[name] = min(item, witnesses.get(name, item))
    classes.append(format(feasible, "016x"))
  return tuple(sorted(solutions)), tuple(classes), tuple(sorted(omitted.items())), tuple(sorted(witnesses.items()))


def enumerate_all(r):
  o = r["study"]
  f = r["observed"]
  return grid(tuple(f["duty_w"]), f["step_s"], o["rating_w"], tuple(o["hourly_cost"]))


def solve(r):
  feasible, classes, _, _ = enumerate_all(r)
  if not feasible:
    return None, None
  return dict(
    value=feasible[0][0],
    feasible=len(feasible),
    optimal=sum(v[0] == feasible[0][0] for v in feasible),
    masks=list(classes),
  ), dict(plan=list(feasible[0][1:]))


def prove(r, ticket):
  best, reference = solve(r)
  if not best or fingerprint(best) != fingerprint(ticket) or calculate(r, reference) != best["value"]:
    raise ValueError("Unproved periodic optimum")
  return best["value"]
