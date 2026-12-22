"""Independent contingency arithmetic and an attainable bound via indivisible survivor loads."""

from __future__ import annotations
from math import gcd
from texsys.evidence import canonical_json_digest as fingerprint


def calculate(rule, candidate):
  if type(candidate) is not dict or set(candidate) != {"plan"}:
    return None
  rows = candidate["plan"]
  tiers = rule["observed"]["tiers"]
  if type(rows) is not list or len(rows) != len(tiers):
    return None
  if any(
    type(r) is not list or len(r) != 6 or any(type(v) is not int or v < 0 for v in r) or sum(r) != t[0]
    for t, r in zip(tiers, rows, strict=True)
  ):
    return None
  counts = [sum(col) for col in zip(*rows, strict=True)]
  n = sum(counts)
  loads = [sum(tier[1] * x for tier, x in zip(tiers, col, strict=True)) for col in zip(*rows, strict=True)]
  a, b, c, d, e, f = counts
  lead = [a + b, c + d, e + f]
  # An installed two-ended connection is absent from exactly one bank.
  if 3 * max(lead) > n + 2 or 3 * min(d + f, b + e, a + c) < n - n % 3:
    return None
  a, b, c, d, e, f = loads
  s = sum(loads)
  normal = (a + b, c + d, e + f)
  # After losing 0, 1, 2 respectively, all power must appear on the other pair.
  survivors = [(a + c + d, b + e + f), (a + b + c, d + e + f), (a + b + e, c + d + f)]
  if any(sum(pair) != s for pair in survivors):
    raise ValueError("Conservation")
  peak = max(max(pair) for pair in survivors)
  if max(normal) * 5 > 2 * s or peak * 5 > 3 * s:
    return None
  return peak


def bound(rule):
  tiers = rule["observed"]["tiers"]
  factor = gcd(*(kw for _, kw in tiers))
  total = sum(n * w for n, w in tiers) // factor
  # Each whole generator must reach one of the two live banks. Ignore the routes
  # and port constraints. Take the best possible unconstrained split as a bound.
  possible = 1
  for n, kw in tiers:
    for _ in range(n):
      possible |= possible << (kw // factor)
  half = total // 2
  best = (possible & ((1 << (half + 1)) - 1)).bit_length() - 1
  return (total - best) * factor


class Inconclusive(Exception):
  """An independent bound is missing or requires a larger proof budget."""


def survivor_choices(tiers, cap):
  total = sum(n * w for n, w in tiers)
  low = total - cap
  results = []
  visited = 0

  def collect(left, remaining, pick):
    nonlocal visited
    visited += 1
    if len(results) > 40 or visited > 125000:
      raise Inconclusive("survivor_search_budget")
    if left > cap or left + remaining < low:
      return
    if len(pick) == len(tiers):
      results.append(pick)
      return
    n, kw = tiers[len(pick)]
    for x in range(n + 1):
      collect(left + x * kw, remaining - n * kw, (*pick, x))

  collect(0, total, ())
  return results


def excluded(tiers, cap):
  # Each of the three outages leaves a two-way split. The three splits must
  # also be implementable by the SAME dual connections. Normal power limits
  # can be relaxed in this lower bound; the primal witness checks them.
  from itertools import product

  sets = survivor_choices(tiers, cap)
  n = sum(n for n, _ in tiers)
  high = (n + 2) // 3
  ports = (2 * n + 2) // 3
  ops = 0
  retained = 0
  for xs, ys, zs in product(sets, repeat=3):
    x, y, z = map(sum, (xs, ys, zs))
    if max(y + z, x + n - z, 2 * n - x - y) > ports + high:
      continue
    retained += 1
    possible = {(0, 0)}
    for a, b, c, (m, _) in zip(xs, ys, zs, tiers, strict=True):
      # With p,q normal units on banks 0,1 the six directed counts in this tier are
      # (a-q, p+q-a, b-p, p+q-b, c-p, m-c-q). Nonnegativity gives the ranges below.
      choices = [(p, q) for p in range(min(b, c) + 1) for q in range(max(0, max(a, b) - p), min(a, m - c, m - p) + 1)]
      ops += len(choices) * len(possible)
      if ops > 3000000:
        raise Inconclusive("coupled_search_budget")
      possible = {(i + p, j + q) for i, j in possible for p, q in choices if i + p <= high and j + q <= high}
      if not possible:
        break
    if any(n - p - q <= high and max(y + z - p, x + n - z - q, n + p + q - x - y) <= ports for p, q in possible):
      raise Inconclusive("port_relaxation_not_tight")
  return dict(lower=cap + 1, survivor_options=len(sets), coupled_options=retained, transitions=ops)


def certify(rule, witness):
  base = bound(rule)
  value = calculate(rule, witness)
  if value is None or value < base:
    raise ValueError("Invalid witness for split lower bound")
  cut = excluded(rule["observed"]["tiers"], value - 1) if value > base else None
  return dict(method="two_survivor_partition", value=value, indivisible=base, cut=cut, witness=witness)


def prove(rule, proof):
  try:
    current = certify(rule, proof["witness"])
  except Inconclusive as exc:
    raise ValueError("Unproved optimum") from exc
  if fingerprint(proof) != fingerprint(current):
    raise ValueError("Changed partition certificate")
  return current["value"]
