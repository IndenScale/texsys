"""Award quality only for feasible designs with an independently checkable matching bound and witness."""

from __future__ import annotations
from fractions import Fraction
import json
from pathlib import Path

import dual
from texsys.environments.contracts import current
from texsys.environments.verify import evaluate
from texsys.evidence import canonical_json_digest as digest, file_digest

DIRECTORY = Path(__file__).resolve().parent
LIBRARY = ("attainment.py", "dual.py", "objective_cli.py")
FORMAT = "texsys.attained/1"
SUPPORTED = {"fixture", "diagnose", "fabric", "transfer", "thermal"}
require = dual.require


def engine(root=DIRECTORY):
  return digest({p: file_digest(root / p) for p in LIBRARY})


def encode(obj):
  return json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def issue(contract, design):
  current_model = current(contract)
  bound = dual.calculate(current_model)
  hard = evaluate(contract, encode(design))
  require(
    hard["status"] == "pass"
    and hard["reward"] == 1
    and hard["contract"] == contract["digest"]
    and hard["product_release"] is False,
    "Witness fails hard constraints",
  )
  quality = hard["quality"]
  require(
    type(quality["value"]) is int and 0 < bound["value"] <= quality["value"],
    "Claimed lower bound exceeds feasible score",
  )
  if quality["value"] != bound["value"]:
    return None
  data = dict(
    format=FORMAT,
    contract=contract["digest"],
    runtime=contract["runtime"],
    engine=engine(),
    metric=quality["metric"],
    direction="min",
    lower=bound["value"],
    proof=bound,
    witness=design,
    decision=hard["digest"],
  )
  return dict(data, digest=digest(data))


def recover(contract, certificate):
  require(
    isinstance(certificate, dict)
    and certificate.get("format") == FORMAT
    and contract["digest"] == certificate.get("contract"),
    "Unbound certificate",
  )
  reference = issue(contract, certificate.get("witness"))
  require(reference is not None and digest(certificate) == digest(reference), "Modified or insufficient proof")
  return reference


def assess(contract, certificate, raw):
  """The candidate bytes drive the original verifier. Candidate-authored scores are never an argument."""
  attested = recover(contract, certificate)
  hard = evaluate(contract, raw)
  require(
    hard["status"] in {"pass", "fail", "error", "indeterminate"}
    and hard["reward"] == int(hard["status"] == "pass")
    and hard["product_release"] is False,
    "Hard verdict changed",
  )
  value = ratio = gap = None
  target = attested["lower"]
  rewards = dict(reward=hard["reward"], efficiency=0.0, at_bound=0)
  if hard["reward"]:
    require(
      hard["checks"] and all(row["status"] == "pass" for row in hard["checks"]) and hard["issue"] is None,
      "Incomplete hard assessment",
    )
    score = hard["quality"]
    value = score["value"]
    require(
      score["metric"] == attested["metric"] and type(value) is int and value >= target,
      "Better than mathematical lower bound",
    )
    r = Fraction(target, value)
    ratio = [r.numerator, r.denominator]
    gap = value - target
    rewards["efficiency"] = round(float(r), 12)
    rewards["at_bound"] = int(gap == 0)
  else:
    require(hard["quality"] is None, "Ineligible quality")
  data = dict(
    format="texsys.optimality.score/1",
    contract=contract["digest"],
    certificate=attested["digest"],
    decision=hard["digest"],
    status=hard["status"],
    bound=target,
    value=value,
    metric=attested["metric"],
    quality_available=bool(hard["reward"]),
    gap=gap,
    exact_ratio=ratio,
    rewards=rewards,
  )
  return hard, dict(data, digest=digest(data))
