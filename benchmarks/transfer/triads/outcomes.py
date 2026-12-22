"""Validate the individual slots and compare all three views with the same eligibility decision."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import books  # noqa:E402
from books import check, save_once, file_sha, fingerprint, pe, load, layout  # noqa:E402

METHOD = "sha256:8f9e91b1553275598717a29a9fa127b0e13ced00dce58d69042ec55c04a7d138"
FORM = "sha256:126299dd75d8bd73ea118033d5ceb7e9fb899011b9dd05e9e2d5a5c7e4c899ba"
ANALYSIS = "sha256:c945bf235ba64e11ea4b46cb95a575190d3c9db46014f412ce5eba10cdbdbb97"
LEVELS = ("quality", "inexpensive_valid", "inexpensive_invalid")
COMPARISONS = (("separate", "parallel"), ("parallel", "margin"), ("separate", "margin"))


def classified(a, b):
  if a not in ("A", "B") or b not in ("A", "B"):
    return "protocol"
  if a == b:
    return "fixed_" + a
  return "stable" if a == "A" else "reversed"


def mark(pair):
  check(set(pair) == {0, 1}, "Partial question")
  first, second = pair[0], pair[1]
  x, y = first["content"], second["content"]
  return dict(
    result=classified(x, y),
    correct=int(x == "A") + int(y == "B"),
    protocol=int(x not in ("A", "B")) + int(y not in ("A", "B")),
    truncated=sum(v["finish"] == "length" for v in pair.values()),
    tokens=sum(v["usage"]["prompt_tokens"] for v in pair.values()),
  )


def import_run(home, plan, attestation):
  record = home / "replies.json"
  check(file_sha(record) == attestation, "Replaced model run")
  ledger = load(record)
  check(ledger["questions"] == FORM and set(ledger["results"]) == set(plan["requests"]), "Different registration")
  check(set((home / "outputs").iterdir()) == {pe.response(home, h) for h in ledger["results"]}, "Extra result")
  packets = {}
  for h, s in ledger["results"].items():
    path = pe.response(home, h)
    check(file_sha(path) == s and path.stat().st_nlink == 1, "Drifted answer")
    raw = load(path)
    pe.verify(raw, h, 16)
    packets[h] = raw
  return packets


def evaluate(plan, packets):
  arrangements = defaultdict(lambda: defaultdict(lambda: defaultdict(dict)))
  reuses = Counter()
  check(set(plan["requests"]) == packets.keys(), "Partial series")
  for h, description in plan["requests"].items():
    for case in [description["case"], *description["same"]]:
      reuses[case] += int(case != description["case"])
      slot = arrangements[case][description["mode"]][description["level"]]
      index = description["position"]
      check(index not in slot and packets[h]["request"] == h, "Overwritten inference")
      slot[index] = packets[h]
  rows = {}
  for case, item in plan["subjects"].items():
    if not item["selected"]:
      check(case not in arrangements, "Irrelevant response")
      continue
    triple = item["contrast"]
    views = arrangements[case]
    check(set(views) == set(layout.MODES) and reuses[case] in (0, 6, 18), "Broken projections")
    groups = {}
    for mode, comparisons in views.items():
      check(set(comparisons) == set(LEVELS), "Incomplete alternatives")
      figures = {name: mark(slots) for name, slots in comparisons.items()}
      groups[mode] = dict(
        comparisons=figures,
        eligible=all(figures[k]["result"] == "stable" for k in LEVELS[1:]),
        full=all(x["result"] == "stable" for x in figures.values()),
      )
    fail = triple["options"][2]["proof"]
    figures = fail["sheet"]["figures"]["rows"]
    bad = [r for r in figures if layout.margin(r) < 0]
    check([z[0] for z in bad] == fail["failures"] and bad, "Missed prerequisite")
    rows[case] = dict(
      partition=item["partition"],
      family=item["family"],
      overlapping=reuses[case],
      lexical=triple["lexical"],
      breaches=sorted({a[0] for a in bad}),
      relations=sorted({a[3] for a in bad}),
      rows=len(figures),
      views=groups,
    )
  check(rows.keys() == set(arrangements), "Dropped rating")
  return rows


def mode_summary(data):
  summary = dict(six=sum(v["full"] for v in data), hard=sum(v["eligible"] for v in data))
  for level in LEVELS:
    entries = [v["comparisons"][level] for v in data]
    summary[level] = dict(
      states=dict(Counter(e["result"] for e in entries)),
      **{f: sum(e[f] for e in entries) for f in ("correct", "truncated", "protocol", "tokens")},
    )
  return summary


def panel(group):
  scores = {mode: mode_summary([d["views"][mode] for d in group]) for mode in layout.MODES}
  change = {}
  for a, b in COMPARISONS:
    x = Counter()
    for row in group:
      p, q = (row["views"][k]["full"] for k in [a, b])
      x[("hit" if p else "miss") + "_" + ("hit" if q else "miss")] += 1
    change[a + "_" + b] = dict(x)
  return dict(n=len(group), modes=scores, paired=change, lexical=dict(Counter(d["lexical"] for d in group)))


def partition(rows):
  cohorts = defaultdict(list)
  for v in rows.values():
    cohorts["signed"].append(v)
    cohorts["signed/" + v["partition"]].append(v)
    if v["overlapping"] != 18:
      cohorts["distinct"].append(v)
    if v["overlapping"]:
      continue
    for k in ("fresh", v["partition"], v["family"], "lex/" + v["lexical"]):
      cohorts[k].append(v)
    for k in v["relations"]:
      cohorts["comparison/" + k].append(v)
    for k in v["breaches"]:
      cohorts["limit/" + k].append(v)
  check([len(cohorts[k]) for k in ("signed", "distinct", "fresh")] == [244, 229, 226], "New request overlaps")
  return {k: panel(v) for k, v in cohorts.items()}


def finish(home, pin):
  check(file_sha(books.HERE / "analysis.md") == ANALYSIS, "Accounting changed")
  plan = books.read(home, FORM)
  expected, _ = books.issue(home, METHOD)
  check(fingerprint(expected) == fingerprint(plan), "Stale source or decisions")
  packets = import_run(home, plan, pin)
  rows = evaluate(plan, packets)
  panels = partition(rows)
  tests = Counter(
    value for case in plan["subjects"].values() for arm in case.get("probes", {}).values() for value in arm.values()
  )
  totals = dict(
    requests=len(packets),
    truncated=sum(x["finish"] == "length" for x in packets.values()),
    milliseconds=round(sum(x["latency_ms"] for x in packets.values()), 2),
    **{k: sum(x["usage"][k] for x in packets.values()) for k in ["prompt_tokens", "completion_tokens"]},
  )
  report = dict(
    format="texsys.transfer.triad-assessment/1",
    method=METHOD,
    questions=FORM,
    analysis=ANALYSIS,
    ledger=pin,
    code=file_sha(Path(__file__)),
    probes=dict(tests),
    usage=totals,
    panels=panels,
    records=rows,
  )
  save_once(home / "answers.json", packets)
  save_once(home / "outcomes.json", report)
  for name in ("signed", "distinct", "fresh", *books.PANELS):
    data = panels[name]
    print(name, data["n"], [(mode, data["modes"][mode]["six"]) for mode in layout.MODES])
  print(totals, dict(tests), file_sha(home / "outcomes.json"), file_sha(home / "answers.json"))


if __name__ == "__main__":
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("home", type=Path)
  parser.add_argument("pin")
  args = parser.parse_args()
  finish(args.home.resolve(), args.pin)
