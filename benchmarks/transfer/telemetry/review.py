"""Reproduce the sealed engineering decisions, fixed plans, model submissions and paired off-policy tests."""

from __future__ import annotations
from collections import Counter
from argparse import ArgumentParser
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from ledger import check, load, local, seal, release, snapshot, packets, alternatives, RUNS, MODEL, current, version  # noqa: E402
from freeze import trusted  # noqa: E402
from scored_runs import cohort, tagged  # noqa: E402
from enriched import engine, verify_controls  # noqa: E402

sys.path.append(str(HERE.parent / "intake"))
from shipment import pack  # noqa: E402

FROZEN = "sha256:170a85271ecc73a2233873eb5f2b976937284958ef058e9c5a27841bc13691ae"
BLIND = {
  "reserve": (
    "first",
    "sha256:6f9f0c3930d31cf55f0562b1f779731319a3e7bf475c7d8a310c37cbca429fa4",
    "sha256:73a9871d3180997e020894c89e962985401ed7669141d1bdcce6b30842c5dc74",
    "sha256:7492bc908f63af92a5441dbea03eb5bf3e47d2879cfdbadf7d6fd44123004dda",
  ),
  "superseded": (
    "past",
    "sha256:57839b0467164ee5109a12466c084e85a43ffb00bcc6ed6528f295896c1bd807",
    "sha256:1bebf14b7bfe4323d04c0792b061cc8316b4da128bf530bb0ecd88068644bbd6",
    "sha256:d9d0aa6c43b22dd53e941fee1a7e6de5f7a70cac5bed210a21414485d8da79dc",
  ),
}


def missed(work):
  records = {}
  for split, (name, pin, sweep, mut) in BLIND.items():
    _, snap = snapshot(work, split)
    root = release(work, name, split, pin)
    check(
      seal(work / ("sweep-" + split + ".json")) == sweep and seal(work / ("interventions-" + split + ".json")) == mut,
      "Missing prior analyses",
    )
    report = load(root / "summary.json")
    check(
      report["classes"] == 0
      and set(report["admission"]) == {"indeterminate"}
      and report["documents"] + len(snap["held"]) == len(snap["entries"]),
      "Untracked admissions",
    )
    records[split] = dict(
      raw=len(snap["entries"]), held=snap["held"], summary=report, content=pin, sweep=sweep, interventions=mut
    )
  return records


def audit_group(work, out, key, doc):
  root = release(work, key)
  driver = RUNS[key][0]
  policy = doc["phases"][key]["controls"]
  judge = driver.dispatch.judge if key == "single" else driver.judge
  meta = dict(freeze=FROZEN, controls=policy)
  result, checks = cohort(
    work / "agent",
    out,
    key,
    root / "harbor/primary",
    MODEL,
    packets(root),
    judge,
    lambda r: alternatives(r, policy),
    meta,
  )
  check(
    result["parents"]["program"]["adapter"] == seal(HERE / "instrument.py")
    and result["parents"]["program"]["instrument"] == seal(HERE.parent / "compute/Containerfile"),
    "Mismatched program protocol",
  )
  for k, v in policy["policies"].items():
    records = [test[k] for test in result["actions"].values()]
    n = sum(
      t["status"] == "pass" and (not v["threshold"] or 100 * t["rewards"]["efficiency"] + 1e-12 >= v["threshold"])
      for t in records
    )
    check(n == v["count"], "Mismatched fixed plan")
  decisions = result["actions"]
  details = {}
  for k in next(iter(decisions.values())):
    rows = [t[k] for t in decisions.values()]
    details[k] = dict(
      n=len(rows),
      passed=sum(x["rewards"]["reward"] for x in rows),
      optimal=sum(x["rewards"]["at_bound"] for x in rows),
      statuses=dict(Counter(x["status"] for x in rows)),
      attempts=dict(Counter(y["status"] for x in rows for y in x.get("history", []))),
    )
  print(
    key,
    [
      (k, x["passed"], x["optimal"])
      for k, x in details.items()
      if k in ("constant", "direct", "program", "oracle", "peak_optimum", "mean", "nameplate")
    ],
    flush=True,
  )
  return result, checks, details


def reevaluate(work, results):
  single = release(work, "single")
  old = load(single / "report.json")
  recent = release(work, "exact")
  now = load(recent / "report.json")
  middle = load(release(work, "dev") / "report.json")
  check(
    now["subjects"].keys() == old["subjects"].keys()
    and all(
      now["subjects"][k].get("form") == v.get("form") and now["subjects"][k].get("observation") == v.get("observation")
      for k, v in middle["subjects"].items()
    ),
    "Disagreed on support",
  )
  tables = {}
  for task, meta in old["tasks"].items():
    code = meta["source"]
    previous = load(single / "parts" / code / "packet.json")
    packet = load(recent / "parts" / code / "packet.json")
    profile = packet["profile"]
    check(
      packet["profile"]["recipe"]["observed"]["scenarios"][0] == previous["profile"]["recipe"]["observed"]["duty_w"]
      and previous["profile"]["recipe"]["study"] == profile["recipe"]["study"],
      "Changed first case",
    )
    found = {}
    for kind in ("oracle", "constant", "direct", "program"):
      old_status = results["single"]["actions"][task][kind]
      if kind == "oracle":
        proposal = previous["choices"]["reference"]
      elif kind == "constant":
        proposal = old_status["choice"]
      else:
        action = old_status["original_index"]
        path = work / "agent" / ("single-" + ("code" if kind == "program" else "direct")) / task
        proposal = load(path / str(action) / "design.json") if action else None
      hard, merit = current.judge(profile, packet["certificate"], proposal)
      check(hard["status"] != "pass" or old_status["status"] == "pass", "Adding constraints admitted a failure")
      found[kind] = dict(former=old_status["status"], evaluation=tagged(hard, merit))
    tables[code] = dict(contract=profile["digest"], current=now["subjects"][code]["metrics"], retained=found)
  print(
    "counterfactual",
    [
      (k, sum(r["retained"][k]["evaluation"]["rewards"]["reward"] for r in tables.values()))
      for k in next(iter(tables.values()))["retained"]
    ],
    flush=True,
  )
  return tables


def main(work, out):
  check(not out.exists(), "Use a fresh output")
  protocol = trusted(work, FROZEN)
  groups = {}
  summaries = {}
  probes = []
  unobserved = missed(work)
  for k in RUNS:
    outcome, jobs, stats = audit_group(work, out, k, protocol)
    groups[k] = outcome
    summaries[k] = stats
    probes.extend(jobs)
  count = len(probes)
  print("local tests", count, flush=True)
  replay = reevaluate(work, groups)
  standalone = verify_controls(probes)
  trusted(work, FROZEN)
  delivery = pack(out / "harbor", out / "texsys-harbor-v12.tar.gz")
  traces = pack(work / "agent", out / "transfer12-model.tar.gz")
  local.write(
    out / "campaign.json",
    dict(
      format="texsys.meter.benchmark/1",
      program=seal(Path(__file__)),
      engine=engine(),
      protocol=FROZEN,
      blind=unobserved,
      groups=groups,
      summaries=summaries,
      replay=replay,
      standalone=standalone,
      archives=dict(delivery=delivery, model=traces),
      receipt=version(protocol),
    ),
  )
  print(standalone, delivery, traces, seal(out / "campaign.json"), flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  p.add_argument("out", type=Path)
  a = p.parse_args()
  main(a.work.resolve(), a.out.resolve())
