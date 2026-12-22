"""Sensitivity to the chosen representative within a class. No new inference or re-grading."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from strategy_probes import read, REPORT, STORE, arc, check  # noqa:E402
from strategy_report import cohort, CADENCE, scores  # noqa:E402


def assess(table):
  """Extrema and the equal-class mean under uniform sampling within each class."""

  def event(predicate):
    counts = [sum(predicate(v) for v in row) for row in table.values()]
    return dict(
      minimum=sum(n == len(row) for row, n in zip(table.values(), counts, strict=True)),
      maximum=sum(n > 0 for n in counts),
      mean_rate=round(
        float(sum(Fraction(n, len(row)) for row, n in zip(table.values(), counts, strict=True)) / len(counts)), 9
      ),
    )

  eligible = {k: row for k, row in table.items() if all(v is not None for v in row)}
  return dict(
    passed=event(lambda v: v is not None),
    optimal=event(lambda v: v == 1),
    always_pass=len(eligible),
    conditional_on_always_pass=[
      round(float(sum(choose(row) for row in eligible.values()) / len(eligible)), 9) for choose in (min, max)
    ]
    if eligible
    else None,
    changed=[key for key, row in table.items() if len(set(row)) > 1],
  )


def sensitivity(rows, subject, selection, base):
  index = defaultdict(list)
  for r in rows:
    if r["phase"] in CADENCE[subject][1] and r["domain"] == subject:
      index[r["class_id"]].append(dict(r, restrictions={}))
  by_key = {r["key"]: r["class_id"] for r in rows}
  ids = [by_key[t] for t in selection]
  check(
    len(ids) == len(set(ids)) and all(index[k][0]["key"] == t for k, t in zip(ids, selection, strict=True)),
    "Selection order differs",
  )
  methods = base["outcomes"]
  report = {}
  for mode, prior in methods.items():
    matrix = {key: [scores.rate(row["best"], scores.observations(row)[mode]) for row in index[key]] for key in ids}
    findings = assess(matrix)
    for k in ("passed", "optimal"):
      check(findings[k]["minimum"] <= prior[k] <= findings[k]["maximum"], "Outside attainable range")
    report[mode] = findings
  return dict(
    histogram=Counter(len(index[k]) for k in ids),
    multiple={k: [v["key"] for v in index[k]] for k in ids if len(index[k]) > 1},
    outcomes=report,
  )


def produce():
  result = read(STORE / "results.json", REPORT)
  rows, _ = cohort()
  return dict(
    format="texsys.transfer.policy-sensitivity/1",
    parent=REPORT,
    code=arc.digest(Path(__file__).read_bytes()),
    subjects={
      domain: {
        batch: sensitivity(rows, domain, section["selection"][batch], section[batch]) for batch in ("held", "unseen")
      }
      for domain, section in result["subjects"].items()
    },
  )


if __name__ == "__main__":
  cli = ArgumentParser(description=__doc__)
  cli.add_argument("--out", type=Path)
  args = cli.parse_args()
  print(arc.emit(args.out or STORE / "sensitivity.json", produce()))
