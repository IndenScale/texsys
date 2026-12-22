"""Measure the unmodified frozen time-series compiler on entirely new collections."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "telemetry")]
from ledger import local, load, current, partition, seal, version, check, RUNS  # noqa: E402
from receive import ids  # noqa: E402

REGISTRY = "sha256:befba8985715409147961cc3dde4bb42ee03b37384583c332e3d5cc82126af1a"
ORIGINAL = "sha256:58703d5ba6bc5975b0817418fc05d51834bedbb40430159a4808757a7fa088fe"


def population(work, acquisition):
  check(acquisition.isidentifier() and seal(work / "pool.json") == REGISTRY, "Invalid registry")
  pool = load(work / "pool.json")
  report = load(work / (acquisition + ".json"))
  check(pool["scripts"] == ids() and report["pool"] == REGISTRY, "Data acquisition drift")
  inventory = {}
  for key, source in pool["reserve"].items():
    check(seal(work / "catalog" / (key + ".json")) == source["revision"], "Changed original catalogue")
    for i, entry in enumerate(source["selected"], 1):
      inventory[f"{key}-{i:02d}"] = (key + "/" + entry["path"], entry["bytes"])
  seen = set()
  files = {}
  for row in report["results"]:
    name = row["group"] + "/" + row["path"]
    tag = row["id"]
    check(inventory[tag] == (name, row["expected"]) and tag not in seen, "Incomplete inventory")
    seen.add(tag)
    if row["status"] == "received":
      files[name] = dict(bytes=row["expected"], seal=row["seal"])
    else:
      check(row["status"] == "unavailable", "Unknown acquisition state")
  check(set(inventory) == seen, "Missing denominator")
  return files


def attempt(work, acquisition):
  check(version(local.batches.freeze(current)) == ORIGINAL == RUNS["exact"][3], "Existing evaluator changed")
  folder = work / "originals/reserve"
  out = work / "prior"
  check(not out.exists() and not (work / "before.json").exists(), "Preserve first run")
  expected = population(work, acquisition)
  filtered = work / "before-input"
  if filtered.exists():
    snap = load(filtered / "index.json")
    view = partition.verify(folder, filtered, snap)
  else:
    snap = partition.stage(folder, filtered)
    view = filtered / "data"
  check(snap["entries"] == expected and snap["ready"], "Source changed")
  run = local.batches.build(current, view, out, ORIGINAL)
  partition.verify(folder, filtered, snap)
  target = work / "before.json"
  local.write(
    target,
    dict(
      format="texsys.recorder.before/1",
      registry=REGISTRY,
      program=seal(Path(__file__)),
      acquisition=seal(work / (acquisition + ".json")),
      index=seal(filtered / "index.json"),
      engine=ORIGINAL,
      receipt=seal(out / "receipt.json"),
      content=run["content"],
    ),
  )
  print(seal(target), run["content"])


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  p.add_argument("--acquisition", default="downloads")
  a = p.parse_args()
  attempt(a.work.resolve(), a.acquisition)
