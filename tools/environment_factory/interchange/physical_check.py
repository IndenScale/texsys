"""Count supported installations independently of matrix rows and the integer solver."""

from __future__ import annotations

from functools import lru_cache
from hashlib import sha256
from itertools import product
import json

APPROVED = {
  "racksteps": "sha256:fb4b787bdb9f67bcba19e43419f3579b368a92a55fba3cee4905930b43f3442f",
  "directbanks": "sha256:21d5bb63103f3ab3188997f78fc57e9a5f1ccaa4dbd6cacc2714016e338e4eb1",
}


def seal(obj):
  return (
    "sha256:"
    + sha256(
      json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()
  )


def check(ok, why):
  if not ok:
    raise ValueError(why)


def integer(obj, lo, hi):
  return type(obj) is int and lo <= obj <= hi


def describe(recipe):
  """No use of the filled coefficients to infer available space, local pin demand, timing or addressing."""
  family = recipe["family"]
  s = recipe["study"]
  check(family in APPROVED and seal([s["form"], s["terms"]]) == APPROVED[family], "Unexpected research conditions")
  o = recipe["observed"]
  if family == "racksteps":
    check(recipe["field"] == "aidc" and set(o) == {"rack", "device"}, "Invalid arrangement")
    rack = o["rack"]
    unit = o["device"]
    check(
      set(unit) == {"through", "parts_half_u", "gross_g"}
      and type(unit["through"]) is bool
      and integer(unit["parts_half_u"], 1, 120)
      and integer(unit["gross_g"], 1, 5_000_000),
      "Incomplete equipment",
    )
    check(
      set(rack) == {"height_u", "rack_width_in", "tare_g", "limit_g"}
      and integer(rack["rack_width_in"], 19, 19)
      and integer(rack["height_u"], 1, 80)
      and integer(rack["tare_g"], 1, 5_000_000)
      and integer(rack["limit_g"], rack["tare_g"] + 1, 5_000_000),
      "Incomplete rack",
    )
    limits = []
    rear = (9, 3, 6) if unit["through"] else (0, 0, 0)
    # Clear an uninterrupted interval at the bottom. Fill indivisible chassis in half-U order.
    for pos, (space, limit) in enumerate(zip((4, 6, 2), (175000, 260000, 370000), strict=True)):
      empty = rack["tare_g"] + 30000
      last = (rack["height_u"] - space - rear[pos]) * 2
      if last < 0 or empty > min(limit, rack["limit_g"]):
        limits.append(-1)
        continue
      population = 0
      while (
        population < 15
        and (population + 1) * unit["parts_half_u"] <= last
        and empty + (population + 1) * unit["gross_g"] <= min(limit, rack["limit_g"])
      ):
        population += 1
      limits.append(population)
    return (family, *limits)
  check(
    recipe["field"] == "keyboard"
    and set(o) == {"small", "large", "bodies"}
    and integer(o["small"], 1, 256)
    and integer(o["large"], o["small"], 256)
    and integer(o["bodies"], 1, 2),
    "Incomplete keyboard",
  )
  return (family, o["large"], o["bodies"])


def splits(total, bound):
  return tuple((a, b, total - a - b) for a in range(bound + 1) for b in range(bound + 1) if 0 <= total - a - b <= bound)


@lru_cache(maxsize=2)
def addresses(bus):
  """Assign distinct device addresses, trying all possible codings, and issue every wire octet."""
  sockets = ((0x20, 0x22, 0x23, 0x24), (0x20, 0x21, 0x22, 0x25, 0x26))[bus]

  def allocate(order, available):
    if not order:
      return ()
    for a in available:
      n = order[0]
      if n == 3 and a not in (0x22, 0x23):
        continue
      tail = allocate(order[1:], tuple(b for b in available if b != a))
      if tail is not None:
        # Address + write, command, repeated address + read, data with the final NACK.
        octets = (a * 2, 0x80 if n == 3 else 0, a * 2 + 1) + tuple(None for _ in range(n))
        return ((a, n, octets),) + tail
    return None

  result = {}
  for numbers in product(range(6), repeat=3):
    if sum(numbers) > len(sockets):
      continue
    order = tuple(size for size, n in zip((1, 2, 3), numbers, strict=True) for _ in range(n))
    assignments = allocate(order, sockets)
    if assignments is None:
      continue
    time = sum(sum(9 for _ in seq) + 4 for _, _, seq in assignments)
    if time > (205, 225)[bus]:
      continue
    result[numbers] = dict(capacity=sum(8 * n for a, n, seq in assignments), cycles=time, parts=assignments)
  return result


def price(family, plan):
  a, b, c, d, e, f = plan
  if family == "racksteps":
    return (8 * a + 14 * d) + (13 * b + 9 * e) + (19 * c + 17 * f)
  return (10 * a + 12 * d) + (17 * b + 18 * e) + (29 * c + 30 * f)


def possible(code, plan):
  family, *values = code
  if family == "racksteps":
    first = plan[:3]
    delta = plan[3:]
    if sum(first) != 15 or sum(delta) != 15:
      return False
    for before, increment, cap in zip(first, delta, values, strict=True):
      if before > 7 or before + increment > min(14, cap):
        return False
    return True
  n, bodies = values
  sides = [addresses(i).get(plan[3 * i : 3 * i + 3]) for i in (0, 1)]
  if None in sides:
    return False
  left, right = (x["capacity"] for x in sides)
  if bodies == 1:
    return left + right >= n
  high, low = (n + 1) // 2, n // 2
  return left >= max(high, low) and right >= max(high, low)


def calculate(recipe, candidate):
  if type(candidate) is not dict or set(candidate) != {"plan"}:
    return None
  plan = candidate["plan"]
  code = describe(recipe)
  if (
    type(plan) is not list
    or len(plan) != 6
    or any(not integer(n, 0, 15 if code[0] == "racksteps" else 5) for n in plan)
  ):
    return None
  return price(code[0], plan) if possible(code, tuple(plan)) else None


def alternatives(code):
  if code[0] == "racksteps":
    for a in splits(15, 7):
      for b in splits(15, 14):
        if possible(code, a + b):
          yield a + b
  else:
    for a in addresses(0):
      for b in addresses(1):
        if possible(code, a + b):
          yield a + b


def physical_digest(entries):
  h = sha256()
  for key, value in sorted(entries.items()):
    h.update(bytes(key))
    h.update(value.to_bytes(4, "big"))
  return "sha256:" + h.hexdigest()


@lru_cache(maxsize=2048)
def summary(code):
  values = {p: price(code[0], p) for p in alternatives(code)}
  if not values:
    return dict(feasible=0, minimum=None)
  low = min(values.values())
  return dict(
    feasible=len(values),
    minimum=low,
    ties=sum(v == low for v in values.values()),
    maximum=max(values.values()),
    classes=physical_digest(values),
    first=list(min(k for k, v in values.items() if v == low)),
    expensive=list(max(values, key=lambda k: (values[k], k))),
  )


def prove(recipe, ticket):
  info = summary(describe(recipe))
  check(info["feasible"] > 0 and seal(info) == seal(ticket), "Unproved physical choices")
  return info["minimum"]
