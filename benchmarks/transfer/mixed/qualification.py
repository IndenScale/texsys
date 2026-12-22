"""Reconcile official hard decisions and audit opportunities for reward saturation."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import jobs  # noqa:E402
from jobs import sources, model, require, load, file_digest, put, enriched, fingerprint  # noqa:E402
import quality  # noqa:E402
import observations  # noqa:E402
import fixed  # noqa:E402
from intake import encode  # noqa:E402

POLICY = "sha256:6baf52980e4c15ede5e6ccb9c4bb35b32365075dc4eec9abfb9de48dad2f5271"


def judge(task, candidate, profile=None):
  if profile is None:
    profile = load(task / "tests/contract.json")
  recipe = profile["recipe"]
  if (task / "tests/certificate.json").exists():
    hard, merit = enriched.local_check(task, False, candidate)
    again, _ = enriched.local_check(task, True, candidate)
    require(again == hard and hard["digest"] == merit["decision"], "Changed reward boundary")
  else:
    hard = quality.evaluate(profile, encode(candidate) if candidate is not None else b"")
    merit = None
    if candidate is not None and hard["issue"] is None and hard["checks"]:
      observations.reconcile(recipe, candidate, hard)
  value = model.calculate(recipe, candidate)
  require(
    bool(hard["reward"]) == (value is not None) == (hard["status"] == "pass")
    and (hard["quality"]["value"] if hard["quality"] else None) == value,
    "Independent objective disagreement",
  )
  require(hard["contract"] == profile["digest"] and hard["product_release"] is False, "Inconsistent scoring scope")
  return hard, merit


def compact(hard, grade):
  return dict(
    status=hard["status"],
    digest=hard["digest"],
    candidate=hard["candidate"],
    value=hard["quality"]["value"] if hard["quality"] else None,
    issue=hard.get("issue"),
    failed=sorted({i["rule"] for i in hard["checks"] if i["status"] != "pass"}),
    certified=grade["rewards"] if grade else None,
    observations=len(hard["checks"]),
  )


def metric(task, profile):
  reference = load(task / "solution/design.json")
  hard, grade = judge(task, reference, profile)
  require(hard["status"] == "pass", "No feasible upper bound")
  if grade is None:
    plan, lower, method = quality.improve(profile["recipe"], hard["quality"])
    ceiling = hard["quality"]["value"]
    if plan:
      candidate = dict(plan=plan)
      better, _ = judge(task, candidate, profile)
      require(better["status"] == "pass", "Failed independent proposal")
      if better["quality"]["value"] < ceiling:
        ceiling = better["quality"]["value"]
        reference = candidate
    lower = max(lower, hard["quality"]["lower_bound"])
  else:
    ceiling = hard["quality"]["value"]
    lower = grade["bound"]
    method = load(task / "tests/certificate.json")["method"]
  require(0 < lower <= ceiling, "Invalid objective bounds")
  return dict(
    lower=lower,
    method=method,
    best_verified=ceiling,
    feasible=fingerprint(reference),
    packaged=hard["quality"]["value"],
    certified=grade is not None,
  )


def shortcut(public):
  frame = public["study"]
  observed = public["observed"]
  if public["kind"] == "fixture":
    sites = observed["sites"]
    limit = frame["frame_limit"]
    yield "cyclic", dict(plan=[i % limit for i in range(len(sites))])
    yield "latin", dict(plan=[(r + c) % limit for r, c in sites])
  elif public["kind"] == "diagnose":
    yield "all_tests", dict(plan=list(range(len(frame["probes"]))))
  elif public["kind"] == "recovery":
    yield "buy_all", dict(plan=[[frame["max_per_type"]] * len(observed["equipment"])])


def reuse_report(home, expected):
  root = home / "prior"
  path = root / "report.json"
  require(file_digest(path) == expected, "Prior model unpinned")
  summary = load(path)
  policy = load(root / "policy.json")
  require(
    summary["policy"] == file_digest(root / "policy.json")
    and policy == fixed.settings(home)[0]
    and model.runner.active.fingerprint(policy) == POLICY,
    "Prior program drift",
  )
  return summary["entries"]


def old_design(home, packet, name, entry):
  seed = load(home / "prior/policy.json")["seeds"][entry["family"]]
  require(
    packet["observation"] == entry["observation"]
    and packet["contract"] == entry["contract"]
    and seed["signature"] == packet["signature"],
    "Prior input drift",
  )
  path = home / "prior" / name / "design.json"
  if packet["status"] == "action_error":
    require(not path.exists(), "Invalid candidate")
    return None
  require(file_digest(path) == packet["candidate"], "Changed fixed design")
  return load(path)


def tally(rows):
  summaries = defaultdict(Counter)
  for r in rows:
    for name, trial in r["outcomes"].items():
      for section in (name, name + "/" + r["family"], name + ("/novel" if r["novel"] else "/repeated")):
        counts = summaries[section]
        counts["n"] += 1
        counts[trial["status"]] += 1
        if trial["status"] == "pass":
          value = trial["value"]
          known = r["objective"]
          require(value >= known["lower"], "Counterexample to bound")
          counts["strict_improvement_available"] += int(known["best_verified"] < value)
          counts["met_independent_bound"] += int(known["lower"] == value)
          counts["better_than_packaged"] += int(value < known["packaged"])
          counts["worse_than_packaged"] += int(value > known["packaged"])
          if trial["certified"]:
            counts["official_certificate"] += 1
            counts["certified_optimum"] += int(trial["certified"]["at_bound"])
  return {k: dict(v) for k, v in summaries.items()}


def run(home, pin):
  reused = reuse_report(home, pin)
  records = {}
  for key, batch in sources(home).items():
    for name, entry in batch["tasks"].items():
      task = home / "first/run/work" / batch["root"] / "tasks" / name
      profile = load(task / "tests/contract.json")
      public, _, _ = model.runner.binding(task)
      trial = reused[name]
      actions = dict(shortcut(public))
      actions["prior"] = old_design(home, trial, name, entry)
      scores = {k: compact(*judge(task, p, profile)) for k, p in actions.items()}
      records[name] = dict(
        contract=profile["digest"],
        family=entry["family"],
        novel=entry["novel"],
        fixed_status=trial["status"],
        objective=metric(task, profile),
        outcomes=scores,
      )
      if len(records) % 20 == 0:
        print(len(records), flush=True)
  require(records.keys() == reused.keys(), "Missing program")
  result = dict(
    format="texsys.portfolio.shortcut/1",
    source=jobs.TRIAL,
    fixed=pin,
    engine={
      p.name: file_digest(p)
      for p in (Path(__file__), Path(quality.__file__), Path(observations.__file__), HERE / "transfer.md")
    },
    records=records,
    summary=tally(records.values()),
  )
  target = home / "shortcuts.json"
  if target.exists():
    require(load(target) == result, "Changed conclusion")
  else:
    put(target, result)
  print(file_digest(target), {k: v for k, v in result["summary"].items() if "/" not in k})


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("pin")
  a = p.parse_args()
  run(a.home.resolve(), a.pin)
