"""Trusted path setup for the time-series driver. No data volume is importable."""

from pathlib import Path
import sys

HOME = Path(__file__).resolve().parent
sys.path.insert(0, str(HOME.parent / "assemblies"))
import dossier  # noqa: E402
from intake import file_sha, digest, write, encode  # noqa: E402
from texsys.environments.contracts import Outside, require  # noqa: E402
from texsys.strict_json import load  # noqa: E402

sys.path[:0] = [str(HOME), str(HOME.parent / "delivery")]
import batches  # noqa: E402
import delivery  # noqa: E402
import qualified  # noqa: E402

fingerprint = dossier.fingerprint
ROOT = dossier.ROOT
check = batches.check
__all__ = [
  "HOME",
  "ROOT",
  "dossier",
  "file_sha",
  "digest",
  "write",
  "encode",
  "require",
  "Outside",
  "load",
  "batches",
  "delivery",
  "qualified",
  "fingerprint",
  "check",
]
