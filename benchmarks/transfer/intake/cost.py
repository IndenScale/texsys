"""One-file additions drawn without regard to solution quality. Measure actual reuse and full re-publication."""

from __future__ import annotations
import argparse
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from time import perf_counter

from novel import HERE, seal, check, read_receipt, file_sha, load, write
from pipeline import build


def trial(src, base, anchor, engine, old, row, work, n):
  name = Path(row["member"]).name
  source = src / row["member"]
  check(file_sha(source) == row["seal"], "Unbound addition")
  extra = work / "batch"
  shutil.copytree(src / "dev", extra)
  shutil.copyfile(source, extra / name)
  result = {}
  for mode in ["reuse", "cold"] if n % 2 == 0 else ["cold", "reuse"]:
    out = work / mode
    t0 = perf_counter()
    stats = build(extra, out, previous=(base, anchor) if mode == "reuse" else None, require_engine=engine)
    total = (perf_counter() - t0) * 1000
    uid = load(out / "release/inputs.json")["entries"][name]["subject"]
    timing = load(out / "timings.json")
    result[mode] = dict(
      external_ms=round(total, 4),
      discovery_ms=timing["discovery_ms"],
      export_ms=timing["export_ms"],
      added_unit=timing["units"][uid],
      cached=stats["cached"],
      content=stats["content"],
    )
    check(stats["documents"] == old["documents"] + 1, "Missing file")
    if mode == "reuse":
      check(stats["cached"] == old["materials"], "Cache miss")
  check(result["reuse"]["content"] == result["cold"]["content"], "Incremental divergence")
  return dict(added={k: stats[k] - old[k] for k in ["materials", "eligible", "variants", "classes"]}, runs=result)


def run(source, lock, measurement, base, dest, repeats):
  study = load(measurement)
  check(file_sha(lock) == study["freeze"] and load(lock) == seal(), "Freeze drift")
  panel = load(HERE / "panel.json")
  dev = study["stages"]["dev"]
  old = load(read_receipt(base, dev["content"]) / "summary.json")
  check(old == dev["summary"], "Reference summary")
  selected = {}
  for code, info in sorted(study["stages"]["blind"]["entries"].items()):
    kind = info["kind"]
    selected.setdefault(kind + "/first", code)
    if info["admission"] == "pass":
      selected.setdefault(kind + "/first_eligible", code)
  data = {}
  for code in sorted(set(selected.values())):
    data[code] = []
    for n in range(repeats):
      with TemporaryDirectory(dir=dest.parent) as tmp:
        result = trial(source, base, dev["content"], load(lock)["engine"], old, panel["entries"][code], Path(tmp), n)
      data[code].append(result)
      print(
        code,
        n,
        result["added"],
        round(result["runs"]["reuse"]["external_ms"]),
        round(result["runs"]["cold"]["external_ms"]),
        flush=True,
      )
    check(len({r["runs"]["cold"]["content"] for r in data[code]}) == 1, "Replay drift")
  write(
    dest,
    dict(
      format="texsys.intake.marginal/1",
      selection=selected,
      baseline=dev["content"],
      cases=data,
      repeats=repeats,
      comparison=file_sha(measurement),
      freeze=study["freeze"],
    ),
  )


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__)
  for k in ["source", "lock", "measurement", "base", "dest"]:
    p.add_argument(k, type=Path)
  p.add_argument("--repeats", type=int, choices=range(1, 10), default=3)
  a = p.parse_args()
  run(a.source, a.lock, a.measurement, a.base, a.dest, a.repeats)
