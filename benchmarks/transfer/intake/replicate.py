"""Separate launch failures from action exceptions. Never change first-pass outcomes."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import re
import sys
from time import perf_counter

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
from reuse import seeds, program, load, assignment, evaluate, digest, encode, file_sha, write  # noqa: E402


def run(base, out):
  original = base / "reuse-78/report.json"
  first = load(original)
  image = program.runtime()
  chosen = seeds([base / "tf-program-4", base / "tf-program-4d"], image)
  if any(first["seeds"][k]["signature"] != v["signature"] for k, v in chosen.items()):
    raise ValueError("Original code changed")
  sources = [base / "tf-all5", base / "intake7/dev-03/release/compiled", base / "intake7/trial-1/release/compiled"]
  sources.extend(
    p for t in ("dev-01", "first") for p in sorted((base / "physical8" / t / "release/parts").glob("*/groups"))
  )
  cases = assignment(sources)
  if set(cases) != set(first["tasks"]):
    raise ValueError("Unexpected problem set")
  final = {}
  stats = Counter()
  for name, v in sorted(first["tasks"].items()):
    if v["status"] != "action_error":
      continue
    expected, contract, record, section = cases[name]
    if v["contract"] != expected or v["record"] != digest(encode(record)):
      raise ValueError("Changed assignment")
    code = chosen[record["kind"]]["code"]
    t = perf_counter()
    try:
      _, design = program.sandbox(code, record, image)
      result = evaluate(contract, encode(design))
      summary = dict(status=result["status"], candidate=result["candidate"], score=result["digest"])
    except (ValueError, RuntimeError, OverflowError, RecursionError, TypeError) as exc:
      short = re.sub("[^A-Za-z0-9 .()_-]", "?", str(exc))[:110]
      summary = dict(status="action_error", kind=type(exc).__name__, detail=short)
    summary.update(seconds=round(perf_counter() - t, 3), contract=expected)
    final[name] = summary
    stats[summary.get("detail", summary["status"])] += 1
  write(out, dict(original=file_sha(original), adapter=file_sha(Path(__file__)), results=final, counts=dict(stats)))
  print(dict(stats), file_sha(out))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("root", type=Path)
  p.add_argument("out", type=Path)
  a = p.parse_args()
  run(a.root.resolve(), a.out.resolve())
