"""Exhaustive public-vs-independent comparisons on every design and every source, including repeated tasks."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import sys
from time import perf_counter

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from ledger import current, local, plans, seal, release, check, load, snapshot  # noqa: E402


def compare(directory):
  packet = load(directory / "packet.json")
  profile = packet["profile"]
  recipe = profile["recipe"]
  proof = packet["certificate"]["proof"]
  masks = [int(k, 16) for k in proof["masks"]]
  trace = load(directory / "observation.json")["trace"]
  check(
    proof["masks"] == trace["proof"]["masks"] and profile["source"]["evidence"] == local.fingerprint(trace), "Bad proof"
  )
  counters = Counter()
  reasons = Counter()
  best = None
  # Actual public verdict and independent arithmetic are checked even on rejected candidates.
  for idx, x in enumerate(plans().points):
    plan = list(x)
    decision, price = current.kernel.assess(recipe, plan)
    net = current.proof.calculate(recipe, dict(plan=plan))
    verdict = all(test["status"] == "pass" for test in decision)
    predicted = bool(masks[idx // 64] & (1 << (idx % 64)))
    if verdict:
      counters["pass"] += 1
      if net is not None and (best is None or net < best):
        best = net
    else:
      counters["fail"] += 1
      reasons.update({test["rule"] for test in decision if test["status"] == "fail"})
    if verdict and not predicted:
      counters["false_accept"] += 1
    if predicted and not verdict:
      counters["false_reject"] += 1
    if (price["value"] if price else None) != net or (net is not None) != predicted:
      counters["mismatch"] += 1
  check(
    not any(counters[k] for k in ("false_accept", "false_reject", "mismatch"))
    and counters["pass"] == proof["feasible"]
    and best == proof["value"],
    "Exhaustive disagreement",
  )
  return directory.name, dict(
    contract=profile["digest"],
    decisions=sum(counters.values()),
    counts=dict(counters),
    violations=dict(reasons),
    cost=best,
    windows=trace["span"]["count"],
    cases=len(trace["span"]["anchors"]),
    separate_rechecks=trace["proof"]["rechecked"],
    single_missed=trace["span"]["missed"],
  )


def run(work, split, folder, pin, output):
  check(not output.exists(), "Unchanged sweep")
  start = perf_counter()
  snapshot(work, split)
  root = release(work, folder, split, pin)
  mapping = load(root / "report.json")["tasks"]
  dirs = [root / "parts" / z["source"] for z in mapping.values()]
  with ProcessPoolExecutor(max_workers=5) as pool:
    rows = dict(pool.map(compare, dirs))
  check(len(rows) == len(dirs), "Duplicate source")
  release(work, folder, split, pin)
  payload = dict(
    format="texsys.meter.sweep/1",
    engine=seal(HERE / "sweep.py"),
    release=seal(root.parent / "receipt.json"),
    split=split,
    records=rows,
    wall_s=round(perf_counter() - start, 4),
  )
  local.write(output, payload)
  print(
    len(rows),
    sum(t["decisions"] for t in rows.values()),
    sum(t["windows"] for t in rows.values()),
    seal(output),
    payload["wall_s"],
    flush=True,
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  p.add_argument("split")
  p.add_argument("folder")
  p.add_argument("output")
  p.add_argument("--pin")
  a = p.parse_args()
  work = a.work.resolve()
  run(work, a.split, a.folder, a.pin, work / (a.output + ".json"))
