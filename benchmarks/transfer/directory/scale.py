"""Measure addition and corruption from raw material with fresh directories per event."""

from pathlib import Path
from tempfile import TemporaryDirectory
from argparse import ArgumentParser
import shutil
import sys
from time import monotonic
import traceback

sys.path.insert(0, str(Path(__file__).resolve().parent))
import reception as rec  # noqa:E402
from reception import app, pinned, check, read, dump, fingerprint, file_sha, EPOCH, STAGES  # noqa:E402


def pairs(rows, phase):
  for stage in STAGES[phase]:
    for kind in ("keyboard", "publication"):
      choices = sorted(
        (k for k, r in rows.items() if r["stage"] == stage and r["kind"] == kind and r["files"]),
        key=lambda k: fingerprint(["size/1", k]),
      )
      for i in range(0, min(len(choices) - 1, 10), 2):
        a, b = choices[i : i + 2]
        n = min(rows[b]["files"], key=lambda x: fingerprint(["change/1", b, x]))
        yield stage + "-" + kind + "-" + str(i // 2), (a, b, n)


def event(w, pair, rows):
  a, b, change = pair
  with TemporaryDirectory(dir=w) as directory:
    root = Path(directory)
    raw = root / "inputs"
    raw.mkdir()
    states = {}

    def copy(k):
      old = rows[k]
      shutil.copytree(w / "originals" / old["batch"] / k, raw / k)

    def capture(name, previous=None):
      out = root / name
      before = (root / previous, states[previous]["receipt"]) if previous else None
      run = app.build(raw, out, engine=EPOCH, previous=before, workers=1)
      info = read(out / "timing.json")
      report = read(out / "run/index.json")
      states[name] = dict(
        **run,
        read=info["read"],
        base_seconds=info["base"]["seconds"],
        forms=sorted({r["form"] for r in report["tasks"].values()}),
        groups={k: dict(issues=g["issues"], errors=g["errors"], tasks=g["tasks"]) for k, g in report["groups"].items()},
      )
      return run["content"]

    copy(a)
    rec.verify_raw(raw, {a: rows[a]})
    capture("one")
    copy(b)
    rec.verify_raw(raw, {a: rows[a], b: rows[b]})
    incremental = capture("add", "one")
    cold = capture("cold")
    file = raw / b / change
    check(file_sha(file) == rows[b]["files"][change]["sha"], "Unplanned removal")
    file.write_bytes(b"texsys unreadable field\x00\n")
    lost = capture("change", "add")
    fresh = capture("fresh")
    result = dict(
      added=incremental == cold,
      invalidated=lost == fresh and lost != incremental,
      no_error=not any(d["summary"]["admission"].get("error") for d in states.values()),
    )
    return dict(states=states, comparison=result, replacement=file_sha(file))


def run(w, phase, policy, access):
  ref = pinned(w / "method.json", policy)
  check(rec.method() == ref, "Unregistered measurement")
  if phase != "dev":
    gate = pinned(w / "run" / (phase + ".json"), access)
    check(gate["phase"] == phase and gate["method"] == policy, "Phase not opened")
  root = w / "cost" / phase
  rows, _ = rec.cohort(w, phase)
  measurements = {}
  t = monotonic()
  for k, pair in pairs(rows, phase):
    started = monotonic()
    try:
      record = event(w, pair, rows)
      status = "ok" if all(record["comparison"].values()) else "divergent"
    except Exception as exc:
      status = "error"
      target = w / ("cost-" + k + ".error")
      with target.open("x") as f:
        f.write(traceback.format_exc())
      record = dict(error=type(exc).__name__, log=file_sha(target))
    measurements[k] = dump(root / (k + ".json"), dict(inputs=list(pair), method=policy, status=status, **record))
    print(k, status, round(monotonic() - started, 4), flush=True)
  check(ref == rec.method(), "Timing method changed")
  result = dict(
    phase=phase, method=policy, sources=access, measurements=measurements, seconds=round(monotonic() - t, 6)
  )
  print(dump(w / "cost" / (phase + ".json"), result), flush=True)


if __name__ == "__main__":
  a = ArgumentParser(description=__doc__)
  a.add_argument("home", type=Path)
  a.add_argument("phase", choices=STAGES)
  a.add_argument("--method", required=True)
  a.add_argument("--release")
  args = a.parse_args()
  run(args.home.resolve(), args.phase, args.method, args.release)
