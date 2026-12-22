"""Measure the unchanged unregistered intake before developing the portfolio engine."""

from __future__ import annotations
from argparse import ArgumentParser
import json
from pathlib import Path
import subprocess
import sys
from time import perf_counter

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "tools/environment_factory/time_series"))
import series_paths as lib  # noqa: E402
import partition  # noqa: E402

PANEL = "sha256:6067d941ccd5b16cfcd935818dae75779636840dc95f8d294f71ae6f01a61afb"
ENGINE = "sha256:ddebd960b0b6919ee2966d36d75a2497299bf0ebd2a4017f3a87648bc035ecc2"
INTAKE = ROOT / "tools/environment_factory/inbox"
CLI = ["uv", "run", "--offline", "--locked", "--project", str(INTAKE), "python", "-B", "-I", str(INTAKE / "produce.py")]


def do(args):
  p = subprocess.run(CLI + list(map(str, args)), capture_output=True, cwd=ROOT, timeout=3600)
  try:
    summary = json.loads(p.stdout.splitlines()[-1])
  except (ValueError, IndexError):
    raise RuntimeError(("Intake worker", p.returncode, p.stderr[-1000:])) from None
  if (
    summary.get("engine") != ENGINE
    or p.returncode not in (0, 1, 2, 3)
    or ("content" not in summary and args != ["freeze"])
  ):
    raise RuntimeError((p.returncode, summary))
  return summary, p.returncode


def run(dest, split):
  panel = dest / "panel"
  if lib.file_sha(panel / "pool.json") != PANEL:
    raise ValueError("Panel changed")
  n = json.loads((panel / "pool.json").read_bytes())["numbers"][split]
  tree = panel / "raw" / split
  folder = dest / ("legacy-" + split)
  folder.mkdir()
  do(["freeze"])
  t = perf_counter()
  stage = folder / "eligible"
  manifest = partition.stage(tree, stage)
  if lib.file_sha(stage / "index.json") != n["inventory"]:
    raise ValueError("Input drift")
  pre = perf_counter()
  primary, rc = do(["build", stage / "data", folder / "archive", "--engine", ENGINE])
  check = perf_counter()
  partition.verify(tree, stage, manifest)
  repeat, rc2 = do(["verify", stage / "data", folder / "archive", "--expect", primary["content"]])
  if rc != rc2 or repeat["content"] != primary["content"]:
    raise ValueError("Cold replay differs")
  partition.verify(tree, stage, manifest)
  result = dict(
    format="texsys.portfolio.before/1",
    worker=lib.file_sha(HERE / "before.py"),
    panel=PANEL,
    split=split,
    inventory=n["inventory"],
    held=manifest["counts"],
    stage_s=round(pre - t, 4),
    run_s=round(check - pre, 4),
    check_s=round(perf_counter() - check, 4),
    summary=primary,
    repeat=repeat,
    exit=rc,
  )
  lib.write(folder / "receipt.json", result)
  if split == "dev":
    print(primary)
  print(split, lib.file_sha(folder / "receipt.json"))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("dest", type=Path)
  p.add_argument("split", choices=("dev", "reserve", "shadow"))
  a = p.parse_args()
  run(a.dest.resolve(), a.split)
