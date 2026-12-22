"""Resolve a trusted compiler from the invoking command. Input data are never an import path."""

from __future__ import annotations
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
import sys

HOME = Path(__file__).resolve().parent
sys.path[:0] = [str(HOME.parent / "travel"), str(HOME.parent / "recordings")]
import joint  # noqa: E402
import rig  # noqa: E402
import bank  # noqa: E402
from travel_paths import lib, source_batch as raw, partition, check, fingerprint  # noqa: E402
from material import separate  # noqa: E402
from pipeline import valid_out, identity  # noqa: E402

DRIVERS = {"cycle": rig, "duty": joint, "meter": bank}
__all__ = [
  "HOME",
  "lib",
  "raw",
  "partition",
  "check",
  "fingerprint",
  "separate",
  "valid_out",
  "identity",
  "DRIVERS",
  "source",
]


@contextmanager
def source(kind, root, folder=None):
  """Optionally select one top-level lot without flattening duplicate document names."""
  if folder is None:
    with adapter(kind, root) as value:
      yield value
    return
  check(
    folder and folder not in (".", "..") and Path(folder).name == folder and not root.is_symlink(),
    "Use a direct source directory name",
  )
  branch = root / folder
  snap = partition.inventory(branch)
  with TemporaryDirectory() as tmp:
    target = Path(tmp)
    for member, meta in snap["entries"].items():
      check(partition.stream(branch / member, target / folder / member) == meta, "Changed incoming document")
    with adapter(kind, target) as value:
      yield value
    check(partition.inventory(branch) == snap, "Incoming lot changed")


@contextmanager
def adapter(kind, root):
  driver = DRIVERS[kind]
  if driver is joint:
    with joint.lots.view(driver, root) as (adapter, prepared):
      yield adapter, prepared
  else:
    yield driver, root
