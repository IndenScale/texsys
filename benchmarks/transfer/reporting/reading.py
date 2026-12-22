"""Reconstruct ordered comparisons directly from sealed completion text. Do not grade designs here."""

from collections import Counter, defaultdict
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from trials import demand, canonical, digest, Evidence, identity  # noqa:E402

COMPARISONS = "sha256:b1236e1df1f5d3b835418455d145c52847b169074df9fb78c648432ec0045cea"
TRIADS = "sha256:a21fff7eebd6953cdc25ea04df395e4fe4f9a61c0e8c61de21d25bc520c172fd"


def responses(index, prefix, order, ids, usage):
  data = index.read(prefix + "answers.json")
  demand(set(order) == ids.keys() == data.keys() and len(order) == len(data), "Unscored or repeated inference")
  totals = Counter()
  for key, v in data.items():
    demand(
      identity(key) == v["request"]
      and digest(v["content"].encode()) == v["response"]
      and digest(canonical(v) + b"\n") == ids[key],
      "Altered raw model answer",
    )
    totals.update(v["usage"])
    totals["truncated"] += v["finish"] == "length"
  for metric in ("prompt_tokens", "completion_tokens", "truncated"):
    demand(totals[metric] == usage.get(metric, 0), "Incorrect budget")
  return data


def pairs(index):
  prefix = "transfer-26/"
  score = index.read(prefix + "marks.json", COMPARISONS)
  spec = index.read(prefix + "method.json", score["parents"]["registration"])
  receipts = {}
  for phase in ("dev", "transfer"):
    entry = index.read(prefix + phase + "-run.json", score["parents"][phase])
    demand(
      entry["partition"] == phase
      and entry["method"] == score["parents"]["registration"]
      and not receipts.keys() & entry["results"].keys(),
      "Duplicate cohort",
    )
    receipts.update(entry["results"])
  raw = responses(index, prefix, spec["order"], receipts, score["usage"])
  subjects = score["tasks"]
  demand(
    raw.keys() == spec["entries"].keys() and spec["tasks"].keys() == subjects.keys() == spec["observations"].keys(),
    "Broken task link",
  )
  coverage = Counter()
  for request, row in spec["entries"].items():
    result = raw[request]["content"]
    for subject in (row["problem"], *row["same_request"]):
      item = subjects[subject]
      coverage[subject] += 1
      if row["kind"] == "copy":
        link = item["copy"]
      else:
        i = row["target"]
        link = item["comparisons"][row["kind"]][row["mode"]][i]
        demand((result == ("A", "B")[i]) == link["correct"], "Comparison mismatch")
      demand(
        link["request"] == request and spec["observations"][subject] == item["observation"], "Task binding changed"
      )
  demand(coverage.keys() == subjects.keys() and set(coverage.values()) == {9}, "Missing comparison")
  distinct = {r["observation"]: r for r in subjects.values() if r["alias"] is None}
  summary = score["panels"]["distinct"]
  demand(len(distinct) == spec["unique"] == summary["problems"] == len(raw) // 9, "Bad unique count")
  copied = sum(v["copy"]["exact"] and v["copy"]["state"] == "pass" for v in distinct.values())
  demand(copied == summary["copy"]["exact"], "Copy result mismatch")
  strata = {}
  for kind in ("quality", "hard"):
    strata[kind] = {}
    for layout in ("raw", "calculation"):
      value = sum(all(answer["correct"] for answer in v["comparisons"][kind][layout]) for v in distinct.values())
      demand(value == summary[kind][layout]["pairs"]["both_correct"], "Pair total changed")
      strata[kind][layout] = value
  return dict(
    records=len(subjects), distinct=len(distinct), copy=copied, calls=len(raw), usage=score["usage"], **strata
  )


def triads(index):
  prefix = "transfer-27/"
  score = index.read(prefix + "outcomes.json", TRIADS)
  spec = index.read(prefix + "questions.json", score["questions"])
  ledger = index.read(prefix + "replies.json", score["ledger"])
  index.read(prefix + "method.json", score["method"])
  demand(ledger["questions"] == score["questions"] and spec["method"] == score["method"], "Lost source")
  raw = responses(index, prefix, spec["order"], ledger["results"], score["usage"])
  demand(raw.keys() == spec["requests"].keys(), "Question drift")
  by_case = defaultdict(dict)
  aliases = Counter()
  for key, q in spec["requests"].items():
    slot = q["mode"], q["level"], q["position"]
    for who in (q["case"], *q["same"]):
      demand(slot not in by_case[who], "Repeated question")
      aliases[who] += int(who != q["case"])
      by_case[who][slot] = raw[key]["content"]
  demand(
    by_case.keys() == {k for k, v in spec["subjects"].items() if v["selected"]} == score["records"].keys(),
    "Incomplete scoring",
  )
  fresh = {k for k in by_case if not aliases[k]}
  metrics = {}
  for mode in ("separate", "parallel", "margin"):
    full = Counter()
    for k, views in by_case.items():
      row = score["records"][k]
      demand(len(views) == 18 and aliases[k] == row["overlapping"], "Missing contrast")
      expected = row["views"][mode]
      for level in ("inexpensive_valid", "inexpensive_invalid", "quality"):
        tally = sum(views[mode, level, i] == wanted for i, wanted in enumerate(("A", "B")))
        demand(tally == expected["comparisons"][level]["correct"], "Reversed presentation mismatch")
        if k in fresh:
          full[level] += tally == 2
      success = all(v["correct"] == 2 for v in expected["comparisons"].values())
      demand(success == expected["full"], "Triad result mismatch")
      if k in fresh:
        full["six"] += int(success)
        full["hard"] += int(
          all(expected["comparisons"][n]["correct"] == 2 for n in ("inexpensive_valid", "inexpensive_invalid"))
        )
    ref = score["panels"]["fresh"]["modes"][mode]
    demand(full["six"] == ref["six"] and full["hard"] == ref["hard"], "Table drift")
    metrics[mode] = dict(full)
  return dict(
    available=len(spec["subjects"]),
    records=len(by_case),
    fresh=len(fresh),
    calls=len(raw),
    usage=score["usage"],
    modes=metrics,
  )


if __name__ == "__main__":
  index = Evidence()
  print(pairs(index), triads(index))
