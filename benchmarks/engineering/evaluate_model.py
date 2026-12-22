"""对已生成的公开任务执行固定预算的本地数据动作评测。模型进程不执行生成的代码。"""

from __future__ import annotations

import argparse
import copy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parent
URL = "http://127.0.0.1:8000/v1/chat/completions"
PROTOCOL = """You are designing a physical system. Read the task, then submit exactly one JSON object.
There is no shell. The harness writes your submission and runs the public design check for you.
To replace the entire design send {"design":{...}}. To replace existing values send
{"edits":{"/field/subfield":value,...}} using absolute slash-delimited paths. Arrays are replaced
as a whole. Do not add a report, reasoning, markdown or comments. You have up to three submissions.
The next message will include the current design and available feedback if a submission fails."""


def encode(obj):
  return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(raw):
  return "sha256:" + hashlib.sha256(raw).hexdigest()


def write(path, obj):
  path.parent.mkdir(exist_ok=True, parents=True)
  path.write_text(encode(obj) + "\n", encoding="utf-8")


def unique(pairs):
  result = dict(pairs)
  if len(result) != len(pairs):
    raise ValueError("Duplicate action fields.")
  return result


def action(raw, current):
  response = json.loads(raw, object_pairs_hook=unique)
  encode(response).encode("utf-8")
  if not isinstance(response, dict):
    raise ValueError("Action must be an object.")
  if set(response) == {"design"} and isinstance(response["design"], dict):
    return response, response["design"]
  edits = response.get("edits")
  if set(response) != {"edits"} or not isinstance(edits, dict) or not edits or not current:
    raise ValueError("Submit design or a non-empty edits map for an existing design.")
  result = copy.deepcopy(current)
  for path, value in edits.items():
    if not path.startswith("/") or path == "/" or any(path.startswith(prefix + "/") for prefix in edits):
      raise ValueError("Use non-overlapping /paths.")
    fields = path[1:].split("/")
    parent = result
    for key in fields[:-1]:
      if not isinstance(parent, dict) or key not in parent:
        raise ValueError("No such parent field. Assign arrays as a whole.")
      parent = parent[key]
    if not isinstance(parent, dict) or fields[-1] not in parent:
      raise ValueError("No such field. Assign arrays as a whole.")
    parent[fields[-1]] = value
  return response, result


def complete(model, messages, seconds):
  request = dict(model=model, messages=messages, temperature=0, max_tokens=3072,
                 chat_template_kwargs={"enable_thinking": False}, stream=False)
  start = time.monotonic()
  body = encode(request).encode("utf-8")
  # A local-only endpoint with proxy discovery disabled. No keys, system files or private test input.
  opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
  with opener.open(urllib.request.Request(URL, data=body, headers={"Content-Type": "application/json"}),
                   timeout=seconds) as response:
    packet = json.load(response)
  choice = packet["choices"][0]
  output = choice["message"].get("content") or ""
  counts = {k: v for k, v in packet.get("usage", {}).items()
            if k in ("completion_tokens", "prompt_tokens", "total_tokens")}
  info = {"seconds": round(time.monotonic() - start, 3), "usage": counts, "model": packet.get("model"),
          "finish": choice.get("finish_reason"), "response": digest(output.encode()),
          "request": digest(body)}
  return output, info


def verify(public, path):
  command = ["uv", "run", "--offline", "--locked", "--project", str(ROOT / "runtime"), "python", "-B",
             str(public / "score.py"), "--candidate", str(path / "design.json"), "--logs", str(path)]
  env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=str(public / "src"))
  for key in ("VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT", "UV_RUN_RECURSION_DEPTH"):
    env.pop(key, None)
  result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=60)
  if result.returncode:
    raise RuntimeError(result.stderr[:800])
  return json.loads(result.stdout), json.loads((path / "checks.json").read_text())


def attempt(task, out, model):
  public = task / "environment/public"
  record = json.loads((public / "record.json").read_text())
  if "solution" in record:
    raise ValueError("Solution in public input.")
  start = time.monotonic()
  current = record["initial"]
  messages = [{"role": "system", "content": PROTOCOL},
              {"role": "user", "content": (task / "instruction.md").read_text() + "\n" + encode(record)}]
  result = dict(task=task.name, domain=record["domain"], kind=record["kind"], turns=[], reward=0,
                record=digest((public / "record.json").read_bytes()), instruction=digest((task / "instruction.md").read_bytes()))
  for i in range(3):
    path = out / task.name / str(i + 1)
    remaining = record["resources"]["agent_s"] - (time.monotonic() - start)
    if remaining <= 0:
      result["interruption"] = "time budget"
      break
    try:
      raw, info = complete(model, messages, min(180, remaining))
    except (TimeoutError, urllib.error.URLError, OSError, KeyError, ValueError) as exc:
      result["interruption"] = type(exc).__name__
      break
    turn = {"index": i+1, **info}
    result["turns"].append(turn)
    if time.monotonic() - start > record["resources"]["agent_s"]:
      result["interruption"] = "time budget"
      break
    try:
      command, updated = action(raw, current)
      if len(encode(updated).encode()) > record["resources"]["bytes"]:
        raise ValueError("Too many bytes.")
    except (ValueError, RecursionError) as exc:
      turn.update(status="protocol", reward=0, error=str(exc)[:100])
      feedback = {"invalid_action": turn["error"]}
      messages.append({"role": "assistant", "content": "[invalid submission]"})
    else:
      current = updated
      write(path / "action.json", command)
      write(path / "design.json", current)
      feedback, outcome = verify(public, path)
      turn.update(status=outcome["status"], reward=outcome["reward"], candidate=outcome.get("candidate"),
                  rules=sorted({r["rule"] for r in outcome.get("issues", [])}),
                  issue=outcome.get("issue"), limits=outcome.get("limits"), metrics=outcome["metrics"])
      result["submission"] = i + 1
      result["reward"] = outcome["reward"]
      messages.append({"role": "assistant", "content": encode(command)})
    write(path / "feedback.json", feedback)
    if result["reward"]:
      break
    messages.append({"role": "user", "content": encode({"current": current, "feedback": feedback,
                                                         "submissions_left": 2 - i})})
  result["seconds"] = round(time.monotonic() - start, 3)
  write(out / task.name / "result.json", result)
  print(task.name, result["reward"], result.get("interruption", "-"),
        *(t.get("status") for t in result["turns"]), result["seconds"], flush=True)
  return result


def run(directory, output, model, only=None):
  directory, output = directory.resolve(), output.resolve()
  output.mkdir(parents=True, exist_ok=False)
  experiment = dict(format="texsys.public-model/1", utc=datetime.now(timezone.utc).isoformat(), model=model,
                    runner=digest(Path(__file__).read_bytes()), protocol=PROTOCOL, temperature=0, thinking_requested=False,
                    max_tokens=3072, max_turns=3, manifest=digest((directory / "dataset.toml").read_bytes()), results=[])
  for task in sorted((directory / "tasks").iterdir()):
    if not only or task.name in only:
      experiment["results"].append(attempt(task, output, model))
      write(output / "run.json", experiment)
  if not experiment["results"]:
    raise ValueError("Empty selection.")


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("directory", type=Path)
  parser.add_argument("output", type=Path)
  parser.add_argument("--model", default="Qwen4-35B-A3B-oQ8e")
  parser.add_argument("--only", nargs="+")
  args = parser.parse_args()
  run(args.directory, args.output, args.model, args.only)
