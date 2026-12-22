"""Standalone private grader for existing TexSys tasks. Hard reports retain their original digest."""

from __future__ import annotations
from argparse import ArgumentParser
import json
import os
from pathlib import Path
import stat

from texsys.evidence import write_json
from texsys.strict_json import load
from attainment import assess


def read(path, limit):
  try:
    before = path.lstat()
  except FileNotFoundError:
    return None
  if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
    return None
  with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
    first = os.fstat(stream.fileno())
    if not os.path.samestat(before, first) or first.st_nlink != 1:
      return None
    data = stream.read(limit + 1)
    final = os.fstat(stream.fileno())
    if (first.st_size, first.st_mtime_ns, first.st_ctime_ns) != (
      final.st_size,
      final.st_mtime_ns,
      final.st_ctime_ns,
    ) or final.st_nlink != 1:
      return None
  return data


def main():
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("--candidate", type=Path, default=Path("/work/out/design.json"))
  parser.add_argument("--logs", type=Path)
  a = parser.parse_args()
  root = Path(__file__).resolve().parent
  contract = load(root / "contract.json")
  proof = load(root / "certificate.json")
  hard, merit = assess(contract, proof, read(a.candidate, contract["budget"]["bytes"]))
  problems = [c for c in hard["checks"] if c["status"] != "pass"]
  if a.logs:
    a.logs.mkdir(parents=True, exist_ok=True)
    write_json(a.logs / "checks.json", dict(hard, issues=problems))
    write_json(a.logs / "efficiency.json", merit)
    write_json(a.logs / "reward.json", merit["rewards"])
  print(json.dumps(dict(status=hard["status"], digest=hard["digest"], rewards=merit["rewards"]), sort_keys=True))


if __name__ == "__main__":
  main()
