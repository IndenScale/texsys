"""Use the existing frozen program runner. Cross-check completed model turns with the independent arithmetic."""

from argparse import ArgumentParser
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [
  str(HERE.parent),
  str(HERE.parents[2] / "tools/environment_factory/time_series"),
  str(HERE.parents[2] / "src"),
]
from cyclic_proof import calculate as first  # noqa: E402
import program  # noqa: E402


def calculate(r, candidate):
  if r["family"] == "cyclic":
    return first(r, candidate)
  if r["family"] == "all_windows":
    from envelope_proof import calculate as robust

    return robust(r, candidate)
  raise ValueError("Unsupported task")


def run(path, baseline, out):
  original = program.judge
  program.judge = calculate
  try:
    program.run(path, baseline, out)
  finally:
    program.judge = original
  program.base.write(
    out / "independent.json",
    dict(
      adapter=program.base.digest(Path(__file__).read_bytes()), run=program.base.digest((out / "run.json").read_bytes())
    ),
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  for key in ("data", "direct", "out"):
    p.add_argument(key, type=Path)
  a = p.parse_args()
  run(a.data.resolve(), a.direct.resolve(), a.out.resolve())
