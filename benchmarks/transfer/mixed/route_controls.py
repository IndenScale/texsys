"""Audit native scoring and source rebinding for every family. Tests are never exposed as new materials."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "tools/environment_factory/portfolio"))
import factory  # noqa:E402
from runtime import file_sha, check, write, load, fingerprint  # noqa:E402
from aggregate import read  # noqa:E402


def chosen(tasks):
  keys = {}
  for task, entry in sorted(tasks.items()):
    role = "primary" if entry["task"] == entry["representative"] else "equivalent"
    key = (entry["route"], entry["family"], role)
    keys.setdefault(key, task)
  return keys


def local(task, out):
  route = task["route"]
  tag = task["task"]
  folder = out / route
  if route == "declaration":
    root = folder / "release/compiled" / tag
    return read(root / "reference.json")
  if route == "notice":
    root = folder / "review/release"
    entry = read(root / "report.json")["tasks"][tag]
    return read(root / "parts" / entry["entry"] / (tag + ".json"))["job"][3]
  if route == "inventory":
    root = folder / "release"
    info = read(root / "catalog.json")["tasks"][tag]
    return read(root / "parts" / info["scope"] / "jobs" / (tag + ".json"))[3]
  if (folder / "projection").exists():
    folder = folder / "batch"
  root = folder / "release"
  entry = read(root / "report.json")["tasks"][tag]
  token = entry["code"] if route == "jig" else entry["source"]
  return read(root / "parts" / token / "packet.json")["choices"]["reference"]


def candidates(d, stem, work, alias):
  raw = local(d, work)
  if not alias:
    check(raw == load(work / d["package"] / "solution/design.json"), "Wrong Harbor witness")
  check(isinstance(raw, dict) and set(raw) == {"plan"}, "Not an independent plan")
  stem.mkdir()
  result = {}
  for key, blob in {
    "witness": raw,
    "self_report": dict(raw, reward=1, status="pass"),
    "invalid": dict(plan=[False]),
    "missing": None,
  }.items():
    path = stem / (key + ".json")
    result[key] = path
    if blob is not None:
      write(path, blob)
  return result


def control(source, out, pin, scope):
  run = factory.trusted(out, pin)
  jobs = read(run / "report.json")["tasks"]
  selection = chosen(jobs)
  trials = {}
  with TemporaryDirectory() as tmp:
    for i, ((route, family, role), task) in enumerate(selection.items()):
      if scope and route != scope:
        continue
      row = jobs[task]
      for kind, path in candidates(row, Path(tmp) / str(i), run / "work", role == "equivalent").items():
        trials[(task, kind)] = path
    reports = factory.evaluate(source, out, pin, [(name, p) for (name, _), p in trials.items()])
    results = {}
    counts = Counter()
    for ((key, kind), p), grade in zip(trials.items(), reports, strict=True):
      status = grade["status"]
      doc = grade["result"]
      hard = doc.get("decision", doc)
      check(grade["task"] == key and hard["contract"] == jobs[key]["contract"], "Scored another task")
      wanted = "pass" if kind == "witness" else "indeterminate" if kind == "missing" else "fail"
      counts[kind + "/" + status] += 1
      if status != wanted:
        counts["unexpected"] += 1
      results.setdefault(key, {})[kind] = dict(
        expected=wanted,
        status=status,
        result=fingerprint(doc),
        sha=file_sha(p) if p.exists() else None,
        receipt=hard["digest"],
        merit=doc.get("efficiency", {}).get("rewards"),
        dimension=jobs[key]["family"],
      )
  return dict(
    format="texsys.portfolio.scoring/1",
    source=pin,
    engine=file_sha(Path(__file__)),
    scope=scope,
    trials=results,
    counts=dict(counts),
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  for name in ("source", "out", "dest"):
    p.add_argument(name, type=Path)
  p.add_argument("--pin", required=True)
  p.add_argument("--route")
  a = p.parse_args()
  result = control(a.source.resolve(), a.out.resolve(), a.pin, a.route)
  if a.dest.exists():
    check(load(a.dest) == result, "Re-evaluation changed")
  else:
    write(a.dest, result)
  print(file_sha(a.dest), result["counts"])
  if result["counts"].get("unexpected"):
    raise SystemExit(1)
