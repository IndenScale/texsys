"""Exact feasible-set certificate by cut capacities and integer suffixes, without importing the active judge."""

from __future__ import annotations
from functools import lru_cache
from hashlib import sha256
from texsys.evidence import canonical_json_digest as pin


def params(rule):
  f = rule["observed"]
  load = f["stress_w"]
  is_device = f["kind"] == "equipment"
  bank = rule["study"]
  weights = tuple(t[2] for t in bank["options"])

  # Derive constraints from active power and nameplate VA independently.
  def rate(va, w, _):
    if is_device:
      return 0 if 20 * load > 230 * 10 * 19 else min(8, 19 * va // (20 * load), w // load)
    return min(30 * w, 30 * 19 * va // 20)

  rates = tuple(rate(*row) for row in bank["options"])
  scale = 1 if is_device else load
  return rates, weights, (12 * scale, 12 * scale, 10 * scale), 30 * scale, 12 if is_device else 48


def calculate(rule, candidate):
  if type(candidate) is not dict or candidate.keys() != {"plan"}:
    return None
  plan = candidate["plan"]
  if type(plan) is not list or len(plan) != 6 or any(type(v) is not int for v in plan):
    return None
  rates, weight, floor, total, n = params(rule)
  body = 0
  limits = []
  for k, (u, c) in enumerate(zip(plan[::2], plan[1::2], strict=True)):
    if u < 1 or u > len(rates) or not 1 <= c <= n:
      return None
    if (cap := c * rates[u - 1]) < floor[k]:
      return None
    limits.append(cap)
    body += weight[u - 1] * c
  return body if sum(sorted(limits)[:2]) >= total else None


@lru_cache(maxsize=256)
def bound(rates, weight, floor, total, n):
  digest = sha256()
  digest.update(bytes((len(rates), n)))
  # For each ordered pair of installed banks and third rating, zero encodes infeasibility.
  # Otherwise every third count from minimum through n is feasible. The price vector is fixed.
  count = ties = 0
  optimum = witness = dearer = None
  worst = 0
  choices = [
    (i, c, c * v, c * m) for i, (v, m) in enumerate(zip(rates, weight, strict=True), 1) for c in range(1, n + 1)
  ]
  for i, a, x, p in choices:
    block = bytearray(len(choices) * len(rates))
    if x >= floor[0]:
      for j0, (j, b, y, q) in enumerate(choices):
        if y < floor[1] or x + y < total:
          continue
        residual = max(floor[2], total - min(x, y))
        for k, step in enumerate(rates):
          if n * step < residual:
            continue
          c = (residual + step - 1) // step
          block[j0 * len(rates) + k] = c
          count += n + 1 - c
          value = p + q + c * weight[k]
          if optimum is None or value < optimum:
            optimum = value
            witness = (i, a, j, b, k + 1, c)
            ties = 1
          elif value == optimum:
            ties += 1
          maximum = p + q + n * weight[k]
          if maximum > worst:
            worst = maximum
            dearer = (i, a, j, b, k + 1, n)
    digest.update(block)
  return optimum, witness, ties, count, "sha256:" + digest.hexdigest(), worst, dearer


def solve(rule):
  price, ref, ties, actions, form, _, _ = bound(*params(rule))
  solution = None if ref is None else dict(plan=list(ref))
  return dict(value=price, ties=ties, count=actions, form=form, contract=pin(rule), witness=pin(solution)), solution


def prove(rule, ticket):
  truth, w = solve(rule)
  if w is None or pin(truth) != pin(ticket) or calculate(rule, w) != truth["value"]:
    raise ValueError("Unverified minimum installed mass")
  return truth["value"]
