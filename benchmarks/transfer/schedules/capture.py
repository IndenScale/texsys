"""Project a complete anonymous cohort to power facts, with paired PDF decoders and visible-cell witnesses."""

from __future__ import annotations

from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from time import monotonic
import sys
import multiprocessing
import importlib.metadata

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
TOOLS = ROOT / "tools/environment_factory"
APP = TOOLS / "observations"
sys.path[:0] = [str(HERE), str(APP), str(HERE.parent / "provenance")]
import dual_evidence as dual  # noqa:E402
from register_links import read, check, file_sha, sign, digest, encode  # noqa:E402

PIN = "sha256:8449ddc64767013960e80cd7a07dd1255f85aa05674f1800b6a9e34589407e46"
PHASES = ("dev", "first", "second")


def lock():
  paths = [
    Path(__file__),
    APP / "dual_evidence.py",
    APP / "vocabulary.toml",
    APP / "published_fields.py",
    APP / "ruled_tables.py",
    Path(dual.optical.__file__),
    HERE / "supplement.py",
    HERE / "initial_scan.py",
    HERE / "protocol.md",
    HERE / "recovery.md",
    *(TOOLS / "plant" / (n + ".py") for n in ("pdf_geometry", "cells", "quantities")),
    TOOLS / "time_series/uv.lock",
  ]
  return dict(
    files={str(p.relative_to(ROOT)): file_sha(p) for p in paths},
    software={n: importlib.metadata.version(n) for n in ["pdfplumber", "pypdfium2", "pdfminer.six"]},
    binaries={p.name: file_sha(p.resolve()) for p in [dual.optical.PDF, dual.optical.OCR, dual.optical.TRAINED]},
  )


def current(w, phase):
  merged = read(w / "merged.json")
  f = w / "added" / (phase + ".json")
  check(
    file_sha(w / "merged.json") == PIN
    and file_sha(f) == merged["phases"][phase]
    and merged["program"] == file_sha(HERE / "supplement.py"),
    "Changed signed cohort",
  )
  group = read(f)
  check(group["phase"] == phase and group["before"] == file_sha(w / "before" / (phase + ".json")), "Changed baseline")
  return group


def file(w, phase, k, r):
  root = w / "added" if r["added"] else w
  return root / "originals" / phase / k / "f000.pdf"


def read_one(args):
  key, path, sha, origin, probe = args
  t = monotonic()
  if not sha:
    sample = dict(status="indeterminate", reason=origin)
  else:
    check(not path.is_symlink() and file_sha(path) == sha, "Missing or altered source")
    try:
      raw = dual.scan(path, probe)
      passed = sum(x["status"] == "pass" for x in raw["candidates"])
      issue = None if passed else "unconfirmed" if raw["candidates"] else "no_supported_claim"
      sample = dict(status="pass" if passed else "indeterminate", reason=issue, **raw)
    except dual.Incomplete as err:
      sample = dict(status="indeterminate", reason=str(err))
    except Exception as err:
      sample = dict(status="error", reason=type(err).__name__)
    check(file_sha(path) == sha, "Reading changed file")
  return key, dict(source=sha, **sample), round((monotonic() - t) * 1000, 3)


def summary(rows):
  counts = Counter(s["status"] for s in rows)
  facts = [f for r in rows for f in r.get("candidates", [])]
  return dict(
    records=len(rows),
    sources=sum(bool(r["source"]) for r in rows),
    states=dict(counts),
    unresolved=dict(Counter(r["reason"] for r in rows if r["reason"])),
    candidate_status=dict(Counter(f["reason"] or f["status"] for f in facts)),
    types=dict(Counter(f["kind"] for f in facts if f["status"] == "pass")),
    pages=sum(r.get("pages", 0) for r in rows),
    crops=sum(r.get("crops", 0) for r in rows),
    warnings=dict(Counter(v["reason"] for r in rows for v in r.get("blocked", []) if v["lane"] == "primary")),
  )


def run(w, dest, phase, pin, count, fast):
  env = lock()
  engine = digest(encode(env))
  check((phase == "dev" and not pin) or (not fast and pin == engine), "Unregistered method")
  cohort = current(w, phase)["records"]
  order = sorted(cohort)
  items = [(k, file(w, phase, k, r), r["source"], r["receipt"], not fast) for k in order for r in [cohort[k]]]
  rows = {}
  times = {}
  observed = {}
  t = monotonic()
  with ProcessPoolExecutor(max_workers=count, mp_context=multiprocessing.get_context("spawn")) as jobs:
    for k, row, duration in jobs.map(read_one, items):
      rows[k] = row
      times[k] = duration
      if row["source"]:
        check(observed.setdefault(row["source"], row) == row, "Different results on byte-identical documents")
      if len(rows) % 25 == 0:
        print(len(rows), round(monotonic() - t, 3), flush=True)
  seconds = round(monotonic() - t, 5)
  check(current(w, phase)["records"] == cohort and env == lock(), "Projection drift")
  groups = {r["group"] for r in cohort.values()}
  summaries = {g: summary([rows[k] for k in order if cohort[k]["group"] == g]) for g in sorted(groups)}
  output = dict(
    format="texsys.published.facts/1",
    phase=phase,
    source=PIN,
    probe=not fast,
    method=env,
    engine=engine,
    records=rows,
    groups=summaries,
    summary=summary(list(rows.values())),
  )
  token = sign(dest / (phase + ".json"), output)
  sign(
    dest / (phase + "-clock.json"), dict(engine=engine, receipt=token, seconds=seconds, workers=count, read_ms=times)
  )
  print(phase, seconds, output["summary"]["states"], engine, token, flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("phase", choices=PHASES)
  p.add_argument("dest", type=Path)
  p.add_argument("--pin")
  p.add_argument("--workers", type=int, choices=range(1, 11), default=6)
  p.add_argument("--diagnostic-without-ocr", action="store_true")
  a = p.parse_args()
  run(a.home.resolve(), a.dest.resolve(), a.phase, a.pin, a.workers, a.diagnostic_without_ocr)
