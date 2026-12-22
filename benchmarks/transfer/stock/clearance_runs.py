"""Bind a geometry evaluator to whole, pre-registered batches of witnessed KiCad profiles."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from time import monotonic
import sys
import multiprocessing

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parents[2] / "tools/environment_factory"
sys.path[:0] = [str(HERE), str(TOOLS / "stock"), str(HERE.parent / "provenance")]
import vector_replay as old  # noqa:E402
import project as initial  # noqa:E402
import clearance_field as field  # noqa:E402
from flat_paths import Outside  # noqa:E402
from inventory import check, read, sign, file_sha  # noqa:E402

TRACES = "sha256:e72fab039a3c465df28f2681900503bcc2dca1b6cb6e70d38b8b9f324a85da46"
TRANSFER = "sha256:1cd08b3ef68d1bc5ffd9e28828ed4cda65419e0fd001bdb9e51f880397107a53"
PHASES = ("archived", "dev", "first", "second")


def inputs(w, phase):
  sources = {}
  refs = {}
  batches = old.BATCHES.keys() if phase == "archived" else [phase]
  home = w.parent / "links32" if phase == "archived" else w
  for p in batches:
    if phase == "archived":
      release = home / "sheets" / (p + ".json")
      check(file_sha(release) == old.BATCHES[p], "Changed earlier run")
      stamp = read(release)
      expected = stamp["geometry"]
      check(file_sha(home / "profiles" / (p + ".json")) == stamp["native"], "Historical trace drift")
    else:
      check(file_sha(w / "traces.json") == TRACES and file_sha(w / "method.json") == TRANSFER, "Unknown registry")
      expected = read(w / "traces.json")["phases"][phase]
      check(file_sha(w / "pool.json") == read(w / "traces.json")["pool"], "Different cohort")
    f = home / "geometry" / (p + ".json")
    q = home / "profiles" / (p + ".json")
    check(file_sha(f) == expected, "Geometry swapped")
    d = read(f)
    check(d["phase"] == p and file_sha(q) == d["native"], "Wrong native view")
    data = read(q)
    check(data["records"].keys() == d["records"].keys(), "Missing profile")
    refs[p] = dict(native=d["native"], trace=expected)
    for k, r in d["records"].items():
      if r["status"] != "pass":
        continue
      check(
        k not in sources and r["audit"]["contract"] == old.vp.fingerprint(r["facts"]), "Profile changed or repeated"
      )
      sources[k] = (home / "profiles" / p / k[7:], k, data["records"][k], r, p)
  return refs, sources


def method(w):
  config = initial.policy(w)
  check(config == read(w / "method.json") and file_sha(w / "method.json") == TRANSFER, "Changed reader")
  deps = [
    Path(__file__),
    HERE / "clearance.md",
    Path(old.__file__),
    Path(field.__file__),
    Path(field.lines.__file__),
    TOOLS / "stock/test_clearance_field.py",
  ]
  return dict(
    format="texsys.clearance.reader/1",
    programs={str(p.relative_to(HERE.parents[2])): file_sha(p) for p in deps},
    archived=old.BATCHES,
    calibration=initial.twin.CONTROL,
    current=TRACES,
    reader=TRANSFER,
  )


def one(spec):
  folder, k, receipt, r, part = spec
  start = monotonic()
  base = dict(part=part, source=k, prior=r["audit"]["contract"], witness=receipt["record"])
  try:
    faces, width, height = old.reconstruct(folder, k, receipt, r)
    facts, verification = field.project(faces, r["facts"]["rows"])
    check([width, height] == [5 * n for n in facts["frame"]], "Frame mismatch")
    row = dict(base, status="pass", facts=facts, verification=verification)
  except Outside as exc:
    row = dict(base, status="indeterminate", reason=str(exc))
  except Exception as exc:
    row = dict(base, status="error", reason=type(exc).__name__, detail=str(exc)[:130])
  return k, row, round((monotonic() - start) * 1e3, 4)


def run(w, phase, pin, n):
  info = method(w)
  root = w / "cuts"
  file = root / "reader.json"
  if phase == "archived" and not pin:
    pin = sign(file, info)
  check(file_sha(file) == pin and read(file) == info, "Reader drift")
  refs, sources = inputs(w, phase)
  t = monotonic()
  results = {}
  ms = {}
  with ProcessPoolExecutor(max_workers=n, mp_context=multiprocessing.get_context("spawn")) as workers:
    for k, r, dt in workers.map(one, sources.values(), chunksize=2):
      results[k] = r
      ms[k] = dt
      if len(results) % 50 == 0:
        print(phase, len(results), round(monotonic() - t, 4), flush=True)
  elapsed = monotonic() - t
  check(
    results.keys() == sources.keys() and inputs(w, phase)[0] == refs and method(w) == info, "Cohort or method changed"
  )
  status = dict(Counter(r.get("reason", r["status"]) for r in results.values()))
  proof = dict(
    format="texsys.clearance.projection/1", phase=phase, reader=pin, inputs=refs, records=results, status=status
  )
  token = sign(root / (phase + ".json"), proof)
  sign(root / (phase + "-clock.json"), dict(seconds=round(elapsed, 5), workers=n, receipt=token, ms=ms))
  print(pin, token, status, round(elapsed, 4), flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("phase", choices=PHASES)
  p.add_argument("--reader")
  p.add_argument("--workers", type=int, choices=range(1, 13), default=6)
  a = p.parse_args()
  run(a.home.resolve(), a.phase, a.reader, a.workers)
