"""Freeze the previous mixed compiler on the linked media without interpreting novel results."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
from time import monotonic

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from partition_links import verify, file_sha, check, reader, sign, read  # noqa:E402

sys.path.insert(0, str(HERE.parent / "interchange"))
import incumbent as old  # noqa:E402

ENGINE = "sha256:3e2b812b371c01bd019f01f6cbc2d6b662d5a21eafcca506ecbb827c7dedc507"


def policy():
  check(old.factory.fingerprint(old.factory.freeze()) == ENGINE, "Previous compiler drifted")
  return dict(engine=ENGINE, driver=file_sha(Path(__file__)), worker=file_sha(Path(old.__file__)))


def missing(row):
  reason = row.get("reason", row["download"] if row["status"] == "unavailable" else row["status"])
  return dict(
    admission="indeterminate",
    issues=[reason],
    observed=False,
    verified=False,
    solved=False,
    tasks=[],
    routes=[],
    roles={},
  )


def groups(pool, phase):
  return {k: r for k, r in pool["entries"].items() if r["phase"] == phase}


def report(pool, phase, rows):
  raw = groups(pool, phase)
  check(rows.keys() == raw.keys(), "Changed cohort")
  by = defaultdict(list)
  for k, v in raw.items():
    by[v["kind"]].append(k)

  def summary(ids):
    return dict(
      **old.report([rows[k] for k in ids]),
      acquired=sum(raw[k]["download"] == "acquired" for k in ids),
      projected=sum(bool(raw[k]["files"]) for k in ids),
      prior=sum(raw[k]["prior_component"] for k in ids),
      extracted_files=sum(len(raw[k]["files"]) for k in ids),
      components=len({raw[k]["component"] for k in ids}),
    )

  notes = Counter()
  for m in pool["members"].values():
    if m["phase"] != phase:
      continue
    ids = m["documents"]
    notes["declarations"] += 1
    notes["with_link"] += int(bool(ids))
    notes["acquired"] += int(any(raw[k]["download"] == "acquired" for k in ids))
    notes["compiler_observed"] += int(any(rows[k]["observed"] for k in ids))
    notes["compiler_tasks"] += int(any(rows[k]["tasks"] for k in ids))
  return dict(totals={k: summary(ids) for k, ids in by.items()}, association=dict(notes))


def run(home, pin, workers):
  pool = verify(home, pin)
  source = policy()
  check(not (home / "legacy").exists(), "Choose fresh work directory")
  start = monotonic()
  shards = defaultdict(list)
  docs = {}
  batch = {}
  for uid, r in pool["entries"].items():
    if r["batch"]:
      shards[r["batch"]].append(uid)
    else:
      docs[uid] = missing(r)

  def compile_one(key):
    return old.shard(home, ENGINE, key, shards[key])

  with ThreadPoolExecutor(workers) as jobs:
    for name, records, receipt in jobs.map(compile_one, sorted(shards)):
      check(not (records.keys() & docs.keys()), "Reused input")
      docs.update(records)
      batch[name] = receipt
      print(name, len(records), receipt["status"], round(receipt["ms"]), flush=True)
  elapsed = monotonic() - start
  check(docs.keys() == pool["entries"].keys() and policy() == source, "Prior tool drift")
  verify(home, pin)
  phases = {}
  for p in reader.PHASES:
    rows = {k: docs[k] for k in groups(pool, p)}
    meta = report(pool, p, rows)
    trace = {n: r for n, r in batch.items() if n.startswith(p + "-")}
    phases[p] = sign(
      home / "before" / (p + ".json"), dict(pool=pin, phase=p, **source, batches=trace, records=rows, **meta)
    )
  if any(r["status"] == "error" for r in batch.values()):
    print("contains failed shards", flush=True)
  print(
    sign(
      home / "before.json",
      dict(
        format="texsys.linked-previous/1", pool=pin, phases=phases, **source, seconds=round(elapsed, 6), workers=workers
      ),
    ),
    round(elapsed, 3),
    flush=True,
  )


def confirmed(home, pin, phase):
  meta = home / "before.json"
  check(pin and file_sha(meta) == pin, "Unknown prior seal")
  doc = read(meta)
  check(all(doc[k] == v for k, v in policy().items()), "Prior changed")
  pool = verify(home, doc["pool"], [phase])
  src = home / "before" / (phase + ".json")
  check(file_sha(src) == doc["phases"][phase], "Changed prior outcomes")
  d = read(src)
  check(
    d["phase"] == phase
    and d["pool"] == doc["pool"]
    and all(d[k] == v for k, v in report(pool, phase, d["records"]).items()),
    "Changed prior stages",
  )
  return pool, d


if __name__ == "__main__":
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("home", type=Path)
  parser.add_argument("pin")
  parser.add_argument("--workers", type=int, choices=range(1, 5), default=2)
  cfg = parser.parse_args()
  run(cfg.home.resolve(), cfg.pin, cfg.workers)
