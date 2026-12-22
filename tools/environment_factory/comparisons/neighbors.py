"""Conditional counterfactuals. The official evaluator signs both sides before use."""

from __future__ import annotations

from copy import deepcopy
from itertools import combinations, permutations, product
from json import dumps

import sheets
from texsys.environments.verify import Rejected


def heads(rule, plan):
  setup = rule["observed"]
  kernel = sheets.indexed.kernel
  for i, keys in enumerate(setup["variants"], start=3):
    row = plan[i]
    for j in range(1, len(row)):
      if row[j] % 2 != row[j - 1] % 2:
        for d in (-1, 1):
          z = j + d
          if 0 <= z < len(row):
            other = deepcopy(plan)
            other[i][z], other[i][j] = other[i][j], other[i][z]
            yield "resequence", other
        other = deepcopy(plan)
        other[i][:] = row[1:] + row[:1]
        yield "rotate", other
    legal = []
    for v in range(len(keys) * 2):
      if v in row:
        continue
      try:
        kernel.execute(keys, setup["ticks_per_u"], plan[:3], [v])
      except Rejected:
        continue
      legal.append(v)
    for j, code in enumerate(row):
      for v in sorted(legal, key=lambda x: (x % 2 != code % 2, abs(x - code))):
        other = deepcopy(plan)
        other[i][j] = v
        yield "move", other
    for v in legal:
      other = deepcopy(plan)
      other[i].append(v)
      yield "repeat_mode", other
    for j in range(len(row)):
      other = deepcopy(plan)
      del other[i][j]
      yield "omit", other


def ways(rule, plan):
  terms = rule["study"]
  count = len(terms["sections"]) * len(terms["stacks"])
  for a, b in combinations(range(1, len(plan)), 2):
    for s, t in permutations(range(3), 2):
      limit = min(plan[a][s], plan[b][t])
      for delta in dict.fromkeys((1, max(1, limit // 2), limit)):
        if not 0 < delta <= limit:
          continue
        other = deepcopy(plan)
        for row, d in [(a, delta), (b, -delta)]:
          other[row][s] -= d
          other[row][t] += d
        yield "exchange", other
  for k, n in enumerate(plan[0]):
    for m in sorted(range(count + 1), key=lambda x: abs(x - n)):
      if n != m:
        other = deepcopy(plan)
        other[0][k] = m
        yield "change_bank", other
  for k, row in enumerate(plan[1:], 1):
    for a, b in permutations(range(3), 2):
      if row[a]:
        other = deepcopy(plan)
        other[k][a] -= 1
        other[k][b] += 1
        yield "shift", other


def plants(rule, plan):
  n, b, *mask = plan
  for a, c in permutations(range(6), 2):
    if mask[a] > mask[c]:
      other = plan[:]
      other[a + 2], other[c + 2] = 0, 1
      yield "dispatch", other
  for i in range(6):
    other = plan[:]
    other[i + 2] ^= 1
    yield "toggle", other
  for supply, store in sorted(product(range(3, 10), range(9)), key=lambda x: abs(n - x[0]) + abs(b - x[1])):
    if [supply, store] != plan[:2]:
      yield "resize", [supply, store, *mask]


def length(plan):
  return len(dumps(plan, separators=(",", ":")))


def choose(profile, certificate, plan):
  rule = profile["recipe"]
  driver = sheets.issued(rule)
  origin = sheets.adjudicate(profile, certificate, plan)
  sheets.check(origin["state"] == "pass" and origin["at_bound"] == 1, "Not a valid witness")
  candidates = {sheets.indexed: heads, sheets.corridors: ways, sheets.electric: plants}[driver]
  out = {}
  form = length(plan)
  for j, (change, other) in enumerate(candidates(rule, plan)):
    checks, score = driver.kernel.assess(rule, other)
    bad = [x["rule"] for x in checks if x["status"] == "fail"]
    if bad:
      kind = "hard"
      priority = (len(set(bad)) != 1, change in {"omit", "shift", "change_bank"}, abs(length(other) - form), len(bad))
    else:
      sheets.check(score["value"] >= origin["value"], "Lower bound broken")
      if score["value"] == origin["value"]:
        continue
      kind = "quality"
      priority = (abs(length(other) - form), score["value"] - origin["value"])
    if kind not in out or priority < out[kind][0]:
      out[kind] = (priority, change, other)
    if j >= 240 and len(out) == 2 and out["hard"][0][:3] == (False, False, 0) and out["quality"][0][0] == 0:
      break
    if j >= 2000:
      break
  if "quality" not in out:
    alt = driver.solve(rule)[2]["alternative"]["plan"]
    out["quality"] = (None, "alternative", alt)
  pairs = {}
  for kind, (_, change, other) in out.items():
    decision = sheets.adjudicate(profile, certificate, other)
    sheets.check((decision["state"] == "fail") == (kind == "hard"), "Independent assessment does not match")
    sheets.check(
      sheets.rank(origin, decision) == 0 and sheets.rank(decision, origin) == 1, "Order-dependent assessment"
    )
    pairs[kind] = dict(change=change, plan=other, result=decision)
  return dict(reference=dict(plan=plan, result=origin), **pairs)
