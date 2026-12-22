"""Batch a second, disjoint, closed-phrase reader over the same immutable input population."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import multiprocessing
from time import monotonic
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import capture  # noqa:E402
from capture import APP, file_sha, check, sign, read, PHASES, digest, encode  # noqa:E402
import clauses  # noqa:E402
from pdf_geometry import Incomplete  # noqa:E402

EARLIER = {
  "dev": "sha256:a01ac86079368d1c4d93c9c881b8ec6bc8702af04d9448bc7101782d7bbf56bd",
  "first": "sha256:1441326c560f971994b5282b2c85445eda7ef8a89133808a1c8f241320f58f8f",
}


def method():
  return dict(
    base=capture.lock(),
    programs={p.name: file_sha(p) for p in [Path(__file__), APP / "clauses.py", APP / "clauses.toml"]},
  )


def parse(t):
  k, path, sha, reason = t
  tic = monotonic()
  if not sha:
    row = dict(status="indeterminate", reason=reason)
  else:
    check(not path.is_symlink() and file_sha(path) == sha, "Changed publication")
    try:
      result = clauses.scan(path)
      ok = any(v["status"] == "pass" for v in result["candidates"])
      row = dict(
        status="pass" if ok else "indeterminate",
        reason=None if ok else "unconfirmed" if result["candidates"] else "no_complete_clause",
        **result,
      )
    except Incomplete as exc:
      row = dict(status="indeterminate", reason=str(exc))
    except Exception as exc:
      row = dict(status="error", reason=type(exc).__name__)
    check(file_sha(path) == sha, "Source drift")
  return k, dict(source=sha, **row), round((monotonic() - tic) * 1000, 4)


def batch(w, phase, out, previous, pin):
  ref = w / "readings" / (phase + ".json")
  check(
    previous and file_sha(ref) == previous and EARLIER.get(phase, previous) == previous, "Previous measurement changed"
  )
  config = method()
  engine = digest(encode(config))
  check(phase in EARLIER or pin == engine, "Unregistered test")
  prior = read(ref)
  check(prior["method"] == config["base"] and prior["phase"] == phase, "Incompatible baseline")
  inputs = capture.current(w, phase)["records"]
  check(inputs.keys() == prior["records"].keys(), "Missing input")
  tasks = [(k, capture.file(w, phase, k, a), a["source"], a["receipt"]) for k, a in sorted(inputs.items())]
  rows = {}
  unique = {}
  times = {}
  start = monotonic()
  with ProcessPoolExecutor(max_workers=6, mp_context=multiprocessing.get_context("spawn")) as jobs:
    for k, row, dt in jobs.map(parse, tasks):
      if row["source"]:
        check(unique.setdefault(row["source"], row) == row, "Divergent duplicate")
      check(row["source"] == prior["records"][k]["source"], "Missing pair")
      rows[k] = row
      times[k] = dt
      if len(rows) % 40 == 0:
        print(len(rows), round(monotonic() - start, 3), flush=True)
  seconds = round(monotonic() - start, 5)
  check(method() == config and capture.current(w, phase)["records"] == inputs, "Reader changed")
  groups = {
    key: capture.summary([rows[i] for i, item in inputs.items() if item["group"] == key])
    for key in sorted({v["group"] for v in inputs.values()})
  }
  relative = Counter((prior["records"][i]["status"], t["status"]) for i, t in rows.items())
  data = dict(
    format="texsys.published.phrases/1",
    phase=phase,
    engine=engine,
    method=config,
    previous=previous,
    records=rows,
    groups=groups,
    transitions={"->".join(k): v for k, v in relative.items()},
  )
  token = sign(out / (phase + ".json"), data)
  sign(out / (phase + "-clock.json"), dict(receipt=token, read_ms=times, seconds=seconds))
  print(token, engine, data["transitions"], seconds, flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("phase", choices=PHASES)
  p.add_argument("destination", type=Path)
  p.add_argument("previous")
  p.add_argument("--method")
  a = p.parse_args()
  batch(a.home.resolve(), a.phase, a.destination.resolve(), a.previous, a.method)
