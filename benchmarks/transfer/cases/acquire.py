"""Read snapshots from a public repository list. Materialize regular blobs by object ID, never a checkout."""

from __future__ import annotations
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
from pathlib import Path, PurePosixPath
from time import perf_counter
import csv
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "intake"))
from panel import git, write, digest, file_sha  # noqa: E402
from texsys.strict_json import load  # noqa: E402

FORMAT = "texsys.source.git/1"
POOL = HERE / "repositories.tsv"
MATERIALS = {
  ".dxf",
  ".dwg",
  ".svg",
  ".pdf",
  ".step",
  ".stp",
  ".stl",
  ".kicad_pcb",
  ".brd",
  ".iges",
  ".igs",
  ".scad",
  ".ai",
  ".fcstd",
}
LIMIT = 64 * 1024**2


def ensure(c, issue):
  if not c:
    raise ValueError(issue)


def table():
  with POOL.open() as f:
    rows = list(csv.DictReader(f, delimiter="\t"))
  for row in rows:
    ensure(
      re.fullmatch(r"[\w-]+/[\w-]+", row["repository"])
      and re.fullmatch(r"[\w-]+", row["branch"])
      and row["split"] in {"dev", "reserve", "catalog"},
      "Invalid publisher or split",
    )
  ensure(len(rows) == len({r["repository"].lower() for r in rows}), "Repeated repository")
  a, b = ({x["family"] for x in rows if x["split"] == k} for k in ["dev", "reserve"])
  ensure(a and b and a.isdisjoint(b), "Series overlap")
  return {f"R{i:03d}": r for i, r in enumerate(rows, 1)}


def configuration():
  return {
    p.name: file_sha(p)
    for p in (
      POOL,
      HERE / "protocol.md",
      Path(__file__),
      HERE.parent / "structured/collect.py",
      HERE.parent / "intake/panel.py",
      HERE.parent / "intake/panel.json",
      HERE.parent / "sources.json",
    )
  }


def safe_path(rel):
  p = PurePosixPath(rel)
  return (
    not p.is_absolute()
    and not any(t == ".." or t.casefold() == ".git" for t in p.parts)
    and p.as_posix() == rel
    and not any(ord(c) < 32 or c == "\\" for c in rel)
  )


def snapshot(meta, cache, pinned):
  url = "https://github.com/" + meta["repository"] + ".git"
  branch = "refs/heads/" + meta["branch"]
  if not cache.exists():
    cache.mkdir(parents=True)
    git(cache, "init", "--quiet", "--bare")
    git(cache, "remote", "add", "origin", url)
  ensure(git(cache, "remote", "get-url", "origin").decode().strip() == url, "Changed provenance")
  if pinned:
    revision = pinned
  else:
    result = git(cache, "ls-remote", "--exit-code", "origin", branch).decode().strip().split()
    ensure(len(result) == 2 and result[1] == branch, "Publisher branch unavailable")
    revision = result[0]
  ensure(re.fullmatch(r"[0-9a-f]{40}", revision), "Invalid Git object")
  try:
    git(cache, "cat-file", "-e", revision + "^{commit}")
  except subprocess.CalledProcessError:
    git(cache, "fetch", "--depth=1", "--no-tags", "--no-recurse-submodules", "origin", revision)
  listing = git(cache, "ls-tree", "-rlz", revision).decode()
  entries = {}
  total = 0
  for line in listing.split("\0"):
    if not line:
      continue
    attrs, name = line.split("\t", 1)
    mode, kind, oid, size = attrs.split()
    ensure(
      safe_path(name) and name not in entries and re.fullmatch(r"[0-9a-f]{40}", oid), "Invalid path or repeated entry"
    )
    n = int(size) if size != "-" else 0
    total += n
    ensure(total <= 2 * 1024**3 and len(entries) < 10000, "Oversized repository")
    path = PurePosixPath(name)
    entry = dict(oid=oid, size=n, mode=mode, kind=kind, extension=path.suffix.lower())
    if entry["extension"] in MATERIALS or path.name.lower().startswith(("license", "readme", "copying")):
      if kind != "blob" or mode not in {"100644", "100755"}:
        entry.update(blocker="not_regular")
      elif n > LIMIT:
        entry.update(blocker="size_limit")
      else:
        raw = git(cache, "cat-file", "blob", oid)
        ensure(len(raw) == n, "Truncated material")
        if raw.startswith(b"version https://git-lfs.github.com/spec/v1"):
          entry.update(blocker="large_file_pointer")
        else:
          entry.update(seal=digest(raw))
    entries[name] = entry
  return dict(**meta, revision=revision, tree=digest(listing.encode()), entries=entries)


def retry(meta, cache, pinned):
  for _ in range(3):
    try:
      return snapshot(meta, cache, pinned)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
      issue = str(exc.stderr)[:240]
  return dict(**meta, unavailable=issue, entries={})


def collect(work, anchor=None):
  target = work / "pool.json"
  rows = table()
  initial = configuration()
  pins = {}
  if anchor:
    ensure(file_sha(target) == anchor, "Index changed")
    reference = load(target)
    ensure(reference["programs"] == initial, "Scope changed")
    pins = {k: v.get("revision") for k, v in reference["records"].items()}
  else:
    ensure(not target.exists(), "Archive exists")
  start = perf_counter()

  def take(key):
    t = perf_counter()
    record = retry(rows[key], work / "objects" / key, pins.get(key))
    print(key, "received" if "revision" in record else "unavailable", flush=True)
    return key, record, round(1000 * (perf_counter() - t), 3)

  with ThreadPoolExecutor(max_workers=3) as pool:
    results = list(pool.map(take, rows))
  report = dict(format=FORMAT, programs=initial, records={k: r for k, r, _ in results})
  ensure(configuration() == initial, "Collection procedure changed")
  if anchor:
    ensure(report == reference, "Reconstruction mismatch")
  else:
    write(target, report)
    write(
      work / "download.json",
      dict(source=file_sha(target), ms=round(1000 * (perf_counter() - start), 3), parts={k: t for k, _, t in results}),
    )
  print(file_sha(target))
  print(dict(Counter(e["extension"] for v in report["records"].values() for e in v["entries"].values() if "seal" in e)))


def blob(work, key, entry):
  raw = git(work / "objects" / key, "cat-file", "blob", entry["oid"])
  ensure(len(raw) == entry["size"] and digest(raw) == entry["seal"], "Source drift")
  return raw


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  p.add_argument("--check")
  cli = p.parse_args()
  collect(cli.work.resolve(), cli.check)
