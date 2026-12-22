"""Measure the actual cost of adding immutable source groups one at a time to a growing study."""

from __future__ import annotations
from argparse import ArgumentParser
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
import shutil
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[2] / "tools/environment_factory/recordings")]
import bank  # noqa: E402
from record_paths import local, source_batch, check, partition  # noqa: E402

MACHINE = "sha256:3f74903f24be9a6b5fe91d138d82c48949937cd089c8ffae69ca7d974906c466"
DEV = "sha256:e975762ec9571e3bf5df90d6d49e82d7917321db7c4b109a3e5faf5dc4947f50"
# Classification by published physical boundary. This file never dispatches a reading or design policy.
COHORTS = [
  ("esif", ["dev/esif"]),
  ("frontier", ["dev/frontier"]),
  ("demonstrator", ["reserve/z14163174"]),
  ("laboratory", ["reserve/z19398358", "reserve/z24831920/AAU.tar.xz"]),
  ("tunnel", ["reserve/z23237930"]),
  ("mp_system", ["reserve/z7588815"]),
  ("legacy_room", ["reserve/z24831920/PSNC.tar.xz"]),
  ("former", ["superseded"]),
]


def stage(src, groups, dst):
  t = perf_counter()
  for group in groups:
    source = src / group
    check(not source.is_symlink() and source.resolve().is_relative_to(src.resolve()), "Invalid cohort")
    target = dst / group
    check(not target.exists(), "Overlapping cohort")
    target.parent.mkdir(exist_ok=True, parents=True)
    if source.is_dir():
      shutil.copytree(source, target, symlinks=True)
    else:
      shutil.copyfile(source, target)
  return round(1000 * (perf_counter() - t), 3)


def simulate(driver, source, cohorts, engine, origin, output):
  check(not output.exists(), "Use a fresh receipt")
  original = partition.inventory(source)
  results = {}
  with TemporaryDirectory(dir=output.parent) as temp:
    home = Path(temp)
    view = home / "stream"
    prior = None
    before = 0
    observed = set()
    kinds = set()
    expected = set()
    last_ids = set()
    for idx, (tag, paths) in enumerate(cohorts):
      prepare = stage(source, paths, view)
      folder = home / str(idx)
      added = {k for k in original["entries"] if any(k == root or k.startswith(root + "/") for root in paths)}
      check(added and not expected.intersection(added) and tag not in results, "Invalid cohort definition")
      expected.update(added)
      receipt = source_batch.build(driver, view, folder, engine, prior)
      root = source_batch.trusted(driver, folder, receipt["content"], view)
      report = local.load(root / "report.json")
      timings = local.load(folder / "timing.json")
      facts = report["sources"]
      jobs = [v for row in facts.values() for v in row["objects"] if row["admission"] == "pass"]
      forms = {v["form"] for v in jobs}
      tags = {v["task"] for v in jobs}
      check(
        expected == set(facts) and before == receipt["cached"] and tags >= observed and forms >= kinds,
        "Inexact or contaminated reuse",
      )
      tasks = local.load(folder / "batch/timing.json") if (folder / "batch").exists() else {}
      check(len(tasks.get("cached", [])) == len(last_ids) if prior else True, "Uncached compiled projection")
      last_ids = tasks.get("measurements", {}).keys()
      record = dict(
        members=paths,
        inputs=len(added),
        added_bytes=sum(facts[f]["bytes"] for f in added),
        admitted=sum(facts[f]["status"] == "pass" for f in added),
        added_designs=len(tags - observed),
        added_decision_classes=len(forms - kinds),
        copied_ms=prepare,
        parse_ms=round(sum(timings["sources"][k]["ms"] for k in added), 3),
        evaluation_ms=round(sum(t.get("total_ms", 0) for t in tasks.get("measurements", {}).values()), 3),
        harbor_ms=tasks.get("harbor_ms"),
        reused_sources=before,
        reused_projections=len(tasks.get("cached", [])),
        total_compilation_ms=receipt["total_ms"],
        fingerprint=receipt["content"],
        pool=receipt["files"],
      )
      results[tag] = record
      print(tag, record["admitted"], record["added_decision_classes"], record["total_compilation_ms"], flush=True)
      before = len(facts)
      observed = tags
      kinds = forms
      prior = folder, receipt["content"]
    check(
      prior and prior[1] == origin and partition.inventory(view) == original == partition.inventory(source),
      "Cold and incremental delivery differ",
    )
  measurements = list(results.values())
  return dict(
    format="texsys.material.growth/1",
    program=local.file_sha(Path(__file__)),
    engine=engine,
    final=origin,
    order=list(results),
    groups=results,
    median_ms_all_steps=median(x["total_compilation_ms"] for x in measurements),
    human_time_s=None,
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  a = p.parse_args()
  base = a.work.resolve()
  target = base / "growth.json"
  result = simulate(bank, base.parent / "telemetry12/originals", COHORTS, MACHINE, DEV, target)
  local.write(target, result)
  print(json.dumps([local.file_sha(target), result["median_ms_all_steps"]]))
