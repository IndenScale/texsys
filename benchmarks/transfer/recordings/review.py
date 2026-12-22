"""Pin all measurements, including zero-yield releases, then independently replay both interfaces."""

from __future__ import annotations
from collections import Counter
from argparse import ArgumentParser
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from registration import verify, local, bank, source_batch, DEV, load, check, seal, version, MODEL  # noqa: E402
from ledger import packets, alternatives  # noqa: E402
from scored_runs import cohort  # noqa: E402
from enriched import engine, verify_controls  # noqa: E402

sys.path.append(str(HERE.parent / "intake"))
from shipment import pack  # noqa: E402

PROTOCOL = "sha256:b9d4ff90ef0d7c28234c0fabc2169572c4143c5367e7e54f38964b62ed954fe4"
RECEIPT = "sha256:57dd20e90426baebeebbcd1ad5fbfa7ab5a8c172d10b1b38f3cedef88de14ea0"
RATES = "sha256:94a7675f049cf91b889a9dc51bb9efd1390e3b64f57f3cd6fb8a71045bd0a572"


def retained(home):
  path = home / "first"
  projection = source_batch.trusted(bank, path, RECEIPT, home / "originals/reserve")
  result = load(projection / "report.json")
  prior = load(home / "prior/release/summary.json")
  baseline = load(home / "before-input/index.json")
  check(
    seal(home / "rates-reserve.json") == RATES and load(home / "rates-reserve.json")["pin"] == RECEIPT,
    "Missing native assessment",
  )
  check(
    prior["documents"] + len(baseline["held"]) == result["files"]
    and not prior["classes"]
    and not result["classes"]
    and set(result["decisions"]) == {"indeterminate"},
    "Unexplained admissions",
  )
  sources = {}
  members = Counter()
  for file, meta in result["sources"].items():
    check(meta["raw"] == baseline["entries"][file]["seal"], "Different inputs")
    item = load(projection / "sources" / (source_batch.key(file) + ".json"))
    detail = item.get("audit", {}).get("blockers", {})
    members.update(detail)
    sources[file] = dict(raw=meta["raw"], blocker=meta["blocker"], members=detail)
  return dict(
    content=RECEIPT,
    rates=RATES,
    prior=prior,
    held=baseline["held"],
    blocked=result["blocked"],
    components=dict(members),
    sources=sources,
  )


def metrics(actions, policy):
  stats = {}
  for k in next(iter(actions.values())):
    rows = [x[k] for x in actions.values()]
    hist = [t for x in rows for t in x.get("history", [])]
    passed = sum(x["rewards"]["reward"] for x in rows)
    at_bound = sum(x["rewards"]["at_bound"] for x in rows)
    levels = {
      str(percent): sum(x["status"] == "pass" and x["rewards"]["efficiency"] * 100 + 1e-12 >= percent for x in rows)
      for percent in [0, 90, 95, 98, 100]
    }
    check(passed == levels["0"] and at_bound == levels["100"], "Efficiency mismatch")
    if k in policy["policies"]:
      rec = policy["policies"][k]
      check(levels[str(rec["threshold"])] == rec["count"], "Unreproducible fixed assignment")
    stats[k] = dict(
      n=len(rows),
      passed=passed,
      optimal=at_bound,
      minimum_efficiency=levels,
      statuses=dict(Counter(x["status"] for x in rows)),
      attempts=dict(Counter(x["status"] for x in hist)),
      failed_checks=dict(Counter(name for row in rows for name in row["failed"])),
    )
  return stats


def main(work, out):
  check(not out.exists(), "Fresh destination required")
  doc = verify(work, PROTOCOL)
  missed = retained(work)
  root = work / "dev-b/batch/release"
  policy = doc["baseline"]
  result, probes = cohort(
    work / "agent",
    out,
    "dev",
    root / "harbor/primary",
    MODEL,
    packets(root),
    bank.judge,
    lambda r: alternatives(r, policy),
    dict(freeze=PROTOCOL, policy=policy),
  )
  check(
    result["parents"]["program"]["adapter"] == seal(HERE.parent / "telemetry/instrument.py")
    and result["parents"]["program"]["instrument"] == seal(HERE.parent / "compute/Containerfile"),
    "Changed model adapter",
  )
  stats = metrics(result["actions"], policy)
  print(len(probes), {k: v["minimum_efficiency"] for k, v in stats.items()}, flush=True)
  standalone = verify_controls(probes)
  delivery = pack(out / "harbor", out / "texsys-harbor-v13.tar.gz")
  traces = pack(work / "agent", out / "transfer13-model.tar.gz")
  check(doc == verify(work, PROTOCOL) and missed == retained(work), "Study drift")
  target = out / "campaign.json"
  local.write(
    target,
    dict(
      format="texsys.recordings.study/1",
      engine=engine(),
      program=seal(Path(__file__)),
      protocol=PROTOCOL,
      receipt=version(doc),
      development=DEV,
      blind=missed,
      groups=dict(dev=result),
      summaries=dict(dev=stats),
      standalone=standalone,
      archives=dict(delivery=delivery, model=traces),
    ),
  )
  print(standalone, delivery, traces, seal(target), flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  p.add_argument("out", type=Path)
  a = p.parse_args()
  main(a.work.resolve(), a.out.resolve())
