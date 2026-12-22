"""Use the existing frozen program runner. Cross-check completed model turns with the independent arithmetic."""

from argparse import ArgumentParser
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "tools/environment_factory/sizing")]
from comparison import calculate  # noqa: E402
import program  # noqa: E402


def price(recipe, candidate):
  if recipe["family"] != "procure":
    return calculate(recipe, candidate)
  stock = recipe["observed"]["ups"]
  slots = recipe["study"]["each_spare_limit"]
  options = [dict(count=slots, va=rating) for rating in sorted({d["va"] for d in stock})]
  study = dict(recipe["study"])
  del study["each_spare_limit"]
  expanded = dict(recipe, family="reserve", study=study, observed=dict(recipe["observed"], ups=stock + options))
  if calculate(expanded, candidate) is None:
    return None
  charges = [d["va"] for d in options for _ in range(slots)]
  extra = candidate["plan"][sum(d["count"] for d in stock) :]
  return sum(p for row, p in zip(extra, charges, strict=True) if sum(row))


def run(path, baseline, out):
  original = program.judge
  program.judge = price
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
