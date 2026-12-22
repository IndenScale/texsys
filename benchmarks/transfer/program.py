"""Paired instrument experiment. A generated program runs only in a one-use Podman sandbox.

The host supplies a public record, accepts a bounded JSON design and invokes the original
read-only verifier. This process never imports or executes model source directly.
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import selectors
import subprocess
import sys
import tempfile
import time
import uuid

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "engineering"))
import evaluate_model as base  # noqa: E402
from adjudicate import judge  # noqa: E402

IMAGE = "localhost/texsys/agent-math:1"
ARGS = "--rm --network none --pull=never --read-only --read-only-tmpfs=false --tmpfs /tmp:rw,size=32m,noexec,nosuid,nodev --cap-drop ALL --security-opt=no-new-privileges --pids-limit 32 --memory 512m --cpus 1 --timeout 8 --ulimit cpu=5:5 --log-driver=none --user 65534:65534 --interactive".split()
POLICY = """Use the Python submission interface. Return one Python 3.12 function design(record).
It receives the public record as a dict and returns the design object {"plan": ...}.
Your function has a fresh offline interpreter, 5 CPU seconds and 512 MiB. Use only Python's
standard mathematical and collection libraries. Do not access files or a shell. Return source
code only. The harness runs it, writes the JSON design and calls the public verifier. You have
up to three submissions. If feedback arrives return a complete replacement function."""
PREPARE = """import json, ast, io, contextlib
def trial(source,record):
    try:
        module=ast.parse(source)
        if not any(isinstance(x,ast.FunctionDef) and x.name=='design' for x in module.body):
            return dict(error='Expected function design(record)')
        scope={}
        with contextlib.redirect_stdout(io.StringIO()):
            exec(compile(module,'action','exec'),scope)
            value=scope['design'](record)
        return dict(design=value)
    except Exception as exc:
        return dict(error=type(exc).__name__+' at line '+str(getattr(exc,'lineno','unknown')))
try:
    print(json.dumps(trial(SOURCE,RECORD),allow_nan=False,separators=(',',':')))
except Exception:
    print('{"error":"Expected JSON-compatible design"}')
"""


def extract(raw):
  code = raw.strip()
  if code.startswith("~~~"):
    raise ValueError("Return one function only.")
  fence = re.fullmatch(r"\x60{3}(?:python|py)?\s*\n(.*?)\n\x60{3}", code, re.S | re.I)
  if fence:
    code = fence[1].strip()
  if not code or len(code.encode()) > 32768 or "\x00" in code:
    raise ValueError("Expected one small function.")
  return code


def runtime():
  name = subprocess.check_output(["podman", "image", "inspect", IMAGE, "--format", "{{.Id}}"], text=True).strip()
  if not re.fullmatch("[0-9a-f]{64}", name):
    raise RuntimeError("Unexpected image identity")
  return name


def sandbox(code, record, image):
  preamble = "SOURCE=" + ascii(code) + "\nRECORD=" + ascii(record) + "\n"
  payload = (preamble + PREPARE).encode("ascii")
  identifier = "texsys-act-" + uuid.uuid4().hex
  command = ["podman", "run", *ARGS, "--name", identifier, image]
  with tempfile.TemporaryFile() as source:
    source.write(payload)
    source.seek(0)
    with subprocess.Popen(command, stdin=source, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
      result = bytearray()
      try:
        until = time.monotonic() + 30
        with selectors.DefaultSelector() as ready:
          ready.register(proc.stdout, selectors.EVENT_READ)
          while ready.select(max(0.01, until - time.monotonic())):
            chunk = os.read(proc.stdout.fileno(), 8192)
            if not chunk:
              break
            result.extend(chunk)
            if len(result) > 278528 or time.monotonic() > until:
              raise ValueError("Action exceeded resource limits")
          else:
            raise ValueError("Action exceeded deadline")
        status = proc.wait(timeout=15)
      finally:
        if proc.poll() is None:
          proc.kill()
          subprocess.run(["podman", "rm", "-f", identifier], timeout=20, capture_output=True)
  if status in (125, 126, 127):
    raise RuntimeError("Podman could not execute the action")
  if status:
    raise ValueError("Interpreter failed or resource limit reached")
  value = json.loads(result, object_pairs_hook=base.unique)
  if isinstance(value, dict) and value.keys() == {"error"}:
    error = str(value["error"])
    raise ValueError(error if re.fullmatch("[A-Za-z0-9 .()_-]{1,90}", error) else "Bad output")
  return base.action(base.encode(value), {})


def solve(task, out, model, image):
  record = json.loads((task / "environment/public/record.json").read_bytes())
  saved = base.action
  ticks = []

  def action(raw, current):
    tick = dict(index=len(ticks) + 1, raw=base.digest(raw.encode()))
    ticks.append(tick)
    code = extract(raw)
    tick["source"] = base.digest(code.encode())
    start = time.monotonic()
    # The original action validator is the only host-side output decoder.
    base.action = saved
    try:
      command, design = sandbox(code, record, image)
      tick["design"] = base.digest(base.encode(design).encode())
      base.write(out / task.name / str(tick["index"]) / "program.json", dict(code=code))
      return command, design
    finally:
      base.action = action
      tick["sandbox_s"] = round(time.monotonic() - start, 3)

  previous = base.PROTOCOL
  base.PROTOCOL = POLICY
  base.action = action
  try:
    row = base.attempt(task, out, model)
  finally:
    base.PROTOCOL = previous
    base.action = saved
  if row.get("interruption") or not ticks or any(x.get("model") != model for x in row["turns"]):
    raise RuntimeError("Interrupted or wrong model")
  guesses = []
  recipe = json.loads((task / "tests/contract.json").read_text())["recipe"]
  for turn, tick in zip(row["turns"], ticks, strict=True):
    if turn["response"] != tick["raw"]:
      raise RuntimeError("program trace mismatch")
    if "candidate" not in turn:
      continue
    location = out / task.name / str(tick["index"])
    candidate = json.loads((location / "design.json").read_bytes())
    score = json.loads((location / "checks.json").read_bytes())
    obj = judge(recipe, candidate)
    if tick["design"] != turn["candidate"] or (obj is not None) != bool(score["reward"]):
      raise ValueError("independent decision disagreement")
    if obj is not None:
      if score["quality"]["value"] != obj:
        raise ValueError("independent objective disagreement")
      row["quality"] = score["quality"]
      if recipe["family"] == "diagnose":
        row["exhaustive"] = obj == len(recipe["study"]["probes"])
    guesses.append(obj)
  row["actions"] = ticks
  row["objectives"] = guesses
  return row


def run(data, baseline, out):
  blind = json.loads((baseline / "run.json").read_bytes())
  manifest = base.digest((data / "dataset.toml").read_bytes())
  if (
    manifest != blind["manifest"]
    or blind["runner"] != base.digest(Path(base.__file__).read_bytes())
    or blind["protocol"] != base.PROTOCOL
    or blind["max_tokens"] != 3072
    or blind["max_turns"] != 3
  ):
    raise ValueError("Protocol or task set changed")
  image = runtime()
  trial, _ = sandbox("def design(record): return dict(plan=[record['n']])", {"n": 17}, image)
  if trial != {"design": {"plan": [17]}}:
    raise RuntimeError("Instrument control failed")
  out.mkdir(parents=True, exist_ok=False)
  report = dict(
    format="texsys.program-evaluation/1",
    manifest=manifest,
    control=base.digest((baseline / "run.json").read_bytes()),
    runner=base.digest(Path(__file__).read_bytes()),
    instrument=base.digest((HERE / "compute/Containerfile").read_bytes()),
    model=blind["model"],
    image=image,
    policy=POLICY,
    temperature=0,
    max_tokens=3072,
    max_turns=3,
    results=[],
  )
  expected = {row["task"]: row for row in blind["results"]}
  tasks = sorted((data / "tasks").iterdir())
  if sorted(expected) != [p.name for p in tasks]:
    raise ValueError("Mismatched trial set")
  for task in tasks:
    row = solve(task, out, blind["model"], image)
    if any(row[key] != expected[task.name][key] for key in ("record", "instruction", "task", "kind")):
      raise ValueError("Paired input mismatch")
    row["prior"] = expected[task.name]["reward"]
    report["results"].append(row)
    base.write(out / "run.json", report)
  c = Counter()
  for item in report["results"]:
    c["tasks"] += 1
    c["submitted"] += int("submission" in item)
    c["passed"] += item["reward"]
    c["before"] += item["prior"]
    c["gain"] += int(item["reward"] > item["prior"])
    c["lost"] += int(item["reward"] < item["prior"])
    c["exhaustive"] += int(item.get("exhaustive", False))
    c[item["kind"] + " passed"] += item["reward"]
    for turn in item["turns"]:
      c.update(turn["usage"])
      c["truncated"] += int(turn["finish"] == "length")
  report["counts"] = dict(c)
  base.write(out / "run.json", report)
  print(dict(c))


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__)
  for name in ("data", "baseline", "out"):
    p.add_argument(name, type=Path)
  a = p.parse_args()
  run(a.data.resolve(), a.baseline.resolve(), a.out.resolve())
