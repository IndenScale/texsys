"""Protocol sensitivity. Keep the exact engineering prompt and budget. Permit one fenced JSON object."""

import argparse
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engineering"))
import evaluate_model as baseline  # noqa: E402


def unwrap(raw):
  block = re.fullmatch(r"\s*\x60{3}(?:json)?\s*(\{.*\})\s*\x60{3}\s*", raw, re.S)
  return block[1] if block else raw


def experiment(dataset, source, out):
  trial = json.loads((source / "run.json").read_text())
  if (
    trial["manifest"] != baseline.digest((dataset / "dataset.toml").read_bytes())
    or trial["runner"] != baseline.digest(Path(baseline.__file__).read_bytes())
    or trial["protocol"] != baseline.PROTOCOL
  ):
    raise ValueError("Baseline drift")
  original = baseline.action
  calls = []

  def tagged(raw, current):
    parsed = unwrap(raw)
    calls.append(bool(raw != parsed))
    return original(parsed, current)

  baseline.action = tagged
  try:
    baseline.run(dataset, out, trial["model"])
  finally:
    baseline.action = original
  revised = json.loads((out / "run.json").read_text())
  if [r["task"] for r in trial["results"]] != [r["task"] for r in revised["results"]]:
    raise ValueError("Different task sets")
  hits = 0
  for before, after in zip(trial["results"], revised["results"], strict=True):
    if before.get("interruption") or after.get("interruption"):
      raise ValueError("Interrupted trial")
    if after["turns"][0]["request"] != before["turns"][0]["request"]:
      raise ValueError("First prompt drift")
    for row in after["turns"]:
      row["fenced"] = calls.pop(0)
    hits += int(after["turns"][0]["response"] == before["turns"][0]["response"])
  if calls:
    raise ValueError("Unmatched responses")
  revised.update(
    base=revised["runner"],
    runner=baseline.digest(Path(__file__).read_bytes()),
    control=baseline.digest((source / "run.json").read_bytes()),
    identical_first_output=hits,
    envelope="one optionally fenced JSON object",
  )
  baseline.write(out / "run.json", revised)


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__)
  for name in ("dataset", "control", "output"):
    p.add_argument(name, type=Path)
  a = p.parse_args()
  experiment(a.dataset, a.control, a.output)
