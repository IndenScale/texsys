"""Run both versions in reverse task order relative to each other after removing source metadata."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / "tools/environment_factory/standby")]
import visible_model as experiment  # noqa:E402
import partition_proof as proof  # noqa:E402


def main(home):
  for i, (label, folder, pin) in enumerate(
    [
      ("initial", "dev-02", "sha256:388b8d3f58fa6d367217de78c8d01e6bbfd22762fe176449480b2444f76d7332"),
      ("revision", "dev-04", "sha256:fb6b2ea9a8a47e6ad31a86412ab1c681b04334adeda4c6cb63c23112c0604be2"),
    ]
  ):
    root = home / folder
    receipt = experiment.json.loads((root / "receipt.json").read_bytes())
    experiment.active.check(
      experiment.active.fingerprint(receipt["body"]) == pin == receipt["content"], "Wrong contents"
    )
    experiment.run(
      root / "batch/release/harbor/primary", home / "visibility" / label, "Qwen4-35B-A3B-oQ8e", proof, reverse=bool(i)
    )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  main(p.parse_args().home.resolve())
