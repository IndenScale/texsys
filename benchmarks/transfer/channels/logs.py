"""Join a cohort to immutable same-scenario power receipts without downloading unrelated project files."""

from __future__ import annotations

from argparse import ArgumentParser
from pathlib import Path
import hashlib
import subprocess
import sys
from time import perf_counter
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from archive_sources import check, seal, save, read, run, catalog, prefetch, version  # noqa:E402
import companions as earlier  # noqa:E402

ORIGINAL = "sha256:4e37f579995368799cca119dc9e159614a76bd2abb26fb2faa3883d841244c51"
ARCHIVE = "sha256:e4b3711b117f651dc31447d54bb747c1ee6772ad7a61871f347aafc432a086c2"


def targets(meta, items):
  paths = {}
  check(items.keys() == meta["subjects"].keys(), "Changed denominator")
  for group, item in items.items():
    if not item["issues"].get("negative_Volts"):
      continue
    for name, (path, _) in meta["subjects"][group]["files"].items():
      if name.endswith("/spl.txt"):
        check(path.endswith("/performance/run_1/spl.txt"), "Expected workload")
        for entry in earlier.SUPPORT:
          paths[group + "/" + name.removesuffix("spl.txt") + entry] = (
            path.removesuffix("run_1/spl.txt") + "power/" + entry
          )
  return paths


def material(root, key, requested, location):
  if not requested:
    return {}, None
  tree = root / "repositories" / key
  repo, revision = catalog.REPOS[key]
  check(
    catalog.git(tree, "remote", "get-url", "origin").decode().strip()
    == "https://github.com/mlcommons/" + repo + ".git",
    "Git origin changed",
  )
  paths = set(requested.values())
  members = {}
  for item in catalog.git(tree, "ls-tree", "-r", "-z", revision).split(b"\0"):
    if not item:
      continue
    info, relative = item.split(b"\t", 1)
    name = relative.decode()
    if name in paths:
      mode, kind, oid = info.decode().split()
      check(mode in ("100644", "100755") and kind == "blob" and name not in members, "Ambiguous receipt")
      members[name] = oid
  inventory = dict(subjects={"all": dict(files={k: [k, v] for k, v in members.items()})})
  fetched = prefetch.fetch(root, key, inventory)
  records = {}
  with TemporaryDirectory(dir=location.parent) as tmp:
    stage = Path(tmp) / "more"
    stage.mkdir()
    for alias, name in requested.items():
      if name not in members:
        records[alias] = dict(path=name, blocked="not_in_source")
        continue
      oid = members[name]
      size = int(catalog.git(tree, "cat-file", "-s", oid))
      if size > 64 * 1024**2:
        records[alias] = dict(path=name, blocked="above_budget", oid=oid)
        continue
      raw = subprocess.check_output(["git", "-C", str(tree), "cat-file", "blob", oid], timeout=120)
      check(
        len(raw) == size and hashlib.sha1(b"blob " + str(size).encode() + b"\0" + raw).hexdigest() == oid,
        "Git object mismatch",
      )
      dest = stage / alias
      dest.parent.mkdir(exist_ok=True, parents=True)
      with dest.open("xb") as stream:
        stream.write(raw)
      records[alias] = dict(path=name, oid=oid, bytes=size, seal=seal(dest))
    if location.exists():
      check(run.grouped.index(location)[0] == run.grouped.index(stage)[0], "Log changes")
    else:
      stage.rename(location)
  return records, fetched


def capture(root, study, pin, dest):
  check(seal(study) == pin, "Wrong baseline")
  result = read(study)
  dest.mkdir(exist_ok=True, parents=True)
  roster = run.population(root, "second")
  recs = {}
  times = {}
  for k, (meta, *_) in roster.items():
    entry = result["releases"][k]
    if not entry["groups"]:
      continue
    t = perf_counter()
    requested = targets(meta, entry["groups"])
    files, fetch = material(root, k, requested, dest / k)
    times[k] = dict(seconds=perf_counter() - t, fetch=fetch, human_seconds=None)
    recs[k] = dict(
      baseline=entry["content"],
      files=files,
      submitted=len(requested),
      available=sum("seal" in v for v in files.values()),
    )
    print(k, len(requested), recs[k]["available"], flush=True)
  stamp = save(dest / "logs.json", dict(prior=pin, method=seal(Path(__file__)), cohorts=recs))
  if not (dest / "cost.json").exists():
    save(dest / "cost.json", dict(receipt=stamp, stages=times))
  print(stamp, flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("--archived")
  a = p.parse_args()
  work = a.home.resolve()
  if a.archived:
    with version(work, ARCHIVE, True):
      capture(work, work / "initial/study.json", a.archived, work / "supplement")
  else:
    base = work.parent / "power20"
    capture(base, base / "sum-second/compiled/study.json", ORIGINAL, work / "discovery")
