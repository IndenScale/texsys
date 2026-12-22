"""Increment one scope at a time. The new directory is selected by acquisition order, never by success."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from time import perf_counter

from census import seal, dossier, write, file_sha, load, require


def measure(work, base, study, split, stage):
  receipts = {}
  for i, site in enumerate(sorted((work / split).iterdir())):
    with TemporaryDirectory(dir=work) as tmp:
      root = Path(tmp)
      source = root / "current"
      shutil.copytree(work / "dev", source)
      shutil.copytree(site, source / site.name)
      group = stage["sites"][site.name]["scope"]
      pairs = {}
      for use in ["cache", "cold"] if i % 2 else ["cold", "cache"]:
        start = perf_counter()
        target = root / use
        prev = (base, study["content"]) if use == "cache" else None
        row = dossier.build(source, target, many=True, previous=prev, pin=seal()["engine"])
        elapsed = 1e3 * (perf_counter() - start)
        costs = load(target / "timing.json")
        if use == "cache":
          require(costs["reused_groups"] == study["totals"]["sites"], "Material recomputed")
        pairs[use] = dict(
          ms=round(elapsed, 4),
          export_ms=costs["export_ms"],
          read_ms=costs["read_ms"],
          scope=costs["entries"][group],
          reused=costs["reused_tasks"],
          content=row["content"],
        )
      require(pairs["cache"]["content"] == pairs["cold"]["content"], "Incremental divergence")
      receipts[site.name] = dict(
        timing=pairs,
        additional_variants=row["variants"] - study["totals"]["variants"],
        additional_local_classes=row["classes"] - study["totals"]["classes"],
        dedicated_code=0,
        expert_seconds=None,
      )
      print(site.name, *(round(pairs[k]["ms"]) for k in ["cache", "cold"]), flush=True)
  return receipts


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  for k in ("work", "base", "freeze", "observed", "out"):
    p.add_argument(k, type=Path)
  x = p.parse_args()
  obs = load(x.observed)
  require(load(x.freeze) == seal() and file_sha(x.freeze) == obs["freeze"], "Unpinned measurement")
  values = measure(x.work, x.base, obs["stages"]["dev"], "reserve", obs["stages"]["reserve"])
  write(x.out, dict(format="texsys.dossier.increment/1", source=file_sha(x.observed), trials=values))
