"""Create, check, export or score with the pinned subject compiler and the original verifier."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import domains  # noqa:E402
import delta  # noqa:E402
from texsys.status import status_exit_code  # noqa:E402


def main():
  p = ArgumentParser(description=__doc__)
  p.add_argument("driver", choices=("fixture", "meter", "cable"))
  p.add_argument("registry", type=Path)
  p.add_argument("raw", type=Path)
  p.add_argument("snapshot", type=Path)
  p.add_argument("--stage", choices=("dev", "first", "second"))
  operations = p.add_subparsers(dest="action", required=True)
  create = operations.add_parser("build")
  create.add_argument("--previous", type=Path)
  create.add_argument("--expect")
  for op in ("verify", "export", "score"):
    sub = operations.add_parser(op)
    sub.add_argument("pin")
    if op == "export":
      sub.add_argument("dest", type=Path)
    if op == "score":
      sub.add_argument("task")
      sub.add_argument("candidate", type=Path)
  a = p.parse_args()
  if a.driver == "cable" and not a.stage:
    p.error("Specify the publication group with --stage")
  domain = domains.registered(a.registry.absolute(), a.driver, a.stage)
  model = domain.driver
  archive = a.snapshot.absolute()
  source = a.raw.absolute()
  if a.action == "build":
    if bool(a.previous) != bool(a.expect):
      p.error("Supply both archive and digest")
    prev = (a.previous.absolute(), a.expect) if a.previous else None
    result = delta.create(domain, source, archive, prev)
  elif a.action == "score":
    with TemporaryDirectory() as folder:
      target = Path(folder) / "bound"
      version, _ = delta.verify(domain, source, archive, a.pin, destination=target)
      original = delta.anchor(domain, source)
      result = domains.grouped.score(model, source, target, version, a.task, a.candidate.absolute())
      domains.check(original == delta.anchor(domain, source) and domains.file_sha(archive) == a.pin, "Changed evidence")
      print(json.dumps(result, sort_keys=True, allow_nan=False))
      return status_exit_code(result["status"])
  else:
    dest = a.dest.absolute() if a.action == "export" else None
    version, report = delta.verify(domain, source, archive, a.pin, destination=dest)
    result = dict(content=version, archive=a.pin, **{k: v for k, v in report.items() if k != "sources"})
  print(json.dumps(result, sort_keys=True, allow_nan=False))
  return 0 if result["classes"] else 3


if __name__ == "__main__":
  raise SystemExit(main())
