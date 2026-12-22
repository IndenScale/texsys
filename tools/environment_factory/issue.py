"""Single admission path from previously validated evidence into frozen task recipes, independent of medium."""

from __future__ import annotations

from time import perf_counter

import compile as frozen
from intake import encode, digest, write
from texsys.environments.contracts import Outside, compile_contract, recipes
from texsys.environments.diagnostics import PROJECTORS, compose


def fingerprint(obj):
  return digest(encode(obj))


def issue(out, source, facts, evidence, extractor):
  if (
    not source.get("origin")
    or not source.get("seal")
    or not extractor
    or not facts
    or not evidence
    or evidence.get("source") != source["seal"]
  ):
    raise ValueError("Missing source authority")
  lineage = dict(
    origin=source["origin"],
    seal=source["seal"],
    extractor=extractor,
    facts=fingerprint(facts),
    evidence=fingerprint(evidence),
  )
  write(out / "source.json", dict(lineage=lineage, facts=facts, evidence=evidence))
  case = dict(
    label=source["label"],
    qa={},
    tasks={},
    blockers=[],
    extensions={},
    solve_ms=0.0,
    qa_ms=0.0,
    capabilities=sorted(facts),
  )
  start = perf_counter()
  for variant, _ in recipes(facts):
    try:
      parent = compile_contract(variant, facts, lineage)
      solution = frozen.apply_recipe(out, parent, case)
    except Outside as exc:
      case["blockers"].append(str(exc))
      continue
    if variant in case["tasks"] and parent["recipe"]["family"] in PROJECTORS:
      try:
        derivative = compose(variant, facts, lineage, solution)
        frozen.apply_recipe(out, derivative, case)
        case["extensions"][variant] = "diagnose" if derivative["variant"] in case["tasks"] else "judge_disagreement"
      except Outside as exc:
        case["extensions"][variant] = str(exc)
  case["stage"] = "verified" if case["tasks"] else "unsupported"
  if any(c["conflicts"] for c in case["qa"].values()):
    case.update(stage="quarantine", tasks={})
  case["task_ms"] = round((perf_counter() - start) * 1000, 5)
  return case
