"""Summarize the raw population, delivered decisions and model outcomes without counting release variants."""

from argparse import ArgumentParser
from collections import Counter
from statistics import median, mean
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from review import local, check, file_sha, trusted, load, FROZEN, SETTINGS, opened  # noqa: E402
from stage import source  # noqa: E402
from enriched import verified  # noqa: E402

REVIEW = "sha256:37743643ecc0ecc4a2558159200a4a22ce1f1d91484252984b02d35d0c772b64"
STAGES = ["input", "observed", "compiled", "solved", "verified"]


def summarize(work, group, inventory, review):
  root, report = opened(work, group)
  folder, split, _, _, mutations, _ = SETTINGS[group]
  costs = load(work / folder / "timing.json")
  index = load(root / "inputs.json")["entries"]
  changes = load(work / (mutations + ".json"))["measurements"]
  rows = report["subjects"]
  scopes = load(work / ("baseline-" + split + ".json"))
  bags = {}
  for key, r in inventory.items():
    if r["split"] == split:
      bags[key] = dict(
        product=r["repository"],
        revision=r["revision"],
        family=r["family"],
        inputs={},
        advertised=sum(t["extension"] == ".dxf" for t in r["entries"].values()),
        extensions=dict(Counter(t["extension"] for t in r["entries"].values())),
        unavailable=r.get("unavailable"),
      )
  for title, v in index.items():
    if title.lower().endswith(".dxf"):
      key = scopes["groups"][title.split("/")[0]]["product"]
      bags[key]["inputs"][title] = v["subject"]
  check(not costs["cached"] and all(k["admission"] != "error" for k in rows.values()), "Incomplete cold run")
  for item in bags.values():
    ids = set(item["inputs"].values())
    values = [rows[code] for code in ids]
    item.update(
      stages=[state for n, state in enumerate(STAGES) if any(STAGES.index(v["stage"]) >= n for v in values)],
      eligible=any(v["admission"] == "pass" for v in values),
      tasks=[rows[code]["task"] for code in sorted(ids) if "task" in rows[code]],
      blockers=dict(Counter(r["blocker"] for r in values if "blocker" in r)) if values else {"absent_dxf": 1},
      processing_ms=round(sum(costs["measurements"][k]["total_ms"] for k in ids), 4) if ids else None,
    )
  subjects = list(bags.values())
  check(all(v["advertised"] == len(v["inputs"]) for v in subjects), "Incomplete population")
  stages = {}
  for n, state in enumerate(STAGES):
    relevant = [r for r in subjects if state in r["stages"]]
    admitted = [z for b in relevant for z in b["inputs"].values() if STAGES.index(rows[z]["stage"]) >= n]
    stages[state] = dict(
      bundles=len(relevant),
      families=len({r["family"] for r in relevant}),
      drawings=len(admitted),
      distinct=len(set(admitted)),
    )
  policy = review["groups"][group]["actions"]
  modes = {}
  pace = review["production"][group]["pace"]
  for label in next(iter(policy.values())):
    records = [r[label] for r in policy.values()]
    actions = [step for r in records for step in r.get("history", [])]
    modes[label] = dict(
      total=len(records),
      outcomes=dict(Counter(r["status"] for r in records)),
      passed=sum(r["rewards"]["reward"] for r in records),
      at_bound=sum(r["rewards"]["at_bound"] for r in records),
      within_90pct=sum(r["rewards"]["reward"] and r["value"] * 90 <= 100 * (r["value"] - r["gap"]) for r in records),
      mean_efficiency=mean(r["rewards"]["efficiency"] for r in records),
      within_5s=sum(r[label]["status"] == "pass" for r in pace["analysis"].values()),
    )
    if actions:
      modes[label].update(
        submitted=sum(r["original_index"] is not None for r in records),
        turns=dict(Counter(v["status"] for v in actions)),
        seconds=sum(v["seconds"] for v in records),
        prompt_tokens=sum(v["prompt_tokens"] for v in records),
        completion_tokens=sum(v["completion_tokens"] for v in records),
      )
  selected = [rows[report["tasks"][task]["source"]]["metrics"] for task in policy]
  volumes = {k: sum(v[k] for v in selected) for k in ("subsets", "valid", "center_additional", "nominal_additional")}
  durations = [item["processing_ms"] for item in subjects if item["processing_ms"] is not None]
  return dict(
    denominator=len(bags),
    series=len({r["family"] for r in subjects}),
    earlier=scopes["report"]["classes"],
    stages=stages,
    primary=len(selected),
    volume=volumes,
    modes=modes,
    revised_contract=dict(
      Counter(x["aperture"].get("original_candidate", "no_initial_plan") for x in changes.values())
    ),
    timing=dict(
      materialization_ms=scopes["ms"],
      median_source_ms=median(durations),
      with_source=len(durations),
      total_ms=costs["total_ms"],
      harbor_ms=costs["harbor_ms"],
      manual_minutes=None,
    ),
    sources=bags,
  )


def main(work, out):
  check(not out.exists(), "Archive exists")
  trusted(work, FROZEN)
  review = verified(work / "review-01/campaign.json", REVIEW)
  check(review["program"] == file_sha(HERE / "review.py"), "Review mismatch")
  inventory = source(work)
  groups = {k: summarize(work, k, inventory, review) for k in SETTINGS}
  materials = [{z for row in info["sources"].values() for z in row["inputs"].values()} for info in groups.values()]
  check(not set.intersection(*materials), "Repeated material")
  result = dict(
    format="texsys.imaging.account/1",
    protocol=FROZEN,
    campaign=REVIEW,
    program=file_sha(Path(__file__)),
    catalog_repositories=sum(v["split"] == "catalog" for v in inventory.values()),
    groups=groups,
  )
  local.write(out, result)
  print(file_sha(out))
  for name, row in groups.items():
    print(name, row["stages"]["verified"], row["primary"], row["volume"], row["timing"])


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  p.add_argument("out", type=Path)
  a = p.parse_args()
  main(a.work.resolve(), a.out.resolve())
