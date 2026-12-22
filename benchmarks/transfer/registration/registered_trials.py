"""Evaluate position-registered keyboard testing tasks with the original controls and all representative layouts."""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import registered_inputs as release  # noqa:E402
from registered_inputs import PHASES, signed, check  # noqa:E402
import issued_trials  # noqa:E402

sys.path.insert(0, str(HERE.parent / "crossviews"))
import enrollment as earlier  # noqa:E402

__all__ = ["DEV", "PHASES", "VERSION", "SAMPLE", "directory", "reopen", "fixed", "sources"]
DEV = "sha256:2fc130bee27eea9503ae3f8b8e5c4272390d740b46f3cdc66f1ae2430aad001c"
ISSUER = "sha256:2a58d5f06432d8090ca45405e5263be9e7200ba7f61788442985893fc465e7dc"
VERSION = "37-registered"
SAMPLE = None


def directory(home):
  return home / "release"


def sources():
  return [Path(release.__file__), Path(earlier.__file__), HERE / "pairing.md"]


def reopen(home, phase, token):
  path = directory(home) / (phase + ".json")
  summary = signed(path, token)
  check(summary["phase"] == phase and summary["policy"] == ISSUER, "Wrong assembly")
  g, snapshot = release.issue(home, phase, summary["inputs"], ISSUER, token)
  return g, snapshot["group"]


def fixed(rule, design):
  return earlier.baselines(rule, dict(mount=design["plan"][:3], plan=design["plan"]))


if __name__ == "__main__":
  issued_trials.run(sys.modules[__name__])
