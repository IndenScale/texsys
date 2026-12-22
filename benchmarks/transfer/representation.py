"""Factorial replay on the same diagnostic tasks, varying only the table and numeric-list encodings."""

from __future__ import annotations

import argparse
from collections import Counter
import copy
import itertools
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "benchmarks/engineering"))
import evaluate_model as base  # noqa: E402
from adjudicate import judge  # noqa: E402

INPUT_NOTE = """A probe table may instead be a lossless Cartesian product. With format "cartesian",
left and right specify inclusive endpoint ID intervals [first,last]. List all pairs in ascending
left ID order, then ascending right ID order within each left ID. The first pair has probe ID 0."""
OUTPUT_NOTE = """You may optionally encode any integer plan array as {"runs":[[start,step,count],...]}.
Each triple contributes count integers start, start+step, and so on. The concatenation is submitted
as a single array. For example {"runs":[[2,3,3],[7,1,1]]} encodes [2,5,8,7]. Integer indices only."""
ARMS = {"raw": (False, False), "table": (True, False), "runs": (False, True), "both": (True, True)}


def interval(values):
  lo, hi = min(values), max(values)
  return [lo, hi] if len(set(values)) == hi - lo + 1 else None


def materialize(spec):
  if not isinstance(spec, dict) or spec.keys() != {"format", "left", "right"} or spec["format"] != "cartesian":
    raise ValueError("Invalid table")
  ranges = []
  for key in ("left", "right"):
    pair = spec[key]
    if (
      not isinstance(pair, list)
      or len(pair) != 2
      or not all(type(n) is int for n in pair)
      or not 0 <= pair[0] <= pair[1] < 256
    ):
      raise ValueError("Invalid endpoints")
    ranges.append(range(pair[0], pair[1] + 1))
  if len(ranges[0]) * len(ranges[1]) > 4096:
    raise ValueError("Table budget")
  return [list(edge) for edge in itertools.product(*ranges)]


def pack(record):
  current = copy.deepcopy(record)
  if current["kind"] != "diagnose":
    raise ValueError("Only single-outage probes are in this experiment.")
  pairs = current["study"]["probes"]
  a, b = (interval(t) for t in zip(*pairs, strict=True))
  if a and b and (a[1] - a[0] + 1) * (b[1] - b[0] + 1) == len(pairs):
    spec = dict(format="cartesian", left=a, right=b)
    if materialize(spec) == pairs and len(base.encode(spec)) < len(base.encode(pairs)):
      current["study"]["probes"] = spec
      back = copy.deepcopy(current)
      back["study"]["probes"] = materialize(spec)
      if base.encode(back) != base.encode(record):
        raise ValueError("Roundtrip mismatch")
  return current


def expand(value):
  if not isinstance(value, dict) or "runs" not in value:
    return value
  rows = value["runs"]
  if set(value) != {"runs"} or not isinstance(rows, list) or not 1 <= len(rows) <= 4096:
    raise ValueError("Expected one runs array.")
  values = []
  for row in rows:
    if (
      not isinstance(row, list)
      or len(row) != 3
      or any(type(n) is not int or abs(n) > 4096 for n in row)
      or row[2] <= 0
      or len(values) + row[2] > 4096
    ):
      raise ValueError("Invalid [start,step,count] or expansion exceeds 4096 entries.")
    start, step, count = row
    values.extend(start + step * i for i in range(count))
  return values


def attempt(task, out, model, arm):
  table, runs = ARMS[arm]
  record = json.loads((task / "environment/public/record.json").read_bytes())
  compact = pack(record)
  transformed = table and record != compact
  controls = {}
  infer = base.complete
  submit = base.action

  def call(model, messages, seconds):
    wave = copy.deepcopy(messages)
    if transformed:
      if not wave[1]["content"].endswith(base.encode(record)):
        raise ValueError("Unexpected record framing")
      wave[0]["content"] += "\n" + INPUT_NOTE
      wave[1]["content"] = wave[1]["content"][: -len(base.encode(record))] + base.encode(compact)
    if runs:
      wave[0]["content"] += "\n" + OUTPUT_NOTE
    return infer(model, wave, seconds)

  def action(raw, current):
    command, updated = submit(raw, current)
    if runs and "plan" in updated:
      updated = copy.deepcopy(updated)
      plan = updated["plan"]
      updated["plan"] = expand(plan)
      if plan != updated["plan"]:
        controls[base.digest(base.encode(updated).encode())] = True
    return command, updated

  try:
    base.complete = call
    base.action = action
    row = base.attempt(task, out, model)
  finally:
    base.complete = infer
    base.action = submit
  row.update(arm=arm, transformed=transformed, runs_enabled=runs, used_runs=bool(controls))
  recipe = json.loads((task / "environment/public/contract.json").read_bytes())["recipe"]
  if row.get("submission"):
    folder = out / task.name / str(row["submission"])
    design = json.loads((folder / "design.json").read_bytes())
    result = json.loads((folder / "checks.json").read_bytes())
    value = judge(recipe, design)
    if (value is not None) != bool(row["reward"]) or result["quality"] and result["quality"]["value"] != value:
      raise ValueError("Different verdict on the uncompressed numeric plan.")
    if value is not None:
      size = len(recipe["study"]["probes"])
      row["quality"] = result["quality"]
      row["reduction"] = round(1 - value / size, 6)
      row["selected_all"] = value == size
  return row


def summary(items):
  turns = [r for item in items for r in item["turns"]]
  return dict(
    n=len(items),
    valid_actions=sum(int("submission" in d) for d in items),
    passes=sum(x["reward"] for x in items),
    all_selected=sum(bool(r.get("selected_all")) for r in items),
    reduced=sum(r.get("reduction", 0) > 0 for r in items),
    uses_runs=sum(x["used_runs"] for x in items),
    actions=dict(Counter(row["status"] for row in turns if "status" in row)),
    truncated=sum(x["finish"] == "length" for x in turns),
    efficiency_sum=round(sum(x.get("quality", {}).get("ratio", 0) for x in items), 5),
    tokens={k: sum(r["usage"][k] for r in turns) for k in ("prompt_tokens", "completion_tokens")},
  )


def run(data, control, out):
  blind = json.loads((control / "run.json").read_bytes())
  manifest = base.digest((data / "dataset.toml").read_bytes())
  if manifest != blind["manifest"] or blind["runner"] != base.digest(Path(base.__file__).read_bytes()):
    raise ValueError("Frozen model harness required")
  out.mkdir(parents=True, exist_ok=False)
  report = dict(
    format="texsys.transfer.encoding/1",
    manifest=manifest,
    control=base.digest((control / "run.json").read_bytes()),
    model=blind["model"],
    protocol=base.PROTOCOL,
    temperature=0,
    max_tokens=3072,
    max_turns=3,
    runner=base.digest(Path(__file__).read_bytes()),
    modifications=[INPUT_NOTE, OUTPUT_NOTE],
    trials=[],
  )
  # Preselect only tasks with an exactly reversible product. No failed example can change this selection.
  tasks = [
    task
    for task in sorted((data / "tasks").iterdir())
    if isinstance(pack(json.loads((task / "environment/public/record.json").read_bytes()))["study"]["probes"], dict)
  ]
  if not tasks:
    raise ValueError("No Cartesian instances")
  arms = list(ARMS)
  for i, task in enumerate(tasks):
    for arm in arms[i % 4 :] + arms[: i % 4]:
      row = attempt(task, out / arm, blind["model"], arm)
      if row.get("interruption"):
        raise ValueError("Interrupted model experiment.")
      if arm == "raw":
        prior = next(prev for prev in blind["results"] if prev["task"] == task.name)
        if prior["turns"][0]["request"] != row["turns"][0]["request"]:
          raise ValueError("Baseline prompt drift")
      report["trials"].append(row)
      base.write(out / "run.json", report)
  report["summary"] = {arm: summary([r for r in report["trials"] if r["arm"] == arm]) for arm in arms}
  base.write(out / "run.json", report)
  for arm in arms:
    packet = {k: v for k, v in report.items() if k not in ("trials", "summary")}
    base.write(out / arm / "run.json", dict(packet, arm=arm, results=[r for r in report["trials"] if r["arm"] == arm]))
  print(report["summary"])


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__)
  for k in ("dataset", "control", "output"):
    p.add_argument(k, type=Path)
  a = p.parse_args()
  run(a.dataset.resolve(), a.control.resolve(), a.output.resolve())
