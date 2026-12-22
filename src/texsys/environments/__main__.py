"""Grade one submitted plan with a separately mounted, trusted environment contract."""

import argparse
import json
from pathlib import Path

from texsys.environments.verify import from_file
from texsys.evidence import write_json
from texsys.status import status_exit_code
from texsys.strict_json import load


def main():
  cli = argparse.ArgumentParser(description=__doc__)
  cli.add_argument("contract", type=Path)
  cli.add_argument("plan", type=Path)
  cli.add_argument("--logs", type=Path)
  cli.add_argument("--json", action="store_true")
  args = cli.parse_args()
  report = from_file(load(args.contract), args.plan)
  if args.logs:
    args.logs.mkdir(exist_ok=True, parents=True)
    write_json(args.logs / "checks.json", report)
    (args.logs / "reward.txt").write_text(str(report["reward"]) + "\n")
    return 0
  summary = {k: v for k, v in report.items() if k != "checks"}
  summary["failures"] = [c for c in report["checks"] if c["status"] != "pass"][:6]
  print(json.dumps(report if args.json else summary, ensure_ascii=False, sort_keys=True))
  return status_exit_code(report["status"])


if __name__ == "__main__":
  raise SystemExit(main())
