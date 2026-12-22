"""Study which single engineering checks are sensitive to current counterexamples.

Inject the omission through a local observer inside this process. No source file or submitted benchmark is changed.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import copy
from pathlib import Path
import sys
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "tools/environment_factory"))
from intake import configure, encode, file_sha, write  # noqa: E402

configure()
import challenge  # noqa: E402
from texsys.environments.verify import VERIFIERS, evaluate  # noqa: E402
from texsys.strict_json import load  # noqa: E402
from adjudicate import judge  # noqa: E402
from observations import reconcile  # noqa: E402
from texsys.environments.contracts import compile_contract  # noqa: E402
from texsys.evidence import canonical_json_digest  # noqa: E402


def extra(recipe, base, alternative):
  f, o = recipe["observed"], recipe["study"]
  family = recipe["family"]
  if family == "fabric":
    width = f["packages_per_node"]
    for name, count, leaves, spines in (
      ("one node missing", f["nodes"] - 1, width, 2),
      ("insufficient segregation", f["nodes"], max(width - 1, 1), 3),
      ("idle terminals", f["nodes"], width + 1, 2),
      ("too many uplinks", f["nodes"], width, o["ports"]),
      ("no surviving route", f["nodes"], width, 1),
    ):
      yield name, dict(plan=[[count, 1, leaves, spines]])
  if family == "thermal":
    for axis, key in enumerate(("liquid", "air")):
      sizes = o[key + "_kw"]
      heat = f["it_kw"] * f[key + "_pct"]
      units = (heat + 100 * max(sizes) - 1) // (100 * max(sizes))
      for name, qty in (("space", [0, 0, 32]), ("one_loss", [0, 0, units])):
        alternate = copy.deepcopy(alternative)
        alternate["plan"][axis] = qty
        if name == "space":
          alternate["plan"][axis][0] = 1
        yield name + " " + key, alternate
  if family == "diagnose":
    for v in range(min(12, len(o["endpoints"]))):
      indices = [i for i, edge in enumerate(o["probes"]) if v not in edge]
      yield f"missed endpoint {v}", dict(plan=indices)


def controls(recipe, candidate, other):
  cases = {}
  for name, design, expected in challenge.cases(recipe, candidate, other):
    cases.setdefault(encode(design), (name, design, expected))
  for name, design in extra(recipe, candidate, other):
    cases.setdefault(encode(design), (name, design, judge(recipe, design) is not None))
  return list(cases.values())


def changes(recipe, rule, mode):
  verify = VERIFIERS[recipe["family"]]

  def injector(f, o, plan, observe):
    def observer(name, target, case, value, bound, unit):
      if name == rule:
        if mode == "omit":
          return
        if mode == "omit_contingencies" and case != "normal":
          return
        if mode == "strict" and value == bound:
          bound -= 1
      observe(name, target, case, value, bound, unit)

    return verify(f, o, plan, observer)

  return injector


def boundary():
  # Equal duty at N-1 is admissible. No plant in the sample happens to have this exact duty.
  facts = {"heat_split": dict(air_pct=50, liquid_pct=50, it_kw=100)}
  key = canonical_json_digest(facts)
  evidence = dict(origin="synthetic:exact_duty", facts=key, seal=key, evidence=key, extractor=key)
  profile = compile_contract("thermal", facts, evidence)
  return profile, {"plan": [[2, 0, 0], [0, 0, 2]]}


def tasks(directory, summary, include_boundary):
  for code, row in summary["subjects"].items():
    if row["stage"] != "verified":
      continue
    for assignment in row["tasks"]:
      folder = directory / code / assignment
      profile = load(folder / "contract.json")
      expert = load(folder / "reference.json")
      other = load(folder / "alternative.json")
      yield code + "/" + assignment, profile, controls(profile["recipe"], expert, other)
  if include_boundary:
    profile, design = boundary()
    yield "synthetic/thermal", profile, [("equal after outage", design, True)]


def run(directory, include_boundary=True):
  summary = load(directory / "report.json")
  groups = defaultdict(dict)
  checks = Counter()
  independent = Counter()
  for identity, profile, suite in tasks(directory, summary, include_boundary):
    recipe = profile["recipe"]
    family = recipe["family"]
    for tag, design, expected in suite:
      baseline = evaluate(profile, encode(design))
      independent[str(expected)] += 1
      if expected != (judge(recipe, design) is not None) or baseline["status"] != ("pass" if expected else "fail"):
        raise ValueError((identity, tag, "independent disagreement"))
      outcomes = baseline["checks"]
      if not baseline["issue"]:
        checks["reconciled_rows"] += reconcile(recipe, design, baseline)
        checks["complete_reports"] += 1
      failed = {c["rule"] for c in outcomes if c["status"] == "fail"}
      for rule in {c["rule"] for c in outcomes}:
        modes = ["omit", "strict"]
        if rule in ("train_capacity", "heat_duty"):
          modes.append("omit_contingencies")
        for mode in modes:
          key = rule + "/" + mode
          info = groups[family].setdefault(
            key,
            dict(
              reached=0,
              triggered=0,
              changed=0,
              false_pass=0,
              false_fail=0,
              lost_evidence=0,
              example=None,
              evidence_example=None,
            ),
          )
          info["reached"] += 1
          if mode == "strict":
            exposed = expected and any(c["rule"] == rule and c["margin"] == 0 for c in outcomes)
          else:
            exposed = failed == {rule} and (
              mode == "omit"
              or all(c["case"] != "normal" or c["status"] == "pass" for c in outcomes if c["rule"] == rule)
            )
          if exposed:
            info["triggered"] += 1
          if (not exposed or info["example"]) and (info["evidence_example"] or baseline["issue"]):
            continue
          if mode == "strict" and not any(c["rule"] == rule and c["margin"] == 0 for c in outcomes):
            continue
          with patch.dict(VERIFIERS, {family: changes(recipe, rule, mode)}):
            verdict = evaluate(profile, encode(design))
          checks["injections"] += 1
          if not baseline["issue"] and not info["evidence_example"]:
            try:
              reconcile(recipe, design, verdict)
            except ValueError as exc:
              info["evidence_example"] = dict(
                task=identity, case=tag, candidate=baseline["candidate"], reason=str(exc), design=design
              )
          if verdict["status"] != baseline["status"] and not info["example"]:
            if verdict["status"] == "pass":
              err = "false_pass"
            elif verdict["status"] == "fail":
              err = "false_fail"
            else:
              err = "lost_evidence"
            info["changed"] += 1
            info[err] += 1
            info["example"] = dict(
              task=identity,
              case=tag,
              before=baseline["status"],
              mutant=verdict["status"],
              effect=err,
              candidate=baseline["candidate"],
              design=design,
            )
  for records in groups.values():
    for info in records.values():
      checks["mutants"] += 1
      checks["evidence_detected" if info["evidence_example"] else "evidence_undetected"] += 1
      checks["detected" if info["example"] else "undetected"] += 1
      if info["example"]:
        checks[info["example"]["effect"]] += 1
  return dict(
    format="texsys.transfer.mutation/2",
    synthetic_boundary_count=int(include_boundary),
    ledger=file_sha(HERE / "observations.py"),
    study=summary["semantic_digest"],
    runner=file_sha(Path(__file__)),
    counts=dict(checks),
    controls=dict(independent),
    families=dict(groups),
  )


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument("compiled", type=Path)
  p.add_argument("out", type=Path)
  p.add_argument("--source-only", action="store_true")
  args = p.parse_args()
  result = run(args.compiled, not args.source_only)
  write(args.out, result)
  print(result["counts"], result["controls"])
  for name, records in result["families"].items():
    print(name, [k for k, d in records.items() if not d["example"]])
