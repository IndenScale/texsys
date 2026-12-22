"""构建、验证或重置参考设计的离线交付包。"""

import argparse
import json
from pathlib import Path
import subprocess
import sys

from aidc_delivery.bundle import DEFAULT_PROJECT, deliver, location, reset, verify
from texsys.project import ProjectError


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("-p", "--project", type=Path, default=DEFAULT_PROJECT)
  mode = parser.add_mutually_exclusive_group()
  mode.add_argument("--verify", action="store_true", help="仅复核现有证据及当前输入")
  mode.add_argument("--reset", action="store_true", help="仅移除未改动的生成包")
  mode.add_argument("--pdf", action="store_true", help="另用 Google Chrome 输出 PDF 计算书与图册")
  args = parser.parse_args()
  root = args.project.resolve()
  try:
    if args.reset:
      reset(root)
      return 0
    result = verify(root) if args.verify else deliver(root, args.pdf)
    print(json.dumps({**result, "directory": str(location(root))}, ensure_ascii=False))
    return {"pass": 0, "fail": 1, "indeterminate": 3}[result["status"]]
  except (OSError, ValueError, TypeError, KeyError, IndexError, ArithmeticError, ProjectError, subprocess.SubprocessError) as exc:
    print(f"未形成可复核的新交付包。{exc}", file=sys.stderr)
    return 2


if __name__ == "__main__":
  raise SystemExit(main())
