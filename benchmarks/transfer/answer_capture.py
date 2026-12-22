"""Lossless local response custody for paired sessions. Messages and judgements are unchanged."""

from __future__ import annotations
from collections import Counter
from pathlib import Path
from unittest.mock import patch
import os
import sys

LAB = Path(__file__).resolve().parent
sys.path.insert(0, str(LAB))
import verified_runs as vr  # noqa:E402
from verified_runs import file_digest, require, read, sign  # noqa:E402

runner = vr.paired.runner


def retain(experiment, pin):
  d = experiment.path / "private-answers"
  d.mkdir(exist_ok=True, mode=0o700)
  base = runner.base
  generate = base.complete

  def record(model, messages, seconds):
    response, stats = generate(model, messages, seconds)
    require(base.digest(response.encode()) == stats["response"], "Different raw answer")
    path = d / (stats["response"][7:] + ".json")
    sign(path, dict(text=response))
    return response, stats

  mask = os.umask(0o077)
  try:
    with patch.object(base, "complete", record):
      experiment.execute(pin)
  finally:
    os.umask(mask)
  return manifest(experiment, pin)


def manifest(experiment, pin):
  path = experiment.path
  trace = path / "model" / experiment.phase / "run.json"
  observed = read(trace)
  entries = []
  for role, rows in observed["results"].items():
    for name, item in rows.items():
      for t in item["turns"]:
        digest = t["response"]
        raw = read(path / "private-answers" / (digest[7:] + ".json"))["text"]
        require(runner.base.digest(raw.encode()) == digest, "Answer changed")
        entries.append(
          dict(
            task=name,
            role=role,
            index=t["index"],
            status=t["status"],
            response=digest,
            request=t["request"],
            bytes=len(raw.encode()),
            placeholder=raw.strip() == "[invalid submission]",
          )
        )
  require(file_digest(path / "input.json") == pin and entries, "Missing inference inputs")
  body = dict(
    format="texsys.answer.commitments/1",
    method=file_digest(Path(__file__)),
    controls=pin,
    trace=file_digest(trace),
    counts=dict(Counter(r["status"] for r in entries)),
    requests=entries,
  )
  print(sign(path / "responses.json", body), len(entries), flush=True)
  return body
