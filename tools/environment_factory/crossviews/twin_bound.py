"""Private independent admissibility and a complete lower bound from path components."""

from __future__ import annotations
from collections import Counter
from functools import lru_cache
from texsys.evidence import canonical_json_digest as fingerprint


def calculate(rule, candidate):
  if type(candidate) is not dict or set(candidate) != {"plan"}:
    return None
  plan = candidate["plan"]
  variants = rule["observed"]["variants"]
  if type(plan) is not list or len(plan) != len(variants) + 2 or type(plan[0]) is not int or type(plan[1]) is not int:
    return None
  dx, dy = plan[:2]
  if (dx, dy) not in INDEX:
    return None
  scale = rule["observed"]["ticks_per_u"]
  amount = 0
  for keys, selection in zip(variants, plan[2:], strict=True):
    if (
      type(selection) is not list
      or not all(type(i) is int and 0 <= i < len(keys) for i in selection)
      or len(set(selection)) != len(selection)
    ):
      return None
    linked = []
    for i in selection:
      row, col, x, y, *_ = keys[i]
      followers = [
        j
        for j, (r, c, u, v, *_) in enumerate(keys)
        if row != r and col != c and (u - x) * 8 == dx * scale and (v - y) * 8 == dy * scale
      ]
      if len(followers) != 1:
        return None
      linked.append((i, followers[0]))
    frequency = Counter(v for pair in linked for v in pair)
    # Two distinct keys have identical responses iff they only appear in one common two-tip stroke.
    if any(frequency[i] == frequency[j] == 1 for i, j in linked):
      return None
    total = len(linked) + len(keys) - len(frequency)
    if total > 9 * len(keys) // 10:
      return None
    amount += total
  return amount


VECTORS = tuple((x, 0) for x in range(8, 25)) + tuple((x, y) for y in (8, 16) for x in range(-24, 25))
INDEX = {v: n for n, v in enumerate(VECTORS)}


def tally(keys, scale):
  chains = [{} for _ in VECTORS]
  for i, (r, c, x, y, *_) in enumerate(keys):
    for j in range(i + 1, len(keys)):
      a, b, u, v, *_ = keys[j]
      if r == a or c == b:
        continue
      dy, ry = divmod(8 * (v - y), scale)
      dx, rx = divmod(8 * (u - x), scale)
      if rx or ry:
        continue
      if (dx, dy) in INDEX:
        chains[INDEX[dx, dy]][i] = j
      elif (-dx, -dy) in INDEX:
        chains[INDEX[-dx, -dy]][j] = i
  amounts = []
  for path in chains:
    reached = set(path.values())
    if len(reached) != len(path):
      raise ValueError("Nonrigid correspondence")
    savings = visits = 0
    for node in path.keys() - reached:
      count = 1
      while node in path:
        node = path[node]
        count += 1
        visits += 1
      savings += count // 3
    if visits != len(path):
      raise ValueError("Unexpected kinematic cycle")
    amounts.append(len(keys) - savings)
  return amounts


@lru_cache(maxsize=48)
def minimum(variants, scale):
  rows = [tally(keys, scale) for keys in variants]
  costs = [
    sum(line) if all(10 * j <= 9 * len(keys) for keys, j in zip(variants, line, strict=True)) else 0
    for line in zip(*rows, strict=True)
  ]
  value = min((x for x in costs if x), default=0)
  return value, fingerprint(rows), costs.count(value) if value else 0


def certificate(rule):
  o = rule["observed"]
  value, table, ties = minimum(tuple(tuple(tuple(item) for item in keys) for keys in o["variants"]), o["ticks_per_u"])
  return dict(value=value, rows=table, choices=len(INDEX), optimal_offsets=ties)


def prove(rule, proof):
  proper = certificate(rule)
  if not proper["value"] or fingerprint(proof) != fingerprint(proper):
    raise ValueError("Unverified motion minimum")
  return proper["value"]
