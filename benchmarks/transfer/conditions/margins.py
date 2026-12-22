"""Replay source addition and withdrawal against cold typed service builds, without re-reading unrelated products."""

from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import shutil
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import field  # noqa:E402
from field import app, checked, check, fingerprint, dump, read, file_sha, ENGINE  # noqa:E402


def pairs(records):
  chosen = {}
  for k, r in sorted(records.items(), key=lambda x: fingerprint(["texsys.capacity.cost/1", x[0]])):
    if r["source"]:
      chosen.setdefault(r["source"], k)
  names = list(chosen.values())
  check(len(names) >= 6, "Insufficient sources")
  return [names[i : i + 2] for i in (0, 2, 4)]


def event(raw, ids, original):
  with TemporaryDirectory() as temp:
    home = Path(temp)
    inputs = home / "incoming"
    results = {}

    def install(k):
      folder = inputs / k
      folder.mkdir(parents=True)
      path = folder / "sample"
      shutil.copyfile(raw / k / "raw", path)
      check(file_sha(path) == original[k]["source"], "Derived input")
      return path

    def build(name, prior=None):
      start = monotonic()
      dest = home / name
      ref = None if prior is None else (home / prior, results[prior]["receipt"])
      body = app.build(inputs, dest, engine=ENGINE, previous=ref, workers=2)
      elapsed = round(monotonic() - start, 6)
      index = read(dest / "run/index.json")
      clock = read(dest / "timing.json")
      check(not body["summary"]["admission"].get("error"), "Error while measuring")
      results[name] = dict(
        **body,
        elapsed=elapsed,
        reads=clock["requests"],
        reused=clock["reused"],
        issued={k: len(v["tasks"]) for k, v in index["groups"].items()},
        index=fingerprint(index),
      )

    a, b = ids
    install(a)
    build("one")
    damaged = install(b)
    build("added", "one")
    build("cold")
    damaged.write_bytes(b"not a publication\n")
    build("withdrawn", "added")
    build("fresh")
    for warm, r in [("added", "cold"), ("withdrawn", "fresh")]:
      check(
        all(results[warm][k] == results[r][k] for k in ("content", "index", "summary", "issued", "reads"))
        and results[warm]["reused"] == 1
        and results[r]["reused"] == 0,
        "Wrong invalidation",
      )
    check(
      results["added"]["content"] != results["withdrawn"]["content"]
      and results["withdrawn"]["issued"][b] == 0
      and len({v["issued"][a] for v in results.values()}) == 1,
      "Unrelated issuance changed",
    )
    return dict(ids=ids, results=results)


def measure(w, phase, release, policy):
  entry = checked(w / "method.json", policy)
  cohort = checked(w / (phase + ".json"), release)
  check(
    entry["code"]["margins.py"] == file_sha(Path(__file__))
    and entry["code"]["field.py"] == file_sha(Path(field.__file__))
    and cohort["method"] == policy
    and cohort["stage"] == phase,
    "Wrong run",
  )
  cases = pairs(cohort["original"])
  events = []
  for i, pair in enumerate(cases):
    p = w / "cost" / phase / (str(i) + ".json")
    if not p.exists():
      info = event(w / "sets" / phase, pair, cohort["original"])
      ref = dump(p, dict(method=policy, source=release, **info))
    else:
      body = read(p)
      check(body["method"] == policy and body["source"] == release and body["ids"] == pair, "Wrong event")
      ref = file_sha(p)
    events.append(ref)
    print(i, read(p)["results"]["added"]["elapsed"], flush=True)
  print(
    dump(
      w / "cost" / (phase + ".json"),
      dict(method=policy, source=release, events=events, phase=phase, manual_seconds=None),
    )
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  p.add_argument("phase", choices=field.STAGES[:3])
  p.add_argument("--release", required=True)
  p.add_argument("--method", required=True)
  a = p.parse_args()
  measure(a.work.resolve(), a.phase, a.release, a.method)
