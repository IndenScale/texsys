"""Use the frozen program interface on commissioning jobs. The agent and judge stay unchanged."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import program  # noqa: E402

original = program.judge


def compute(recipe, document):
  if recipe["family"] != "batch":
    return original(recipe, document)
  if not isinstance(document, dict) or set(document) != {"plan"}:
    return None
  sequence = document["plan"]
  data = recipe["observed"]
  rule = recipe["study"]
  if not isinstance(sequence, list) or len(sequence) != len(data["weights"]):
    return None
  occupied = {}
  power = {}
  for slot, ports, w in zip(sequence, data["exclusive"], data["weights"], strict=True):
    if type(slot) is not int or slot not in range(rule["windows"]):
      return None
    occupied.setdefault(slot, set())
    if occupied[slot].intersection(ports):
      return None
    occupied[slot].update(ports)
    power[slot] = power.get(slot, 0) + w
    if power[slot] > rule["capacity"]:
      return None
  return len(occupied)


def run(path, baseline, out):
  # This hook checks a returned verdict after the last model call of each task.
  # No extra prompts, data or retries go to the model.
  program.judge = compute
  try:
    program.run(path, baseline, out)
  finally:
    program.judge = original
  program.base.write(
    out / "independent.json",
    dict(
      adapter=program.base.digest(Path(__file__).read_bytes()), run=program.base.digest((out / "run.json").read_bytes())
    ),
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  for key in ("path", "baseline", "output"):
    p.add_argument(key, type=Path)
  a = p.parse_args()
  run(a.path.resolve(), a.baseline.resolve(), a.output.resolve())
