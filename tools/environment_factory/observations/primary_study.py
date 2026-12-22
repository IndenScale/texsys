"""Upstream single-exchanger projection using the unmodified two-bank evaluator."""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "plant"))
import plant_study as original  # noqa:E402
from plant_study import recipe, solve, equivalence, proof, kernel  # noqa:E402

__all__ = ["recipe", "solve", "equivalence", "proof", "kernel", "SCOPE", "prompt", "sources"]
SCOPE = dict(original.SCOPE, title="Central exchanger reserve for a proposed IT heat service", version="34.0.0")


def sources():
  return [HERE / "primary.txt", Path(original.__file__), *original.sources()]


def prompt(record):
  return (HERE / "primary.txt").read_text().strip() + "\n\n" + original.prompt(record)
