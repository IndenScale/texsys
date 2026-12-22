"""Paired replay of both registered readers over every original, including historical failures."""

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
import read_clauses as legacy  # noqa:E402
from capture import APP, check, digest, encode, file_sha, sign, read, PHASES, current, file, summary  # noqa:E402
import visible_bounds as view  # noqa:E402

BASE = {
  "readings": {**legacy.EARLIER, "second": "sha256:e86655363f06ff6612e62d0b25f6dcc7a3a8cc845006778f1af8d58c2b614de6"},
  "cp2": {
    "dev": "sha256:a35674d80ef7b7bb50c7ae75905fbe088cfffe2046204427953759fe791c3b50",
    "first": "sha256:70252bb6aafe78b78bf0cf3eb291363d8d85fe26f3d6cd175828ad3e9b3283ce",
    "second": "sha256:502c1e9f0f709d4e2c1c6f1620212b2f526bec5898fa1a3a6fea0258d547d543",
  },
}


def method():
  return dict(
    version="34.2.0",
    previous=BASE,
    origin=legacy.method(),
    programs={p.name: file_sha(p) for p in (Path(__file__), APP / "visible_bounds.py", APP / "test_visible_bounds.py")},
  )


def one(item):
  name, key, path, sha, reason = item
  tic = monotonic()
  if not sha:
    result = dict(status="indeterminate", reason=reason)
  else:
    check(not path.is_symlink() and file_sha(path) == sha, "Missing or changed publication")
    try:
      data = view.scan(path, name == "cp2")
      ok = any(r["status"] == "pass" for r in data["candidates"])
      reason = (
        None
        if ok
        else "unconfirmed"
        if data["candidates"]
        else ("no_complete_clause" if name == "cp2" else "no_supported_claim")
      )
      result = dict(status="pass" if ok else "indeterminate", reason=reason, **data)
    except view.audit.Incomplete as exc:
      result = dict(status="indeterminate", reason=str(exc))
    except Exception as exc:
      result = dict(status="error", reason=type(exc).__name__, message=str(exc)[:150])
    check(file_sha(path) == sha, "File drift")
  return name, key, dict(source=sha, **result), round(1000 * (monotonic() - tic), 4)


def admitted(row):
  return sorted(digest(encode(r)) for r in row.get("candidates", []) if r["status"] == "pass")


def batch(w, phase, pin, workers):
  path = w / "visible" / "method.json"
  config = method()
  check(file_sha(path) == pin and config == read(path), "Reader drift")
  inputs = current(w, phase)["records"]
  prior = {}
  jobs = []
  for name, pins in BASE.items():
    f = w / name / (phase + ".json")
    check(file_sha(f) == pins[phase], "Pair changed")
    prior[name] = read(f)["records"]
    check(prior[name].keys() == inputs.keys(), "Cohort drift")
    jobs.extend((name, k, file(w, phase, k, v), v["source"], v["receipt"]) for k, v in sorted(inputs.items()))
  out = {n: {} for n in BASE}
  times = {n: {} for n in BASE}
  unique = {}
  tic = monotonic()
  with ProcessPoolExecutor(max_workers=workers, mp_context=multiprocessing.get_context("spawn")) as pool:
    for i, (name, k, data, dt) in enumerate(pool.map(one, jobs), 1):
      sha = data["source"]
      if sha:
        check(unique.setdefault((name, sha), data) == data, "Inconsistent duplicate")
      check(sha == prior[name][k]["source"], "Substitute document")
      out[name][k] = data
      times[name][k] = dt
      if i % 40 == 0:
        print(phase, i, len(jobs), round(monotonic() - tic, 3), flush=True)
  seconds = round(monotonic() - tic, 5)
  check(method() == config and current(w, phase)["records"] == inputs, "Cohort or program drift")
  results = {}
  for name, rows in out.items():
    check(rows.keys() == inputs.keys(), "Missing observations")
    old = prior[name]
    changes = Counter((old[k]["status"] + "->" + x["status"]) for k, x in rows.items())
    changed = [k for k, x in rows.items() if admitted(x) != admitted(old[k])]
    results[name] = dict(
      previous=BASE[name][phase],
      transitions=dict(changes),
      changed_approved=changed,
      changed_records=[k for k, x in rows.items() if encode(x) != encode(old[k])],
      summary=summary(list(rows.values())),
      records=rows,
    )
    print(name, changes, len(changed), len(results[name]["changed_records"]), flush=True)
  mark = sign(
    w / "visible" / (phase + ".json"), dict(format="texsys.visible.pages/1", phase=phase, method=pin, readers=results)
  )
  sign(w / "visible" / (phase + "-clock.json"), dict(receipt=mark, workers=workers, seconds=seconds, read_ms=times))
  print(mark, seconds, flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("phase", choices=["freeze", *PHASES])
  p.add_argument("--method")
  p.add_argument("--workers", type=int, choices=range(1, 13), default=6)
  args = p.parse_args()
  home = args.home.resolve()
  if args.phase == "freeze":
    print(sign(home / "visible/method.json", method()))
  else:
    batch(home, args.phase, args.method, args.workers)
