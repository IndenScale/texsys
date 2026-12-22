"""Trusted loader for switch-force sources, raw-material receipts and qualified Harbor packaging."""

from pathlib import Path
import sys

HOME = Path(__file__).resolve().parent
sys.path.insert(0, str(HOME.parent / "time_series"))
import series_paths as lib  # noqa: E402
import source_batch  # noqa: E402
import partition  # noqa: E402

sys.path.insert(0, str(HOME))
Outside = lib.Outside
require = lib.require
check = lib.check
digest = lib.digest
fingerprint = lib.fingerprint
__all__ = ["HOME", "lib", "source_batch", "partition", "Outside", "require", "check", "digest", "fingerprint"]
