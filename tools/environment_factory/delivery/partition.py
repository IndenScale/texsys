"""Snapshot a mixed collection without discarding unrelated admissible files due to one large item."""

from __future__ import annotations

from collections import Counter
from hashlib import sha256
from pathlib import Path
import os
import stat
from tempfile import TemporaryDirectory

from material import LIMITS, LOG_SUFFIX, discover, separate
from intake import file_sha, write
from texsys.strict_json import load

FORMAT = "texsys.material.partition/1"
TOTAL = 8 * 1024**3
COUNT = LIMITS["max_files"]


def check(ok, why):
  if not ok:
    raise ValueError(why)


def stream(path, dest=None):
  first = path.lstat()
  check(stat.S_ISREG(first.st_mode) and first.st_size <= TOTAL, "Unsupported material entry")
  seal = sha256()
  read = 0
  with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as source:
    before = os.fstat(source.fileno())
    check(
      os.path.samestat(first, before) and stat.S_ISREG(before.st_mode) and before.st_size == first.st_size,
      "Entry changed",
    )
    out = None
    if dest:
      dest.parent.mkdir(parents=True, exist_ok=True)
      out = dest.open("xb")
    try:
      while chunk := source.read(1024**2):
        read += len(chunk)
        check(read <= before.st_size, "Grew during read")
        seal.update(chunk)
        if out:
          out.write(chunk)
      after = os.fstat(source.fileno())
      check(before.st_size == read == after.st_size and before.st_mtime_ns == after.st_mtime_ns, "Changed during read")
    finally:
      if out:
        out.close()
  return dict(bytes=read, seal="sha256:" + seal.hexdigest())


def inventory(folder):
  check(folder.is_dir() and not folder.is_symlink(), "Expected a real directory")
  entries = {}
  queue = [folder]
  visited = 0
  size = 0
  while queue:
    path = queue.pop()
    visited += 1
    check(not path.is_symlink() and visited <= 2 * COUNT + 1, "Symbolic link or excessive directory fanout")
    if path.is_dir():
      for child in path.iterdir():
        check(len(queue) + visited <= 2 * COUNT, "Collection entry bound")
        queue.append(child)
      continue
    key = path.relative_to(folder).as_posix()
    check(not any(ord(c) < 32 or c == "\\" for c in key), "Unexpected material name")
    size += path.lstat().st_size
    check(size <= TOTAL and len(entries) < COUNT, "Collection byte or file limit")
    entries[key] = stream(path)
  check(entries, "No source material")
  decisions = {k: "file_size" for k, v in entries.items() if v["bytes"] > LIMITS["max_bytes"]}
  for key in entries:
    if key + LOG_SUFFIX in entries:
      check(key + LOG_SUFFIX * 2 not in entries, "Nested auxiliary chain")
      if key in decisions or key + LOG_SUFFIX in decisions:
        for f in (key, key + LOG_SUFFIX):
          decisions.setdefault(f, "paired_size")
  ready = sorted(entries.keys() - decisions.keys())
  check(
    sum(entries[k]["bytes"] for k in ready) <= LIMITS["max_media_bytes"], "Partition the collection into smaller groups"
  )
  return dict(
    format=FORMAT,
    policy=file_sha(Path(__file__)),
    file_bound=LIMITS["max_bytes"],
    bytes=size,
    entries=dict(sorted(entries.items())),
    ready=ready,
    held={k: dict(status="indeterminate", reason=v) for k, v in sorted(decisions.items())},
    counts=dict(Counter(decisions.values())),
  )


def verify(folder, stage, expected):
  separate(folder, stage)
  check(
    inventory(folder) == expected
    and not stage.is_symlink()
    and {p.name for p in stage.iterdir()} == {"data", "index.json"}
    and not (stage / "index.json").is_symlink()
    and load(stage / "index.json", max_bytes=16 * 1024**2) == expected,
    "Material change",
  )
  active = stage / "data"
  check(active.is_dir() and not active.is_symlink(), "Missing raw partition")
  if expected["ready"]:
    _, index = discover(active)
    check(index["files"] == len(expected["ready"]), "Changed staged input count")
    for k in expected["ready"]:
      path = active / k
      check(stream(path) == expected["entries"][k], "Changed staged input")
  else:
    check(not list(active.iterdir()), "Not an empty partition")
  return active


def stage(folder, out):
  separate(folder, out)
  check(not out.exists() and not out.is_symlink(), "Use an unused partition location")
  out.parent.mkdir(parents=True, exist_ok=True)
  with TemporaryDirectory(dir=out.parent) as tmp:
    dest = Path(tmp) / "snapshot"
    active = dest / "data"
    active.mkdir(parents=True)
    snap = inventory(folder)
    for key in snap["ready"]:
      check(stream(folder / key, active / key) == snap["entries"][key], "Material changed during staging")
    write(dest / "index.json", snap)
    verify(folder, dest, snap)
    dest.rename(out)
  return snap
