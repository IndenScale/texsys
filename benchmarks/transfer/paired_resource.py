"""An offline paired limit intervention on newly signed samples. No change to original verdicts."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import monotonic
from unittest.mock import patch
import os
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import request_replay as source  # noqa:E402
from request_replay import require, read, sign, file_digest, base, program  # noqa:E402


def flags(seconds):
  require(seconds in (5, 15), "Unknown resource arm")
  args = program.ARGS.copy()
  i = args.index("--timeout") + 1
  j = args.index("--ulimit") + 1
  require((args[i], args[j]) == ("8", "cpu=5:5"), "Changed limits")
  if seconds == 15:
    args[i], args[j] = "21", "cpu=15:15"
  return args


def shape(raw):
  s = raw.strip()
  if s == "[invalid submission]":
    return "placeholder"
  if not s:
    return "empty"
  if s.startswith(("{", "[")):
    return "structured"
  if s.startswith(("\x60\x60\x60", "~~~")):
    return "fence"
  if "def design(" in s:
    return "function"
  return "other"


def run(raw, record, profile, study, image, seconds):
  t = monotonic()
  summary = dict(budget=seconds, answer=False, accepted=False, optimal=False, cost=None)
  try:
    code = program.extract(raw)
    summary["source"] = base.digest(code.encode())
    with patch.object(program, "ARGS", flags(seconds)):
      _, candidate = program.sandbox(code, record, image)
    if len(base.encode(candidate).encode()) > record["resources"]["bytes"]:
      raise ValueError("Too many bytes.")
  except ValueError as exc:
    reason = str(exc)
    category = (
      "interpreter_or_limits"
      if reason == source.RESOURCE
      else "syntax"
      if reason.startswith(("SyntaxError", "IndentationError"))
      else "interface"
    )
    return dict(**summary, status=category, seconds=round(monotonic() - t, 3))
  measured = round(monotonic() - t, 3)
  lib = study.traced.lib
  outcome = lib.qualified.judge(profile, study.kernel, lib.encode(candidate))
  rule = profile["recipe"]
  value = study.proof.calculate(rule, candidate)
  require(
    outcome["reward"] == int(value is not None)
    and (outcome["quality"]["value"] if outcome["quality"] else None) == value,
    "Different authority and proof",
  )
  optimum = study.proof.solve(rule)[0]["value"]
  require(optimum and (value is None or value >= optimum), "Beaten lower bound")
  return dict(
    summary,
    answer=True,
    accepted=value is not None,
    optimal=value == optimum,
    cost=value,
    status=outcome["status"],
    seconds=measured,
    design=candidate,
    verdict=lib.fingerprint(outcome),
  )


def matched(w, receipt):
  path = w / "index.json"
  require(file_digest(path) == receipt, "Unknown repeat")
  raw = read(path)
  require(
    raw["reader"] == file_digest(Path(source.__file__))
    and raw["parents"] == source.PARENTS
    and raw["model"] == source.MODEL,
    "Changed repeat",
  )
  queries = {r[0]["request"]: r for r in source.batches(w.parent)}
  require(
    len(queries) == len(raw["results"]) and queries.keys() == {r["request"] for r in raw["results"]}, "Missing response"
  )
  for row in raw["results"]:
    key = row["request"]
    meta, _, record, task, study, image = queries[key]
    reply = read(w / "responses" / (key[7:] + ".json"))
    require(
      reply["reader"] == raw["reader"] and source.identify(meta, reply["raw"], reply["info"]) == row,
      "Answer differs from signed content",
    )
    profile = read(task / "tests/contract.json")
    require(
      profile == read(task / "environment/public/contract.json")
      and record["observed"] == profile["recipe"]["observed"]
      and record["study"] == profile["recipe"]["study"],
      "Changed public claim",
    )
    yield row, reply["raw"], record, profile, study, image


def methods(receipt):
  return dict(
    repeat=receipt,
    protocol=file_digest(HERE / "diagnostic.md"),
    method=file_digest(Path(__file__)),
    flags={str(s): flags(s) for s in (5, 15)},
  )


def audit(w, receipt):
  start = monotonic()
  protocol = methods(receipt)
  items = list(matched(w, receipt))
  rows = []
  stats = Counter()
  for row, raw, record, profile, study, image in items:
    key = row["request"]
    label = dict(
      request=key,
      response=row["rerun"]["response"],
      exact=row["exact"],
      role=row["role"],
      phase=row["phase"],
      cohort=row["cohort"],
      task=row["task"],
      index=row["index"],
      shape=shape(raw),
    )
    if row["reason"] == source.RESOURCE:
      require(row["role"] == "program", "Wrong resource population")
      path = w / "arms" / (key[7:] + ".json")
      if not path.exists():
        order = (15, 5) if int(key[-1], 16) % 2 else (5, 15)
        results = {str(s): run(raw, record, profile, study, image, s) for s in order}
        sign(path, dict(version=protocol, observation=label, arms=results, first=order[0]))
      existing = read(path)
      require(
        existing["version"] == protocol and existing["observation"] == label and set(existing["arms"]) == {"5", "15"},
        "Different pair",
      )
      arms = existing["arms"]
      require(arms["5"].get("source") == arms["15"].get("source"), "Unpaired source")
      label = dict(label, arms=arms, first=existing["first"])
      stats[arms["5"]["status"] + "->" + arms["15"]["status"]] += 1
      if stats.total() % 5 == 0:
        print(stats.total(), dict(stats), round(monotonic() - start, 2), flush=True)
    rows.append(label)
  require(methods(receipt) == protocol and file_digest(w / "index.json") == receipt, "Changed intervention")
  result = dict(
    format="texsys.protocol.budget/1",
    policy=protocol,
    matched=sum(x["exact"] for x in rows),
    counts=dict(stats),
    samples=rows,
  )
  print(sign(w / "paired.json", result), dict(stats), flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("receipt")
  a = p.parse_args()
  os.umask(0o077)
  audit(a.home.resolve(), a.receipt)
