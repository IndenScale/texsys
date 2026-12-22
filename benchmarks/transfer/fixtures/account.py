"""Measure the full acquired denominator, effective decisions and rechecked actions separately."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
from collections import Counter
import re
from statistics import mean, median
from math import ceil
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from evaluate import BRANCHES, FROZEN, lab, snapshot, trusted, file_sha, write, load  # noqa: E402
from enriched import verified  # noqa: E402

REVIEW = "sha256:e6159289cac18dea52829e910ed2e511cdf99d572b305be10c6740901b3cdfcb"
STEPS = ("input", "geometry", "reconciled", "compiled", "solved", "verified")


def normalized(text):
  return re.sub(r"[^a-z0-9]", "", text.casefold())


def previous():
  rows = [o["path"] for o in load(HERE.parent / "intake/panel.json")["entries"].values()]
  rows.extend(o["locator"] for o in load(HERE.parent / "sources.json")["subjects"])
  return sorted({normalized(m[1]) for loc in rows if (m := re.search(r"(?:^|/)keychron/([^/]+)/", loc, re.I))})


def layout(label):
  if not label:
    return "unspecified"
  t = label.lower()
  for word in ("alice", "ortholinear", "southpaw", "numpad", "split"):
    if word in t:
      return word
  if "full" in t or "100%" in t:
    return "100%"
  if "tkl" in t:
    return "80%"
  pct = re.search(r"\d+%", t)
  return pct[0] if pct else "other"


def duration(data):
  x = sorted(data)
  if not x:
    return None
  return dict(
    count=len(x),
    median_ms=round(median(x), 4),
    p95_ms=round(x[ceil(0.95 * len(x)) - 1], 4),
    max_ms=round(x[-1], 4),
    sum_ms=round(sum(x), 4),
  )


def agent(actions):
  items = list(actions.values())
  result = {}
  for kind in items[0]:
    docs = [e[kind] for e in items]
    steps = [v for j in docs for v in j.get("history", [])]
    result[kind] = dict(
      examples=len(items),
      passed=sum(v["rewards"]["reward"] for v in docs),
      optimal=sum(v["rewards"]["at_bound"] for v in docs),
      statuses=dict(Counter(v["status"] for v in docs)),
      failed_checks=dict(Counter(k for v in docs for k in v["failed"])),
      mean_efficiency=mean(v["rewards"]["efficiency"] for v in docs),
    )
    if steps:
      result[kind].update(
        answers=sum(v["original_index"] is not None for v in docs),
        first_pass=sum(v["history"][0]["status"] == "pass" for v in docs),
        turns=dict(Counter(v["status"] for v in steps)),
        prompt_tokens=sum(v["prompt_tokens"] for v in docs),
        completion_tokens=sum(v["completion_tokens"] for v in docs),
        timing=duration(1000 * v["seconds"] for v in docs),
      )
  return result


def totals(drawings, allowed):
  decisions = [v["exercise"] for v in drawings if v.get("tag") in allowed]
  return dict(
    examples=len(decisions),
    **{
      k: sum(v[k] for v in decisions)
      for k in ("all", "valid", "center_additional", "nominal_additional", "full_vertex_cases")
    },
    max_residual_atto_n=max(v["max_residual_atto_n"] for v in decisions),
    uniform_expected_pass=mean(v["valid"] / v["all"] for v in decisions),
    considered_forms={k: len({v["form"][k] for v in decisions}) for k in ("exact", "rank", "feasibility")},
  )


def analyze(work, label, pool, issues, actions):
  root, data = snapshot(work, label)
  name, split, *_ = BRANCHES[label]
  runtime = load(work / name / "timing.json")
  material = load(work / ("project-" + split + ".json"))
  old = material["previous"]
  incoming = load(root / "inputs.json")
  catalog = data["products"]
  prior = previous()
  lab.check(
    set(catalog) == {k for k, v in pool.items() if v["split"] == split}
    and not runtime["cached"]
    and old["eligible"] == 0,
    "Invalid pairing",
  )
  lab.check({v["representative"] for v in data["tasks"].values()} == set(actions), "Decision mismatch")
  samples = {}
  drawings = []
  for key, row in catalog.items():
    source = pool[key]
    family = normalized(source["family"])
    model = source["product"]
    series = any(re.fullmatch(re.escape(family) + r"(?:[a-z].*)?", m) for m in prior)
    vals = list(row["drawings"].values())
    drawings.extend(vals)
    lab.check(
      vals
      and len(vals) == len(source["links"])
      and row["admission"] != "error"
      and not any(z["product_release"] for z in vals),
      "Incomplete or erroneous inputs",
    )
    stages = [n for n in STEPS if any(STEPS.index(r["stage"]) >= STEPS.index(n) for r in vals)]
    passed = row["admission"] == "pass"
    lab.check(passed == ("verified" in stages), "Incorrect admission")
    samples[key] = dict(
      product=model,
      family=source["family"],
      layout=layout(source["layout"]),
      layout_text=source["layout"],
      earlier_model=normalized(model) in prior,
      earlier_family=series,
      admission=row["admission"],
      native=row["native"],
      all_drawings=all(r["admission"] == "pass" for r in vals),
      stages=stages,
      barriers=dict(Counter(q["blocker"] for q in vals if "blocker" in q)),
      milliseconds=runtime["pdf_and_design"][key]["total_ms"],
      source=incoming[key]["scope"],
      tasks=[r["tag"] for r in vals if r.get("tag")],
    )
  lab.check(old["files"] == len(drawings) and all(v["admission"] != "error" for v in drawings), "Denominator changed")
  profiles = [r for r in samples.values() if r["admission"] == "pass"]
  acquisition = {
    kind: duration(z["ms"] for z in bundle["records"] if z["product"] in catalog) for kind, bundle in issues.items()
  }
  labels = sorted({v["layout"] for v in samples.values()})
  checks = dict(
    products=len(catalog),
    families=len({r["family"] for r in samples.values()}),
    eligible=len(profiles),
    native=sum(v["native"] for v in profiles),
    all_drawings=sum(v["all_drawings"] for v in profiles),
    eligible_families=len({r["family"] for r in profiles}),
    submitted_with_papers=sum(bool(v["papers"]) for v in catalog.values()),
    prior_dxf=old["eligible"],
    first_model=sum(not r["earlier_model"] for r in profiles),
    first_family_products=sum(not r["earlier_family"] for r in profiles),
    first_families=len({r["family"] for r in profiles if not r["earlier_family"]}),
    known_model_entries=sum(v["earlier_model"] for v in samples.values()),
    families_previously_seen=sorted({r["family"] for r in samples.values() if r["earlier_family"]}),
  )
  stages = {
    k: dict(
      products=sum(k in e["stages"] for e in samples.values()),
      drawings=sum(STEPS.index(e["stage"]) >= STEPS.index(k) for e in drawings),
    )
    for k in STEPS
  }
  blocks = {
    k: sum(k in r["barriers"] and not r["tasks"] for r in samples.values())
    for k in sorted({e["blocker"] for e in drawings if "blocker" in e})
  }
  layouts = {
    kind: dict(
      input=sum(v["layout"] == kind for v in samples.values()), eligible=sum(v["layout"] == kind for v in profiles)
    )
    for kind in labels
  }
  timing = dict(
    acquisition=acquisition,
    materialization_ms=material["ms"],
    compile_including_harbor_ms=runtime["elapsed_ms"],
    harbor_ms=runtime["harbor_ms"],
    cold=duration(v["milliseconds"] for v in samples.values()),
    eligible=duration(v["milliseconds"] for v in profiles),
    blocked=duration(v["milliseconds"] for v in samples.values() if not v["tasks"]),
    per_admitted_ms=round(runtime["elapsed_ms"] / len(profiles), 4),
    manual_per_product=None,
  )
  return dict(
    summary=checks,
    stages=stages,
    blocking_products=blocks,
    layouts=layouts,
    timing=timing,
    policy=agent(actions),
    instances=totals(drawings, set(data["tasks"])),
    primary=totals(drawings, set(actions)),
    scopes=samples,
  )


def main(work, out):
  lab.check(not out.exists(), "Preserve previous measurements")
  freeze = trusted(work, FROZEN)
  memo = verified(work / "review-01/campaign.json", REVIEW)
  pool = load(work / "pool.json")["records"]
  issues = {k: load(work / k / "receipt.json") for k in freeze["downloads"]}
  results = {}
  for label, entry in BRANCHES.items():
    results[label] = analyze(work, label, pool, issues, memo["groups"][label]["actions"])
    print(label, results[label]["summary"], results[label]["primary"])
  duplicate = {}
  for k, issue in issues.items():
    values = {
      split: [j["digest"] for j in issue["records"] if pool[j["product"]]["split"] == split]
      for split in ("dev", "reserve")
    }
    overlap = set(values["dev"]) & set(values["reserve"])
    duplicate[k] = dict(
      cross_split=sorted(overlap),
      totals={label: len(v) for label, v in values.items()},
      distinct={label: len(set(v)) for label, v in values.items()},
    )
    lab.check(not overlap, "Holdout leakage")
  overlap = {}
  for criterion in ("exact", "rank", "feasibility"):
    sets = [{v["form"][criterion] for v in snapshot(work, k)[1]["tasks"].values()} for k in BRANCHES]
    overlap[criterion] = len(sets[0] & sets[1])
  result = dict(
    format="texsys.fixtures.account/1",
    review=REVIEW,
    freeze=FROZEN,
    program=file_sha(Path(__file__)),
    previous=previous(),
    duplicates=duplicate,
    decision_overlap=overlap,
    acquisition_ms={k: v["elapsed_ms"] for k, v in issues.items()},
    groups=results,
  )
  write(out, result)
  print(overlap, file_sha(out))


if __name__ == "__main__":
  parser = ArgumentParser(description=__doc__)
  parser.add_argument("work", type=Path)
  parser.add_argument("out", type=Path)
  args = parser.parse_args()
  main(args.work.resolve(), args.out.resolve())
