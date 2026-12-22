"""Aggregate intact observed windows with reproducible upward rounding for decimal meter readings."""

from pathlib import Path
from decimal import Context, localcontext, Inexact, Rounded
import sys

HOME = Path(__file__).resolve().parent
sys.path.insert(0, str(HOME))
import all_windows as envelope  # noqa: E402
from all_windows import local, kernel, proof, recipe, solve, packet, prompt, judge, equivalence  # noqa: E402

__all__ = [
  "local",
  "kernel",
  "proof",
  "recipe",
  "observe",
  "solve",
  "packet",
  "prompt",
  "judge",
  "equivalence",
  "dependencies",
]
SCOPE = dict(envelope.SCOPE, version="12.2.0")


def dependencies():
  return dict(parent=local.batches.freeze(envelope), decimal_digits=256)


def observe(raw):
  # Each field has at most 40 characters and a two-digit exponent. A checked reading is
  # bounded by 10^10 W. Summing 32 channels of even the finest supported precision is exact.
  context = Context(prec=256)
  context.traps[Inexact] = True
  context.traps[Rounded] = True
  with localcontext(context):
    return envelope.observe(raw)


if __name__ == "__main__":
  raise SystemExit(local.batches.cli(sys.modules[__name__]))
