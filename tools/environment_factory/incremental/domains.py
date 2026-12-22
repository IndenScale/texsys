"""Frozen driver selection. Product data cannot select program paths or load evaluation methods."""

from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
FACTORY = HERE.parent
sys.path[:0] = [str(FACTORY / n) for n in ("time_series", "crossviews", "channels", "architecture")]
import series_paths as lib  # noqa:E402
import sealed_views as dual  # noqa:E402
import channel_capture as meter  # noqa:E402
import corridors as corridor  # noqa:E402
from reconcile_counts import Joined  # noqa:E402
from paired_input import grouped, source_batch as raw  # noqa:E402
from series_paths import fingerprint, check, file_sha, load, write  # noqa:E402

__all__ = ["grouped", "raw", "fingerprint", "check", "file_sha", "load", "write", "lib"]
CHANNELS = "sha256:9a3b5a650a6805604328e2c24abb30bf694bc5e24ab0859ef8ddf54decf28bcd"
FABRIC = "sha256:a662fbbcadf163e68020cf88f4710e937de4b1ab265813fd62e16f00b1880af0"


@dataclass(frozen=True)
class Domain:
  kind: str
  driver: object
  pin: str
  guard: object = None

  def check(self, source):
    check(fingerprint(raw.freeze(self.driver)) == self.pin, "Changed contract or compiler")
    if self.guard:
      return self.guard.check(source)
    return fingerprint(grouped.index(source)[1])

  def verify(self, source, folder, stamp):
    before = self.check(source)
    out = grouped.trusted(self.driver, source, folder, stamp)
    check(self.check(source) == before, "Input drift")
    return out


def registered(root, kind, stage):
  if kind == "fixture":
    worker = dual.Study(root)
    return Domain(kind, worker.driver, dual.ENGINE, worker)
  if kind == "meter":
    return Domain(kind, meter, CHANNELS)
  check(kind == "cable" and stage in {"dev", "first", "second"}, "Unregistered driver")
  return Domain(kind, Joined(corridor, root, stage), FABRIC)
