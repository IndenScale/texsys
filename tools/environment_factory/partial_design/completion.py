"""Solve remaining variables given a fixed, explicit public engineering choice."""

from __future__ import annotations
from pathlib import Path
from random import Random
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "collection"))
from file_policy import MODELS, check, fingerprint  # noqa:E402

VERSION = "texsys.fixed.choice/1"
HEADS = ("declared", "paired")
SCOPES = (*HEADS, "clearance", "joint")


def model(scope, rule):
  check(scope in SCOPES and MODELS[scope].SCOPE["family"] == rule["family"], "Incompatible problem")
  return MODELS[scope]


def prefix(scope, rule, move):
  """Read no trailing values. A legal prefix says nothing about validity of a submission."""
  study = model(scope, rule)
  n = 1 if scope == "joint" else 3
  if type(move) is not dict or move.keys() != {"plan"}:
    return None
  plan = move["plan"]
  if type(plan) is not list or len(plan) < n or any(type(x) is not int for x in plan[:n]):
    return None
  key = tuple(plan[:n])
  if scope in HEADS:
    allowed = key in study.proof.INDEX
  elif scope == "clearance":
    allowed = key[0] in range(4) and all(i in study.proof.CELLS for i in key[1:])
  else:
    allowed = 1 <= key[0] <= len(rule["observed"]["coolers"])
  return key if allowed else None


def control(scope, rule):
  study = model(scope, rule)
  rng = Random(int(fingerprint([VERSION, rule])[7:], 16))
  if scope in HEADS:
    return rng.choice(study.proof.SETTINGS)
  if scope == "clearance":
    return rng.randrange(4), rng.choice(study.proof.CELLS), rng.choice(study.proof.CELLS)
  return (1 + rng.randrange(len(rule["observed"]["coolers"])),)


def schedule(study, rule, key):
  facts = rule["observed"]
  scale = facts["ticks_per_u"]
  p = study.proof
  plan = list(key)
  margins = []
  ticks = 0
  for keys in facts["variants"]:
    gain, triples = study.indexed.optimizer(keys, scale, key)
    a, b = p.pair(p.graph(keys, scale), key)
    one, both = p.relaxation(a, b)
    exact = one if both <= one else max(one, p.pack(a + b) - 1)
    check(gain == exact, "Unconfirmed conditional cycle bound")
    margins.append(gain - (len(keys) + 9) // 10)
    plan.append(study.indexed.ordered(triples))
    ticks += len(keys) - gain
  answer = dict(plan=plan)
  result = study.faults.simulate(facts, answer)
  ok = min(margins) >= 0
  check(
    result["admitted"] == ok and result.get("cost") == ticks and all(v["identifiable"] for v in result["layouts"]),
    "Fault trace disagrees",
  )
  return answer, ticks if ok else None, dict(slack=margins, minimum=ticks, obstacle=None if ok else "cycle")


def dimensions(study, rule, key):
  q, x, y = key
  p = study.proof
  frame, insets, runs = p.key(rule["observed"])
  measures = []
  for i, d in enumerate((x, y)):
    j = i ^ (q % 2)
    width = p.length(frame, insets, i, q, d)
    check(width == int(study.minimum(frame[i], insets[i], frame[j], insets[j])[study.LIMIT + d]), "Dimensions disagree")
    measures.append(width)
  collides = bool(study.exclusion(runs[q])[y + study.LIMIT, x + study.LIMIT])
  too_big = max(measures) > 580 or min(measures) > 420
  problem = "both" if collides and too_big else "interference" if collides else "size" if too_big else None
  a, b = measures
  return dict(plan=[*key, a, b]), None if problem else a * b, dict(dimensions=measures, obstacle=problem)


def supply(study, rule, key):
  stress, options, rows, weights = study.design_space(rule)
  row = key[0]
  chosen = rows[row - 1]
  value, plan = study.independent(stress, options, (chosen,), weights)
  p = study.proof
  mass, y = p.cheapest(tuple(p.capacity(*t) for t in options), stress, 30 * chosen[0])
  if value is None:
    check(plan is None and mass is None and y is None, "Unconfirmed loss of service")
    return None, None, dict(pump_w=chosen[0], obstacle="supply")
  check(
    plan is not None
    and y is not None
    and mass is not None
    and plan[0] == 1
    and mass * weights[1] + weights[0] * chosen[1] == value == p.calculate(rule, dict(plan=[row, *y])),
    "Conditional costs disagree",
  )
  return dict(plan=[row, *plan[1:]]), value, dict(mass_kg=mass, pump_w=chosen[0], obstacle=None)


def solve(scope, rule, key):
  study = model(scope, rule)
  check(type(key) is tuple and key == prefix(scope, rule, dict(plan=list(key))), "Invalid fixed choice")
  study.kernel.validate(rule)
  fn = schedule if scope in HEADS else dimensions if scope == "clearance" else supply
  plan, value, evidence = fn(study, rule, key)
  check(
    (plan is None or prefix(scope, rule, plan) == key)
    and (value is None) == bool(evidence["obstacle"])
    and study.proof.calculate(rule, plan) == value,
    "Changed choice or inconsistent quality",
  )
  return dict(
    version=VERSION,
    scope=scope,
    rule=fingerprint(rule),
    fixed=list(key),
    plan=plan,
    conditional=value,
    evidence=evidence,
  )
