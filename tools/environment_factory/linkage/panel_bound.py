"""Independent certificate. Exact integer horizontal exclusions between every pair of occupied scan lines."""

from __future__ import annotations
from functools import lru_cache
from texsys.evidence import canonical_json_digest as pin


def turns(rows):
  # Rotate a matrix by transposing its reversed rows. Rows in the input run bottom to top.
  table = [list(reversed(f"{int(v, 16):0{max(int(s, 16).bit_length() for s in rows)}b}")) for v in rows]
  for _ in range(4):
    yield tuple(int("".join(reversed(row)), 2) for row in table)
    table = list(zip(*reversed(table), strict=True))


def interval(a, b, delta):
  # Number of columns in the enclosing box of two spans at relative offset delta.
  return max(a, b, a - delta, b + delta)


def calculate(rule, candidate):
  if type(candidate) is not dict or set(candidate) != {"plan"}:
    return None
  p = candidate["plan"]
  if type(p) is not list or len(p) != 5 or any(type(v) is not int for v in p):
    return None
  q, x, y, w, h = p
  if q not in range(4) or not (50 <= w <= 580 and 50 <= h <= 580 and (w <= 420 or h <= 420)):
    return None
  fixed = rule["observed"]
  m = fixed["cols"]
  n = len(fixed["rows"])
  r, s = (m, n) if q in (0, 2) else (n, m)
  if 5 * interval(m, r, x) + 12 > w or 5 * interval(n, s, y) + 12 > h:
    return None
  first = [int(lane, 16) for lane in fixed["rows"]]
  for j, mask in enumerate(first):
    for i in range(mask.bit_length()):
      if not mask & (1 << i):
        continue
      a, b = [(i, j), (n - j - 1, i), (m - i - 1, n - j - 1), (j, m - i - 1)][q]
      x2 = x + a
      y2 = y + b
      if 0 <= x2 < m and 0 <= y2 < n and first[y2] & (1 << x2):
        return None
  return w * h


@lru_cache(maxsize=8192)
def spans(v):
  out = []
  while v:
    a = (v & -v).bit_length() - 1
    t = v >> a
    b = a + ((t + 1) & -(t + 1)).bit_length() - 2
    out.append((a, b))
    v ^= ((1 << (b - a + 1)) - 1) << a
  return tuple(out)


@lru_cache(maxsize=65536)
def conflict(a, b, offset):
  mask = 0
  for lo, hi in spans(a):
    for u, v in spans(b):
      mask |= (2 ** (hi - lo + v - u + 1) - 1) << (offset + lo - v)
  return mask


def allowed(rows):
  first = [int(t, 16) for t in rows]
  n = len(first)
  m = max(x.bit_length() for x in first)
  offset = 132
  for q, other in enumerate(turns(rows)):
    s = len(other)
    r = max(x.bit_length() for x in other)
    if max(m, n, r, s) > 113:
      continue
    hits = [0] * (n + s - 1)
    for j, a in enumerate(first):
      for k, b in enumerate(other):
        hits[j - k + s - 1] |= conflict(a, b, offset)
    for dy in range(n - 113, 114 - s):
      high = max(50, interval(n, s, dy) * 5 + 12)
      xmax = 113 if high <= 420 else 81
      lo, hi = m - xmax, xmax - r
      if max(m, r) > xmax:
        continue
      blocked = hits[dy + s - 1] if 1 - s <= dy < n else 0
      free = ((1 << (hi - lo + 1)) - 1) & ~(blocked >> (offset + lo))
      if free:
        yield q, dy, high, m, r, lo, free


@lru_cache(maxsize=1024)
def optimum(rows):
  best = None
  witness = None
  total = 0
  for q, dy, h, m, r, lo, free in allowed(rows):
    total += free.bit_count()
    # For fixed y and rotation the smallest enclosing width is monotone on both sides of zero.
    for choices, sign in [(free >> -lo, 1), (free & ((1 << -lo) - 1), -1)]:
      if not choices:
        continue
      dx = (choices & -choices).bit_length() - 1 if sign == 1 else lo + choices.bit_length() - 1
      w = max(50, interval(m, r, dx) * 5 + 12)
      if best is None or w * h < best:
        best = w * h
        witness = (q, dx, dy, w, h)
  return best, witness, total


def solve(rule):
  value, w, count = optimum(tuple(rule["observed"]["rows"]))
  candidate = None if w is None else dict(plan=list(w))
  return dict(value=value, witness=pin(candidate), placements=count, contract=pin(rule)), candidate


def prove(rule, ticket):
  truth, answer = solve(rule)
  if not answer or pin(ticket) != pin(truth) or calculate(rule, answer) != truth["value"]:
    raise ValueError("Unattained cutting bound or unbound proof")
  return truth["value"]
