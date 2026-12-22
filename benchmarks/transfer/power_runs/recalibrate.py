"""Replay every previously admitted channel and all saved model actions at their native rate."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "tools/environment_factory/power_runs"))
import grid_power as grid  # noqa:E402
from grid_power import bank, source_batch, check, fingerprint, file_sha as seal  # noqa:E402
from power_paths import load, services  # noqa:E402

PREVIOUS = "sha256:e975762ec9571e3bf5df90d6d49e82d7917321db7c4b109a3e5faf5dc4947f50"
RECORDED = "sha256:2d6913fd31a26c26a2794cd80b7357132053ebfdd148e4a5a93d9588174d9ae0"
CAMPAIGN = "sha256:dbf10439312faa9ebe9bee5c82da19351f08dde615976a7bc599f7a8142be5b1"
OUTSIDE = "sha256:57dd20e90426baebeebbcd1ad5fbfa7ab5a8c172d10b1b38f3cedef88de14ea0"
NATIVE = "sha256:338ca5df829a6d218c65e86d7b2c7048c96112d9333c1d876832a609caeb8fb2"
RESERVE = "sha256:e2af03a0367eeda9a4fe1ce78267dee3cbf64856f86e4426327f2422d6204794"


def subject(root):
  view = load(root / "projection/report.json")["sources"]
  return {obs["file"]: obs for d in view.values() for obs in d["objects"] if obs["admission"] == "pass"}


def exercises(root):
  return load(root / "batch/release/report.json")["tasks"]


def pack(root, name):
  return load(root / "batch/release/parts" / exercises(root)[name]["source"] / "packet.json")


def score(engine, pkt, proposal):
  hard, merit = engine.judge(pkt["profile"], pkt["certificate"], proposal)
  return dict(
    status=hard["status"],
    hard=hard["digest"],
    reward=hard["reward"],
    candidate=hard["candidate"],
    measure=merit["digest"],
    value=merit["value"],
    optimal=merit["rewards"]["at_bound"],
    gap=merit["gap"],
  )


def submissions(prior, old, keys, out):
  cp = prior / "review-01/campaign.json"
  check(seal(cp) == CAMPAIGN, "Model campaign changed")
  base = load(cp)["groups"]["dev"]
  results = {}
  for mode, filename in (("direct", "dev-direct"), ("program", "dev-code")):
    folder = prior / "agent" / filename
    check(seal(folder / "run.json") == base["parents"][mode]["trace"], "Changed trajectory")
    totals = Counter()
    rows = {}
    for record in load(folder / "run.json")["results"]:
      name = record["task"]
      a = pack(old, name)
      b = pack(out, keys[name])
      turns = []
      final = None
      for t in record["turns"]:
        if t["status"] == "protocol":
          totals["protocol"] += 1
          continue
        action = load(folder / name / str(t["index"]) / "design.json")
        passed = score(bank, a, action)
        now = score(grid, b, action)
        check(
          passed["candidate"] == t["candidate"] == now["candidate"]
          and passed["status"] == t["status"]
          and passed["reward"] == t["reward"] <= now["reward"],
          "Prior action mismatch",
        )
        totals["actions"] += 1
        totals["changed_hard"] += int(passed["status"] != now["status"])
        turns.append(dict(turn=t["index"], previous=passed, current=now))
        if t["index"] == record["submission"]:
          final = action
      old_rating = score(bank, a, final)
      current = score(grid, b, final)
      check(
        base["actions"][name][mode]["decision"] == old_rating["hard"] and old_rating["reward"] == record["reward"],
        "Prior reward drift",
      )
      totals.update(
        tasks=1,
        before=old_rating["reward"],
        after=current["reward"],
        before_optimal=old_rating["optimal"],
        after_optimal=current["optimal"],
      )
      rows[name] = dict(new=keys[name], previous=old_rating, current=current, history=turns)
    check(set(rows) == base["actions"].keys(), "Incomplete replay")
    results[mode] = dict(totals=dict(totals), tasks=rows)
  return results


def compare(home):
  prior = home.parent / "signals13"
  old = prior / "dev-b"
  out = home / "grid-b"
  raw = home.parent / "telemetry12/originals"
  source_batch.trusted(bank, old, PREVIOUS, raw)
  source_batch.trusted(grid, out, NATIVE, raw)
  ref = prior / "rates-dev.json"
  check(seal(ref) == RECORDED and load(ref)["pin"] == PREVIOUS, "Original judgments changed")
  records = load(ref)["records"]
  before = subject(old)
  after = subject(out)
  check(before.keys() == after.keys() == records.keys(), "Incomplete channel replay")
  rows = {}
  keys = {}
  total = Counter()
  for k in sorted(before):
    orig, now = before[k], after[k]
    a, b = orig["task"], now["task"]
    keys[a] = b
    past = load(old / "projection/data" / k)
    v = load(out / "projection/data" / k)
    raw_case = v["body"]
    pkt, new = pack(old, a), pack(out, b)
    expected = records[k]["full"]
    proof = new["certificate"]["proof"]
    reduction = raw_case["coverage"]
    details = raw_case["comparison"]
    check(
      past["source"] == v["source"] == records[k]["source"]
      and past["member"] == v["member"]
      and pkt["profile"]["digest"] == records[k]["contract"]
      and raw_case["previous"] == fingerprint(past["body"]["observed"]),
      "Changed source",
    )
    check(
      proof["masks"] == expected["masks"] == reduction["masks"]
      and proof["value"] == expected["optimum"]
      and reduction["pairs"] == expected["pairs"]
      and reduction["accepted_pairs"] == expected["passing_pairs"]
      and details["restored"] == records[k]["conservative_exclusions"]
      and details["admitted"] == 0,
      "Native replay drift",
    )
    previous = score(grid, new, pkt["choices"]["reference"])
    check(previous["reward"] == 1 and previous["value"] == records[k]["prior_value"], "Historical witness changed")
    total.update(
      channels=1,
      windows=expected["complete_windows"],
      pairs=expected["pairs"],
      eligible=proof["feasible"],
      restored=details["restored"],
      formerly=details["old"],
      prior_false_positives=details["admitted"],
      raw_mismatches=0,
      peak_only_excess=reduction["peak_only_excess"],
      changed_optimum=int(proof["value"] != previous["value"]),
      witnesses=len(reduction["selected"]),
    )
    rows[k] = dict(
      source=v["source"],
      old=a,
      new=b,
      reference=records[k]["contract"],
      new_contract=new["profile"]["digest"],
      comparison=details,
      new_proof=proof,
      rate=records[k]["mode"],
      previous_witness=previous,
      summary=reduction,
    )
  check(total["eligible"] == total["formerly"] + total["restored"], "Domain shift")
  actions = submissions(prior, old, keys, out)
  extra = prior / "originals/reserve"
  previous_release = source_batch.trusted(bank, prior / "first", OUTSIDE, extra)
  r = source_batch.trusted(grid, home / "grid-rb", RESERVE, extra)
  blocked = load(r / "report.json")
  check(load(previous_release / "report.json") == blocked and not blocked["tasks"], "Different out-of-domain records")
  return dict(
    format="texsys.native.calibration/1",
    program=seal(Path(__file__)),
    old=PREVIOUS,
    new=NATIVE,
    earlier_rates=RECORDED,
    action_campaign=CAMPAIGN,
    engine=fingerprint(source_batch.freeze(grid)),
    counts=dict(total),
    records=rows,
    terms=actions,
    times=load(out / "timing.json"),
    held=dict(previous=OUTSIDE, now=RESERVE, counts=blocked["decisions"], issues=blocked["blocked"]),
  )


if __name__ == "__main__":
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("home", type=Path)
  parser.add_argument("output", type=Path)
  args = parser.parse_args()
  result = compare(args.home.resolve())
  check(not args.output.exists(), "Preserve previous receipts")
  services.write(args.output, result)
  print(result["counts"], {k: v["totals"] for k, v in result["terms"].items()}, seal(args.output))
