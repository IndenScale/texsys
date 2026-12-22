"""从一份文件或一批原始资料生成、复核和评分。"""

from __future__ import annotations
import argparse
import json
from pathlib import Path
import sys

if __package__ in {None, ""}:
  sys.path.insert(0, str(Path(__file__).resolve().parent))

from pipeline import build, freeze, fingerprint, score, verify


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  actions = parser.add_subparsers(dest="action", required=True)
  actions.add_parser("freeze", help="输出当前生成器和评估器指纹")
  for command, caption in [
    ("build", "自动识别原件，生成可执行任务"),
    ("verify", "从输入重读并核对整套交付"),
    ("score", "验证新提交的设计"),
  ]:
    p = actions.add_parser(command, help=caption)
    p.add_argument("source", type=Path, help="输入文件或资料目录")
    p.add_argument("directory", type=Path, help="评估目录")
    if command == "build":
      p.add_argument("--no-harbor", action="store_true", help="仅生成已校核本地契约")
      p.add_argument("--engine", help="要求生成器匹配外部记录")
      p.add_argument("--reuse", type=Path, help="复用具有独立指纹的旧目录")
    else:
      if command == "score":
        p.add_argument("task", help="tasks.json 中的资料键和任务名")
        p.add_argument("submission", type=Path)
    p.add_argument("--expect", required=command != "build", help="独立保留的内容指纹，增量生成时指向旧版本")
  args = parser.parse_args()
  try:
    if args.action == "freeze":
      result = dict(engine=fingerprint(freeze()))
    elif args.action == "build":
      if bool(args.reuse) != bool(args.expect):
        parser.error("增量构建需要同时指定 --reuse 与 --expect")
      result = build(
        args.source,
        args.directory,
        package=not args.no_harbor,
        previous=(args.reuse, args.expect) if args.reuse else None,
        require_engine=args.engine,
      )
    elif args.action == "verify":
      result = verify(args.source, args.directory, args.expect)
    else:
      result = score(args.source, args.directory, args.expect, args.task, args.submission)
  except (ValueError, KeyError, TypeError, OSError, RuntimeError) as exc:
    print(json.dumps(dict(status="error", issue=f"{type(exc).__name__}: {exc}"), ensure_ascii=False))
    return 2
  print(json.dumps(result, sort_keys=True, ensure_ascii=False, allow_nan=False))
  if args.action == "score":
    return {"pass": 0, "fail": 1, "error": 2, "indeterminate": 3}[result["status"]]
  if args.action == "freeze":
    return 0
  if result["admission"].get("error"):
    return 2
  if result["admission"].get("fail"):
    return 1
  return 0 if result["eligible"] else 3


if __name__ == "__main__":
  raise SystemExit(main())
