"""Run the existing model protocol and verify the result with independent contingency arithmetic."""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "tools/environment_factory/standby")]
import paired_actions  # noqa: E402
import partition_proof  # noqa: E402

if __name__ == "__main__":
  paired_actions.cli(partition_proof, Path(__file__))
