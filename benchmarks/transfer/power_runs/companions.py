"""Obtain a second acquisition record only when the primary reading cannot be explained by one RMS channel."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
import hashlib
import subprocess
import shutil
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from measurements import check, seal, save, read, RATING, grouped, population, driver  # noqa:E402
from source import c  # noqa:E402

SUPPORT = ("server.json", "ptd_logs.txt")
PARENT = "sha256:5ff1b7c4fd2f834619290b499d72ab23bf0e23ed43dad0d73b5c2b0b016a8963"


def material(home, code, meta, study, location, baseline):
  start = perf_counter()
  original = home / "inputs" / code
  grouped.trusted(driver, original, baseline, study["content"])
  check(meta["subjects"].keys() == study["groups"].keys(), "Wrong intake population")
  paths = {}
  requested = []
  staged = {}
  if code.startswith("i"):
    for g, item in sorted(study["groups"].items()):
      if not item["issues"].get("meter_factor_disagrees"):
        continue
      requested.append(g)
      for rel, (file, _) in meta["subjects"][g]["files"].items():
        if not rel.endswith("/spl.txt"):
          continue
        check(file.endswith("/performance/run_1/spl.txt"), "Mixed power file source")
        for support in SUPPORT:
          alias = g + "/" + rel[:-7] + support
          paths[alias] = file.removesuffix("run_1/spl.txt") + "power/" + support
  root = home / "repositories" / code
  objects = {}
  if paths:
    name, commit = c.REPOS[code]
    check(
      c.git(root, "remote", "get-url", "origin").decode().strip() == "https://github.com/mlcommons/" + name + ".git",
      "Different capture location",
    )
    manifest = c.git(root, "ls-tree", "-r", "-z", commit)
    wanted = set(paths.values())
    for raw in manifest.split(b"\x00"):
      if not raw:
        continue
      head, key = raw.split(b"\t", 1)
      if key.decode() in wanted:
        mode, kind, obj = head.decode().split()
        check(mode in ("100644", "100755") and kind == "blob", "Unsupported secondary path")
        objects[key.decode()] = obj
    known = set(c.git(root, "cat-file", "--batch-all-objects", "--batch-check=%(objectname)").decode().splitlines())
    missing = sorted(set(objects.values()) - known)
    for j in range(0, len(missing), 100):
      c.git(
        root,
        "fetch",
        "--no-write-fetch-head",
        "--no-tags",
        "--no-auto-maintenance",
        "--filter=blob:none",
        "--stdin",
        "origin",
        data=b"".join(p.encode() + b"\n" for p in missing[j : j + 100]),
      )
  with TemporaryDirectory(dir=location.parent) as temp:
    view = Path(temp) / "staged"
    shutil.copytree(original, view, symlinks=True)
    for rel, file in sorted(paths.items()):
      if file not in objects:
        staged[rel] = dict(path=file, blocked="not_in_source")
        continue
      obj = objects[file]
      size = int(c.git(root, "cat-file", "-s", obj))
      if size > 64 * 1024**2:
        staged[rel] = dict(path=file, oid=obj, blocked="above_budget")
        continue
      buf = subprocess.check_output(["git", "-C", str(root), "cat-file", "blob", obj], timeout=120)
      check(
        len(buf) == size and hashlib.sha1(b"blob " + str(size).encode() + b"\0" + buf).hexdigest() == obj,
        "Changed git content",
      )
      target = view / rel
      with target.open("xb") as f:
        f.write(buf)
      staged[rel] = dict(path=file, oid=obj, seal=seal(target), bytes=size)
    inv = grouped.index(view)[0]
    if location.exists():
      check(grouped.index(location)[0] == inv, "Earlier material drift")
    else:
      view.rename(location)
  summary = dict(
    groups=len(requested),
    requested=len(paths),
    materialized=sum("seal" in v for v in staged.values()),
    bytes=sum(t.get("bytes", 0) for t in staged.values()),
  )
  print(code, summary, round(perf_counter() - start, 4), flush=True)
  return dict(base=study["content"], requested=requested, files=staged, summary=summary, entries=inv["entries"])


def extend(work, folder, pin, target):
  token = folder / "study.json"
  check(seal(token) == pin, "Unpinned campaign")
  record = read(token)
  phase = record["split"]
  check(record["engine"] == RATING and (record["registration"] == PARENT or phase == "dev"), "Wrong initial diagnostic")
  roster = population(work, phase)
  target.mkdir(parents=True, exist_ok=True)
  result = {}
  durations = {}
  for code, (meta, _, _) in roster.items():
    if meta["subjects"]:
      start = perf_counter()
      result[code] = material(work, code, meta, record["releases"][code], target / code, folder / code)
      durations[code] = round(perf_counter() - start, 4)
  output = dict(
    format="texsys.acquisition/1",
    base=pin,
    registration=PARENT,
    method=seal(Path(__file__)),
    phase=phase,
    inputs=result,
  )
  receipt = save(target / "companions.json", output)
  if not (target / "timings.json").exists():
    save(target / "timings.json", dict(content=receipt, seconds=durations, human_seconds=None))
  print(receipt, flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("directory", type=Path)
  p.add_argument("folder")
  p.add_argument("pin")
  p.add_argument("target")
  a = p.parse_args()
  base = a.directory.resolve()
  extend(base, base / a.folder, a.pin, base / a.target)
