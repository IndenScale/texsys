"""Incrementally index independent original lots, score one cited lot, or validate a full Harbor release."""

from argparse import ArgumentParser
from pathlib import Path
import sys
import json

sys.path.insert(0, str(Path(__file__).resolve().parent))
import segments  # noqa: E402
from catalog_paths import DRIVERS, source, separate, check  # noqa: E402
from texsys.status import status_exit_code  # noqa: E402


def execute(a):
  driver = DRIVERS[a.kind]
  if a.command == "engine":
    return dict(engine=segments.fingerprint_of(driver)), 0
  store = a.store.absolute()
  if a.command == "start":
    return dict(content=segments.start(driver, store)), 0
  if a.command == "show":
    index = segments.read(driver, store, a.expect)
    return dict(content=a.expect, membership_only=True, counts=segments.counts(index["lots"]), lots=index["lots"]), 0
  root = a.source.absolute()
  separate(root, store)
  if a.command == "publish":
    separate(root, a.out.absolute())
  with source(a.kind, root, getattr(a, "folder", None)) as (adapted, view):
    if a.command in ("add", "replace"):
      return segments.add(adapted, view, store, a.expect, a.label, replace=a.command == "replace"), 0
    if a.command == "score":
      value = segments.score(adapted, view, store, a.expect, a.label, a.task, a.candidate.absolute())
      return value, status_exit_code(value["status"])
    if a.command == "publish":
      result = segments.assemble(adapted, view, store, a.expect, a.out.absolute())
    else:
      check(a.command == "verify", "Unknown operation")
      index = segments.validate(adapted, view, store, a.expect)
      result = dict(content=a.expect, verified=True, counts=segments.counts(index["lots"]))
  return result, 0 if result["counts"]["classes"] else 3


def main():
  p = ArgumentParser(description=__doc__)
  p.add_argument("kind", choices=DRIVERS)
  sub = p.add_subparsers(dest="command", required=True)
  sub.add_parser("engine")
  for name in ("start", "add", "replace", "verify", "publish", "score", "show"):
    task = sub.add_parser(name)
    task.add_argument("store", type=Path)
    if name == "start":
      continue
    task.add_argument("--expect", required=True)
    if name == "show":
      continue
    task.add_argument("source", type=Path)
    if name in ("add", "replace", "score"):
      task.add_argument("label")
      task.add_argument("--folder", help="Select this child directory of source and preserve its relative names")
    if name == "publish":
      task.add_argument("out", type=Path)
    if name == "score":
      task.add_argument("task")
      task.add_argument("candidate", type=Path)
  options = p.parse_args()
  result, code = execute(options)
  print(json.dumps(result, allow_nan=False, sort_keys=True))
  return code


if __name__ == "__main__":
  raise SystemExit(main())
