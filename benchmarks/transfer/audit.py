"""Cross-check every isolated Harbor trial against the pinned dataset and the submitted action bytes."""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import tomllib
import warnings

from texsys.evidence import canonical_json_digest as fingerprint, file_digest
from texsys.strict_json import load


def check(ok, message):
  if not ok:
    raise ValueError(message)


def controls(dataset, run):
  from harbor.models.task.task import Task
  from harbor.publisher.packager import Packager

  data = tomllib.loads((dataset / "dataset.toml").read_text())
  manifest = {item["name"].split("/")[-1]: item["digest"] for item in data["tasks"]}
  qa = load(dataset / "qa.json")
  model = load(run / "run.json")
  results = {row["task"]: row for row in model["results"]}
  check(file_digest(dataset / "dataset.toml") == model["manifest"], "Wrong model dataset.")
  check(len(results) == len(model["results"]) == len(data["tasks"]) > 0, "Missing or duplicate model trace.")
  check(results.keys() == manifest.keys() == qa["results"].keys(), "Task sets differ.")
  expected = {}
  for name, digest in manifest.items():
    task = dataset / "tasks" / name
    public = task / "environment/public"
    entry = results[name]
    q = qa["results"][name]
    check(not entry.get("interruption"), name + " interrupted")
    check(
      file_digest(public / "record.json") == entry["record"]
      and file_digest(task / "instruction.md") == entry["instruction"],
      name + " public input drift",
    )
    check(digest == "sha256:" + Packager.compute_content_hash(task)[0], name + " task drift")
    standalone = Task(task)
    with warnings.catch_warnings():
      warnings.simplefilter("ignore", DeprecationWarning)
      legacy = standalone.checksum
    check(
      standalone.config.environment.network_mode.value == "no-network"
      and standalone.config.verifier.environment_mode.value == "separate",
      name + " verifier boundary",
    )
    check(load(task / "tests/contract.json")["digest"] == q["contract"], name + " judge mismatch")
    cases = q["controls"]
    check(
      fingerprint(load(task / "solution/design.json")) == cases["reference"]["candidate"], name + " expert mismatch"
    )
    replay = cases["absent"]
    if "submission" in entry:
      turn = entry["turns"][entry["submission"] - 1]
      folder = run / name / str(entry["submission"])
      replay = load(folder / "checks.json")
      check(
        fingerprint(load(folder / "design.json")) == turn["candidate"] == replay["candidate"]
        and turn["status"] == replay["status"],
        name + " action drift",
      )
    check(entry["reward"] == replay["reward"], name + " recorded reward differs")
    expected[name] = dict(
      digest=digest,
      checksum=legacy,
      contract=q["contract"],
      oracle=cases["reference"],
      nop=cases["absent"],
      replay=replay,
    )
  return expected, model, qa["receipt"]


def trial(root, role, expected):
  lock = load(root / "lock.json")
  result = load(root / "result.json")
  name = lock["task"]["name"]
  want = expected[name]
  agent = "texsys-replay" if role == "replay" else role
  check(
    result["task_name"].split("/")[-1] == name
    and result["trial_name"] == root.name
    and lock["task"]["digest"] == want["digest"]
    and result["task_checksum"] == want["checksum"],
    name + " wrong task or revision",
  )
  check(
    result["agent_info"]["name"] == agent
    and result["reward_valid"] is True
    and not result["exception_info"]
    and result["finished_at"],
    name + " invalid or failed trial",
  )
  check(
    result["verifier_environment_mode"] == "separate"
    and lock["verifier"]["environment_mode"] == "separate"
    and not lock["verifier"]["disable"]
    and not lock["install_only"],
    name + " wrong verifier mode",
  )
  report = load(root / "verifier/checks.json")
  core = {k: v for k, v in report.items() if k not in ("digest", "issues")}
  check(
    fingerprint(core) == report["digest"]
    and report["issues"] == [c for c in report["checks"] if c["status"] != "pass"]
    and report["contract"] == want["contract"]
    and report["product_release"] is False,
    name + " corrupted report",
  )
  reward = int((root / "verifier/reward.txt").read_text())
  check(
    reward == report["reward"] == int(report["status"] == "pass") == result["verifier_result"]["rewards"]["reward"],
    name + " inconsistent reward",
  )
  check(
    all(report[k] == want[role][k] for k in ("status", "reward", "candidate", "digest", "metrics")),
    name + " isolated and public verdicts differ",
  )
  return name, dict(
    status=report["status"],
    reward=reward,
    digest=report["digest"],
    candidate=report["candidate"],
    observations=len(report["checks"]),
    violations=len(report["issues"]),
    quality=report.get("quality"),
  )


def job(directory, role, expected):
  result = load(directory / "result.json")
  stats = result["stats"]
  check(
    result["finished_at"]
    and result["n_total_trials"] == stats["n_completed_trials"] == len(expected)
    and not any(
      stats.get(k)
      for k in ("n_running_trials", "n_pending_trials", "n_errored_trials", "n_cancelled_trials", "n_retries")
    ),
    str(directory) + " incomplete",
  )
  rows = [trial(p.parent, role, expected) for p in sorted(directory.glob("*/result.json"))]
  items = dict(rows)
  check(len(items) == len(rows) and items.keys() == expected.keys(), role + " incomplete or repeated task")
  return dict(
    id=result["id"],
    results=items,
    counts=dict(Counter(d["status"] for d in items.values())),
    started_at=result["started_at"],
    finished_at=result["finished_at"],
    errors=stats["n_errored_trials"],
    rewards=sum(d["reward"] for d in items.values()),
  )


def audit(dataset, run, oracle, nop, replay):
  expected, model, receipt = controls(dataset, run)
  jobs = {role: job(root, role, expected) for role, root in (("oracle", oracle), ("nop", nop), ("replay", replay))}
  return dict(
    format="texsys.transfer.harbor/1",
    isolated=True,
    manifest=model["manifest"],
    study=receipt,
    model=model["model"],
    trace=file_digest(run / "run.json"),
    tasks=len(expected),
    trials=len(expected) * 3,
    jobs=jobs,
    contracts={k: {f: d[f] for f in ("digest", "checksum", "contract")} for k, d in expected.items()},
  )


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__)
  for name in ("dataset", "run", "oracle", "nop", "replay", "output"):
    p.add_argument(name, type=Path)
  a = p.parse_args()
  receipt = audit(a.dataset, a.run, a.oracle, a.nop, a.replay)
  with a.output.open("x", encoding="utf-8") as fp:
    json.dump(receipt, fp, ensure_ascii=False, sort_keys=True, indent=2)
    fp.write("\n")
  print(receipt["trials"], {k: v["counts"] for k, v in receipt["jobs"].items()}, fingerprint(receipt))
