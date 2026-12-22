"""Exact electrical domains by fixing two complete zones and the third zone type.

For any fixed cooler and wiring the feasible counts in zone C are an upper
interval. Its first member (49 for the empty set) suffices to decide every
assignment. Only positively priced equipment occurs in these contracts.
"""

from math import gcd
from functools import lru_cache
from hashlib import sha256
from itertools import combinations
import numpy as np
from texsys.evidence import canonical_json_digest as pin


def check(test, detail):
  if not test:
    raise ValueError(detail)


def normalized(r):
  f = r["observed"]
  options = r["study"]["options"]
  powers = tuple(30 * min(w, va * 19 // 20) for va, w, _ in options)
  scale = gcd(*powers)
  divisions = tuple((c // scale, g // 1000) for c, (_, _, g) in zip(powers, options, strict=True))
  check(
    all(c > 0 and price > 0 for c, price in divisions) and max(c for c, _ in divisions) * 48 < 10000,
    "Unexpected stock scaling",
  )

  def ceil(t):
    return (t + scale - 1) // scale

  watts = f["stress_w"]
  base = tuple(ceil(watts * s) for s in (12, 10, 8))
  rows = []
  for row in f["coolers"]:
    extra = tuple(ceil(s * watts + row[3] * 30) for s in (12, 10, 8, 30))
    rows.append((tuple(row[:3]), extra, ceil(row[3] * 30), row[4]))
  return divisions, base, rows


def signature(r):
  _, base, rows = normalized(r)
  return pin(
    [
      r["family"],
      r["study"],
      base,
      r["observed"]["reference"],
      [(*label, extra, block, cost) for label, extra, block, cost in rows],
    ]
  )


@lru_cache(maxsize=8)
def axes(stock):
  index = np.repeat(np.arange(1, len(stock) + 1, dtype=np.int64), 48)
  counts = np.tile(np.arange(1, 49, dtype=np.int64), len(stock))
  per = np.repeat([c for c, _ in stock], 48)
  return index, counts, per, counts * per, np.repeat([m for _, m in stock], 48) * counts


def threshold(stock, base, extra, block, link):
  # Every pair must carry the full load. A forced pump host must also
  # be large enough for its own block and the residual non-divisible cut.
  _, _, per, cap, _ = axes(stock)
  x = cap[:, None]
  y = cap[None, :]
  i, j, k = link, (link + 1) % 3, (link + 2) % 3
  lower = [None] * 3
  lower[i] = max(base[k], extra[i])
  lower[j] = max(base[j], extra[i])
  lower[k] = max(base[j], base[k])
  valid = (x >= lower[0]) & (y >= lower[1]) & (x + y >= extra[3])
  if k != 0:
    valid &= per[:, None] >= block
  if k != 1:
    valid &= per[None, :] >= block
  z = np.maximum(lower[2], extra[3] - np.minimum(x, y))
  # When neither pump endpoint is lost, at least one must host the entire block.
  if k == 2:
    valid &= (x >= extra[k]) | (y >= extra[j])
  elif i == 2:
    z = np.where(x < extra[j], np.maximum(z, extra[k]), z)
  else:
    z = np.where(y < extra[k], np.maximum(z, extra[j]), z)
  planes = []
  for unit, _ in stock:
    if k != 2 and unit < block:
      planes.append(np.full(valid.shape, 49, dtype=np.uint8))
    else:
      planes.append(np.where(valid, np.minimum((z + unit - 1) // unit, 49), 49).astype(np.uint8))
  return np.stack(planes)


def value_at(matrix, bank):
  a, u, b, v, c, w = bank
  return w >= matrix[c - 1, 48 * (a - 1) + u - 1, 48 * (b - 1) + v - 1]


def decode(a, b, c, n):
  return [int(a) // 48 + 1, int(a) % 48 + 1, int(b) // 48 + 1, int(b) % 48 + 1, int(c) + 1, int(n)]


def separator(m, n):
  diff = m != n
  if not diff.any():
    return None
  c, a, b = np.unravel_index(diff.argmax(), diff.shape)
  return decode(a, b, c, min(m[c, a, b], n[c, a, b]))


def cheapest(matrix, stock):
  # For each (A,B,C-type), the smallest feasible C count also minimizes mass.
  rates, counts, _, _, cost = axes(stock)
  common = cost[:, None] + cost[None, :]
  mass = np.array([m for _, m in stock], dtype=np.int64)[:, None, None] * matrix + common
  invalid = 10**15
  mass[matrix > 48] = invalid

  def extract(m):
    v = int(m.min())
    if v == invalid:
      return None
    c, a, b = np.unravel_index(m.argmin(), m.shape)
    return (v, decode(a, b, c, matrix[c, a, b]))

  any_solution = extract(mass)
  if any_solution is None:
    return (None, None, None)
  single_type = np.where(
    (rates[:, None] == rates[None, :]) & (rates[:, None] == np.arange(1, len(stock) + 1)[:, None, None]), mass, invalid
  )
  # Equal model and equal counts must increase C above its lower bound when
  # that is needed for equality. Simply filtering minima could drop feasible designs.
  balanced = []
  for c in range(len(stock)):
    n = np.arange(48 * c, 48 * (c + 1))
    fit = n[matrix[c, n, n] <= counts[n]]
    if fit.size:
      a = int(fit.min())
      balanced.append((int(3 * cost[a]), decode(a, a, c, counts[a])))
  return any_solution, extract(single_type), min(balanced, default=None)


def candidates(stock, base, extra, block):
  tabs = [threshold(stock, base, extra, block, k) for k in range(3)]
  outcomes = [cheapest(m, stock) for m in tabs]
  digest = "sha256:" + sha256(b"".join(m.tobytes() for m in tabs)).hexdigest()
  link = None
  for a, b in combinations(range(3), 2):
    diff = separator(tabs[a], tabs[b])
    if diff:
      link = (a + 1, b + 1, diff)
      break
  return outcomes, digest, link


def compare_plans(task, v, w, index, mode):
  a = task.grade(dict(plan=v))
  b = task.grade(dict(plan=w))
  check([j for j in range(8) if v[j] != w[j]] == [index], "More than one submitted variable changed")
  if a["status"] != "pass":
    a, b = b, a
  check(
    a["status"] == "pass"
    and (b["status"] == "fail" if mode == "hard" else b["status"] == "pass" and a["value"] != b["value"]),
    "No separating observation",
  )
  return dict(first=a, second=b, index=index, effect=mode)


def local_effects(task, conditional, all_wired, pump_pair):
  r = task.rule
  obs = r["observed"]
  options = r["study"]["options"]
  out = {"pump_pair": pump_pair}
  matrix_keys = {}
  for row, doc in enumerate(conditional, 1):
    matrix_keys.setdefault(doc["domain"], row)
  if len(matrix_keys) > 1:
    stock, base, rows = normalized(r)
    a, b = list(matrix_keys.values())[:2]
    for link in range(3):
      diff = separator(*(threshold(stock, base, rows[j - 1][1], rows[j - 1][2], link) for j in (a, b)))
      if diff:
        out["plant"] = compare_plans(task, [a, link + 1, *diff], [b, link + 1, *diff], 0, "hard")
        break
    check("plant" in out, "Unverified plant difference")
  else:
    out["plant"] = None
  if all_wired:
    first = all_wired[0]
    alt = next((j for j in all_wired if obs["coolers"][j - 1][-1] != obs["coolers"][first - 1][-1]), None)
    if alt:
      out["plant_quality"] = compare_plans(
        task, [first, 1, 4, 48, 4, 48, 4, 48], [alt, 1, 4, 48, 4, 48, 4, 48], 0, "quality"
      )
  # Search the explicit restricted optima and the maximum design for local
  # witnesses only. Absence here is not proof of an inert coordinate.
  unique = [task.reference["plan"]]
  for row in conditional:
    for plan in row["best"]:
      if plan:
        unique.append(plan[1])
  unique.append([all_wired[0], 1, 4, 48, 4, 48, 4, 48])
  for idx, label in ((2, "model"), (3, "count")):
    outcomes = {"hard": None, "quality": None}
    for v in unique:
      for i in range(idx, 8, 2):
        for x in range(1, len(options) + 1) if idx == 2 else (1, v[i] - 1, v[i] + 1, 48):
          if not 1 <= x <= (len(options) if idx == 2 else 48) or x == v[i]:
            continue
          candidate = v[:]
          candidate[i] = x
          import coupled_bound

          value = coupled_bound.calculate(r, dict(plan=candidate))
          effect = "quality" if value else "hard"
          if not outcomes[effect]:
            outcomes[effect] = compare_plans(task, v, candidate, i, effect)
        if all(outcomes.values()):
          break
      if all(outcomes.values()):
        break
    out[label] = outcomes
  return out


def analyse(task, unused, scores):
  r = task.rule
  f = r["observed"]
  stock, base, rows = normalized(r)
  mass0, cold0 = f["reference"]

  def best(values):
    return min((v for v in values if v is not None), default=None)

  cache = {}
  rows_out = []
  saved = {}
  topology = None
  all_wired = []
  for idx, (description, extra, block, price) in enumerate(rows, 1):
    if (extra, block) not in cache:
      cache[extra, block] = candidates(stock, base, extra, block)
    choices, domain, wire = cache[extra, block]
    if wire and topology is None:
      a, b, v = wire
      topology = compare_plans(task, [idx, a, *v], [idx, b, *v], 1, "hard")

    def joint(result, link):
      if result is None:
        return None
      kg, plan = result
      return (cold0 * kg + mass0 * price, [idx, link + 1, *plan])

    by_link = [joint(c[0], k) for k, c in enumerate(choices)]
    uniform = best(joint(c[1], k) for k, c in enumerate(choices))
    equal = best(joint(c[2], k) for k, c in enumerate(choices))
    if best(by_link):
      # The product order is componentwise monotone. If any assignment
      # works, the largest cabinet and count in all zones must work too.
      check(all(by_link), "Maximum capacities did not support every wiring")
      all_wired.append(idx)
    rows_out.append(dict(design=description, domain=domain, best=by_link, same_type=uniform, equal=equal))

  def validate(key, solution):
    if solution is None:
      saved[key] = None
      return
    cost, v = solution
    verified = task.grade(dict(plan=v))
    check(verified["status"] == "pass" and verified["value"] == cost, "Restricted optimum rejected or repriced")
    saved[key] = verified

  for i in range(3):
    validate("pair" + str(i + 1), best(q["best"][i] for q in rows_out))
  for label in ("same_type", "equal"):
    validate(label, best(q[label] for q in rows_out))
  for j in (0, 1):
    validate("standby" + str(j), best(best(q["best"]) for q in rows_out if q["design"][2] == j))
  validate("lowest_plant", best(best(q["best"]) for q, o in zip(rows_out, f["coolers"], strict=True) if o[4] == cold0))
  validate("first_plant", best(rows_out[0]["best"]))
  optimum = best(best(q["best"]) for q in rows_out)[0]
  check(optimum == task.best, "Global optimum and original certificate differ")

  def loss(label):
    report = saved[label]
    return not report or report["value"] != task.best

  choices = [saved["pair" + str(k)]["value"] for k in range(1, 4)]
  # A weak order over structural restrictions collapses prices and volume.
  levels = [
    (saved[label]["value"] if saved[label] else None)
    for label in ("pair1", "pair2", "pair3", "same_type", "equal", "standby0", "standby1", "lowest_plant")
  ]
  ordered = sorted({n for n in levels if n is not None})
  legal = [(q["design"], q["domain"]) for q in rows_out if best(q["best"])]
  return dict(
    order=[None if n is None else ordered.index(n) for n in levels],
    domain=pin([stock, legal]),
    threshold_count=len(cache),
    eligible=all_wired,
    rows=rows_out,
    conditional=saved,
    requires_asymmetry=bool(loss("equal")),
    requires_mixed_ratings=bool(loss("same_type")),
    requires_nonminimum_cooling=bool(loss("lowest_plant")),
    link_changes_minimum=len(set(choices)) > 1,
    optimal_pump_pairs=choices.count(task.best),
    optimal_coolers=sum(1 for z in rows_out if best(z["best"]) and best(z["best"])[0] == task.best),
    effects=local_effects(task, rows_out, all_wired, topology),
  )
