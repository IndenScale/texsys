"""Compile and verify a Harbor library from one or more sealed collection builds."""

from argparse import ArgumentParser
from pathlib import Path
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import edition_core as core  # noqa:E402


def archive(out, pin, dest, name):
  g, r = core.reopen(out, pin, name)
  stamp = r["stamp"]
  if not stamp["summary"]["classes"]:
    core.check(not stamp["summary"]["records"], "Missing representatives")
    return None
  dest.mkdir(parents=True, exist_ok=True)
  return core.trial_set.archive(g.restored(stamp), g, stamp, "edition-" + pin[7:23] + "-" + name, dest)


def main():
  p = ArgumentParser(description=__doc__)
  a = p.add_subparsers(dest="cmd", required=True)
  a.add_parser("freeze")
  for name in ("build", "verify", "pack"):
    t = a.add_parser(name)
    t.add_argument("output", type=Path)
    if name != "pack":
      t.add_argument("--source", nargs=4, action="append", required=True, metavar=("LABEL", "RAW", "BUILD", "RECEIPT"))
    else:
      t.add_argument("dest", type=Path)
    t.add_argument("--method" if name == "build" else "--expect", required=True)
  args = p.parse_args()
  if args.cmd == "freeze":
    result = core.fingerprint(core.policy())
  elif args.cmd == "pack":
    result = {s: archive(args.output, args.expect, args.dest, s) for s in core.MODELS}
  else:
    inputs = [(n, Path(r).resolve(), Path(d).resolve(), pin) for n, r, d, pin in args.source]
    target = args.output.resolve()
    result = (
      core.compose(inputs, target, args.method) if args.cmd == "build" else core.verify(inputs, target, args.expect)
    )
  print(json.dumps(result, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
  main()
