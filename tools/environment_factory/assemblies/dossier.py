"""Compile collections without an equipment registry. Only folder boundaries declare independent study scopes."""

from __future__ import annotations
import argparse
from collections import Counter
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

if __package__ in (None, ""):
  sys.path.insert(0, str(Path(__file__).resolve().parent))
from bootstrap import HOME, ROOT
import pipeline
from compose import part
from controls_window import canonical
from material import discover, separate
from harbor_output import emit
from intake import file_sha, write
from measure import ProblemClasses
from texsys.strict_json import load
from texsys.status import status_exit_code
from texsys.environments.verify import from_file
import window

VERSION = "texsys.dossier/1"
fingerprint = window.fingerprint


def freeze():
  names = "association.py batch_score.py bootstrap.py compose.py controls_window.py dossier.py harbor_output.py optimize.py window.py roles.toml pyproject.toml uv.lock".split()
  return dict(
    format=VERSION,
    dependencies=pipeline.freeze(),
    files={str((HOME / name).relative_to(ROOT)): file_sha(HOME / name) for name in names},
  )


def scan(root, many):
  if root.is_symlink() or not root.is_dir():
    raise ValueError("Select a real folder")
  folders = sorted(root.iterdir()) if many else [root]
  if not 1 <= len(folders) <= 512 or any(p.is_symlink() or not p.is_dir() for p in folders):
    raise ValueError("Use one nonempty folder per scope")
  groups = {}
  counts = Counter()
  n = 0
  for folder in folders:
    units, receipt = discover(folder)
    n += receipt["files"]
    if n > 65536:
      raise ValueError("Record bound")
    raw = sorted((v["subject"] for v in receipt["entries"].values()))
    packet = dict(
      materials={k: u.signature for k, u in units.items()}, entries=raw, files=receipt["files"], bytes=receipt["bytes"]
    )
    key = fingerprint(packet)
    ident = "G" + key[7:27].upper()
    prior = groups.setdefault(ident, (units, packet))
    if prior[1] != packet:
      raise ValueError("Scope collision")
    counts[ident] += 1
  return dict(sorted(groups.items())), dict(
    files=n,
    scopes=len(folders),
    copies=dict(counts),
    seals={k: fingerprint(v[1]) for k, v in groups.items()},
    many=many,
  )


def trusted(out, expected):
  root = out / "release"
  if (
    not expected
    or out.is_symlink()
    or load(out / "receipt.json")["content"] != expected
    or pipeline.identity(root) != expected
  ):
    raise ValueError("Changed release")
  if load(root / "engine.json") != freeze():
    raise ValueError("Wrong compiler")
  return root


def subjects(groups, old, parts, engine):
  summary = {}
  costs = {}
  for key, (units, snap) in groups.items():
    start = perf_counter()
    cached = old / "parts" / key if old else None
    if cached and cached.is_dir():
      shutil.copytree(cached, parts / key)
      data = load(parts / key / "summary.json")
      elapsed = dict(reused=True)
    else:
      data, elapsed = part(parts / key, units, snap, engine)
      elapsed["reused"] = False
    if data["packet"] != snap or data["scope"] != key or data["engine"] != engine:
      raise ValueError("Wrong receipt")
    summary[key] = {k: v for k, v in data.items() if k != "packet"}
    costs[key] = dict(elapsed, wall_ms=pipeline.milliseconds(start))
  return summary, costs


def catalog(summaries, parts):
  classes = ProblemClasses()
  envelopes = {}
  tasks = {}
  jobs = []
  for code, summary in sorted(summaries.items()):
    for name, row in sorted(summary["index"].items()):
      job = load(parts / code / "jobs" / (name + ".json"))
      packed, profile, record, design, controls = job
      if (
        name in tasks
        or packed != name
        or profile["digest"] != row["contract"]
        or record["contract"] != profile["digest"]
      ):
        raise ValueError("Contract or task drift")
      recipe = profile["recipe"]
      kind = recipe["family"]
      if kind == "batch":
        window.current(profile)
        eq = canonical(recipe["observed"], recipe["study"])
        selected = envelopes.setdefault(eq, name)
      else:
        selected = classes.add(name, recipe)
      if selected == name:
        jobs.append(job)
      tasks[name] = dict(
        row, scope=code, representative=selected, track="diagnostics" if kind == "diagnose" else "primary"
      )
  if len(jobs) != len(classes.problems) + len(envelopes):
    raise ValueError("Wrong partition")
  return tasks, jobs


def build(src, out, *, many=False, previous=None, pin=None):
  first = perf_counter()
  separate(src, out)
  pipeline.valid_out(out)
  version = freeze()
  engine = fingerprint(version)
  if pin and engine != pin:
    raise ValueError("Engine drift")
  old = None
  if previous:
    separate(src, previous[0])
    separate(previous[0], out)
    old = trusted(*previous)
  groups, index = scan(src, many)
  read_ms = pipeline.milliseconds(first)
  with TemporaryDirectory(dir=out.parent) as tmp:
    submitted = Path(tmp) / "result"
    root = submitted / "release"
    write(root / "engine.json", version)
    write(root / "index.json", index)
    summaries, costs = subjects(groups, old, root / "parts", engine)
    where = perf_counter()
    tasks, jobs = catalog(summaries, root / "parts")
    plan = dict(format=VERSION, groups=summaries, engine=engine, tasks=tasks)
    write(root / "catalog.json", plan)
    counts = {}
    reuse = 0
    for track in ("primary", "diagnostics"):
      prior = old / "harbor" / track if old else None
      n, k = emit(root / "harbor" / track, jobs, fingerprint(plan), track, prior)
      counts[track] = n
      reuse += k
    if sum(counts.values()) != len(jobs):
      raise ValueError("Incomplete publication")
    export_ms = pipeline.milliseconds(where)
    details = dict(
      format=VERSION,
      engine=engine,
      files=index["files"],
      scopes=index["scopes"],
      distinct=len(groups),
      eligible=sum(row["eligible"] for row in summaries.values()),
      admissions={k: "pass" if row["eligible"] else "indeterminate" for k, row in summaries.items()},
      variants=len(tasks),
      classes=len(jobs),
      sizes=counts,
      families=dict(Counter(v["family"] for v in tasks.values())),
      product_releases=0,
    )
    write(root / "summary.json", details)
    if scan(src, many)[1] != index or freeze() != version:
      raise ValueError("Source or generator changed during build")
    if previous:
      trusted(*previous)
    stamp = pipeline.identity(root)
    times = dict(
      entries=costs,
      read_ms=read_ms,
      export_ms=export_ms,
      reused_tasks=reuse,
      reused_groups=sum(v["reused"] for v in costs.values()),
      total_ms=pipeline.milliseconds(first),
    )
    write(submitted / "timing.json", times)
    write(submitted / "receipt.json", dict(content=stamp, timing=file_sha(submitted / "timing.json")))
    pipeline.valid_out(out)
    submitted.rename(out)
  return dict(details, content=stamp, elapsed_ms=times["total_ms"], reused_tasks=reuse)


def check(src, out, expected):
  separate(src, out)
  root = trusted(out, expected)
  index = load(root / "index.json")
  if scan(src, index["many"])[1] != index:
    raise ValueError("Inputs changed")
  return root, index


def verify(src, out, expected):
  root, index = check(src, out, expected)
  with TemporaryDirectory(dir=out.parent) as tmp:
    result = build(src, Path(tmp) / "fresh", many=index["many"])
    if result["content"] != expected:
      raise ValueError("Fresh compilation gave a different result")
  check(src, out, expected)
  return result


def score(src, out, expected, name, path):
  root, _ = check(src, out, expected)
  row = load(root / "catalog.json")["tasks"][name]
  job = load(root / "parts" / row["scope"] / "jobs" / (name + ".json"))
  if job[0] != name or job[1]["digest"] != row["contract"]:
    raise ValueError("Incorrect evaluator")
  verifier = window.from_file if row["family"] == "batch" else from_file
  return verifier(job[1], path)


def main():
  p = argparse.ArgumentParser(description=__doc__)
  cmds = p.add_subparsers(dest="action", required=True)
  cmds.add_parser("freeze")
  for name in ("build", "verify", "score"):
    sub = cmds.add_parser(name)
    sub.add_argument("raw", type=Path)
    sub.add_argument("out", type=Path)
    sub.add_argument("--expect", required=name != "build")
    if name == "build":
      sub.add_argument("--many", action="store_true", help="One independent dossier per child directory")
      sub.add_argument("--reuse", type=Path)
      sub.add_argument("--engine")
    if name == "score":
      sub.add_argument("id")
      sub.add_argument("candidate", type=Path)
  x = p.parse_args()
  try:
    if x.action == "freeze":
      print(json.dumps(dict(engine=fingerprint(freeze()))))
      return 0
    if x.action == "build":
      if bool(x.reuse) != bool(x.expect):
        p.error("Use --expect with --reuse")
      result = build(x.raw, x.out, many=x.many, previous=(x.reuse, x.expect) if x.reuse else None, pin=x.engine)
    elif x.action == "verify":
      result = verify(x.raw, x.out, x.expect)
    else:
      result = score(x.raw, x.out, x.expect, x.id, x.candidate)
  except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
    print(json.dumps(dict(status="error", issue=type(exc).__name__, detail=str(exc)[:200])))
    return 2
  print(json.dumps(result, sort_keys=True, allow_nan=False))
  if "status" in result:
    return status_exit_code(result["status"])
  return 0 if result["classes"] else 3


if __name__ == "__main__":
  raise SystemExit(main())
