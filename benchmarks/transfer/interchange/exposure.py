"""Nonadaptive multi-submission probes calibrated on development data, then scored by the original engine."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parents[2] / "tools"
sys.path[:0] = [str(TOOLS / "assessment_lab/studies"), str(TOOLS / "environment_factory/selection")]
import blind_cover as solver  # noqa:E402
import review_export as audit  # noqa:E402
from review_export import x, check, index  # noqa:E402

proof = x.study.proof


def tables(book, family, stages):
  members = defaultdict(list)
  for uid, row in book["subjects"].items():
    if row["phase"] in stages and row.get("family") == family:
      members[row["form"]].append(uid)
  grids = {}
  for k, ids in members.items():
    item = index.expected(book, min(ids), "reference")
    facts = item["profile"]["recipe"]
    desc = proof.describe(facts)
    ticket = item["certificate"]["proof"]
    proof.prove(facts, ticket)
    results = {a: proof.price(family, a) for a in proof.alternatives(desc)}
    check(
      len(results) == ticket["feasible"]
      and min(results.values()) == ticket["minimum"]
      and x.fingerprint([family, proof.physical_digest(results)]) == k,
      "Class not reproducible",
    )
    grids[k] = results
  return grids, {k: len(v) for k, v in members.items()}


def development(book):
  rows = {}
  for family in x.KINDS:
    grid, weights = tables(book, family, ["dev"])
    rows[family] = {}
    for mode, w in [("classes", dict.fromkeys(weights, 1)), ("records", weights)]:
      result = solver.plan(grid, w)
      rows[family][mode] = result
      print(
        family,
        mode,
        result["classes"],
        result["distinct_columns"],
        {k: q["size"] for k, q in result["minimum_cover"].items()},
        flush=True,
      )
  return dict(
    format="texsys.coverage.blind/1",
    source=index.DATA,
    engine=x.ENGINE,
    method=index.sources.replay.POLICY,
    programs={
      f.name: x.file_sha(f)
      for f in [
        Path(__file__),
        HERE / "portfolio.md",
        Path(solver.__file__),
        Path(audit.__file__),
        Path(index.__file__),
      ]
    },
    sealed=rows,
  )


def named_sets(result):
  for mode, g in result.items():
    for role, front in g["frontier"].items():
      for entry in front:
        yield f"{mode}/{role}/{entry['budget']}", entry


def evaluate(item, plans, driver):
  # Re-admit the downloaded document. Re-evaluate every candidate on this particular contract.
  stamp = audit.verify(item)
  check(stamp["status"] == "pass" and stamp["choice"] == "reference", "Incorrect source")
  row = {}
  for plan in plans:
    hard, merit = audit.recompute(item, driver, dict(plan=list(plan)))
    check(hard["status"] in ("pass", "fail"), "Unexpected status")
    result = merit["rewards"]
    check(hard["reward"] == result["reward"] and result["at_bound"] <= hard["reward"], "Contradictory reward")
    row[plan] = (hard["digest"], merit["digest"], hard["reward"], result["at_bound"], result["efficiency"])
  return row


def totals(data):
  rows = list(data.values())
  return dict(
    n=len(rows),
    passed=sum(a[0] for a in rows),
    optimal=sum(a[1] for a in rows),
    first_success=dict(Counter(a[3] for a in rows if a[0])),
    mean_efficiency=(sum(a[2] for a in rows) / len(rows) if rows else None),
  )


def run_phase(book, phase, family, prior, probes):
  driver = audit.pins()[1][family]
  plans = sorted({tuple(a) for _, v in probes.items() for a in v["plans"]})
  cases = {}
  decisions = {}
  group = {}
  for uid, item in book["subjects"].items():
    if item["phase"] == phase and item.get("family") == family:
      data = index.expected(book, uid, "reference")
      record = evaluate(data, plans, driver)
      cases[uid] = record
      group[uid] = item["form"]
      decisions[uid] = x.fingerprint([record[a] for a in plans])
  check(cases, "Unpopulated phase")
  results = {}
  for name, v in probes.items():
    ids = [tuple(t) for t in v["plans"]]
    all_rows = {}
    different = {}
    for uid, t in cases.items():
      rows = [t[a] for a in ids]
      success = next((i + 1 for i, r in enumerate(rows) if r[2]), 0)
      summary = (*(rows[success - 1][2:] if success else (0, 0, 0.0)), success)
      check(summary[2] == max(r[4] for r in rows) and summary[1] == max(r[3] for r in rows), "Price ordering invalid")
      check(different.setdefault(group[uid], summary) == summary, "Class-equivalent actions diverged")
      all_rows[uid] = summary
    added = {k: r for k, r in different.items() if k not in prior}
    result = dict(records=totals(all_rows), classes=totals(different), new=totals(added))
    if phase == "dev":
      basis = result[name.split("/")[0]]
      check(all(v[k] == basis[k] for k in ("passed", "optimal")), "Development prediction differs from evaluator")
    results[name] = result
  prior.update(group.values())
  print(phase, family, len(cases), len(plans), len(prior), flush=True)
  return dict(plans=plans, judgments=len(plans) * len(cases), decision_seals=decisions, strategies=results)


def run(book, dev, seal):
  all_families = {}
  for family, r in dev["sealed"].items():
    grid, _ = tables(book, family, x.STAGES)
    reference = solver.plan(grid, dict.fromkeys(grid, 1))
    policies = dict(named_sets(r))
    prior = set()
    phases = {p: run_phase(book, p, family, prior, policies) for p in x.STAGES}
    check(prior == grid.keys(), "Missing classes")
    all_families[family] = dict(all_known_ceiling=reference, phases=phases)
  return dict(format="texsys.coverage.rescore/1", policy=seal, engine=x.ENGINE, study=all_families)


def main():
  p = ArgumentParser(description=__doc__)
  p.add_argument("catalogue", type=Path)
  p.add_argument("out", type=Path)
  p.add_argument("--freeze")
  args = p.parse_args()
  book = index.catalogue(args.catalogue)
  audit.pins()
  dev = development(book)
  path = args.out / "calibration.json"
  if args.freeze:
    check(x.file_sha(path) == args.freeze and x.read(path) == dev, "Different declared strategy")
    summary = run(book, dev, args.freeze)
    print(x.roster.compact(args.out / "portfolio.json", summary))
  else:
    print(x.roster.compact(path, dev))


if __name__ == "__main__":
  main()
