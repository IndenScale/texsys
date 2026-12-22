"""Verify earlier fixed-choice diagnostics against original sealed replies and untouched decisions."""

from collections import defaultdict
from pathlib import Path
import sys

from trials import digest, canonical, demand, identity

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "partial_design"))
import outcome  # noqa:E402

METHOD = "sha256:74527d24ba45890f330917a96b391e53e08b6c215ed1a34adb78c1fb49b3ed1b"
SOURCES = [
  ["declared", "declared", "transfer-37/tiers/declared", ["dev", "first", "second"]],
  ["clearance", "clearance", "transfer-35/cuts", ["dev", "first", "second"]],
  ["paired", "paired", "transfer-37/tiers/paired", ["dev", "second"]],
  ["registered", "paired", "transfer-37/release", ["dev", "second"]],
  ["joint", "joint", "transfer-39/release", ["dev"]],
]
MODES = ("direct", "program")


def validate_task(task, prior, actions):
  picks = task["bank"]
  for token, r in picks.items():
    fixed = r["fixed"]
    demand(
      type(fixed) is list and fixed and all(type(v) is int for v in fixed) and digest(canonical(fixed)) == token,
      "Replaced fixed value",
    )
    if r["status"] == "indeterminate":
      demand(bool(r["reason"]), "Unexplained indeterminacy")
      continue
    if r["status"] == "infeasible":
      demand(r["conditional"] is None and r["plan"] is None, "Improper design")
      continue
    demand(
      identity(r["decision"])
      and identity(r["merit"])
      and r["status"] in ("pass", "fail")
      and r["plan"]["plan"][: len(fixed)] == fixed
      and (r["conditional"] is not None) == (r["status"] == "pass") == bool(r["rewards"]["reward"]),
      "Inconsistent partial decision",
    )
  demand(picks[task["controls"]["oracle"]]["rewards"]["at_bound"], "Lost optimum")
  for k in ("observation", "certificate", "contract"):
    identity(task[k])
  count = 0
  for mode in MODES:
    trace = task["episodes"][mode]
    recorded = prior[mode]
    demand(
      len(trace) == len(recorded["history"])
      and 1 <= len(trace) <= 3
      and (trace[-1]["status"] == "pass") == bool(recorded["rewards"]["reward"]),
      "Changed original outcome",
    )
    for i, (e, move) in enumerate(zip(trace, recorded["history"], strict=True), 1):
      t = actions[mode, i]
      demand(
        e["index"] == i
        and e["status"] == move["status"] == t["status"]
        and e["response"] == t["response"]
        and e["finish"] == move["finish"]
        and (e["attempt"] is None or e["attempt"] in picks),
        "Missing historical event",
      )
      if e["status"] == "protocol":
        demand(e["attempt"] is None and "original" not in e, "Unsubmitted choice inferred")
      else:
        demand(
          e["original"] == move["decision"]
          and e["reward"] == move["rewards"]["reward"]
          and e["optimal"] == move["rewards"]["at_bound"],
          "Historical reward drift",
        )
      count += 1
  demand(count == len(actions), "Different action population")


def report(index):
  policy = index.read("transfer-41/policy.json", METHOD)
  demand(digest(Path(outcome.__file__).read_bytes()) == policy["code"]["outcome.py"], "Unregistered aggregation")
  panels = []
  blocks = defaultdict(dict)
  for tag, scope, path, phases in SOURCES:
    for phase in phases:
      rel = f"transfer-41/{tag}/{phase}.json"
      obj = index.read(rel)
      demand(obj["method"] == METHOD and obj["phase"] == phase and obj["scope"] == scope, "Mixed experiment")
      base = path + "/trial-" + phase + "/"
      audit = index.read(base + "audit/review.json", obj["audit"])
      raw = index.read(base + "responses.json", obj["responses"])
      demand(audit["protocol"] == obj["protocol"], "Changed original contract")
      actions = audit["groups"][phase]["actions"]
      messages = defaultdict(dict)
      for msg in raw["requests"]:
        key = (msg["role"], msg["index"])
        records = messages[msg["task"]]
        demand(key not in records, "Repeated response")
        records[key] = msg
      expected = obj["tasks"]
      demand(messages.keys() == expected.keys() == actions.keys(), "Unpaired record")
      for k, item in expected.items():
        validate_task(item, actions[k], messages[k])
        blocks[tag][phase, k] = item
      count = outcome.summary(expected)
      demand(count == obj["summary"], "Wrong conditional summary")
      panels.append(dict(track=tag, phase=phase, source=rel, **count))
  merged = {(n, *k): v for n, g in blocks.items() for k, v in g.items()}
  return dict(
    method=METHOD,
    model=policy["model"],
    panels=panels,
    by_scope={k: outcome.summary(t) for k, t in blocks.items()},
    total=outcome.summary(merged),
  )
