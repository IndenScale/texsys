"""Link each answer to a sealed public packet, challenge both scorer copies, and build isolated replay inputs."""

from __future__ import annotations
import shutil

from audit import controls, check
from enriched import prepare
from harbor_pack import inventory
from texsys.evidence import canonical_json_digest as fingerprint, file_digest as file_sha
from texsys.strict_json import load


def tagged(hard, merit):
  return dict(
    status=hard["status"],
    decision=hard["digest"],
    merit=merit["digest"],
    rewards=merit["rewards"],
    value=merit["value"],
    gap=merit["gap"],
    issue=hard["issue"],
    failed=sorted({row["rule"] for row in hard["checks"] if row["status"] != "pass"}),
  )


def submission(check_one, task, profile, cert, entry, source):
  history = []
  chosen = None
  ordinal = entry.get("submission")
  if ordinal is not None:
    check(type(ordinal) is int and 1 <= ordinal <= len(entry["turns"]), "Invalid submission")
  for i, t in enumerate(entry["turns"], 1):
    part = source / task.name / str(i)
    check(t["index"] == i, "Invalid step")
    if t["status"] == "protocol":
      check(not (part / "design.json").exists() and ordinal != i, "Unsubmitted answer")
      history.append(dict(status="protocol", reason=t["error"][:140], finish=t["finish"]))
      continue
    item = load(part / "design.json")
    hard, merit = check_one(profile, cert, item)
    check(
      fingerprint(dict(hard, issues=[row for row in hard["checks"] if row["status"] != "pass"]))
      == fingerprint(load(part / "checks.json"))
      and t["candidate"] == hard["candidate"]
      and hard["status"] == t["status"]
      and hard["reward"] == t["reward"],
      "Prior hard judgement drift",
    )
    history.append(dict(**tagged(hard, merit), finish=t["finish"]))
    if ordinal == i:
      chosen = item
  hard, merit = check_one(profile, cert, chosen)
  check(
    ordinal == max((i for i, state in enumerate(history, 1) if state["status"] != "protocol"), default=None)
    and hard["reward"] == entry["reward"],
    "Lost submission",
  )
  return (
    chosen,
    hard,
    merit,
    dict(
      history=history,
      original_index=ordinal,
      seconds=entry["seconds"],
      prompt_tokens=sum(t["usage"]["prompt_tokens"] for t in entry["turns"]),
      completion_tokens=sum(t["usage"]["completion_tokens"] for t in entry["turns"]),
    ),
  )


def traces(location, group, tier, policy):
  prior, meta = {}, {}
  for kind, run in [("direct", "direct"), ("program", "code")]:
    base = location / (group + "-" + run)
    _, model, _ = controls(tier, base)
    check(
      all(model[key] == policy[key] for key in ("max_tokens", "temperature", "max_turns"))
      and model["model"] == policy["id"],
      "Changed model or inference budget",
    )
    check(all(1 <= len(r["turns"]) <= policy["max_turns"] for r in model["results"]), "Invalid model history")
    prior[kind] = (base, {r["task"]: r for r in model["results"]})
    meta[kind] = dict(trace=file_sha(base / "run.json"), source=model["manifest"], model=model["model"])
    if kind == "program":
      independent = load(base / "independent.json")
      check(
        model["control"] == meta["direct"]["trace"] and independent["run"] == meta[kind]["trace"], "Invalid paired run"
      )
      meta[kind].update(adapter=independent["adapter"], image=model["image"], instrument=model["instrument"])
  return prior, meta


def cohort(location, out, group, source, policy, packets, check_one, strategies, proof):
  tier = out / "harbor" / group / "primary"
  shutil.copytree(source, tier)
  check(inventory(tier) == inventory(source), "Changed public or private packet")
  qa = load(tier / "qa.json")["results"]
  check(packets.keys() == qa.keys(), "Wrong task collection")
  prior, meta = traces(location, group, tier, policy)
  meta["constant"] = proof
  records = {k: {} for k in meta}
  reports = {k: {} for k in meta}
  actions = {}
  probes = []
  for key, case in sorted(qa.items()):
    task = tier / "tasks" / key
    bundle = packets[key]
    profile = load(task / "tests/contract.json")
    cert = load(task / "tests/certificate.json")
    check(
      profile == bundle["profile"] == load(task / "environment/public/contract.json")
      and cert == bundle["certificate"]
      and bundle["name"] == key
      and bundle["controls"] == case["controls"]
      and bundle["choices"].keys() == case["controls"].keys()
      and bundle["record"] == load(task / "environment/public/record.json"),
      "Task binding drift",
    )
    details = {}
    for control, candidate in bundle["choices"].items():
      decision, merit = check_one(profile, cert, candidate)
      check(
        decision["digest"] == case["controls"][control]["digest"] and merit == bundle["grades"][control],
        "Changed evaluation",
      )
      facts = tagged(decision, merit)
      if control in ("reference", "absent"):
        details["oracle" if control == "reference" else "nop"] = facts
      for public in (True, False):
        probes.append((task, public, control, dict(facts, candidate=candidate)))
    fixed = strategies(profile["recipe"])
    check(set(fixed).isdisjoint({"oracle", "nop", *prior}) and "constant" in fixed, "Overlapping policies")
    for kind in [*fixed, *prior]:
      if kind in fixed:
        candidate = fixed[kind]
        hard, merit = check_one(profile, cert, candidate)
        trace = {"choice": candidate}
      else:
        base, src = prior[kind]
        candidate, hard, merit, trace = submission(check_one, task, profile, cert, src[key], base)
      details[kind] = dict(**tagged(hard, merit), **trace)
      if kind in meta:
        records[kind][key] = candidate
        reports[kind][key] = hard
      probes.append((task, False, kind, dict(details[kind], candidate=candidate)))
    actions[key] = details
  replays = {
    kind: prepare(out / "trials" / group / kind / "trace", tier, kind, records[kind], reports[kind], meta[kind])
    for kind in records
  }
  return dict(dataset=fingerprint(inventory(tier)), replays=replays, actions=actions, parents=meta), probes
