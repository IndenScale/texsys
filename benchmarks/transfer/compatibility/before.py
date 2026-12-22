"""Run the existing unmodified selector on all original documents and retain stage-level outcomes."""

from argparse import ArgumentParser
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor
from time import monotonic
import sys
import multiprocessing as mp

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bay_roster as reg  # noqa:E402


def worker(home, pin, n, jobs):
  pool = reg.restore(home, pin)
  root = home / "old"
  policy = reg.engine.policy()
  times = {}
  for shard in sorted(pool["shards"])[n::jobs]:
    started = monotonic()
    target = root / (shard + ".json")
    inputs = ({shard: reg.raw_folder(home, pool, shard)}, [], {})
    directory = root / shard
    if target.exists():
      saved = reg.engine.read(target)
      reg.check(saved["pin"] == pin, "Obsolete shard")
      _, _, links, record = reg.engine.trusted(directory, saved["receipt"], policy, inputs)
      reg.check(links == saved["links"] and record == saved["record"], "Corrupt prior result")
    else:
      _, _, links, meta = reg.old.prepare(home, directory, policy, inputs)
      reg.check(len(links) == len(pool["shards"][shard]), "Missing source")
      reg.dump(target, dict(pin=pin, links=links, **meta))
    times[shard] = reg.file_sha(target)
    print(n, shard, round(monotonic() - started, 2), flush=True)
  return times


def all_batches(home, pin, jobs):
  start = monotonic()
  pool = reg.restore(home, pin)
  shards = {}
  with ProcessPoolExecutor(max_workers=jobs, mp_context=mp.get_context("spawn")) as p:
    for r in [p.submit(worker, home, pin, n, jobs) for n in range(jobs)]:
      shards.update(r.result())
  reg.check(shards.keys() == pool["shards"].keys() and pool == reg.restore(home, pin), "Partial baseline")
  output = {}
  for name, digest in sorted(shards.items()):
    doc = reg.pinned(home / "old" / (name + ".json"), digest)
    reg.check(doc["pin"] == pin, "Wrong baseline source")
    for k in pool["shards"][name]:
      output[k] = doc["links"][name + "/" + k]
  reg.check(output.keys() == pool["sources"].keys(), "Missing cohort records")
  outcome = reg.dump(
    home / "before.json", dict(registry=pin, policy=pool["lock"]["policy"], shards=shards, records=output)
  )
  reg.dump(home / "before-clock.json", dict(workers=jobs, seconds=round(monotonic() - start, 6), outcome=outcome))
  print(outcome, len(output), flush=True)


if __name__ == "__main__":
  a = ArgumentParser(description=__doc__)
  a.add_argument("home", type=Path)
  a.add_argument("registry")
  a.add_argument("--workers", type=int, choices=range(1, 13), default=9)
  args = a.parse_args()
  all_batches(args.home.resolve(), args.registry, args.workers)
