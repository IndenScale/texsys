"""Counterfactual data-only adapter. Only one explicit final JSON plan, never code, never repairs."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import json
import sys
import re

LAB = Path(__file__).resolve().parent
sys.path.insert(0, str(LAB))
import request_replay as replay  # noqa:E402
from request_replay import require, read, sign, base, file_digest  # noqa:E402
import paired_resource  # noqa:E402


def terminal(raw):
  # The sole explicit plan object must occupy the final nonblank line.
  # No searches for a valid subplan, truncation, conversion or decision-dependent fallback.
  if type(raw) is not str or not 0 < len(raw.encode()) <= 32768:
    return None
  data = raw.strip()
  if not data or data.count("{") != 1 or data.count("}") != 1 or "\x00" in data:
    return None
  before, _, tail = data.rpartition("\n")
  if not re.fullmatch(
    r'\s*\{\s*"plan"\s*:\s*\[\s*-?[0-9]+(?:\s*,\s*-?[0-9]+){0,63}\s*\]\s*\}\s*', tail, flags=re.ASCII
  ):
    return None
  if any(k in before for k in ["\x60\x60\x60", "~~~", "def design(", "<tool_call>"]):
    return None
  try:
    parsed = json.loads(tail, object_pairs_hook=base.unique)
  except ValueError:
    return None
  if not all(type(v) is int and abs(v) < 2**53 for v in parsed["plan"]):
    return None
  return parsed


def rescore(design, profile, study):
  lib = study.traced.lib
  report = lib.qualified.judge(profile, study.kernel, lib.encode(design))
  cost = study.proof.calculate(profile["recipe"], design)
  require(
    report["reward"] == int(cost is not None) and (report["quality"]["value"] if report["quality"] else None) == cost,
    "Data-only decision disagreement",
  )
  return dict(
    design=design,
    status=report["status"],
    verdict=lib.fingerprint(report),
    optimal=cost is not None and study.proof.solve(profile["recipe"])[0]["value"] == cost,
  )


def comparison(w, pin):
  rows = {}
  counts = Counter()
  for label, raw, _, profile, study, _ in paired_resource.matched(w, pin):
    key = label["request"]
    state = "unrecovered"
    data = None
    if label["exact"]:
      plan = terminal(raw)
      if plan is None:
        state = "no_terminal"
      else:
        data = rescore(plan, profile, study)
        state = data["status"]
    rows[key] = dict(
      state=state,
      replay=data,
      task=label["task"],
      role=label["role"],
      index=label["index"],
      prior_pass=label["accepted_later"],
      exact=label["exact"],
      cohort=label["cohort"],
      phase=label["phase"],
    )
    counts[state] += 1
  require(len(rows) == len(read(w / "index.json")["results"]), "Scope lost")
  return dict(
    format="texsys.protocol.terminal/1",
    requests=pin,
    policy={p.name: file_digest(p) for p in [Path(__file__), Path(replay.__file__), Path(paired_resource.__file__)]},
    results=rows,
    counts=dict(counts),
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("pin")
  a = p.parse_args()
  out = comparison(a.home.resolve(), a.pin)
  print(sign(a.home / "terminal.json", out), out["counts"], flush=True)
