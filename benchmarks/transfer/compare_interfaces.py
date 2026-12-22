"""Audit direct, programme-writing and prior program reuse separately. No new questions or reward changes."""

from __future__ import annotations

from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
import re
from publish import HERE, fingerprint, require, load, put, file_digest
from audit import controls
from adjudicate import check_case
from observations import reconcile
from transfer_analysis import summarize
from texsys.environments.verify import evaluate


FROZEN = HERE / "evidence/transfer-6"


def review(base, source, entry, assignment, proof):
  name = entry["task"]
  turns = entry["turns"]
  decisions = []
  for i, action in enumerate(turns, 1):
    folder = source / name / str(i)
    if action.get("status") == "protocol":
      require(not (folder / "design.json").exists(), "Unrecorded submission")
      decisions.append("protocol")
      continue
    record = check_case(assignment["recipe"], folder, action)
    require(record["classification"] not in ("false_accept", "false_reject"), "Action disagreement")
    raw = (folder / "design.json").read_bytes()
    observed = evaluate(assignment, raw)
    require(observed["digest"] == load(folder / "checks.json")["digest"], "Replayed action differs")
    if observed["issue"] is None:
      reconcile(assignment["recipe"], load(folder / "design.json"), observed)
    if observed["reward"]:
      require(proof["lower"] <= record["truth"], "Violates published lower bound")
    decisions.append(record["classification"])
  submitted = entry.get("submission")
  last = turns[submitted - 1] if submitted else {}
  if submitted:
    current = load(source / name / str(submitted) / "checks.json")
    require(current["reward"] == entry["reward"], "Decision drift")
    cost = (current["quality"] or {}).get("value")
  else:
    require(not entry["reward"], "No recorded action")
    cost = None
  return dict(
    outcome=last.get("status", "no_action"),
    reward=entry["reward"],
    objective=cost,
    optimal=cost == proof["lower"],
    ai_turns=len(turns),
    protocol=decisions.count("protocol"),
    accepted=decisions.count("valid"),
    invalid=decisions.count("invalid"),
    decisions=decisions,
    actions=len(turns) - decisions.count("protocol"),
    budget=sum(t.get("finish") == "length" for t in turns),
    failure=last.get("issue"),
    rules=sorted(set(last.get("rules", []))),
    errors=[re.sub(r"\d+", "#", str(t.get("error", "")))[:120] for t in turns if t.get("status") == "protocol"],
    input=sum(t["usage"]["prompt_tokens"] for t in turns),
    output=sum(t["usage"]["completion_tokens"] for t in turns),
    seconds=entry["seconds"],
    candidate=last.get("candidate"),
  )


def track(root, t, suffix, index, bounds, algorithms):
  dataset = root / "release6" / t
  all_rows = {}
  pins = {}
  prior = {}
  for key, source in [("direct", root / ("tf-model-6" + suffix)), ("program", root / ("tf-program-6" + suffix))]:
    _, run, _ = controls(dataset, source)
    if key == "direct":
      recorded = run
    else:
      require(
        run["control"] == pins["direct"]
        and all(recorded[n] == run[n] for n in ("model", "manifest", "temperature", "max_turns", "max_tokens")),
        "Paired run mismatch",
      )
    pins[key] = file_digest(source / "run.json")
    for result in run["results"]:
      name = result["task"]
      task = dataset / "tasks" / name
      assignment = load(task / "tests/contract.json")
      public = load(task / "environment/public/record.json")
      identifier = public["code"] + "/" + assignment["variant"]
      proof = bounds[identifier]
      solution = algorithms[identifier]
      require(
        index[identifier]["first"]
        and index[identifier]["track"] == t
        and assignment["digest"] == index[identifier]["contract"] == proof["contract"] == solution["contract"],
        "Wrong task identity",
      )
      original = {k: result[k] for k in ("record", "instruction", "task", "kind", "domain")}
      require(prior.setdefault(identifier, original) == original, "Pairing drift")
      row = all_rows.setdefault(
        identifier,
        dict(
          group=index[identifier]["group"],
          kind=result["kind"],
          track=t,
          budget=public["resources"],
          lower=proof["lower"],
          reuse=dict(
            outcome=solution["status"],
            objective=solution.get("objective"),
            reward=int(solution["status"] == "pass"),
            optimal=solution.get("objective") == proof["lower"],
          ),
        ),
      )
      row[key] = review(dataset, source, result, assignment, proof)
  return all_rows, pins


def summary(values):
  items = list(values)
  out = dict(tasks=len(items))
  for label in ("direct", "program", "reuse"):
    v = [row[label] for row in items]
    meta = dict(
      counts=dict(Counter(x["outcome"] for x in v)),
      passed=sum(x["reward"] for x in v),
      optimal=sum(x["optimal"] for x in v),
    )
    if label != "reuse":
      meta.update(
        {
          k: round(sum(x[k] for x in v), 3)
          for k in ("ai_turns", "protocol", "budget", "actions", "accepted", "invalid", "input", "output", "seconds")
        }
      )
      meta["reasons"] = dict(Counter(r for x in v for r in x["rules"]))
    out[label] = meta
  measures = Counter(str(i["direct"]["reward"]) + "→" + str(i["program"]["reward"]) for i in items)
  out["paired"] = dict(measures)
  return out


def main(root):
  sources = load(FROZEN / "index.json")
  index = sources["examples"]
  require(fingerprint(sources) == load(FROZEN / "dataset.json")["index"], "Registry mismatch")
  proofs = load(FROZEN / "quality.json")["tasks"]
  programs = load(FROZEN / "program-transfer.json")
  old = load(HERE / "evidence/transfer-5/program-transfer-seal.json")
  require(programs["seeds"] == old["seeds"] and programs["runner"] == old["runner"], "Learned programme changed")
  algorithms = programs["tasks"]
  families = defaultdict(list)
  trials = {}
  runs = {}
  for t, post in [("primary", ""), ("diagnostics", "d")]:
    rows, pins = track(root, t, post, index, proofs, algorithms)
    trials.update(rows)
    runs[t] = pins
    for row in rows.values():
      condition = "holdout" if row["group"] in ("N", "V60", "V61") else "development"
      for group in ["all", t, condition, condition + "-" + t, row["kind"], row["group"]]:
        families[group].append(row)
  require(set(trials) == {k for k, v in index.items() if v["first"]}, "Missing new task")
  classes = defaultdict(Counter)
  problems = defaultdict(Counter)
  for k, v in index.items():
    alg = algorithms[k]
    require(alg["contract"] == v["contract"] == proofs[k]["contract"], "Foreign candidate")
    classes[v["representative"]][alg["status"]] += 1
    if alg["status"] != "pass":
      problems[v["representative"]].update(alg.get("failed") or [alg["status"]])
  fixed = {k: dict(c) for k, c in classes.items() if len(c) > 1}
  base = {
    "unmerged": list(index),
    "new": list(trials),
    "aliases": sorted(index.keys() - trials.keys()),
    "external": [k for k, entry in trials.items() if entry["group"] in ("N", "V60", "V61")],
  }
  report = dict(
    format="texsys.transfer.interfaces/1",
    tool=file_digest(Path(__file__)),
    pins=runs,
    exclusions=0,
    metrics={k: summary(v) for k, v in families.items()},
    results=trials,
    algorithms={k: summarize(keys, algorithms, proofs) for k, keys in base.items()},
    failed_classes={k: dict(v) for k, v in problems.items()},
    changed_in_class=fixed,
  )
  print({n: r["paired"] for n, r in report["metrics"].items() if n in ("primary", "diagnostics", "holdout")})
  return report


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("root", type=Path)
  p.add_argument("output", type=Path)
  a = p.parse_args()
  doc = main(a.root)
  put(a.output, doc)
