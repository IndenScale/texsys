"""Re-run the original mixed-media compiler for every raw source. Holdout logs stay sealed."""

from argparse import ArgumentParser
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import monotonic
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cohorts import verify, file_sha, check, reader, sign, read  # noqa:E402
import baseline as current  # noqa:E402


def method(w):
  path = w.parent / "links32/before.json"
  check(
    file_sha(path) == "sha256:186c8cd6fdeb6ea500d1696e4de754d7efa8f14757cc7f06bb63a9615de8a585", "Earlier run changed"
  )
  policy = current.policy()
  check(all(read(path)[k] == v for k, v in policy.items()), "Mixed compiler drift")
  return dict(**policy, wrapper=file_sha(Path(__file__)))


def run(w, pin, workers):
  pool = verify(w, pin)
  source = method(w)
  check(not (w / "legacy").exists(), "Choose fresh location")
  start = monotonic()
  shards = defaultdict(list)
  rows = {}
  batches = {}
  for uid, r in pool["entries"].items():
    if r["batch"]:
      shards[r["batch"]].append(uid)
    else:
      rows[uid] = current.missing(r)

  def shard(k):
    return current.old.shard(w, current.ENGINE, k, shards[k])

  with ThreadPoolExecutor(workers) as jobs:
    for name, records, receipt in jobs.map(shard, sorted(shards)):
      check(not records.keys() & rows.keys(), "Duplicated records")
      rows.update(records)
      batches[name] = receipt
      print(len(batches), len(shards), round(monotonic() - start, 3), flush=True)
  elapsed = monotonic() - start
  check(
    pool == verify(w, pin) and method(w) == source and rows.keys() == pool["entries"].keys(),
    "Compiler or sources changed",
  )
  phases = {}
  for phase in reader.PHASES:
    part = {k: rows[k] for k in current.groups(pool, phase)}
    meta = current.report(pool, phase, part)
    trace = {n: r for n, r in batches.items() if n.startswith(phase + "-")}
    phases[phase] = sign(
      w / "before" / (phase + ".json"), dict(pool=pin, phase=phase, **source, batches=trace, records=part, **meta)
    )
  print(
    sign(
      w / "before.json",
      dict(
        format="texsys.hardware-before/1", pool=pin, phases=phases, **source, seconds=round(elapsed, 6), workers=workers
      ),
    ),
    round(elapsed, 3),
  )


def confirmed(w, pin, phase):
  path = w / "before.json"
  check(file_sha(path) == pin, "Different mixed run")
  d = read(path)
  check(all(d[k] == v for k, v in method(w).items()), "Previous method changed")
  population = verify(w, d["pool"], [phase])
  src = w / "before" / (phase + ".json")
  check(file_sha(src) == d["phases"][phase], "Prior results changed")
  batch = read(src)
  check(
    batch["phase"] == phase
    and batch["pool"] == d["pool"]
    and all(batch[k] == v for k, v in current.report(population, phase, batch["records"]).items()),
    "Wrong prior ledger",
  )
  return population, batch


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("pin")
  p.add_argument("--workers", type=int, choices=range(1, 5), default=3)
  a = p.parse_args()
  run(a.home.resolve(), a.pin, a.workers)
