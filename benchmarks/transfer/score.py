"""Harbor container entrypoint for a read-only, source-bound environment contract."""

import argparse
import json
from pathlib import Path

from texsys.environments.verify import from_file
from texsys.evidence import write_json
from texsys.strict_json import load


def main():
  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument("--candidate", type=Path, default=Path("/work/out/design.json"))
  p.add_argument("--logs", type=Path)
  args = p.parse_args()
  profile = load(Path(__file__).parent / "contract.json")
  report = from_file(profile, args.candidate)
  summary = {k: report[k] for k in ("status", "reward", "quality", "metrics", "issue", "digest")}
  rejected = [row for row in report["checks"] if row["status"] != "pass"]
  summary["issues"] = rejected[:6]
  summary["rejected_observations"] = len(rejected)
  print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
  if args.logs:
    args.logs.mkdir(exist_ok=True, parents=True)
    write_json(args.logs / "checks.json", {**report, "issues": rejected})
    (args.logs / "reward.txt").write_text(str(report["reward"]) + "\n")


if __name__ == "__main__":
  main()
