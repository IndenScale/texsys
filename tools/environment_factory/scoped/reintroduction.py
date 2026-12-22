"""Time restoration of every extracted obligation from one original as a single indivisible unit."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

import traced
from traced import check
from cluster import read


def build(group, where, prior=None):
  t = monotonic()
  r = group.driver.build(group.src, where, group.engine, prior)
  dt = monotonic() - t
  clock = read(where / "timing.json")
  return dict(
    seconds=round(dt, 6),
    reuse=r["cached"],
    content=r["content"],
    core_ms=clock["total_ms"],
    export_ms=clock["harbor_ms"],
  )


def measure(group, stamp, keys):
  affected = set(keys)
  check(affected and affected < group.items.keys(), "Not a proper subset of the active units")
  without = {k: v for k, v in group.items.items() if k not in affected}
  with TemporaryDirectory(dir=group.home) as tmp:
    home = Path(tmp)
    traced.stage(without, home / "before")
    prior = group.driver.build(home / "before", home / "prior", group.engine)
    both = {}
    first = ["reused", "fresh"]
    if int(traced.fingerprint(sorted(affected))[-2:], 16) & 1:
      first.reverse()
    for name in first:
      old = (home / "prior", prior["content"]) if name == "reused" else None
      both[name] = build(group, home / name, old)
    check(
      both["fresh"]["content"] == both["reused"]["content"] == stamp["release"] != prior["content"]
      and both["reused"]["reuse"] == len(without)
      and both["fresh"]["reuse"] == 0,
      "Incomplete invalidation or release mismatch",
    )
    entries = stamp["entries"]
    old = {entries[k].get("form") for k in without}
    new = {entries[k]["form"] for k in affected if entries[k].get("task")}
    return dict(removed=sorted(affected), new_classes=len(new - old), order=first, initial=prior["content"], **both)
