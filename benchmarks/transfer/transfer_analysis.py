"""Compare reusable algorithms with post-freeze quality bounds, using exactly the compiled problem classes."""

import argparse
from collections import Counter, defaultdict
from pathlib import Path
import statistics

from measure import load, require, file_sha, write


def summarize(keys, rows, proofs):
  chosen = [k for k in keys if rows[k]["status"] == "pass"]
  efficient = [proofs[k]["lower"] / rows[k]["objective"] for k in chosen]
  return dict(
    total=len(keys),
    outcomes=dict(Counter(rows[k]["status"] for k in keys)),
    at_bound=sum(x == 1 for x in efficient),
    median_bound_ratio=round(statistics.median(efficient), 6) if efficient else None,
    feasible_within_10_percent=sum(10 * rows[k]["objective"] <= 11 * proofs[k]["lower"] for k in chosen),
  )


def analyze(experiment, study, certificate, revision):
  report = load(experiment)
  measured = load(study)["runs"][revision]
  receipt = load(certificate)
  require(report["study"] == receipt["inputs"], "different study order")
  tasks, proofs = report["tasks"], receipt["tasks"]
  require(tasks.keys() == proofs.keys() and measured["tasks"] == len(tasks), "task drift")
  classes = defaultdict(list)
  for key, item in tasks.items():
    proof = proofs[key]
    require(proof["contract"] == item["contract"] and proof["family"] == item["kind"], "changed recipe")
    require(item["solution"] == report["seeds"][item["kind"]]["signature"], "changed program")
    if item["status"] == "pass":
      require(proof["lower"] <= item["objective"] == item["quality"]["value"], "inconsistent certificate")
    classes[measured["equivalents"].get(key, key)].append(key)
  require(len(classes) == measured["distinct"], "class mismatch")
  train = {c for c, keys in classes.items() if any(tasks[k]["section"] != "external" for k in keys)}
  test = {k for k, v in tasks.items() if v["section"] == "external"}
  unique = {c: sorted(keys) for c, keys in classes.items() if c not in train}
  reps = {keys[0] for keys in unique.values()}
  changing = {
    c: [(k, tasks[k]["status"]) for k in keys]
    for c, keys in unique.items()
    if len({tasks[k]["status"] for k in keys}) > 1
  }
  populations = {
    "experiment": sorted(tasks),
    "external": sorted(test),
    "new_classes": sorted(reps),
    "same_class": sorted(k for c in train for k in classes[c] if k in test),
  }
  results = {}
  for name, keys in populations.items():
    families = defaultdict(list)
    for k in keys:
      families[tasks[k]["kind"]].append(k)
    results[name] = dict(
      overall=summarize(keys, tasks, proofs),
      families={family: summarize(items, tasks, proofs) for family, items in sorted(families.items())},
    )
  card = Counter()
  for items in unique.values():
    verdict = [tasks[k]["status"] == "pass" for k in items]
    card["all_feasible"] += int(all(verdict))
    card["any_feasible"] += int(any(verdict))
    card["no_feasible"] += int(not any(verdict))
  return dict(
    format="texsys.transfer.generalization/1",
    runner=file_sha(Path(__file__)),
    evaluation=file_sha(experiment),
    study=file_sha(study),
    certificates=file_sha(certificate),
    original_classes=len(train),
    new_classes=len(unique),
    variation=changing,
    classes=dict(card),
    groups=results,
  )


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__)
  for key in ("experiment", "study", "certificate", "output"):
    p.add_argument(key, type=Path)
  p.add_argument("--revision", default="v5")
  a = p.parse_args()
  result = analyze(a.experiment, a.study, a.certificate, a.revision)
  write(a.output, result)
  print(result["classes"])
  for name, data in result["groups"].items():
    print(name, data["overall"])
  print(result["groups"]["new_classes"]["families"])
