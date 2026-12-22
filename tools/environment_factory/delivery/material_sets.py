"""Treat each top-level source directory as one declared duty set. Stable, byte-bound projections."""

from __future__ import annotations
from argparse import ArgumentParser
from contextlib import contextmanager
from dataclasses import dataclass
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import partition
import source_batch as raw
from material import separate
from intake import digest, write, file_sha
from texsys.evidence import canonical_json_digest as fingerprint
from texsys.environments.contracts import require
from texsys.status import status_exit_code

check = raw.check
FORMAT = "texsys.duty-set/1"


@dataclass(frozen=True)
class Document:
  key: str
  seal: str
  size: int
  path: Path

  def read(self, bound):
    require(self.size <= bound, "member_budget")
    check(not self.path.is_symlink() and self.path.is_file(), "Member changed")
    with self.path.open("rb") as f:
      data = f.read(bound + 1)
    check(len(data) == self.size and digest(data) == self.seal, "Member changed")
    return data


def index(root):
  snap = partition.inventory(root)
  check(all(f.is_dir() and not f.is_symlink() for f in root.iterdir()), "Put one duty set per directory")
  units = {f.name: {} for f in root.iterdir()}
  for key, meta in snap["entries"].items():
    label, member = key.split("/", 1)
    units[label][member] = meta
  check(all(units.values()), "Empty duty set")
  return snap, units


def name(label):
  return "P" + fingerprint(label)[7:39]


class Grouped:
  """Only CLI-owned evaluators can read the documents described by a generated manifest."""

  def __init__(self, driver, origin, groups):
    self.driver = driver
    self.origin = origin
    self.groups = groups

  def __getattr__(self, key):
    return getattr(self.driver, key)

  def extract(self, path, meta):
    label, parts, h = self.groups[path.name]
    check(meta["seal"] == h == file_sha(path), "Unbound group manifest")
    documents = [Document(k, v["seal"], v["bytes"], self.origin / label / k) for k, v in sorted(parts.items())]
    return self.driver.extract_set(documents)


@contextmanager
def view(driver, src):
  snap, groups = index(src)
  with TemporaryDirectory() as tmp:
    target = Path(tmp)
    labels = {}
    for label, entries in groups.items():
      key = name(label)
      check(key not in labels, "Conflicting duty sets")
      write(target / key, dict(format=FORMAT, group=label, members=entries))
      labels[key] = (label, entries, file_sha(target / key))
    adapted = Grouped(driver, src, labels)
    check(raw.freeze(adapted) == raw.freeze(driver), "Driver identity changed")
    yield adapted, target
    check(index(src) == (snap, groups), "Duty sets changed")


def build(driver, source, out, engine=None, reuse=None):
  separate(source, out)
  if reuse:
    separate(source, reuse[0])
  with view(driver, source) as (adapted, staged):
    result = raw.build(adapted, staged, out, engine, reuse)
    raw.trusted(adapted, out, result["content"], staged)
  return result


def trusted(driver, source, out, pin):
  separate(source, out)
  with view(driver, source) as (adapted, staged):
    return raw.trusted(adapted, out, pin, staged)


def score(driver, source, out, pin, task, candidate):
  separate(source, out)
  with view(driver, source) as (adapted, staged):
    return raw.score(adapted, staged, out, pin, task, candidate)


def common(certificates, combined):
  """Require equality at every point in a shared finite design space, not only at one optimum."""
  from functools import reduce
  from operator import and_

  check(certificates, "Empty duty list")
  intersection = [
    reduce(and_, (int(v, 16) for v in row)) for row in zip(*(c["masks"] for c in certificates), strict=True)
  ]
  if not any(intersection):
    check(combined is None, "Spurious common solution")
    return 0
  total = sum(v.bit_count() for v in intersection)
  check(
    combined and intersection == [int(v, 16) for v in combined["masks"]] and total == combined["feasible"],
    "Changed feasible intersection",
  )
  check(combined["value"] >= max(p["value"] for p in certificates), "Objective outside shared domain")
  return total


def cli(driver):
  p = ArgumentParser(description=driver.__doc__)
  sub = p.add_subparsers(dest="mode", required=True)
  sub.add_parser("freeze")
  for which in ("build", "verify", "score"):
    task = sub.add_parser(which)
    task.add_argument("source", type=Path)
    task.add_argument("out", type=Path)
    task.add_argument("--expect", required=which != "build")
    if which == "build":
      task.add_argument("--engine")
      task.add_argument("--reuse", type=Path)
    if which == "score":
      task.add_argument("task")
      task.add_argument("candidate", type=Path)
  a = p.parse_args()
  if a.mode == "freeze":
    print(fingerprint(raw.freeze(driver)))
    return 0
  src, out = a.source.absolute(), a.out.absolute()
  if a.mode == "score":
    report = score(driver, src, out, a.expect, a.task, a.candidate)
    print(json.dumps(report, sort_keys=True, allow_nan=False))
    return status_exit_code(report["status"])
  if a.mode == "verify":
    trusted(driver, src, out, a.expect)
    with TemporaryDirectory(dir=out.parent) as tmp:
      result = build(driver, src, Path(tmp) / "again")
      check(result["content"] == a.expect, "Cold replay differs")
    trusted(driver, src, out, a.expect)
  else:
    if bool(a.reuse) != bool(a.expect):
      p.error("Use both --reuse and --expect")
    result = build(driver, src, out, a.engine, (a.reuse.absolute(), a.expect) if a.reuse else None)
  print(json.dumps(result, sort_keys=True, allow_nan=False))
  if result["decisions"].get("error"):
    return 2
  return 0 if result["classes"] else 3
