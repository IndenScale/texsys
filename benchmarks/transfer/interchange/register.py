"""Prepare all cohorts from the pinned archives, without consulting any expected outcome."""

from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
import sys
import tomllib

HERE = Path(__file__).resolve().parent
LAB = HERE.parent
BASE = LAB.parents[1] / "tools/environment_factory"
sys.path.insert(0, str(BASE / "interchange"))
import source_units as su  # noqa:E402
from intake import encode, digest, file_sha, write  # noqa:E402

check = su.require
STAGES = ("dev", "first", "second")


def read(p):
  return json.loads(p.read_bytes())


def compact(path, value):
  path.parent.mkdir(exist_ok=True, parents=True)
  data = encode(value) + b"\n"
  if path.exists():
    check(file_sha(path) == digest(data), "Refusing to replace a receipt")
  else:
    with path.open("xb") as f:
      f.write(data)
  return digest(data)


def environment():
  doc = HERE / "sources.toml"
  config = tomllib.loads(doc.read_text())
  check(config["protocol"] == file_sha(HERE / "protocol.md"), "Scope changed")
  return dict(
    config=config,
    code=file_sha(Path(__file__)),
    source=file_sha(Path(su.__file__)),
    support=file_sha(BASE / "intake.py"),
    manifest=file_sha(doc),
    lock=file_sha(BASE / "time_series/uv.lock"),
  )


def plan(work, target=None):
  cfg = environment()

  def emit(k, name, data):
    sub = target / "pending" / k
    sub.mkdir(exist_ok=True, parents=True)
    with (sub / name).open("xb") as stream:
      stream.write(data)

  items, missing = su.prepare(work / "raw", cfg["config"], emit if target else None)
  stats = {}
  files = Counter()
  for phase in STAGES:
    rows = {k: d for k, d in items.items() if d["phase"] == phase}
    stats[phase] = dict(
      count=len(rows),
      components=len({d["group"] for d in rows.values()}),
      by_kind=dict(Counter(d["source"]["kind"] for d in rows.values())),
      batches=len({d["batch"] for d in rows.values()}),
      documents=sum(len(d["files"]) for d in rows.values()),
    )
    for k, d in rows.items():
      dst = d["batch"]
      files[dst] += len(d["files"])
      if target:
        (target / dst).mkdir(exist_ok=True)
        (target / "pending" / k).rename(target / dst / k)
  check(max(files.values()) <= 4096, "Input limit")
  if target:
    (target / "pending").rmdir()
  return dict(format="texsys.sources.partition/1", support=cfg, unmatched=missing, stats=stats, entries=items)


def verify(work, pin, phases=STAGES):
  path = work / "index.json"
  check(file_sha(path) == pin, "Unexpected cohort")
  result = read(path)
  check(result["support"] == environment(), "Acquisition changed")
  folders = {r["batch"] for r in result["entries"].values()}
  root = work / "originals"
  check({p.name for p in root.iterdir()} == folders, "Different cohort directories")
  trusted = {
    r["batch"] + "/" + k + "/" + f: m["sha"]
    for k, r in result["entries"].items()
    if r["phase"] in phases
    for f, m in r["files"].items()
  }
  got = {}
  for name in sorted(folders):
    if name.split("-")[0] not in phases:
      continue
    for p in (root / name).rglob("*"):
      check(not p.is_symlink(), "Invalid link")
      if not p.is_dir():
        got[p.relative_to(root).as_posix()] = file_sha(p)
  check(got == trusted, "Source projection changed")
  return result


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("--replay")
  a = p.parse_args()
  home = a.home.resolve()
  t = perf_counter()
  if a.replay:
    pool = verify(home, a.replay)
    check(pool == plan(home), "Source partition not reproducible")
    stamp = a.replay
  else:
    check(not (home / "index.json").exists() and not (home / "originals").exists(), "New destination required")
    with TemporaryDirectory(dir=home) as tmp:
      dest = Path(tmp) / "originals"
      pool = plan(home, dest)
      dest.rename(home / "originals")
    stamp = compact(home / "index.json", pool)
    verify(home, stamp)
    write(home / "clock.json", dict(index=stamp, select_sort_rehash_seconds=perf_counter() - t))
  print(pool["stats"], len(pool["unmatched"].get("split", {})), stamp, round(perf_counter() - t, 3))
