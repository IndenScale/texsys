"""An additive inventory reader over a frozen run. Every input, supported or not, stays in the denominator."""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
import re
from time import perf_counter

import compile as base
from intake import HERE, ROOT, STUDY, digest, encode, file_sha, read_study, write
import table_reader

from texsys.environments.contracts import Outside, compile_contract, recipes
from texsys.environments.diagnostics import compose
from texsys.strict_json import load


def freeze(study, original):
  previous = base.seal(study)
  if previous != load(original / "freeze.json"):
    raise ValueError("regenerate or recover the matching baseline first")
  extension = {
    path.relative_to(ROOT).as_posix(): file_sha(path)
    for path in [HERE / "table_reader.py", HERE / "columns.toml", Path(__file__).resolve(), STUDY / "catalog.md"]
  }
  report = load(original / "report.json")
  filtered = {k: {a: v for a, v in r.items() if not a.endswith("_ms")} for k, r in report["subjects"].items()}
  if fingerprint(filtered) != report["semantic_digest"] or fingerprint(previous) != report["frozen"]:
    raise ValueError("untrusted parent summary")
  return dict(
    format="texsys.transfer.inventory/1",
    parent=report["semantic_digest"],
    previous=previous,
    generator={**previous["generator"], **extension},
    model_receipts=report["proposals"],
  )


def fingerprint(obj):
  return digest(encode(obj))


def same_source(row, item, origin):
  if any(origin["lineage"][k] != item[k] for k in ("origin", "seal")) or any(
    fingerprint(origin[k]) != origin["lineage"][k] for k in ("facts", "evidence")
  ):
    raise ValueError("unbound evidence")
  if row["stage"] == "verified" and not row.get("tasks"):
    raise ValueError("verified without a task")


def transfer(row, item, old, new):
  # Preserve the baseline exactly. No arbitrary files, symlinks or code copied.
  if not (old / "source.json").is_file():
    if row["tasks"]:
      raise ValueError("untraceable task")
    return
  data = load(old / "source.json")
  same_source(row, item, data)
  write(new / "source.json", data)
  source = data["lineage"]
  for key, want in row["tasks"].items():
    if not re.fullmatch(r"(?:diagnose-)?(?:fixture|fabric|thermal|transfer)(?:-\d{2,4})?", key):
      raise ValueError("unrecognized task key")
    original = old / key
    if key.startswith("diagnose-"):
      parent = key.removeprefix("diagnose-")
      if parent not in row["tasks"]:
        raise ValueError("missing parent")
      contract = compose(parent, data["facts"], source, load(old / parent / "reference.json"))
    else:
      contract = compile_contract(key, data["facts"], source)
    if contract != load(original / "contract.json") or contract["digest"] != want:
      raise ValueError("changed input contract")
    for name in ("reference", "alternative", "initial", "control", "quality", "qa", "contract"):
      write(new / key / (name + ".json"), load(original / (name + ".json")))


def adopt(row, item, new, evidence, extractor):
  facts = {"compute_pool": [v["value"] for v in evidence["claims"]["partition"]]}
  lineage = dict(
    origin=item["origin"],
    seal=item["seal"],
    facts=fingerprint(facts),
    evidence=fingerprint(evidence),
    extractor=extractor,
  )
  same_source(row, item, dict(lineage=lineage, facts=facts, evidence=evidence))
  write(new / "source.json", dict(lineage=lineage, facts=facts, evidence=evidence))
  row.update(
    stage="unsupported",
    capabilities=sorted(facts),
    tasks={},
    qa={},
    extensions={},
    blockers=[],
    warnings=evidence["warnings"],
    prior_solve_ms=row["solve_ms"],
    prior_qa_ms=row["qa_ms"],
    solve_ms=0.0,
    qa_ms=0.0,
    extension_ms=0.0,
  )
  for key, _ in recipes(facts):
    try:
      contract = compile_contract(key, facts, lineage)
      answer = base.apply_recipe(new, contract, row)
      if key not in row["tasks"]:
        continue
      start = perf_counter()
      try:
        derived = compose(key, facts, lineage, answer)
        base.apply_recipe(new, derived, row)
        row["extensions"][key] = "diagnose" if derived["variant"] in row["tasks"] else "judge_disagreement"
      except Outside as exc:
        row["extensions"][key] = str(exc)
      row["extension_ms"] += 1000 * (perf_counter() - start)
    except Outside as exc:
      row["blockers"].append(str(exc))
  if any(q["conflicts"] for q in row["qa"].values()):
    row.update(stage="quarantine", tasks={})
  elif row["tasks"]:
    row["stage"] = "verified"
  for k in ("solve_ms", "qa_ms", "extension_ms"):
    row[k] = round(row[k], 4)


def augment(corpus, original, out, key, row, item, extractor):
  old = original / key
  target = out / key
  evidence = None
  entry = dict(parent_stage=row["stage"], disposition="unchanged", records=[], exceptions=[])
  elapsed = 0
  if item["source"] == "html" and item["seal"]:
    path = corpus / item["path"]
    raw = path.read_bytes()
    if digest(raw) != item["seal"]:
      raise ValueError("unbound page")
    started = perf_counter()
    claims, flags = table_reader.extract(raw)
    row["tables_ms"] = round((perf_counter() - started) * 1000, 4)
    entry.update(records=claims, exceptions=flags, disposition="unresolved")
    if claims:
      if row["stage"] == "verified":
        prior = load(old / "source.json")["facts"]["compute_pool"]
        known = [prior] if isinstance(prior, dict) else prior

        def counts(values):
          return sorted([v["nodes"], v["packages_per_node"]] for v in values)

        entry["disposition"] = "same" if counts(known) == counts([v["value"] for v in claims]) else "different_scope"
      elif row["stage"] in ("partial", "conditional", "unsupported"):
        entry["disposition"] = "attempt"
        evidence = dict(
          claims={"partition": claims},
          warnings=["row_inventory_not_a_site_total"],
          unresolved=flags,
          parser=["lxml", "html.parser"],
          source=item["seal"],
        )
        adopt(row, item, target, evidence, extractor)
        entry["disposition"] = "gained" if row["stage"] == "verified" else "blocked"
    elapsed = (perf_counter() - started) * 1000
    row["catalog_ms"] = round(elapsed, 4)
    row["read_ms"] = round(row["read_ms"] + row["tables_ms"], 4)
    row["wall_ms"] = round(row["wall_ms"] + elapsed, 4)
    row["catalog"] = entry["disposition"]
  if evidence is None:
    transfer(row, item, old, target)
  return entry


def run(corpus, study, original, out, seal):
  t = perf_counter()
  frozen = freeze(study, original)
  if frozen != load(seal):
    raise ValueError("frozen protocol mismatch")
  subjects, _ = read_study(study)
  parent = load(original / "report.json")
  material = load(original / "material.json")
  rows = parent["subjects"]
  if subjects != material["subjects"] or subjects.keys() != rows.keys():
    raise ValueError("a complete study is required")
  out.mkdir(parents=True, exist_ok=False)
  write(out / "material.json", material)
  write(out / "freeze.json", frozen)
  extractor = fingerprint(frozen["generator"])
  entries = {}
  for key, row in sorted(rows.items()):
    entries[key] = augment(corpus, original, out, key, row, subjects[key], extractor)
  if frozen != freeze(study, original):
    raise ValueError("run inputs changed")
  write(out / "inventory.json", entries)
  report = {k: {a: v for a, v in r.items() if not a.endswith("_ms")} for k, r in rows.items()}
  counts = Counter(r["stage"] for r in rows.values())
  elapsed = round(perf_counter() - t, 5)
  summary = dict(
    parent,
    semantic_digest=fingerprint(report),
    frozen=fingerprint(frozen),
    catalog_s=elapsed,
    wall_s=parent["wall_s"] + elapsed,
    tasks=sum(len(r["tasks"]) for r in rows.values() if r["stage"] == "verified"),
    conditional_tasks=sum(len(r["tasks"]) for r in rows.values() if r["stage"] == "conditional"),
    products=counts["verified"],
    counts=dict(counts),
    inventory=file_sha(out / "inventory.json"),
  )
  write(out / "report.json", summary)
  print(
    summary["tasks"],
    summary["counts"],
    {k: len(e["records"]) for k, e in entries.items() if e["disposition"] == "gained"},
  )
  return int(bool(counts["quarantine"] or counts["error"]))


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument("corpus", type=Path)
  p.add_argument("original", type=Path)
  p.add_argument("out", type=Path)
  p.add_argument("--study", type=Path, default=STUDY)
  options = p.add_mutually_exclusive_group(required=True)
  options.add_argument("--freeze-only", action="store_true")
  options.add_argument("--frozen", type=Path)
  a = p.parse_args()
  if a.freeze_only:
    write(a.out, freeze(a.study, a.original))
  else:
    raise SystemExit(run(a.corpus, a.study, a.original, a.out, a.frozen))
