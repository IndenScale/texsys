"""Check the paired receipt chains and report the two different publication costs without mixing them."""

from __future__ import annotations

from argparse import ArgumentParser
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import throughput as run  # noqa: E402
from throughput import load, seal, lib, check, distribution  # noqa: E402


def rebuild_counts(rows, prior):
  """Replay both the historic source-stage grouping and verified object-stage grouping."""
  former = {k: set() for k in ("task", "form")}
  true = {k: set() for k in former}
  historic = {}
  actual = {}
  diffs = {}
  seen = set()
  skipped = 0
  for name in prior["order"]:
    row = prior["groups"][name]
    keys = {k for k in rows if any(k == g or k.startswith(g + "/") for g in row["members"])}
    check(len(keys) == row["inputs"] and not keys.intersection(seen), "Original lot membership changed")
    seen.update(keys)
    objects = [o for k in keys if rows[k]["admission"] == "pass" for o in rows[k]["objects"]]
    accepted = [o for o in objects if o["admission"] == "pass"]
    check(
      all(
        type(o["task"]) is str and o["task"] and type(o["form"]) is str and o["form"] and o["stage"] == "verified"
        for o in accepted
      ),
      "Invalid successful task",
    )
    check(
      all(o["task"] is None and o["form"] is None for o in objects if o["admission"] != "pass"),
      "Unverified task identity",
    )
    check(sum(rows[k]["status"] == "pass" for k in keys) == row["admitted"], "Unreconciled status")
    skipped += len(objects) - len(accepted)
    for cache, data, record in ((former, objects, historic), (true, accepted, actual)):
      updates = {}
      for field, what in [("task", "tasks"), ("form", "classes")]:
        ids = {a[field] for a in data}
        updates[what] = len(ids - cache[field])
        cache[field].update(ids)
      record[name] = updates
    check(
      historic[name] == {"tasks": row["added_designs"], "classes": row["added_decision_classes"]},
      "Unexpected legacy difference",
    )
    if actual[name] != historic[name]:
      diffs[name] = dict(source_stage=historic[name], verified=actual[name])
  check(set(rows) == seen, "Incomplete acquisition history")
  return actual, dict(
    historic_nonempty_additions=sum(bool(r["tasks"]) for r in historic.values()),
    verified_nonempty_additions=sum(bool(r["tasks"]) for r in actual.values()),
    blocked_objects=skipped,
    reconciled=diffs,
  )


def compare(folder, kind, fold, pin):
  name = kind + "-" + fold + ".json"
  source = folder / name
  if kind == "meter":
    path = folder / "meter-growth.json" if fold == "reserve" else folder.parent / "signals13/growth.json"
    prior = load(path)
  else:
    path = folder.parent / "keys14" / ("measured_" + fold + ".json")
    prior = load(path)["single" if kind == "cycle" else "combinations"]
  check(seal(path) == pin, "Different historic measurements")
  new = load(source)
  groups = prior["groups"]
  check(
    new["program"] == seal(Path(run.__file__))
    and new["protocol"] == seal(run.HERE / "protocol.md")
    and run.ENGINE[kind] == new["engine"],
    "Different incremental test",
  )
  check(
    new["baseline"] == prior["final"] == run.COLD[kind, fold][1]
    and prior["order"] == new["order"]
    and set(groups) == set(new["steps"]) == set(new["order"]),
    "Unpaired source or chronology",
  )
  check(prior["program"] == seal(run.HERE.parent / "recordings/growth.py"), "Historical metric program changed")
  old_dir = folder.parent / run.COLD[kind, fold][0]
  root = run.raw.trusted(run.DRIVERS[kind], old_dir, prior["final"])
  corrected, audit = rebuild_counts(load(root / "report.json")["sources"], prior)
  start = None
  trials = 0
  slow = []
  issued = []
  for k in new["order"]:
    a = groups[k]
    b = new["steps"][k]
    c = b["counts"]
    check(start is None or start == b["previous"], "Broken ledger")
    start = b["content"]
    check(
      corrected[k]["tasks"] == b["delta"]["tasks"]
      and corrected[k]["classes"] == b["delta"]["classes"]
      and a["pool"] == c["documents"]
      and a["inputs"] == b["delta"]["documents"],
      "Changed eligibility or task count",
    )
    trials += a["inputs"]
    if b["delta"]["tasks"]:
      issued.append(b["wall_ms"])
    if b["wall_ms"] > a["total_compilation_ms"]:
      slow.append(k)
  end = new["release"]
  check(
    end["index"] == start
    and end["counts"] == c
    and trials == c["documents"]
    and end["counts"]["tasks"] == new["tasks"],
    "Different final outcome",
  )
  cost = distribution([groups[k]["total_compilation_ms"] for k in new["order"]])
  copied = sum(g["copied_ms"] for g in groups.values())
  delta = distribution([new["steps"][k]["wall_ms"] for k in new["order"]])
  check(delta == new["add_ms"], "Timing mismatch")
  return dict(
    audit=audit,
    previous=pin,
    measurement=seal(source),
    counts=c,
    observations=new["projections"],
    classes_digest=end["delivery"],
    stepwise_full=dict(build_ms=cost, stage_ms=round(copied, 4), sum_ms=round(copied + cost["total"], 4)),
    segmented=dict(
      start_ms=new["start_ms"],
      addition_ms=delta,
      adds_with_new_task_ms=distribution(issued) if issued else None,
      additions_with_new_tasks=len(issued),
      longer_than_prior_build=len(slow),
      prepare_and_finish_ms=round(sum(v["prepare_ms"] + v["finish_ms"] for v in new["steps"].values()), 4),
      last_publication_ms=new["publish_ms"],
      sum_ms=new["total_ms"],
    ),
    one_cold_build_ms=new["cold_ms"],
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("new_switch_measurements")
  p.add_argument("new_recording_measurements")
  a = p.parse_args()
  dest = a.home / "comparison.json"
  check(not dest.exists(), "New destination required")
  rows = {}
  for k in run.DRIVERS:
    for fold in ("dev", "reserve"):
      meter = k == "meter"
      if fold == "dev":
        pin = run.POWER_ORDER if meter else "sha256:7a996bcbc9ee531e5116b380af252302a0e028be7baa52752be33e32ea1009d5"
      else:
        pin = a.new_recording_measurements if meter else a.new_switch_measurements
      row = compare(a.home.resolve(), k, fold, pin)
      rows[k + "-" + fold] = row
      print(
        k,
        fold,
        row["counts"]["effective"],
        row["stepwise_full"]["build_ms"],
        row["segmented"]["addition_ms"],
        row["segmented"]["longer_than_prior_build"],
      )
  lib.write(
    dest,
    dict(format="texsys.production.paired/1", tool=seal(Path(__file__)), product_gain=0, probes=rows, human_s=None),
  )
  print(seal(dest))
