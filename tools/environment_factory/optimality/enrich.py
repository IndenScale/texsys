"""Quality compilation over an existing, feasible hard contract. No labels or expected scores enter the proof."""

from __future__ import annotations
from pathlib import Path
import sys
from collections import Counter
from functools import lru_cache

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [
  str(HERE),
  str(ROOT / "src"),
  str(ROOT / "benchmarks/transfer"),
  str(HERE.parent / "portfolio"),
  str(HERE.parent),
]
import quality  # noqa:E402
import attainment  # noqa:E402
from attainment import dual, encode, digest, evaluate, require, file_digest  # noqa:E402
import runtime  # noqa:E402
import aggregate  # noqa:E402


def version():
  core = [HERE / name for name in (*attainment.LIBRARY, "enrich.py", "overlay.py")]
  core.extend(
    ROOT / "benchmarks/transfer" / name for name in ("quality.py", "adjudicate.py", "observations.py", "harbor_pack.py")
  )
  return dict(
    format="texsys.optimality/1",
    checker=attainment.engine(),
    source=digest(runtime.freeze()),
    files={p.relative_to(ROOT).as_posix(): file_digest(p) for p in core},
  )


@lru_cache(maxsize=1024)
def proposed(recipe_blob, older):
  # Cache by complete recipe bytes and previous objective, never by orbit or product.
  from texsys.strict_json import loads

  recipe = loads(recipe_blob.decode())
  raw = loads(older.decode())
  plan, _, mechanism = quality.improve(recipe, raw)
  return plan, mechanism


def compile_quality(contract, reference):
  evidence = quality.check(contract, reference)
  recipe = contract["recipe"]
  old = evidence["quality"]
  bound = dual.calculate(recipe)
  require(old["value"] >= bound["value"], "Potentially invalid bound")
  method = "supplied_witness"
  best = reference
  upper = old["value"]
  if upper > bound["value"]:
    proposal, method = proposed(encode(recipe), encode(old))
    if proposal:
      trial = dict(plan=proposal)
      score = quality.check(contract, trial)
      if score["quality"]["value"] < upper:
        best = trial
        upper = score["quality"]["value"]
  certificate = attainment.issue(contract, best)
  entry = dict(
    admission="pass" if certificate else "indeterminate",
    reason=None if certificate else "bound_gap",
    family=recipe["family"],
    contract=contract["digest"],
    source=contract["source"]["seal"],
    design=digest(reference),
    hard=evidence["digest"],
    measured=old["value"],
    lower=bound["value"],
    prior_bound=old["lower_bound"],
    upper=upper,
    criterion=bound["method"],
    generation=method,
    improved=upper < old["value"],
    form=aggregate.signature(recipe),
  )
  require((certificate is not None) == (upper == bound["value"]), "Inconsistent proof")
  if certificate:
    entry["certificate"] = certificate["digest"]
    entry["controls"] = exercise(contract, reference, certificate)
  return entry, certificate


def alternate(recipe, best):
  values = best["plan"]
  kind = recipe["family"]
  if kind == "fixture":
    return dict(plan=[(k + 1) % recipe["study"]["frame_limit"] for k in values])
  if kind == "diagnose":
    return dict(plan=list(reversed(values)))
  if kind == "transfer":
    n = recipe["observed"]["active"] + 1
    return dict(plan=[[(a + 1) % n, (b + 1) % n] for a, b in values])
  if kind == "fabric" and len(values) > 1:
    return dict(plan=list(reversed(values)))
  if kind == "fabric" and values[0][0] > 1:
    q, *rest = values[0]
    return dict(plan=[[1, *rest], [q - 1, *rest]])
  return None


def exercise(contract, original, certificate):
  witness = certificate["witness"]
  test = dict(
    original=original,
    optimal=witness,
    self_report=dict(witness, reward=1, quality=1),
    missing=None,
    wrong_type=dict(plan=[False]),
    bad_json=b"!",
    false_witness=dict(witness, proof=certificate["digest"]),
  )
  expected = {
    "original": "pass",
    "optimal": "pass",
    "self_report": "fail",
    "missing": "indeterminate",
    "wrong_type": "fail",
    "bad_json": "error",
    "false_witness": "fail",
  }
  equiv = alternate(contract["recipe"], witness)
  if equiv and equiv != witness:
    test["equivalent"] = equiv
    expected["equivalent"] = "pass"
  stats = {}
  for role, design in test.items():
    blob = encode(design) if design is not None and not isinstance(design, bytes) else design
    hard, quality_score = attainment.assess(contract, certificate, blob)
    require(hard == evaluate(contract, blob) and hard["status"] == expected[role], "Altered hard judgement " + role)
    eligible = role in ("optimal", "original", "equivalent")
    require(bool(hard["reward"]) == eligible and eligible == quality_score["quality_available"], "Unqualified reward")
    if eligible:
      computed = quality.check(contract, design)
      require(computed["digest"] == hard["digest"], "Objective mismatch")
      if role != "original":
        require(quality_score["gap"] == 0 and quality_score["rewards"]["at_bound"] == 1, "Non-optimal witness")
    else:
      require(not any(quality_score["rewards"].values()), "Nonzero reward on blocked design")
    stats[role] = dict(
      status=hard["status"], decision=hard["digest"], grade=quality_score["digest"], rewards=quality_score["rewards"]
    )
  return stats


def summary(records):
  rows = list(records)
  eligible = [r for r in rows if r["admission"] == "pass"]
  return dict(
    contracts=len(rows),
    certified=len(eligible),
    incomplete=len(rows) - len(eligible),
    forms=len({r["form"] for r in rows}),
    proven_forms=len({r["form"] for r in eligible}),
    already_optimal=sum(r["measured"] == r["lower"] for r in rows),
    improved=sum(r["improved"] for r in rows),
    tighter_bound=sum(r["lower"] > r["prior_bound"] for r in rows),
    verdicts=dict(Counter(v["status"] for row in eligible for v in row["controls"].values())),
    transformations=dict(Counter(k for row in eligible for k in row["controls"])),
    families=dict(Counter(r["family"] for r in rows)),
    proven_families=dict(Counter(r["family"] for r in eligible)),
  )
