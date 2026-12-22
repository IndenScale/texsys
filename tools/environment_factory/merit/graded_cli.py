"""Separate Harbor assessment. Neither the candidate nor the public task selects the method or target."""

from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import stat
from texsys.strict_json import load
from texsys.evidence import write_json
import assessment
import procurement


def read(path):
  try:
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
      return None
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
      a = os.fstat(stream.fileno())
      if not os.path.samestat(before, a) or a.st_nlink != 1:
        return None
      data = stream.read(assessment.BUDGET["bytes"] + 1)
      b = os.fstat(stream.fileno())
      if a.st_size != b.st_size or a.st_mtime_ns != b.st_mtime_ns or b.st_nlink != 1:
        return None
      return data
  except FileNotFoundError:
    return None
  except OSError:
    return b"!"


def main(with_quality=True):
  root = Path(__file__).resolve().parent
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--candidate", type=Path, default=Path("/work/out/design.json"))
  parser.add_argument("--logs", type=Path)
  args = parser.parse_args()
  profile = load(root / "contract.json")
  judge = procurement.evaluate if profile["variant"] == "procure" else assessment.evaluate
  result = judge(profile, read(args.candidate))
  failed = [r for r in result["checks"] if r["status"] != "pass"]
  merit = None
  if with_quality:
    from quality_grade import decision

    merit = decision(profile, load(root / "certificate.json"), result)
  if args.logs:
    out = args.logs
    out.mkdir(exist_ok=True, parents=True)
    write_json(out / "checks.json", dict(result, issues=failed))
    if merit is not None:
      write_json(out / "efficiency.json", merit)
      write_json(out / "reward.json", merit["rewards"])
    else:
      (out / "reward.txt").write_text(str(result["reward"]) + "\n")
  public = {k: result[k] for k in ("status", "reward", "quality", "metrics", "issue", "digest")}
  print(json.dumps(dict(public, issues=failed[:6], rejected_observations=len(failed)), sort_keys=True))


if __name__ == "__main__":
  main()
