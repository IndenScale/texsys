"""One-shot engineering strategies. Only unprivileged task fields or literal plans enter here."""

from math import ceil
from fractions import Fraction
from time import process_time

CONSTANTS = {
  "clearcut": {"blind": (0, 0, -34, 514, 352), "common": (0, 0, -20, 300, 210)},
  "auxiliary": {"blind": (1, 1, 4, 48, 4, 48, 4, 48), "common": (256, 1, 2, 8, 2, 8, 2, 8)},
}


def fixed(family, label):
  return list(CONSTANTS[family][label])


def span(obs, axis, turn, offset):
  j = axis ^ (turn & 1)
  a, b = obs["inset_um"][axis], obs["inset_um"][j]
  s, t = obs["frame"][axis] * 5000, obs["frame"][j] * 5000
  delta = offset * 5000
  extent = max(s - a, delta + t - b) - min(a, delta + b)
  return max(50, (extent + 14100 + 999) // 1000)


def tighten(obs, q, x, y):
  return [q, x, y, span(obs, 0, q, x), span(obs, 1, q, y)]


def simple_layout(rule):
  f = rule["observed"]
  x, y = f["frame"]
  p = [tighten(f, 0, x, 0), tighten(f, 0, 0, y)]
  return min(p, key=lambda v: (min(v[3:]) > 420 or max(v[3:]) > 580, v[3] * v[4], v))


def scan_axes(rule):
  f = rule["observed"]
  best = None
  for q, table in enumerate(f["forbidden"]):
    blocked = set()
    for lo, hi, *runs in table:
      for left, right in zip(runs[::2], runs[1::2], strict=True):
        if lo <= 0 <= hi:
          blocked.update((x, 0) for x in range(max(-116, left), min(116, right) + 1))
        if left <= 0 <= right:
          blocked.update((0, y) for y in range(max(-116, lo), min(116, hi) + 1))
    for i in range(-116, 117):
      for x, y in ((i, 0), (0, i)):
        if (x, y) in blocked:
          continue
        v = tighten(f, q, x, y)
        if min(v[3:]) <= 420 and max(v[3:]) <= 580:
          candidate = (v[3] * v[4], v)
          if best is None or candidate < best:
            best = candidate
  return best[1] if best is not None else simple_layout(rule)


def symmetric(rule, *, pumps):
  f = rule["observed"]
  o = rule["study"]["options"]
  stress = f["stress_w"]
  curves = f["coolers"]
  m0, c0 = f["reference"]
  cheapest = min(range(len(curves)), key=lambda j: curves[j][4])
  capacities = [min(w, Fraction(95 * va, 100)) for va, w, g in o]
  choices = []
  for j in range(len(curves)) if pumps else [cheapest]:
    draw = curves[j][3] if pumps else 0
    target = max(Fraction(stress + draw, 2), Fraction(2 * stress, 5) + draw)
    for i, power in enumerate(capacities):
      n = ceil(target / power)
      if draw <= power and n <= 48:
        cost = 3 * n * (o[i][2] // 1000) * c0 + m0 * curves[j][4]
        choices.append((cost, j + 1, i + 1, n))
  _, row, kind, n = min(choices, default=(0, 1, 4, 48))
  return [row, 1, *([kind, n] * 3)]


def simple_joint(rule):
  return symmetric(rule, pumps=False)


def cautious_joint(rule):
  return symmetric(rule, pumps=True)


def reduce_zone(rule):
  initial = cautious_joint(rule)
  obs = rule["observed"]
  ratings = rule["study"]["options"]
  plant = initial[0]
  draw = obs["coolers"][plant - 1][3] * 30
  stress = obs["stress_w"]
  pairs = [(va, w, g) for va, w, g in ratings]
  capacity = {i: min(30 * w, 285 * va // 10) for i, (va, w, g) in enumerate(pairs, 1)}
  alternatives = sorted((n * g, i, n, n * capacity[i]) for i, (_, _, g) in enumerate(pairs, 1) for n in range(1, 49))
  by_id = {(v[1], v[2]): v for v in alternatives}
  current = tuple(by_id[tuple(initial[k : k + 2])] for k in (2, 4, 6))

  def routable(reservations, selected):
    # A load with one lost endpoint is forced onto the remaining endpoint.
    # A load with both endpoints alive can use their combined residual.
    supply = [r[-1] for r in reservations]
    targets = (selected, (selected + 1) % 3)
    for lost in range(3):
      a, b = (lost + 1) % 3, (lost + 2) % 3
      x, y = (12, 10, 8)[lost] * stress, (12, 10, 8)[b] * stress
      if supply[a] + supply[b] < 30 * stress + draw:
        return False
      if not any(
        k != lost
        and capacity[reservations[k][1]] >= draw
        and supply[a] >= x + draw * (a == k)
        and supply[b] >= y + draw * (b == k)
        for k in targets
      ):
        return False
    return True

  link = initial[1] - 1
  while True:
    best = None
    for j, item in enumerate(current):
      for option in alternatives:
        if option[0] >= item[0]:
          break
        pending = (*current[:j], option, *current[j + 1 :])
        row = next((k for k in range(3) if routable(pending, k)), None)
        if row is not None:
          choice = (option[0] - item[0], row, pending)
          if best is None or choice < best:
            best = choice
          break
    if best is None:
      return [plant, link + 1, *(x for row in current for x in row[1:3])]
    _, link, current = best


PUBLIC = {
  "clearcut": {"simple": simple_layout, "informed": scan_axes},
  "auxiliary": {"simple": simple_joint, "informed": cautious_joint, "descent": reduce_zone},
}


def run(family, label, rule):
  t0 = process_time()
  if label in CONSTANTS[family]:
    plan = fixed(family, label)
  else:
    plan = PUBLIC[family][label](rule)
  duration = process_time() - t0
  return (None if duration > 2 else {"plan": plan}), duration
