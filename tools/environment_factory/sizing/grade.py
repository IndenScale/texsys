"""Standalone offline entry point. In Harbor the trace and reward live in the separate verifier."""

import argparse
import json
from pathlib import Path
from texsys.evidence import write_json
from texsys.strict_json import load
from assessment import from_file


def main():
  cli = argparse.ArgumentParser(description=__doc__)
  cli.add_argument("--candidate", type=Path, default=Path("/work/out/design.json"))
  cli.add_argument("--logs", type=Path)
  args = cli.parse_args()
  rule = load(Path(__file__).with_name("contract.json"))
  result = from_file(rule, args.candidate)
  errors = [row for row in result["checks"] if row["status"] != "pass"]
  summary = {k: result[k] for k in ("status", "reward", "quality", "metrics", "issue", "digest")}
  print(json.dumps(dict(summary, issues=errors[:6], rejected_observations=len(errors)), sort_keys=True))
  if args.logs:
    args.logs.mkdir(parents=True, exist_ok=True)
    write_json(args.logs / "checks.json", dict(result, issues=errors))
    (args.logs / "reward.txt").write_text(str(result["reward"]) + "\n")


if __name__ == "__main__":
  main()
