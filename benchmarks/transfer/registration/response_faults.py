"""Challenge all committed controls and submissions using explicit contact faults, without executing any answer."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
from registered_inputs import study, check, file_sha, PHASES, fingerprint, seal  # noqa:E402
import frozen_replies as replies  # noqa:E402
from frozen_replies import bounded_plan  # noqa:E402

METHODS = dict(
  registered="sha256:f7a506e2f62f95042397cdfa19ec26679e0c003362548531300709ea605fea18",
  paired="sha256:0ce6031946cbe21e06a8d55df1495dcb9cdcd1ed16adaa20967e0530f4f261b8",
  declared="sha256:67809dfd30ce00dd039a6dd68b8f08b74c46b1bc926593e76ad3e8525b7f2eed",
)


def verify(folder, scope, phase, audit, responses):
  trace = {}
  totals = defaultdict(Counter)
  events = defaultdict(Counter)
  examples = {}
  mismatches = []
  for key, profile, cert, prior, channels in replies.records(folder, phase, study, METHODS[scope], audit, responses):
    rule = profile["recipe"]
    _, ticket, choices = study.indexed.solve(rule)
    check(fingerprint(ticket) == fingerprint(cert["proof"]), "Wrong optimum")
    local = defaultdict(Counter)
    sequence = []

    def assess(label, move, explicit=True, old=None):
      hard, quality = study.indexed.judge(profile, cert, move)
      alt = study.faults.simulate(rule["observed"], move, full=explicit)
      check(not old or old == hard["digest"], "Inconsistent original judgement")
      passed = hard["reward"]
      c = local[label]
      c["tested"] += 1
      c["accepted"] += passed
      c["optimal"] += quality["rewards"]["at_bound"]
      if passed != int(alt["admitted"]) or (passed and alt["cost"] != hard["quality"]["value"]):
        mismatches.append(dict(task=key, role=label, move=move, report=hard, simulated=alt))
      layouts = alt.get("layouts", [])
      if explicit and layouts:
        for layout in layouts:
          for code in ("opens", "transpositions", "missed_opens", "collisions"):
            c[code] += layout["faults"][code]
        shortcut = None
        if label == "hidden_swap" and all(v["strokes"] + v["changes"] <= v["limit"] for v in layouts):
          shortcut = "time_only"
        if label == "oscillate" and all(v["identifiable"] and v["strokes"] <= v["limit"] for v in layouts):
          shortcut = "no_change_cost"
        if shortcut and not passed:
          c[shortcut] += 1
          examples.setdefault(shortcut, dict(task=key, design=move, proof=alt, rejection=hard["digest"]))
      sequence.append([label, hard["digest"], fingerprint(alt)])
      return hard

    assess("reference", choices["reference"], old=prior["oracle"]["decision"])
    assess("alternative", choices["alternative"])
    for role in ("common", "greedy", "rigid", "constant"):
      assess(role, prior[role]["choice"], old=prior[role]["decision"])
    recovered = {}
    for mode, answers in channels.items():
      t = events[mode]
      seen = []
      t["tasks"] += 1
      t["passed"] += int(prior[mode]["status"] == "pass")
      for msg in answers:
        turn = msg["turn"]
        t["attempts"] += 1
        t[turn["status"]] += 1
        t["finish_" + str(turn["finish"])] += 1
        if turn["status"] == "protocol":
          pick = bounded_plan(msg["raw"], nested=True)
          if pick is None:
            continue
          grade = assess(mode + "_terminal", pick)
          seen.append(
            dict(turn=turn["index"], response=turn["response"], grade=grade["digest"], status=grade["status"])
          )
          t["terminal"] += 1
          t["terminal_pass"] += grade["reward"]
          continue
        grade = assess(mode, msg["submitted"], old=msg["expected"])
        check(grade["status"] == turn["status"] and grade["reward"] == turn["reward"], "Move changed")
        for rule_name in {q["rule"] for q in grade["checks"] if q["status"] != "pass"}:
          t[rule_name] += 1
        if grade.get("issue"):
          t["invalid_" + grade["issue"]] += 1
      t["recovered"] += int(prior[mode]["status"] != "pass" and any(v["status"] == "pass" for v in seen))
      recovered[mode] = seen
    for case, move in study.faults.perturb(dict(choices=choices)):
      assess(case, move, case not in {"omit_one", "flip_detent", "copy_program"})
    for label in ("x", "y"):
      plan = choices["reference"]["plan"].copy()
      plan[int(label == "y")] += 1
      assess("move_" + label, dict(plan=plan))
    for tag, values in local.items():
      totals[tag].update(values)
    trace[key] = dict(actions=fingerprint(sequence), counts=dict(local), recovered=recovered)
  report = dict(
    format="texsys.keyboard.replies/1",
    scope=scope,
    phase=phase,
    audit=audit,
    responses=responses,
    method=METHODS[scope],
    sources={
      p.name: file_sha(p)
      for p in [Path(__file__), Path(replies.__file__), Path(study.faults.__file__), HERE / "trials.md"]
    },
    totals=dict(totals),
    transcripts=dict(events),
    examples=examples,
    records=trace,
    disagreements=mismatches,
  )
  proof = seal(folder / "response-faults.json", report)
  print(proof, dict(events), len(trace), len(mismatches), flush=True)
  check(not mismatches and trace, "Missing or conflicting independent evidence")


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("folder", type=Path)
  p.add_argument("scope", choices=METHODS)
  p.add_argument("phase", choices=PHASES)
  p.add_argument("audit")
  p.add_argument("responses")
  a = p.parse_args()
  verify(a.folder.resolve(), a.scope, a.phase, a.audit, a.responses)
