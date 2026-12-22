"""Re-use the paired, isolated action runner with an independently supplied decision function."""

from argparse import ArgumentParser
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "src")]
import program  # noqa: E402


def run(data, direct, out, checker, entry):
  original = program.judge
  program.judge = checker.calculate
  try:
    program.run(data, direct, out)
  finally:
    program.judge = original
  seal = lambda p: program.base.digest(Path(p).read_bytes())  # noqa: E731
  program.base.write(
    out / "independent.json",
    dict(adapter=seal(entry), runner=seal(Path(__file__)), checker=seal(checker.__file__), run=seal(out / "run.json")),
  )


def cli(checker, entry):
  p = ArgumentParser(description=__doc__)
  for key in ("data", "direct", "out"):
    p.add_argument(key, type=Path)
  a = p.parse_args()
  run(a.data.resolve(), a.direct.resolve(), a.out.resolve(), checker, entry)
