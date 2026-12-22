"""Load only repository-owned evaluators. Project data never enter Python's search path."""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "fixtures"))
import fixture_lab as lab  # noqa: E402
from fixture_paths import ROOT, Outside, require, write, encode, digest, fingerprint, file_sha  # noqa: E402

sys.path.insert(0, str(HERE))

__all__ = ["lab", "HERE", "ROOT", "Outside", "require", "write", "encode", "digest", "fingerprint", "file_sha"]
