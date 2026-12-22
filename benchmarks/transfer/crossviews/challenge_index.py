"""Audit every released model move and attack two incomplete interpretations of the keyboard program."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
from collections import Counter, defaultdict
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import pilot  # noqa:E402
from pilot import indexed, ledger, check, save, paired, file_sha  # noqa:E402
import fixture_faults as faults  # noqa:E402
from enrollment import fingerprint  # noqa:E402


def verify(home, step, pair, trial, stamp):
  reg, root, packets, tier, links = pilot.prepare(home, step, pair, trial)
  review = root / "audit/review.json"
  check(file_sha(review) == stamp, "Missing attested trial")
  data = ledger(review)
  check(data["inputs"] == trial and data["protocol"] == pilot.POLICY, "Wrong study")
  results = data["groups"][step]["actions"]
  run = root / "model" / step
  raw = paired.verified(tier, run, reg["protocol"]["controls"], links)
  check(packets.keys() == results.keys(), "Missing actions")
  groups = defaultdict(Counter)
  inputs = defaultdict(Counter)
  cases = {}
  mismatches = []
  shortcuts = {}
  for name, packet in sorted(packets.items()):
    profile = packet["profile"]
    observation = profile["recipe"]["observed"]
    rows = []
    counts = defaultdict(Counter)

    def evaluate(tag, design, full=True, expected=None):
      hard, score = indexed.judge(profile, packet["certificate"], design)
      independent = faults.simulate(observation, design, full=full)
      if expected:
        check(expected == hard["digest"], "Original decision mismatch")
      key = counts[tag]
      key["tested"] += 1
      key["accepted"] += hard["reward"]
      key["optimal"] += score["rewards"]["at_bound"]
      key["inhypothesis" if independent["admitted"] else "outside"] += 1
      if hard["reward"] != int(independent["admitted"]) or (
        hard["reward"] and hard["quality"]["value"] != independent["cost"]
      ):
        mismatches.append(dict(name=name, tag=tag, choice=design, decision=hard, independent=independent))
      records = independent.get("layouts", [])
      if full:
        for row in records:
          loss = row["faults"]
          for k in ("opens", "transpositions", "collisions", "missed_opens"):
            key[k] += loss[k]
        if tag == "hidden_swap" and records and all(v["strokes"] + v["changes"] <= v["limit"] for v in records):
          key["bad_pass_if_only_budget"] += int(not hard["reward"])
          if not hard["reward"]:
            shortcuts.setdefault(tag, dict(task=name, design=design, independent=independent, issued=hard["digest"]))
        if tag == "oscillate" and records and all(v["identifiable"] and v["strokes"] <= v["limit"] for v in records):
          key["bad_pass_if_free_switching"] += int(not hard["reward"])
          if not hard["reward"]:
            shortcuts.setdefault(tag, dict(task=name, design=design, independent=independent, issued=hard["digest"]))
      rows.append([tag, hard["digest"], fingerprint(independent)])
      return hard

    for tag in ("reference", "alternative"):
      evaluate(tag, packet["choices"][tag])
    for tag in ("rigid", "common", "greedy", "constant"):
      item = results[name][tag]
      evaluate(tag, item["choice"], expected=item["decision"])
    for slot in paired.SLOTS:
      stats = inputs[slot]
      sample = raw[slot][name]
      valid = 0
      for turn in sample["turns"]:
        stats["attempts"] += 1
        stats["finish_" + str(turn.get("finish"))] += 1
        here = run / slot / name / str(turn["index"])
        if turn["status"] == "protocol":
          check(not turn["reward"], "Broken action rewarded")
          stats["protocol"] += 1
          stats["syntax"] += int(str(turn.get("error")).startswith("SyntaxError"))
          continue
        valid += 1
        move = ledger(here / "design.json")
        decision = ledger(here / "authoritative.json")
        hard = evaluate(slot, move, expected=decision["digest"])
        check(turn["status"] == hard["status"] and turn["reward"] == hard["reward"], "Turn mismatch")
        for k in {c["rule"] for c in hard["checks"] if c["status"] != "pass"}:
          stats[k] += 1
        if hard.get("issue"):
          stats["invalid_" + hard["issue"]] += 1
      stats["none"] += int(valid == 0)
      stats["products"] += 1
    for tag, move in faults.perturb(packet):
      evaluate(tag, move, full=tag not in ("omit_one", "flip_detent", "copy_program"))
    for tag, items in counts.items():
      groups[tag].update(items)
    cases[name] = dict(trace=fingerprint(rows), counts=dict(counts))
    if len(cases) % 10 == 0:
      print(step, len(cases), len(mismatches), flush=True)
  check(
    file_sha(review) == stamp and paired.verified(tier, run, reg["protocol"]["controls"], links) == raw, "Trial changed"
  )
  report = dict(
    format="texsys.ideal_fault_replay/1",
    study=pair,
    audit=stamp,
    experiment=trial,
    phase=step,
    script=file_sha(Path(__file__)),
    simulation=file_sha(Path(faults.__file__)),
    totals=dict(groups),
    model=dict(inputs),
    mismatches=mismatches,
    cases=cases,
    examples=shortcuts,
  )
  pin = save(root / "faults.json", report)
  print(
    pin,
    step,
    len(cases),
    len(mismatches),
    dict(groups["reference"]),
    dict(groups["hidden_swap"]),
    dict(groups["oscillate"]),
    flush=True,
  )
  check(not mismatches, "Independent blind replay has counterexamples")


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("step", choices=("first", "second"))
  for k in ("pair", "trial", "audit"):
    p.add_argument("--" + k, required=True)
  a = p.parse_args()
  verify(a.home.resolve(), a.step, a.pair, a.trial, a.audit)
