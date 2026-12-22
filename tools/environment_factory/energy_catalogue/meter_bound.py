"""Finite proof using unordered primary partitions and the independent cuts of each offline section."""

from functools import lru_cache
from itertools import combinations, product
from texsys.evidence import canonical_json_digest as pin


def calculate(rule, candidate):
  if type(candidate) is not dict or candidate.keys() != {"plan"}:
    return None
  rows = rule["observed"]["input_mw"]
  v = candidate["plan"]
  if type(v) is not list or len(v) != 2 * len(rows) or any(type(x) is not int or x not in (0, 1, 2) for x in v):
    return None
  destinations = [[] for _ in range(3)]
  fallback = [[[] for _ in range(3)] for _ in range(3)]
  for idx, row in enumerate(rows):
    a, b = v[2 * idx : 2 * idx + 2]
    if a == b:
      return None
    destinations[a].append(row)
    fallback[a][b].append(row)
  if {len(g) for g in destinations} - {2, 3}:
    return None
  # Every active section during normal operation is contained in at least one
  # surviving section during isolation. Nonnegative loads make this exact.
  cases = [g + fallback[missing][k] for k, g in enumerate(destinations) for missing in range(3) if k != missing]
  if max(map(len, cases)) > 4:
    return None
  totals = [tuple(map(sum, zip(*g, strict=True))) for g in cases]
  maxima = list(map(max, zip(*totals, strict=True)))
  return sum(maxima) if all(x <= cap for x, cap in zip(maxima, rule["observed"]["limits_mw"], strict=True)) else None


@lru_cache(maxsize=3)
def patterns(n):
  # Labels are interchangeable. The first unused device fixes the next label.
  def parts(rest, blocks):
    if len(blocks) == 2:
      if len(rest) in (2, 3):
        yield (*blocks, tuple(sorted(rest)))
      return
    for size in (2, 3):
      first = min(rest)
      for group in combinations(sorted(rest - {first}), size - 1):
        block = (first, *group)
        yield from parts(rest - set(block), (*blocks, block))

  return tuple(parts(set(range(n)), ()))


def optimum(rows, limits):
  total = tuple(map(sum, zip(*rows, strict=True)))

  @lru_cache(maxsize=256)
  def cut(kept):
    values = tuple(map(sum, zip(*(rows[i] for i in kept), strict=True)))
    worst = tuple(max(x, t - x) for x, t in zip(values, total, strict=True))
    return worst if all(x <= b for x, b in zip(worst, limits, strict=True)) else None

  best = incumbent = None
  checked = 0
  count = 0
  for groups in patterns(len(rows)):
    variants = []
    for i, source in enumerate(groups):
      a, b = (i + 1) % 3, (i + 2) % 3
      choices = []
      for k in range(max(0, len(source) + len(groups[b]) - 4), min(len(source), 4 - len(groups[a])) + 1):
        for moved in combinations(source, k):
          score = cut(frozenset(moved + groups[a]))
          if score is not None:
            choices.append((score, moved))
      if not choices:
        break
      variants.append(choices)
    if len(variants) != 3:
      continue
    count += 1
    for combo in product(*variants):
      checked += 1
      value = sum(max(axis) for axis in zip(*(entry[0] for entry in combo), strict=True))
      if best is None or value < best:
        best = value
        v = [None] * (2 * len(rows))
        for i, (_, moved) in enumerate(combo):
          for j in groups[i]:
            v[2 * j] = i
            v[2 * j + 1] = (i + 1 + (j not in moved)) % 3
        incumbent = tuple(v)
  return best, incumbent, count, checked


@lru_cache(maxsize=1024)
def cached(rows, limits):
  return optimum(rows, limits)


def solve(rule):
  f = rule["observed"]
  value, choice, legal, checked = cached(tuple(map(tuple, f["input_mw"])), tuple(f["limits_mw"]))
  winner = None if choice is None else dict(plan=list(choice))
  return dict(
    contract=pin(rule),
    value=value,
    witness=pin(winner),
    primary=len(patterns(len(f["input_mw"]))),
    feasible=legal,
    assignments=checked,
  ), winner


def prove(rule, certificate):
  truth, winner = solve(rule)
  if winner is None or pin(truth) != pin(certificate) or calculate(rule, winner) != truth["value"]:
    raise ValueError("Invalid isolated section proof")
  return truth["value"]
