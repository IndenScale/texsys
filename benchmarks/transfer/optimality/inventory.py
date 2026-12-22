"""Blinded cohort outcomes by source, raw coverage, quality coverage and novelty."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import registration as reg  # noqa:E402
from registration import history, st, overlay as opt, check, file_sha, read, save  # noqa:E402


def known(home):
  prior = home.parent / "mixed18"
  ledger, seen, totals = history.past(home.parent)
  initial = read(prior / "first-report.json")
  before = read(prior / "precedents.json")
  check(len(ledger) == before["counts"]["comparison"] and totals == before["pools"], "Exposure drift")
  for k, v in initial["tasks"].items():
    ledger.setdefault(v["form"], {}).setdefault("mixed18/first", k)
  seen.update(f for v in read(prior / "panel/pool.json")["records"].values() for f in v["members"])
  return ledger, seen


def outcome(home, pin, key="unseen-first"):
  tag = home / key
  rebuilt, run, old = opt.original(home / "panel/raw", home / "before", tag, pin)
  check(rebuilt["source"] == reg.ORIGINAL and rebuilt["compiler"] == reg.ENGINE, "Wrong quality overlay")
  initial = read(home / "first.json")
  replay = read(home / "cold.json")
  first = read(home / "before/receipt.json")
  check(
    replay["replay"] == "identical"
    and replay["receipt"] == initial["receipt"] == reg.ORIGINAL
    and initial["content"] == replay["content"] == first["tree"]["semantic"]
    and initial["summary"] == replay["summary"] == old["summary"],
    "Old receipt drift",
  )
  panel = read(home / "panel/selection.json")
  check(
    panel["program"] == file_sha(HERE / "collection.py")
    and panel["protocol"] == file_sha(HERE / "protocol.md")
    and panel["engine"] == first["engine"],
    "Selection code drift",
  )
  for source, seal in panel["git"].items():
    check(file_sha(home / (source + ".json")) == seal, "Missing selection tree")
  records = panel["records"]
  plan = read(run / "plan.json")
  raw = {f"{k}/{name}": meta for k, v in records.items() for name, meta in v["files"].items()}
  check(
    raw == plan["manifest"]["entries"]
    and len(records) == len(old["groups"])
    and set(records) == {v["source"] for v in old["groups"].values()}
    and Counter(v["kind"] for v in records.values()) == panel["counts"],
    "Intake denominator changed",
  )
  return rebuilt, old, plan, records


def distribution(items):
  seq = list(items)
  return (
    dict(n=len(seq), median_ms=round(median(seq), 4), min_ms=min(seq), max_ms=max(seq), sum_ms=round(sum(seq), 4))
    if seq
    else dict(n=0)
  )


def summarize(groups, tasks):
  subjects = list(groups)
  keys = {k for v in subjects for k in v["tasks"]}
  jobs = [tasks[k] for k in keys]
  active = [t for t in jobs if t["certified"]]
  return dict(
    groups=len(subjects),
    files=sum(len(v["members"]) for v in subjects),
    distinct_files=len({d for v in subjects for d in v["members"]}),
    distinct_bundles=len({tuple(v["members"]) for v in subjects}),
    parents=len({(v["source"], v["parent"]) for v in subjects}),
    stages={
      k: sum(v[k] for v in subjects)
      for k in (
        "received",
        "routed",
        "observed",
        "solved",
        "verified",
        "issued",
        "target",
        "proof",
        "all_proven",
        "published_here",
        "new_form",
        "prior_bytes",
        "internal_repeat",
        "new_without_prior_bytes",
      )
    },
    status=dict(Counter(v["state"] for v in subjects)),
    stopped=dict(Counter(v["stop"] for v in subjects)),
    issues=dict(Counter(reason for v in subjects if not v["issued"] for reason in v["issues"])),
    partial=dict(Counter(reason for v in subjects if v["issued"] for reason in v["issues"])),
    medium=dict(Counter(d for v in subjects for d in v["medium"])),
    contracts=len(keys),
    families=dict(Counter(t["family"] for t in jobs)),
    packages=len({t["package"] for t in jobs}),
    classes=len({t["form"] for t in jobs}),
    fresh=len({t["form"] for t in jobs if t["fresh"]}),
    enhanced=len(active),
    bundled=len({t["package"] for t in active if t["bundled"]}),
    proven_classes=len({t["form"] for t in active}),
    proven_fresh=len({t["form"] for t in active if t["fresh"]}),
    improved=sum(t["improved"] for t in jobs),
    tighter=sum(t["tighter"] for t in jobs),
    reused_hard=sum(t["hard_agreement"] for t in jobs),
    product_specific_exceptions=0,
  )


def analyze(home, seal, pin, label="unseen-first"):
  reg.verify(home, seal)
  ledger, seen = known(home)
  proof, prior, plan, pool = outcome(home, pin, label)
  records = proof["contracts"]
  counts = Counter(f["seal"] for v in pool.values() for f in v["files"].values())
  kinds = defaultdict(set)
  for v in pool.values():
    for f in v["files"].values():
      kinds[f["seal"]].add(v["kind"])
  packages = {v["package"] for v in records.values() if v["primary"] and v["admission"] == "pass"}
  tasks = {}
  check(
    not records.keys() & proof["excluded"].keys()
    and records.keys() | proof["excluded"].keys() == prior["tasks"].keys(),
    "Contract loss",
  )
  for k, v in prior["tasks"].items():
    p = records.get(k)
    if p:
      check(
        p["contract"] == v["contract"]
        and p["package"] == v["package"]
        and p["form"] == v["form"]
        and p["physical_group"] == [prior["groups"][g]["source"] for g in v["group_ids"]],
        "Contract drift",
      )
    ok = bool(p and p["admission"] == "pass")
    same = bool(ok and p["controls"]["original"]["decision"] == p["hard"])
    check(not ok or same, "Original verdict changed")
    tasks[k] = dict(
      v,
      fresh=v["form"] not in ledger,
      prior=list(ledger.get(v["form"], {})),
      target=bool(p),
      certified=ok,
      bundled=v["package"] in packages,
      improved=bool(p and p["improved"]),
      tighter=bool(p and p["prior_bound"] < p["lower"]),
      hard_agreement=same,
    )
  groups = {}
  for tag, old in prior["groups"].items():
    unique = old["source"]
    rec = pool[unique]
    keys = old["tasks"]
    items = [tasks[k] for k in keys]
    members = sorted(t["seal"] for t in rec["files"].values())
    stages = dict(
      received=bool(members),
      routed=bool(old["records"]),
      observed=old["observed"],
      solved=old["solved"],
      verified=old["verified"],
      issued=bool(items),
    )
    check(
      stages["verified"] == stages["issued"] and old["files"] == len(members) and not old["product_release"],
      "Missing link",
    )
    new_form = any(t["fresh"] for t in items)
    overlaps = any(t in seen for t in members)
    groups[unique] = dict(
      kind=rec["kind"],
      source=rec["info"]["repo"],
      parent=rec["info"]["parent"],
      member=rec["info"]["member"],
      alias=tag,
      members=members,
      **stages,
      target=any(t["target"] for t in items),
      proof=any(t["certified"] for t in items),
      all_proven=bool(items) and all(t["certified"] for t in items),
      published_here=any(t["task"] == t["representative"] for t in items),
      new_form=new_form,
      prior_bytes=overlaps,
      internal_repeat=any(counts[t] > 1 for t in members),
      new_without_prior_bytes=new_form and not overlaps,
      state=old["admission"],
      issues=old["issues"],
      tasks=keys,
      stop=next((k for k, b in stages.items() if not b), "issued"),
      medium=sorted(plan["groups"][tag]["roles"].values()),
      unused=plan["groups"][tag]["unused"],
      scopes=old["records"],
    )
  split = {
    kind: summarize((v for v in groups.values() if v["kind"] == kind), tasks)
    for kind in sorted({v["kind"] for v in groups.values()})
  }
  domains = {
    k: summarize((v for v in groups.values() if (v["kind"] in st.FIRMWARE) == keyboard), tasks)
    for k, keyboard in [("keyboard", True), ("mlperf", False)]
  }
  overall = summarize(groups.values(), tasks)
  check(
    overall["contracts"] == len(tasks)
    and overall["enhanced"] == proof["summary"]["certified"]
    and overall["bundled"] == proof["summary"]["packages"]
    and overall["classes"] == prior["summary"]["classes"]
    and overall["packages"] == prior["summary"]["representatives"]
    and overall["stages"]["issued"] == prior["summary"]["with_tasks"],
    "Denominators disagree",
  )
  costs = read(home / label / "cost.json")
  metrics = read(home / "before/metrics.json")
  repeated = {
    k: dict(files=v, kinds=sorted(kinds[k]), in_prior=k in seen) for k, v in counts.items() if v > 1 or k in seen
  }
  result = dict(
    format="texsys.optimality.summary/1",
    registration=seal,
    original=reg.ORIGINAL,
    overlay=pin,
    history=dict(classes=len(ledger), bytes_identities=len(seen)),
    raw=prior["summary"],
    proofs=proof["summary"],
    groups=groups,
    tasks=tasks,
    repeated=repeated,
    summary=overall,
    sources=split,
    domains=domains,
    cost=dict(
      base=metrics,
      proof_total_ms=costs["total_ms"],
      contract_checks=distribution(costs["contracts_ms"].values()),
      human_seconds=None,
    ),
    product_release=False,
  )
  reg.verify(home, seal)
  print(save(home / (label + "-study.json"), result), overall, flush=True)
  for k, v in split.items():
    print(k, v["groups"], v["stages"]["issued"], v["classes"], v["fresh"], v["issues"], flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("seal")
  p.add_argument("pin")
  a = p.parse_args()
  analyze(a.home.resolve(), a.seal, a.pin)
