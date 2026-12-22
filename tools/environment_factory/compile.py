"""Compile source-bound design tasks. A study entry has identity and a locator, never a task or a solution."""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
import platform
from time import perf_counter

from intake import HERE, ROOT, STUDY, configure, digest, encode, file_sha, prepare, write

configure()

from texsys.environments.contracts import Outside, compile_contract, implementation, recipes  # noqa: E402
from texsys.environments.verify import evaluate  # noqa: E402
from texsys.environments.diagnostics import PROJECTORS, compose  # noqa: E402
from texsys.evidence import canonical_json_digest  # noqa: E402
from texsys.strict_json import load  # noqa: E402

import challenge  # noqa: E402
import construct  # noqa: E402
import contacts  # noqa: E402
import resources  # noqa: E402


def code_hashes():
  scripts = [
    HERE / f
    for f in (
      "intake.py",
      "contacts.py",
      "resources.py",
      "compile.py",
      "construct.py",
      "challenge.py",
      "locate.py",
      "predict.py",
      "ground.py",
      "scope.py",
      "uv.lock",
      "pyproject.toml",
    )
  ]
  return {
    **{p.relative_to(ROOT).as_posix(): file_sha(p) for p in scripts},
    **{"src/texsys/" + p: s for p, s in implementation().items()},
  }


def seal(study):
  return {
    "format": "texsys.transfer.freeze/1",
    "generator": code_hashes(),
    "cohort": file_sha(study / "sources.json"),
    "pages": file_sha(study / "pages.sha256"),
    "protocol": file_sha(STUDY / "protocol.md"),
    "extension": file_sha(STUDY / "generality.md"),
    "retrieval": file_sha(study / "retrieval.json") if (study / "retrieval.json").is_file() else None,
  }


def apply_recipe(folder, rec, case):
  kind = rec["variant"]
  spec = rec["recipe"]
  start = perf_counter()
  answer = construct.solve(spec)
  second = construct.variant(spec)
  if second == answer:
    raise ValueError("no_distinct_control")
  case["solve_ms"] += 1000 * (perf_counter() - start)
  start = perf_counter()
  tests = challenge.test(rec, answer, second, evaluate)
  checks = evaluate(rec, encode(answer))
  other = evaluate(rec, encode(second))
  case["qa_ms"] += 1000 * (perf_counter() - start)
  for filename, doc in [
    ("contract", rec),
    ("reference", answer),
    ("alternative", second),
    ("initial", challenge.broken(spec, answer)),
    ("control", checks),
    ("quality", other),
    ("qa", tests),
  ]:
    write(folder / kind / (filename + ".json"), doc)
  conflicts = [tag for tag, (expected, measured) in tests.items() if measured != expected]
  case["qa"][kind] = dict(
    samples=len(tests),
    conflicts=conflicts,
    primary=checks["metrics"],
    alternative=other["metrics"],
    bound=checks["quality"],
    alternate_bound=other["quality"],
    different_quality=checks["quality"] != other["quality"],
  )
  if conflicts:
    case["blockers"].append("judge_disagreement")
  else:
    case["tasks"][kind] = rec["digest"]
  return answer


def compile_one(folder, corpus, item, extractor, proposal=None):
  timing = perf_counter()
  case = dict(
    format=item["source"],
    split=item["split"],
    stage="source",
    label=item["label"],
    tasks={},
    qa={},
    blockers=[],
    warnings=[],
    read_ms=0.0,
    solve_ms=0.0,
    qa_ms=0.0,
  )
  if item["seal"] is None:
    case.update(stage="unavailable", blockers=["retrieval_failed: " + item["retrieval_failure"]], wall_ms=0.0)
    return case
  try:
    if item["source"] in contacts.READERS:
      facts, evidence = contacts.extract(corpus, item)
    else:
      facts, evidence = resources.extract(corpus, item, proposal)
    if proposal is not None:
      case["proposal"] = {k: evidence["model"][k] for k in ("status", "grade", "attempts")}
      case["locate_ms"] = round(proposal["seconds"] * 1000, 4)
    case["read_ms"] = 1000 * (perf_counter() - timing)
    case["warnings"] = evidence["warnings"]
    case["stage"] = "facts" if facts else "partial"
    case["capabilities"] = sorted(facts)
    case["bytes"] = (
      sum((corpus / n).stat().st_size for n in evidence["files"])
      if "files" in evidence
      else (corpus / item["path"]).stat().st_size
    )
    origin = dict(
      origin=item["origin"],
      seal=item["seal"],
      facts=canonical_json_digest(facts),
      evidence=canonical_json_digest(evidence),
      extractor=extractor,
    )
    write(folder / "source.json", dict(lineage=origin, facts=facts, evidence=evidence))
    if not facts:
      case["blockers"] = evidence["warnings"] or ["unresolved_input"]
    case["extensions"] = {}
    for family, _ in recipes(facts):
      case["stage"] = "recipe"
      try:
        parent = compile_contract(family, facts, origin)
        answer = apply_recipe(folder, parent, case)
        if parent["recipe"]["family"] in PROJECTORS and family in case["tasks"]:
          start = perf_counter()
          try:
            child = compose(family, facts, origin, answer)
            apply_recipe(folder, child, case)
            case["extensions"][family] = "diagnose" if child["variant"] in case["tasks"] else "judge_disagreement"
          except Outside as unsupported:
            case["extensions"][family] = str(unsupported)
          case["extension_ms"] = round(case.get("extension_ms", 0) + 1000 * (perf_counter() - start), 4)
      except Outside as exc:
        case["blockers"].append(str(exc))
        case["stage"] = "unsupported"
    if facts and case["blockers"] and not case["tasks"]:
      case["stage"] = "unsupported"
    if case["tasks"]:
      case["stage"] = "conditional" if evidence.get("model", {}).get("grade") == "conditional" else "verified"
    if any(v["conflicts"] for v in case["qa"].values()):
      case["stage"] = "quarantine"
      case["tasks"] = {}
  except (contacts.Unsupported, Outside) as exc:
    case["blockers"].append(str(exc))
    case["stage"] = "unsupported"
  except Exception as exc:
    case["blockers"].append(f"{type(exc).__name__}: {str(exc)[:180]}")
    case["stage"] = "error"
    case["tasks"] = {}
  if not case["read_ms"]:
    case["read_ms"] = 1000 * (perf_counter() - timing)
  case["wall_ms"] = round(1000 * (perf_counter() - timing), 4)
  for name in ("read_ms", "solve_ms", "qa_ms"):
    case[name] = round(case[name], 4)
  return case


def proposals(directory, subjects, selected):
  if directory is None:
    return {}
  required = {
    k
    for k, item in subjects.items()
    if item["source"] == "html" and item["seal"] is not None and (selected == "all" or item["split"] == selected)
  }
  files = {p.stem: p for p in directory.glob("*.json")}
  if not required or files.keys() != required or any(p.is_symlink() for p in files.values()):
    raise ValueError("Expected one proposal receipt per selected document, including failures.")
  return {code: load(path) for code, path in sorted(files.items())}


def run(corpus, out, study, selected, frozen=None, online=False, proposed=None):
  t = perf_counter()
  inputs = seal(study)
  if selected != "dev" and not frozen:
    raise ValueError("Provide an independently frozen compiler for holdout reports.")
  if frozen and inputs != load(frozen):
    raise ValueError("Compiler, policy, or cohort changed; use a new revision.")
  out.mkdir(parents=True, exist_ok=False)
  write(out / "freeze.json", inputs)
  sources = prepare(corpus, online=online, study=study)
  write(out / "material.json", sources)
  hints = proposals(proposed, sources["subjects"], selected)
  if hints:
    write(out / "proposals.json", hints)
  versions = canonical_json_digest(inputs["generator"])
  cases = {}
  for code, item in sources["subjects"].items():
    if selected != "all" and item["split"] != selected:
      continue
    row = compile_one(out / code, corpus, item, versions, hints.get(code))
    cases[code] = row
    print(code, row["stage"], list(row["tasks"]), row["wall_ms"], row["blockers"], flush=True)
  if not cases or inputs != seal(study) or hints != proposals(proposed, sources["subjects"], selected):
    raise ValueError("Compilation not stationary or empty sample.")
  stats = Counter(v["stage"] for v in cases.values())
  result = dict(
    format="texsys.transfer.audit/1",
    frozen=canonical_json_digest(inputs),
    python=platform.python_version(),
    selected=selected,
    material_s=sources["wall_s"],
    wall_s=round(perf_counter() - t, 5),
    subjects=cases,
    counts=dict(stats),
    products=stats["verified"],
    proposals=canonical_json_digest(hints),
    tasks=sum(len(v["tasks"]) for v in cases.values() if v["stage"] == "verified"),
    conditional_tasks=sum(len(v["tasks"]) for v in cases.values() if v["stage"] == "conditional"),
    product_releases=0,
  )
  report = {code: {k: v for k, v in row.items() if not k.endswith("_ms")} for code, row in cases.items()}
  result["semantic_digest"] = digest(encode(report))
  write(out / "report.json", result)
  print(result["semantic_digest"], result["counts"], result["tasks"])
  return int(stats.get("error", 0) > 0 or any("judge_disagreement" in x["blockers"] for x in cases.values()))


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument("corpus", type=Path)
  p.add_argument("output", type=Path)
  p.add_argument("--study", type=Path, default=STUDY)
  p.add_argument("--fetch", action="store_true")
  p.add_argument("--proposals", type=Path)
  p.add_argument("--freeze-only", action="store_true", help="Write a pre-run receipt without opening subject files.")
  p.add_argument("--split", choices=("dev", "reserve", "all", "external"), default="dev")
  p.add_argument("--frozen", type=Path)
  args = p.parse_args()
  if args.freeze_only:
    write(args.output, seal(args.study))
    raise SystemExit(0)
  raise SystemExit(
    run(args.corpus.resolve(), args.output, args.study, args.split, args.frozen, args.fetch, args.proposals)
  )
