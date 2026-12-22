"""Verify membership, per-turn replay and per-task quality totals before including any newer model series."""

from __future__ import annotations
from collections import Counter
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from trials import demand, identity, bit  # noqa:E402


def model(index, folder, phase, units, policy, novel):
  assigned = {k for k, v in units.items() if v["representative"] == k}
  demand(
    assigned == {v["representative"] for v in units.values()}
    and len(assigned) == len({v["form"] for v in units.values()}),
    "Repeated representatives",
  )
  for name, row in units.items():
    rep = row["representative"]
    demand(identity(row["form"]) == units[rep]["form"], "Mismatched representative")
    identity(row["observation"])
    identity(row["contract"])
  input_name = folder + "/input.json"
  received = index.inputs[input_name]
  review = folder + "/audit/review.json"
  responses = folder + "/responses.json"
  for name in (review, responses):
    if not (index.root / name).is_file():
      index.missing.append(name)
      return None
  scores = index.read(review)
  turns = index.read(responses)
  demand(
    scores["inputs"] == received and scores["protocol"] == policy and turns["input"] == index.inputs[review],
    "Broken study references",
  )
  actions = scores["groups"][phase]["actions"]
  details = turns["details"]
  demand(details.keys() == actions.keys() == assigned and novel <= assigned, "Scored cohort mismatch")
  totals = {}
  for name, stats in scores["results"][phase]["summary"].items():
    accepted = best = 0
    novel_ok = novel_best = 0
    earned = []
    states = Counter()
    raw = Counter()
    for k, sample in actions.items():
      choice = sample[name]
      states[choice["status"]] += 1
      reward = bit(choice["rewards"]["reward"])
      at = bit(choice["rewards"]["at_bound"])
      demand(at <= reward and (choice["status"] == "pass") == bool(reward), "Improper quality eligibility")
      identity(choice["decision"])
      if reward:
        value = choice["value"]
        quality = choice["rewards"]["efficiency"]
        bound = sample["oracle"]["value"]
        demand(
          0 < bound <= value and at == int(bound == value) and abs(quality - bound / value) < 1e-12, "Quality drift"
        )
        earned.append(quality)
      else:
        demand(choice["value"] is None and choice["rewards"]["efficiency"] == 0, "Ineligible objective")
      accepted += reward
      best += at
      novel_ok += reward * int(k in novel)
      novel_best += at * int(k in novel)
      if name not in {"direct", "program"}:
        continue
      demand(details[k]["form"] == units[k]["form"], "Changed replay assignment")
      history = details[k]["roles"][name]
      prior = choice["history"]
      demand(1 <= len(history) == len(prior) <= 3, "Invalid model trial length")
      raw["calls"] += len(history)
      seen = set()
      for i, (row, source) in enumerate(zip(history, prior, strict=True), 1):
        demand(row["ordinal"] == i and row["stage"] == source["status"], "Step order changed")
        raw["truncated"] += source["finish"] == "length"
        if row["stage"] == "protocol":
          raw["protocol"] += 1
          continue
        demand(
          row["decision"] == identity(source["decision"])
          and row["valid"] is (source["status"] == "pass")
          and row.get("value") == source["value"]
          and not (row["valid"] and row["exposed"]),
          "Independent calculation differs",
        )
        raw["judged"] += 1
        raw["weak_pass"] += bool(row["exposed"])
        raw["repeated"] += row["candidate"] in seen
        raw.update("weakened_" + key for key in row["exposed"])
        raw.update("failed_" + key for key in row["why"])
        seen.add(row["candidate"])
      raw["no_design"] += not seen
      raw["improved"] += reward * any(row["stage"] == "fail" for row in history)
      demand(reward == int(history[-1]["stage"] == "pass"), "Trial outcome changed")
    demand(
      (accepted, best, len(actions), dict(states))
      == (stats["passed"], stats["optimal"], stats["n"], stats["decisions"]),
      "Role tally drift",
    )
    if raw:
      demand(all(turns["account"][name].get(k, 0) == v for k, v in raw.items()), "Step tally drift")
    totals[name] = dict(
      tasks=len(actions),
      passed=accepted,
      optimal=best,
      new=len(novel),
      new_pass=novel_ok,
      new_optimal=novel_best,
      mean_efficiency=sum(earned) / len(actions),
      statuses=states,
      attempts=raw,
    )
  expected = {"oracle", "constant", "nop", "direct", "program"}
  demand(
    expected <= totals.keys() and totals["oracle"]["optimal"] == len(assigned) and totals["nop"]["passed"] == 0,
    "Missing controls",
  )
  return totals
