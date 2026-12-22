"""Attach either scope of a multi-scope receipt to the same frozen model study."""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import registered_trials as prior  # noqa:E402
import evidence_tiers as tiers  # noqa:E402
from registered_trials import fixed, PHASES, check, issued_trials, signed  # noqa:E402

__all__ = ["PHASES", "fixed", "DEV", "directory", "sources", "reopen"]
DEV = "sha256:3f4669d692e435c588c5d2002b60b916a1754cad5ae93da0498ce7a9e2dea335"
METHOD = "sha256:8dc790ab3a3b20edebf002e3e2ef4aaf05392b66e92f8deb566e0cf269a289b3"


def directory(home):
  return home / "tiers" / SCOPE


def sources():
  return [*prior.sources(), Path(prior.__file__), Path(tiers.__file__), HERE / "trials.md"]


def reopen(home, phase, token):
  body = signed(home / "tiers" / (phase + ".json"), token)
  check(body["method"] == METHOD and body["phase"] == phase, "Changed material")
  g, d = tiers.process(home, phase, METHOD, body["previous"], token)
  return g[SCOPE], d["releases"][SCOPE]


if __name__ == "__main__":
  SCOPE = sys.argv.pop(1)
  check(SCOPE in tiers.SCOPES, "Unregistered evidence layer")
  SAMPLE = 32 if SCOPE == "declared" else None
  VERSION = "37-" + SCOPE
  issued_trials.run(sys.modules[__name__])
