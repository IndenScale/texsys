"""Qualify first. Emit separate efficiency and attainment channels from administrator-bound arithmetic."""

from __future__ import annotations
from fractions import Fraction
from pathlib import Path
from texsys.evidence import canonical_json_digest as fingerprint, file_digest

FORMAT = "texsys.efficiency/1"
LIBRARY = ("quality_grade.py", "comparison.py", "capacity_proof.py", "procurement.py", "graded_cli.py")


def package_seal(home):
  if isinstance(home, dict):
    return fingerprint({n: file_digest(home[n]) for n in LIBRARY})
  return fingerprint({n: file_digest(home / n) for n in LIBRARY})


def sign(profile, method, lower, proof, engine):
  body = dict(format=FORMAT, contract=profile["digest"], method=method, lower=lower, evidence=proof, engine=engine)
  return dict(body, digest=fingerprint(body))


def lower_bound(profile, certificate, home=None):
  root = home or Path(__file__).resolve().parent
  mechanism = certificate["method"]
  lower = certificate["lower"]
  witness = certificate["evidence"]
  if (
    type(lower) is not int
    or lower <= 0
    or fingerprint(certificate) != fingerprint(sign(profile, mechanism, lower, witness, package_seal(root)))
  ):
    raise ValueError("Corrupted or unbound certificate")
  r = profile["recipe"]
  name = r["family"]
  if name == "recovery" and mechanism == "complete_enumeration":
    from comparison import frontier

    cases = frontier(r)
    if not cases or fingerprint(cases) != witness["key"] or min(cost for design, cost in cases) != lower:
      raise ValueError("Unproved annual target")
  elif name == "reserve" and mechanism == "integer_stock":
    from comparison import limits
    from capacity_proof import verify

    base = limits(r)
    value = base["lower"]
    if witness["cut"] is not None:
      value = max(value, verify(r, witness["cut"]))
    if base != witness["base"] or value != lower:
      raise ValueError("Unproved UPS capacity")
  elif name == "procure" and mechanism == "stock_deficit":
    from procurement import underlying, incremental
    from capacity_proof import verify

    original = underlying(r)
    if verify(original, witness["cut"]) <= original["study"]["parts"] or lower != min(p["va"] for p in incremental(r)):
      raise ValueError("Missing expansion justification")
  else:
    raise ValueError("Unknown efficiency dimension")
  return lower


def decision(profile, certificate, hard, home=None):
  if (
    hard["contract"] != profile["digest"]
    or hard["product_release"] is not False
    or type(hard["reward"]) is not int
    or hard["reward"] != int(hard["status"] == "pass")
    or hard["status"] not in ("pass", "indeterminate", "fail", "error")
    or fingerprint({k: v for k, v in hard.items() if k not in ("digest", "issues")}) != hard["digest"]
  ):
    raise ValueError("Hard decision drift")
  lower = lower_bound(profile, certificate, home)
  cost = None
  efficiency = None
  gap = None
  if hard["reward"]:
    if (
      not hard["quality"]
      or not hard["checks"]
      or hard["quality"]["direction"] != "min"
      or any(v["status"] != "pass" for v in hard["checks"])
    ):
      raise ValueError("Inconsistent feasibility")
    cost = hard["quality"]["value"]
    if type(cost) is not int or cost < lower:
      raise ValueError("Lower bound contradicted")
    efficiency = Fraction(lower, cost)
    gap = cost - lower
  elif hard["quality"] is not None:
    raise ValueError("Quality on invalid submission")
  rewards = dict(reward=hard["reward"], efficiency=float(efficiency or 0), at_bound=int(cost == lower))
  meta = dict(
    format=FORMAT,
    contract=profile["digest"],
    decision=hard["digest"],
    certificate=certificate["digest"],
    status=hard["status"],
    quality_available=efficiency is not None,
    bound=lower,
    value=cost,
    gap=gap,
    exact_ratio=[efficiency.numerator, efficiency.denominator] if efficiency else None,
    rewards=rewards,
  )
  return dict(meta, digest=fingerprint(meta))
