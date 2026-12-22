"""Resolve the repository and its existing assessment stack without loading source-supplied code."""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
FACTORY = HERE.parent
ROOT = FACTORY.parents[1]
LAB = ROOT / "benchmarks/transfer"
sys.path.insert(0, str(FACTORY / "assemblies"))
import dossier  # noqa: E402
from texsys.environments.contracts import require, Outside  # noqa: E402
from intake import digest, write, file_sha, encode  # noqa: E402

sys.path[:0] = [str(HERE), str(FACTORY / "delivery")]
fingerprint = dossier.fingerprint

__all__ = [
  "HERE",
  "FACTORY",
  "ROOT",
  "LAB",
  "dossier",
  "require",
  "Outside",
  "digest",
  "write",
  "file_sha",
  "encode",
  "fingerprint",
]
