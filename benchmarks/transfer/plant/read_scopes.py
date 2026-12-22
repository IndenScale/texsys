"""Frozen third reading of branch duty fields. No accesses to other publications while a paper is interpreted."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from time import monotonic
import sys
import re
import multiprocessing
import importlib.metadata

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PIPE = ROOT / "tools/environment_factory/plant"
sys.path[:0] = [str(HERE), str(PIPE), str(HERE.parent / "architecture")]
import cells  # noqa:E402
import quantities  # noqa:E402
from pdf_geometry import Incomplete  # noqa:E402
import prior_reader as incumbent  # noqa:E402
import optical as raster  # noqa:E402
from register_links import encode  # noqa:E402
from inventory import digest, sign, read, check, file_sha, STAGES  # noqa:E402

BEFORE = "sha256:705db20a9725835a719c2f6fb66531a4b7f1d22524dbaf196287e194d0fb3964"
DPI = 288


def locked():
  files = [
    p
    for p in (
      HERE / "inventory.py",
      HERE / "prior_reader.py",
      Path(__file__),
      Path(raster.__file__),
      PIPE / "pdf_geometry.py",
      PIPE / "cells.py",
      PIPE / "quantities.py",
      PIPE.parent / "time_series" / "uv.lock",
    )
  ]
  return dict(
    files={str(p.relative_to(ROOT)): file_sha(p) for p in files},
    binaries={p.name: file_sha(p.resolve()) for p in (raster.PDF, raster.OCR, raster.TRAINED)},
    packages={k: importlib.metadata.version(k) for k in ("pdfplumber", "pypdfium2", "pdfminer.six", "pint")},
    dpi=DPI,
  )


def inputs(home, phase):
  check(file_sha(home / "before.json") == BEFORE, "Unregistered baseline")
  before = read(home / "before.json")
  doc = home / "before" / (phase + ".json")
  check(file_sha(doc) == before["phases"][phase] and before["engine"] == incumbent.ENGINE, "Prior result changed")
  meta = {k: r for k, r in incumbent.files(home).items() if r["phase"] == phase}
  prior = read(doc)
  check(meta.keys() == prior["records"].keys(), "Incomplete phase")
  return meta, prior


def visual(path, page, cell):
  x, y, u, v = cell.box
  bounds = (x - 3, y - 1.6, u + 3, v + 1.6)
  if min(bounds) < 0:
    raise Incomplete("bad_optical_bounds")
  pixels = raster.raster(path, page, bounds, DPI // 72)
  text = re.sub(r"\s+", "", raster.read_block(pixels).lower())
  return dict(pixels=digest(pixels), read=digest(text.encode()), match=bool(text) and text == cell.text)


def read_group(path, expected):
  check(not path.is_symlink() and file_sha(path) == expected, "Changed source")
  try:
    data, record = cells.extract(path)
    optical = {k: visual(path, record[k]["page"], v) for k, v in data.items()}
    facts = quantities.read_scopes(data, optical)
    ok = any(s["status"] == "pass" for s in facts["scopes"].values())
    result = dict(status="pass" if ok else "indeterminate", cells=record, visual=optical, **facts)
  except Incomplete as exc:
    result = dict(status="indeterminate", reason=str(exc))
  except Exception as exc:
    result = dict(status="error", reason=type(exc).__name__)
  check(file_sha(path) == expected, "Source changed during reading")
  return dict(source=expected, **result)


def one(args):
  uid, path, r = args
  t = monotonic()
  if r["digest"]:
    case = read_group(path, r["digest"])
  else:
    case = dict(source=None, status="indeterminate", reason=r["status"])
  return uid, case, round((monotonic() - t) * 1.0e3, 3)


def stats(rows):
  return dict(
    n=len(rows),
    files=sum(r["source"] is not None for r in rows.values()),
    status=dict(Counter(r["status"] for r in rows.values())),
    reasons=dict(Counter(r["reason"] for r in rows.values() if "reason" in r)),
    cells=sum(len(r.get("cells", {})) for r in rows.values()),
    visible=sum(v["match"] for r in rows.values() for v in r.get("visual", {}).values()),
    fields=dict(Counter(b for r in rows.values() for b in r.get("blocked", {}).values())),
    scopes=dict(Counter(b["status"] for r in rows.values() for b in r.get("scopes", {}).values())),
  )


def main():
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("phase", choices=STAGES)
  p.add_argument("dest", type=Path)
  p.add_argument("--freeze")
  p.add_argument("--workers", type=int, choices=range(1, 11), default=6)
  args = p.parse_args()
  w = args.home.resolve()
  phase = args.phase
  tool = locked()
  pin = digest(encode(tool))
  check((phase == "dev" and not args.freeze) or pin == args.freeze, "Different extraction method")
  meta, prior = inputs(w, phase)
  t = monotonic()
  items = [(k, w / "originals" / phase / k / "f000.pdf", r) for k, r in sorted(meta.items())]
  results = {}
  times = {}
  with ProcessPoolExecutor(max_workers=args.workers, mp_context=multiprocessing.get_context("spawn")) as pool:
    for k, record, ms in pool.map(one, items):
      results[k] = record
      times[k] = ms
      print(k, record["status"], round(ms), flush=True)
  elapsed = round(monotonic() - t, 5)
  distinct = {}
  for key, row in results.items():
    if row["source"]:
      check(distinct.setdefault(row["source"], row) == row, "Inconsistent replica")
  check(locked() == tool and inputs(w, phase) == (meta, prior), "Inputs changed")
  result = dict(
    format="texsys.plant.readings/1",
    phase=phase,
    previous=BEFORE,
    method=tool,
    engine=pin,
    records=results,
    summary=stats(results),
    unique=stats(distinct),
  )
  seal = sign(args.dest / (phase + ".json"), result)
  perf = dict(phase=phase, receipt=seal, workers=args.workers, wall_s=elapsed, elapsed_ms=times)
  sign(args.dest / (phase + "-clock.json"), perf)
  print(phase, elapsed, result["summary"], pin, seal, flush=True)


if __name__ == "__main__":
  main()
