"""Compile a typed equipment schedule into the common integer capacity model, using the locked CP-SAT adapter."""

from __future__ import annotations
from math import gcd
from pathlib import Path
import sys

HOME = Path(__file__).resolve().parent
sys.path[:0] = [str(HOME), str(HOME.parent / "time_series"), str(HOME.parent / "sizing")]
import series_paths as lib  # noqa: E402
import changeover as kernel  # noqa: E402
import partition_proof as proof  # noqa: E402
import optimizer  # noqa: E402
from linear import Problem  # noqa: E402


def recipe(data):
  return dict(field="facility", family="changeover", observed=data, study=kernel.STUDY)


def layout(rule):
  kernel.validate(rule)
  tiers = rule["observed"]["tiers"]
  unit = kernel.SERVICE[rule["observed"]["boundary"]]
  count = sum(n for n, _ in tiers)
  power = sum(n * w for n, w in tiers)
  q = Problem([[n] * 6 for n, w in tiers], "common_bank_rating", unit)
  for i, (n, _) in enumerate(tiers):
    q.add("inventory", str(i), "installed", [(i * 6 + j, 1) for j in range(6)], "=", n, "units")

  def vector(include, weighted=False):
    return [
      (6 * i + j, w if weighted else 1)
      for i, (_, w) in enumerate(tiers)
      for j, (p, b) in enumerate(kernel.ROUTES)
      if include(p, b)
    ]

  for bank in range(3):
    q.add("primary_ports", str(bank), "installed", vector(lambda p, b, k=bank: p == k), "<=", (count + 2) // 3, "ports")
    q.add(
      "connected_ports",
      str(bank),
      "installed",
      vector(lambda p, b, k=bank: k in (p, b)),
      "<=",
      (2 * count + 2) // 3,
      "ports",
    )
    for state in range(-1, 3):
      if bank == state:
        continue
      terms = vector(lambda p, b, k=bank, j=state: p == k or (p == j and b == k), True)
      label = "normal" if state == -1 else "loss_of_" + str(state)
      pct = rule["study"]["normal_percent" if state == -1 else "transfer_percent"]
      q.add("demand", str(bank), label, terms, "<=", power * pct // 100, unit)
      q.minimize(label + "/" + str(bank), terms)
  q.schema()
  return q


def alternate(q, minimum):
  # Minimize-free feasibility on one stricter halfspace. Identical banks make every post-loss pair equivalent.
  objective = next(t for t in q.goals if t.target == "loss_of_0/1")
  q.add("strict_witness", "1", "loss_of_0", objective.terms, ">=", minimum + 1, "kW")
  return optimizer.solve(q, lower=minimum + 1, loose=True, work=0.75)


def checked(rule, problem, proposal, value):
  plan = proposal["plan"]
  result = kernel.assess(rule, plan)[1]
  answer = problem.check(plan)[1]
  lib.check(
    result and result == answer and result["value"] == proof.calculate(rule, proposal) == value,
    "Inconsistent dispatch arithmetic",
  )


def solve(rule):
  base = layout(rule)
  lower = proof.bound(rule)
  answer = optimizer.solve(base, lower=lower, work=1.5)
  info = dict(lower=lower, program=base.signature(), search=answer["status"], attained=False)
  if answer["status"] != "pass":
    return info, None, None
  optimum = dict(plan=answer["plan"])
  value = answer["value"]
  checked(rule, base, optimum, value)
  info.update(value=value, solver_bound=answer["solver_lower"])
  try:
    certificate = proof.certify(rule, optimum)
  except proof.Inconclusive as exc:
    return dict(info, reason=str(exc)), None, None
  info.update(attained=True, proof=certificate["cut"])
  other = alternate(layout(rule), value)
  info["alternative"] = other["status"]
  if other["status"] != "pass":
    return info, None, None
  additional = dict(plan=other["plan"])
  checked(rule, base, additional, other["value"])
  info.update(contrast=other["value"])
  return info, certificate, dict(reference=optimum, alternative=additional)


def equivalence(rule, measurement, certificate):
  # The boundary and scale remain in the delivered record. Ignore scale for the count of mathematical challenges.
  tiers = rule["observed"]["tiers"]
  factor = gcd(*(w for _, w in tiers))
  return lib.fingerprint(dict(study=rule["study"], tiers=[[n, w // factor] for n, w in tiers]))
