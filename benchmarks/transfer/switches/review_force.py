"""Re-grade every interaction, held-out constant, one-program transfer and local score copy."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import portable  # noqa: E402
from unseen_force import experiment, SEAL, REFERENCE, populations  # noqa: E402
from freeze_force import check, lib, seal, load, write, MODEL, view, engine, rig  # noqa: E402
from series_report import packets, alternatives  # noqa: E402
from scored_runs import cohort, tagged  # noqa: E402
from enriched import verify_controls  # noqa: E402
from review_metrics import summary, comparison  # noqa: E402

sys.path.append(str(HERE.parent / "intake"))
from shipment import pack  # noqa: E402

RESERVE = "sha256:2734b3dc9a3734c22dec33fa3de2507adaf4fdaf12e8f6d0996437e4b6f92a15"
FIXED = "sha256:20076734cae79ddcf281a14f3c2c57140339f4fa01bf7e2759d971109ae0dad1"
LABELS = {"dev-a": "dev", "joint-a": "joint", "first": "first", "joint-first": "common"}


def study(home):
  policy, blind = experiment(home)
  path = home / "lineage-reserve.json"
  check(seal(path) == RESERVE and seal(home / "fixed-source.json") == FIXED, "Missing full comparison")
  key = load(path)
  check(
    key["reference"] == REFERENCE
    and key["first"] == SEAL
    and key["version"] == seal(HERE / "unseen_force.py")
    and key["overlap"] == populations(home, policy, blind),
    "Registry drift",
  )
  archived = load(home / "fixed-source.json")
  check(
    archived["blind"] == SEAL
    and archived["program"] == seal(HERE / "portable.py")
    and archived["study"] == portable.TRIAL
    and archived["code"] == portable.SOURCE
    and archived["control"] == portable.CONTROL,
    "Source trial changed",
  )
  return policy, blind, archived


def unchanged(task, packets, trial, skip):
  picked = {}
  expected = set(packets) - {skip}
  check(set(trial["actions"]) == expected, "Incorrect program replay set")
  for key, item in trial["actions"].items():
    packet = packets[key]
    candidate = item["choice"]
    hard, merit = rig.judge(packet["profile"], packet["certificate"], candidate)
    full = tagged(hard, merit)
    check(
      all(item[k] == v for k, v in full.items()) and item["record"] == lib.fingerprint(packet["record"]),
      "Mismatched shared program run",
    )
    picked[key] = dict(full, candidate=candidate)
  return [(task / key, side, "unmodified", value) for key, value in picked.items() for side in (True, False)]


def group(home, dest, split, kind, entry, study, archived):
  name, token = entry
  which = LABELS[name]
  _, report, release = view(home, split, kind, name, token)
  config = study["policies"][kind]
  tasks = packets(release)
  record, jobs = cohort(
    home / "agent",
    dest,
    which,
    release / "harbor/primary",
    MODEL,
    tasks,
    rig.judge,
    lambda r: alternatives(r, config),
    dict(policies=config, registration=portable.FROZEN),
  )
  prog = record["parents"]["program"]
  origin = load(home / "agent" / (which + "-code") / "independent.json")
  check(
    prog["adapter"] == seal(HERE / "runner.py")
    and prog["instrument"] == seal(HERE.parent / "compute/Containerfile")
    and origin["checker"] == seal(Path(rig.proof.__file__))
    and origin["runner"] == seal(HERE.parent / "paired_actions.py"),
    "Action protocol drift",
  )
  check(len(record["actions"]) == report["classes"], "Subset of tasks")
  shared = archived["groups"][name]
  check(shared["parent"] == token, "Wrong source transfer")
  jobs.extend(
    unchanged(dest / "harbor" / which / "primary/tasks", tasks, shared, archived["origin"] if name == "dev-a" else "")
  )
  results = record["actions"]
  metrics = summary(results)
  if split == "dev":
    for label, frozen in config["policies"].items():
      check(
        metrics[label]["thresholds"][str(frozen["threshold"])] == frozen["count"],
        "Fixed strategy no longer matches the training fold",
      )
  matched = comparison(results, "direct", "program")
  print(
    which,
    [
      (k, metrics[k]["passed"], metrics[k]["optimal"])
      for k in ("direct", "program", "constant", "fixed100", "spec_sheet", "skip_recovery")
    ],
    len(jobs),
    flush=True,
  )
  return record, dict(metrics=metrics, contrast=matched, unchanged=shared["measurements"]), jobs


def main(home, dest, training_only):
  check(not dest.exists(), "Fresh evaluation directory required")
  policy, blind, fixed = study(home)
  groups = {}
  stats = {}
  probes = []
  for split, entries in (("dev", policy["development"]), ("reserve", blind)):
    if training_only and split != "dev":
      continue
    for kind, entry in entries.items():
      label = LABELS[entry[0]]
      results, counts, local = group(home, dest, split, kind, entry, policy, fixed)
      groups[label] = results
      stats[label] = counts
      probes.extend(local)
  if training_only:
    print("Development checks", len(probes), flush=True)
    return
  print("Local checker executions", len(probes), flush=True)
  standalone = verify_controls(probes)
  check(sum(sum(r.values()) for r in standalone.values()) == len(probes), "Incomplete local trials")
  check((policy, blind, fixed) == study(home), "Changed study")
  delivery = pack(dest / "harbor", dest / "texsys-harbor-v14.tar.gz")
  traces = pack(home / "agent", dest / "transfer14-model.tar.gz")
  entry = dest / "campaign.json"
  write(
    entry,
    dict(
      format="texsys.switch.model-study/1",
      engine=engine(),
      registration=portable.FROZEN,
      blind=SEAL,
      lineage=RESERVE,
      fixed=FIXED,
      program=seal(Path(__file__)),
      measure=seal(HERE.parent / "review_metrics.py"),
      groups=groups,
      summaries=stats,
      standalone=standalone,
      archives=dict(delivery=delivery, model=traces),
    ),
  )
  print(standalone, delivery, traces, seal(entry))


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("out", type=Path)
  p.add_argument("--dev-only", action="store_true")
  a = p.parse_args()
  main(a.home.resolve(), a.out.resolve(), a.dev_only)
