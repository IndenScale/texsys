"""Independent integer solver using center separation, interval complements and level sets of the panel width."""

from functools import lru_cache
from texsys.evidence import canonical_json_digest as pin

LIMIT = 116
CELLS = range(-LIMIT, LIMIT + 1)


def length(frame, offset, axis, rot, d):
  j = axis ^ int(rot % 2)
  center = (frame[j] - frame[axis] + d * 2) * 2500
  a = frame[axis] * 2500 - offset[axis]
  b = frame[j] * 2500 - offset[j]
  return max(50, (max(2 * a, 2 * b, abs(center) + a + b) + 14100 + 999) // 1000)


def calculate(rule, candidate):
  if type(candidate) is not dict or candidate.keys() != {"plan"}:
    return None
  plan = candidate["plan"]
  if type(plan) is not list or len(plan) != 5 or any(type(v) is not int for v in plan):
    return None
  q, x, y, w, h = plan
  if q not in range(4) or x not in CELLS or y not in CELLS or not (50 <= min(w, h) <= 420 and max(w, h) <= 580):
    return None
  f = rule["observed"]
  if any(length(f["frame"], f["inset_um"], i, q, d) > maximum for i, d, maximum in [(0, x, w), (1, y, h)]):
    return None
  for group in f["forbidden"][q]:
    if group[0] <= y <= group[1]:
      if sum(mark <= x for mark in group[2::2]) > sum(mark < x for mark in group[3::2]):
        return None
      break
  return w * h


def exclusions(runs):
  masks = {}
  for start, end, *parts in runs:
    covered = 0
    for a, b in zip(parts[::2], parts[1::2], strict=True):
      a = max(-LIMIT, a)
      b = min(LIMIT, b)
      if a <= b:
        covered |= ((1 << (b - a + 1)) - 1) << (a + LIMIT)
    for y in range(start, end + 1):
      masks[y] = covered
  return masks


def allowed(frame, offset, groups):
  for q, runs in enumerate(groups):
    blockers = exclusions(runs)
    by_width = {}
    large = small = 0
    for x in CELLS:
      w = length(frame, offset, 0, q, x)
      if w <= 580:
        bit = 1 << (x + LIMIT)
        large |= bit
        if w <= 420:
          small |= bit
        by_width[w] = by_width.get(w, 0) | bit
    ordered = sorted(by_width.items())
    for y in CELLS:
      h = length(frame, offset, 1, q, y)
      if h > 580:
        continue
      xs = (small if h > 420 else large) & ~blockers.get(y, 0)
      if xs:
        yield q, y, h, xs, ordered


@lru_cache(maxsize=1536)
def optimum(frame, offset, groups):
  best = witness = None
  count = ties = 0
  for q, y, h, free, widths in allowed(frame, offset, groups):
    count += free.bit_count()
    w, subset = next((w, bits & free) for w, bits in widths if bits & free)
    if best is None or w * h < best:
      best = w * h
      x = (subset & -subset).bit_length() - 1 - LIMIT
      witness = (q, x, y, w, h)
      ties = 0
    if w * h == best:
      ties += subset.bit_count()
  return best, witness, count, ties


def key(o):
  return tuple(o["frame"]), tuple(o["inset_um"]), tuple(tuple(map(tuple, t)) for t in o["forbidden"])


def solve(rule):
  value, where, count, ties = optimum(*key(rule["observed"]))
  winner = None if where is None else dict(plan=list(where))
  return dict(contract=pin(rule), value=value, placements=count, ties=ties, witness=pin(winner)), winner


def prove(rule, certificate):
  truth, winner = solve(rule)
  if not winner or pin(truth) != pin(certificate) or calculate(rule, winner) != truth["value"]:
    raise ValueError("Invalid stock certificate")
  return truth["value"]
