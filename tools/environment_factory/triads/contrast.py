"""Choose three plans whose prices are strictly increasing but whose eligibility alternates."""

from __future__ import annotations
from collections import defaultdict
from copy import deepcopy
from itertools import islice, product
from pathlib import Path
import json
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "comparisons"))
import neighbors  # noqa:E402
import sheets  # noqa:E402
from sheets import check  # noqa:E402


def text(data):
  return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def permute(rule, plan):
  # Add extra changes without changing any assigned key or the stroke geometry.
  for i, row in enumerate(plan[3:], 3):
    if len({n % 2 for n in row}) < 2:
      continue
    for k in range(1, min(len(row), 9)):
      changed = deepcopy(plan)
      mode = [[z for z in row if z % 2 == j] for j in [0, 1]]
      alternates = []
      for _ in range(min(k, len(mode[0]), len(mode[1]))):
        alternates.extend([x.pop(0) for x in mode])
      changed[i] = alternates + mode[0] + mode[1]
      yield "interleave", changed
  yield from neighbors.heads(rule, plan)


def find_prices(rule, plan, low, maximum):
  driver = sheets.issued(rule)
  good = defaultdict(list)
  bad = defaultdict(list)
  count = 0
  width = neighbors.length(plan)
  if driver is sheets.electric:
    prices, marks = driver.proof.feasible(rule)
    check(prices[0][0] == low, "Wrong witness cost")
    for n, b in product(range(3, 10), range(9)):
      mask = int(marks[(n - 3) * 9 + b], 16)
      for j, bits in enumerate(product(range(2), repeat=6)):
        value = n * 110 + b * 18 + sum(x * y for x, y in zip(bits, rule["study"]["hourly_cost"], strict=True))
        count += 1
        if value > low:
          change = "dispatch" if [n, b] == plan[:2] else "equipment"
          (good if mask & (1 << j) else bad)[value].append((change, [n, b, *bits]))
    return count, good, bad
  elif driver is sheets.corridors:
    pool = neighbors.ways(rule, plan)
  else:
    pool = permute(rule, plan)
  seen = set()
  for kind, other in islice(pool, maximum):
    if other == plan or len(text(other)) != width or (key := text(other)) in seen:
      continue
    seen.add(key)
    count += 1
    if driver is sheets.indexed:
      checks, score = driver.kernel.assess(rule, other)
      eligible = score is not None
      price = sum(x["actual"] for x in checks if x["rule"] == "cycle_budget")
    else:
      report = sheets.public_checks(rule, other)
      eligible = driver.proof.calculate(rule, dict(plan=other)) is not None
      price = report["resources"]["value"]
    if price > low:
      bucket = (good if eligible else bad)[price]
      if len(bucket) < 8:
        bucket.append((kind, other))
  return count, good, bad


def lex(a, b, c):
  return "asc" if a < b < c else "desc" if a > b > c else "mixed"


def match(plan, low, good, bad):
  if not good or not bad or min(bad) >= max(good):
    return None
  # Prefer cases defeating either direction of string sorting. No model feedback.
  left = text(plan)
  top = None
  high = sorted(good)
  for wrong in sorted(bad):
    if wrong <= low:
      continue
    for value in islice((x for x in high if x > wrong), 3):
      for v, w in product(good[value][:4], bad[wrong][:4]):
        orientation = lex(left, text(v[1]), text(w[1]))
        preference = (orientation != "mixed", value - low, abs(2 * wrong - low - value))
        if top is None or top[0] > preference:
          top = (preference, v, w, orientation, value, wrong)
    if top and not top[0][0] and wrong >= top[-2]:
      break
  return top


def choices(item, limit=1200):
  p = item["profile"]
  cert = item["certificate"]
  rule = p["recipe"]
  plan = item["plan"]
  signed = sheets.adjudicate(p, cert, plan)
  low = signed["value"]
  check(signed["state"] == "pass" and signed["at_bound"] == 1, "Missing optimal witness")
  count, good, bad = find_prices(rule, plan, low, limit)
  info = dict(scanned=count, eligible_prices=len(good), ineligible_prices=len(bad))
  best = match(plan, low, good, bad)
  if best is None:
    reason = "no_costlier_valid" if not good else ("no_costlier_fault" if not bad else "no_intermediate_fault")
    return dict(**info, status="indeterminate", reason=reason)
  _, (changed, higher), (fault, other), lexical, high, middle = best
  certified = sheets.adjudicate(p, cert, higher)
  rejected = sheets.adjudicate(p, cert, other)
  check(
    rejected["state"] == "fail"
    and rejected["value"] is None
    and certified["state"] == "pass"
    and certified["value"] == high,
    "Invalid contrast",
  )
  check(low < middle == rejected["sheet"]["figures"]["resources"]["value"] < high, "Outcome confounded by price")
  check(len(text(plan)) == len(text(higher)) == len(text(other)), "Outcome confounded by plan length")
  return dict(
    **info,
    status="pass",
    lexical=lexical,
    edits=[changed, fault],
    options=[dict(plan=act, proof=proof) for act, proof in [(plan, signed), (higher, certified), (other, rejected)]],
  )
