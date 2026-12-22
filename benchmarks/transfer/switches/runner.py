"""Evaluate the same switch-stand assignments on the frozen program interface."""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "tools/environment_factory/travel")]
import paired_actions  # noqa: E402
import lever_proof  # noqa: E402

if __name__ == "__main__":
  paired_actions.cli(lever_proof, Path(__file__))
