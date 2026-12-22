"""Local laboratory dependencies only. The user-supplied source tree never enters sys.path."""

from pathlib import Path
import sys

HOME = Path(__file__).resolve().parent
FACTORY = HOME.parent
ROOT = FACTORY.parents[1]
LAB = ROOT / "benchmarks/transfer"
sys.path.insert(0, str(FACTORY / "assemblies"))
import dossier  # noqa: E402

sys.path.insert(0, str(HOME))
fingerprint = dossier.fingerprint
file_sha = dossier.file_sha
