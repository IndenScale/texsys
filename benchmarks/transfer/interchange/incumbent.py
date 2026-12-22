"""Run the old compiler on every source. Keep each failed shard and all its member identities."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import perf_counter
import sys
import traceback

sys.path.insert(0, str(Path(__file__).resolve().parent))
import register as reg  # noqa:E402
from register import check, read, compact, file_sha, write  # noqa:E402

sys.path.insert(0, str(reg.BASE / "portfolio"))
import factory  # noqa:E402
from classify import alias  # noqa:E402


def shard(work, engine, name, keys):
  folder = work / "legacy" / name
  src = work / "originals" / name
  t = perf_counter()
  try:
    receipt = factory.build(src, folder, engine, workers=2)
    data = read(folder / "run/report.json")["groups"]
    plan = read(folder / "run/plan.json")["groups"]
    check(set(plan) == set(data) == {alias(k) for k in keys}, "Incumbent group loss")
    results = {}
    for key in keys:
      original = plan[alias(key)]
      r = data[alias(key)]
      check(r["source"] == key == original["source"], "Mismatched input")
      item = {k: r[k] for k in ("admission", "issues", "observed", "verified", "solved", "tasks")}
      item.update(routes=sorted(original["lanes"]), roles=original["roles"])
      results[key] = item
    return (
      name,
      results,
      dict(receipt=receipt["receipt"], tree=receipt["content"], status="complete", ms=receipt["elapsed_ms"]),
    )
  except Exception as err:
    msg = traceback.format_exc()
    (work / "legacy").mkdir(exist_ok=True)
    log = work / "legacy" / (name + ".error")
    with log.open("x") as f:
      f.write(msg)
    return (
      name,
      {
        key: dict(
          admission="error",
          issues=["batch_error"],
          observed=False,
          verified=False,
          solved=False,
          tasks=[],
          routes=[],
          roles={},
        )
        for key in keys
      },
      dict(status="error", ms=(perf_counter() - t) * 1000, trace=file_sha(log), reason=type(err).__name__),
    )


def report(rows):
  return dict(
    total=len(rows),
    read=sum(r["observed"] for r in rows),
    checked=sum(r["verified"] for r in rows),
    solved=sum(r["solved"] for r in rows),
    admission=dict(Counter(r["admission"] for r in rows)),
    executable=sum(bool(r["tasks"]) for r in rows),
    tasks=sum(len(r["tasks"]) for r in rows),
    issues=dict(Counter(j for r in rows for j in r["issues"])),
    routes=dict(Counter(j for r in rows for j in r["routes"])),
  )


def run(work, pin, workers):
  t = perf_counter()
  pool = reg.verify(work, pin)
  engine = pool["support"]["config"]["previous"]
  check(factory.fingerprint(factory.freeze()) == engine, "Incumbent changed")
  check(not (work / "legacy").exists(), "A new destination is required")
  sheets = defaultdict(list)
  for key, r in pool["entries"].items():
    sheets[r["batch"]].append(key)
  docs = {}
  batch = {}
  with ThreadPoolExecutor(workers) as jobs:
    for name, rows, res in jobs.map(lambda n: shard(work, engine, n, sheets[n]), sorted(sheets)):
      batch[name] = res
      docs.update(rows)
      print(name, len(rows), round(res["ms"], 2), flush=True)
  check(set(docs) == set(pool["entries"]), "Missing old verdict")
  reg.verify(work, pin)
  values = {}
  for phase in reg.STAGES:
    group = {k: r for k, r in docs.items() if pool["entries"][k]["phase"] == phase}
    by = defaultdict(list)
    for k, r in group.items():
      by[pool["entries"][k]["source"]["kind"]].append(r)
    parts = {k: d for k, d in batch.items() if k.startswith(phase + "-")}
    doc = dict(
      index=pin,
      engine=engine,
      records=group,
      summary={kind: report(items) for kind, items in by.items()},
      batches=parts,
    )
    values[phase] = compact(work / "previous" / (phase + ".json"), doc)
  value = dict(
    index=pin, engine=engine, code=file_sha(Path(__file__)), phases=values, workers=workers, wall=perf_counter() - t
  )
  write(work / "before.json", value)
  print("before", file_sha(work / "before.json"), round(value["wall"], 2), flush=True)
  if any(r["status"] == "error" for r in batch.values()):
    raise SystemExit(2)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("pin")
  p.add_argument("--workers", type=int, choices=range(1, 6), default=3)
  a = p.parse_args()
  run(a.home.resolve(), a.pin, a.workers)
