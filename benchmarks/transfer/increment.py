"""Append only novel tasks relative to a previously released Harbor corpus, preserving the disposition of every input."""

from __future__ import annotations
import argparse
from collections import Counter, defaultdict
from pathlib import Path
import json
from tempfile import TemporaryDirectory

from publish import (
  HERE,
  ROOT,
  TRACKS,
  fingerprint,
  file_digest,
  load,
  require,
  source_cases,
  certify,
  materialize,
  put,
  ProblemClasses,
  inventory,
)
from measure import timing


BATCHES = {
  "M": "native/dev-m2",
  "N": "native/test-n",
  "V51": "mlsystems/paired51",
  "V60": "mlsystems/paired60",
  "V61": "mlsystems/paired61",
}
PARENT = HERE / "evidence/transfer-5/dataset.json"
RECEIPTS = HERE / "evidence/transfer-6"


def prior(folder):
  """Start from the sealed V5 index and reconstitute each class from a verified contract."""
  receipt = load(PARENT)
  doc = load(folder / "index.json")
  require(receipt["index"] == fingerprint(doc), "Unexpected parent index")
  classes = ProblemClasses()
  for key, row in sorted(doc["examples"].items()):
    name = row["representative"]
    if name != key.replace("/", "-").lower():
      continue
    profile = load(folder / row["track"] / "tasks" / name / "tests/contract.json")
    require(profile["digest"] == row["contract"], "Old task identity mismatch")
    require(
      fingerprint({k: v for k, v in profile.items() if k != "digest"}) == row["contract"], "Old task contents mismatch"
    )
    require(classes.add(key, profile["recipe"]) == key, "Duplicate in prior representatives")
  require(len(classes.problems) == doc["classes"], "Incomplete baseline")
  return classes


def batch(root, name):
  where = root / BATCHES[name]
  report = load(where / "report.json")
  expected = load(RECEIPTS / (name + ".json"))
  frozen = load(where / "freeze.json")
  pcb = name in ("M", "N")
  archive = HERE / "evidence" / ("native/bridge-v2.json" if pcb else "structured/bridge.json")
  require(
    expected["semantic_digest"] == report["semantic_digest"] and expected["format"] == report["format"],
    "Different first pass",
  )
  require(fingerprint(frozen) == expected["frozen"] == report["frozen"] == fingerprint(load(archive)), "Wrong bridge")
  pinned = dict(frozen["base" if pcb else "parent"], **frozen["bridge"])
  if pcb:
    pinned.update({"tools/environment_factory/native/" + k: v for k, v in frozen["environment"]["adapter"].items()})
  for key, value in pinned.items():
    require(file_digest(ROOT / key) == value, "Modified dependency " + key)
  registry = load(HERE / ("native" if pcb else "structured") / "sources.json")["subjects"]
  subjects = {k: v for k, v in registry.items() if k.startswith(name)}
  require(subjects.keys() == report["subjects"].keys(), "Population mismatch")
  all_entries = list(source_cases(where, expected["semantic_digest"]))
  for key, profile, record, answer, checks in all_entries:
    code = record["code"]
    origin = subjects[code] if pcb else subjects[code]["system"]
    require(all(profile["source"][k] == origin[k] for k in ("seal", "origin")), "Provenance drift")
    require(profile["source"]["extractor"] == expected["frozen"], "Unpinned reader")
    source = load(where / code / "source.json")
    if pcb:
      artifact = root / "native" / "boards" / (code + ".kicad_pcb")
    else:
      artifact = root / "mlsystems" / "systems" / (code + ".json")
      log = subjects[code]["run"]
      if log and log.get("seal"):
        require(file_digest(root / "mlsystems" / "logs" / (code + ".txt")) == log["seal"], "Changed log")
      require(source["evidence"]["run"] == (log or {}), "Detached paired channels")
    require(file_digest(artifact) == origin["seal"] == source["evidence"]["source"], "Changed original")
    require(fingerprint(source["facts"]) == profile["source"]["facts"], "Changed input projection")
  return where, expected, all_entries


def identity(fields):
  def key(v):
    return " ".join(v.casefold().split()) if isinstance(v, str) else v

  return tuple(key(fields[k]) for k in ("cpu_model", "cpus", "device_model", "devices", "units"))


def quantify(report, seen, group):
  rows = report["subjects"]
  usable = {k: v for k, v in rows.items() if v["stage"] == "verified"}
  counters = {}
  for field in ("native_s", "read_ms", "solve_ms", "qa_ms", "task_ms", "wall_ms"):
    stats = timing([r[field] for r in rows.values() if r.get(field) is not None])
    if stats:
      counters[field] = stats
  measures = {}
  if group.startswith("V"):
    unpaired = load(HERE / "evidence/structured" / ("declaration-" + group[1:] + ".json"))
    require(unpaired["subjects"].keys() == rows.keys(), "Unpaired group differs")
    require(unpaired["frozen"] == report["frozen"], "Unpaired version differs")
    before = {k for k, row in unpaired["subjects"].items() if row["stage"] == "verified"}
    for name, f in [
      ("owner", lambda r: " ".join(r["fields"]["owner"].casefold().split())),
      ("model", lambda r: " ".join(r["fields"]["model"].casefold().split())),
      ("inventory", lambda r: identity(r["fields"])),
      ("device", lambda r: identity(r["fields"])[2]),
    ]:
      unique = {f(r) for r in rows.values() if "fields" in r}
      old = seen[name]
      admitted = {f(r) for r in usable.values()}
      measures[name] = dict(
        total=len(unique),
        first=len(unique - old),
        admitted=len(admitted),
        first_admitted=len(admitted - old),
        admitted_rows_first=sum(f(r) not in old for r in usable.values()),
      )
      old.update(unique)
    measures.update(
      unpaired=len(before),
      removed=sorted(before - usable.keys()),
      added=sorted(usable.keys() - before),
      allocated=sum(v["allocation_supported"] for v in usable.values()),
      probes=sum(v["local_probe"] for v in usable.values()),
      observations=dict(Counter(v["comparison"] for v in usable.values())),
      combinations=dict(Counter(tuple_key(v) for v in usable.values())),
    )
  else:
    measures.update(
      contacts=sum(v["contacts"] for v in usable.values()),
      native=dict(Counter(v.get("native", "unread") for v in rows.values())),
      native_on_usable=dict(Counter(v["native"] for v in usable.values())),
    )
  return dict(
    total=len(rows),
    subjects=len(usable),
    stages=dict(Counter(v["stage"] for v in rows.values())),
    blockers=dict(Counter(b for r in rows.values() for b in r["blockers"])),
    first_run=counters,
    **measures,
  )


def tuple_key(row):
  return "-".join(
    (
      row["comparison"],
      "allocation" if row["allocation_supported"] else "unknown",
      "local" if row["local_probe"] else "unscoped",
    )
  )


def extend(base):
  classes = prior(base / "release5")
  n = len(classes.problems)
  novel = []
  examples = {}
  groups = {}
  counts = Counter()
  seen = defaultdict(set)
  for group in BATCHES:
    jobs = set()
    where, report, entries = batch(base, group)
    meta = quantify(report, seen, group)
    histogram = Counter()
    fresh = Counter()
    sources = set()
    previous = set(classes.problems.values())
    for entry in entries:
      name, profile, record, answer, checks = entry
      code = record["code"]
      variant = profile["variant"]
      key = code + "/" + variant
      family = record["kind"]
      require(name == key.replace("/", "-").lower() and key not in examples, "Inconsistent task name")
      counts.update(certify(where / code / variant, profile, answer, record))
      histogram[family] += 1
      representative = classes.add(key, profile["recipe"])
      if representative == key:
        novel.append(entry)
        fresh[family] += 1
        sources.add(code)
      examples[key] = dict(
        track="diagnostics" if family == "diagnose" else "primary",
        representative=representative,
        first=representative == key,
        family=family,
        contract=profile["digest"],
        origin=profile["source"]["origin"],
        source=profile["source"]["seal"],
        group=group,
      )
      jobs.add(representative)
    groups[group] = dict(
      **meta,
      semantic_digest=report["semantic_digest"],
      frozen=report["frozen"],
      tasks=len(entries),
      families=dict(histogram),
      unique=len(jobs),
      earlier=len(jobs & previous),
      first=sum(fresh.values()),
      novel=dict(fresh),
      new_sources=sorted(sources),
    )
  require(n + len(novel) == len(classes.problems), "Unexpected change to classes")
  index = dict(
    format="texsys.transfer.increment/1",
    base=load(PARENT)["index"],
    prior=n,
    classes=len(novel),
    variants=len(examples),
    total=len(classes.problems),
    controls=dict(counts),
    groups=groups,
    examples=examples,
  )
  return index, novel


def emit(index, selected, out):
  out.mkdir(parents=True, exist_ok=False)
  proof = fingerprint(index)
  sizes = {}
  for track in TRACKS:
    qa = materialize(out / track, selected, proof, track, "6.0.0")
    require(
      set(qa)
      == {k.replace("/", "-").lower() for k, v in index["examples"].items() if v["track"] == track and v["first"]},
      "Unexpected class",
    )
    sizes[track] = len(qa)
  put(out / "index.json", index)
  return sizes


def run(base, dest, build):
  index, novel = extend(base.resolve())
  if build:
    require(not dest.exists() and not dest.is_symlink(), "New release path required")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=dest.parent) as directory:
      path = Path(directory) / "release"
      emit(index, novel, path)
      path.rename(dest)
  with TemporaryDirectory() as directory:
    path = Path(directory) / "expected"
    sizes = emit(index, novel, path)
    generated = inventory(path)
    require(inventory(dest) == generated, "Rebuilt task files differ")
    return dict(
      fingerprint=fingerprint(generated),
      files=sum(x is not None for x in generated.values()),
      index=fingerprint(index),
      tasks=sizes,
      controls=index["controls"],
      manifests={k: file_digest(dest / k / "dataset.toml") for k in TRACKS},
    )


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument("action", choices=["build", "verify"])
  p.add_argument("parent", type=Path)
  p.add_argument("output", type=Path)
  args = p.parse_args()
  print(json.dumps(run(args.parent, args.output, args.action == "build"), indent=2, sort_keys=True))
