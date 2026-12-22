"""Read a committed model transcript without generating, executing, repairing or selecting responses."""

from __future__ import annotations
from pathlib import Path
import json
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import answer_capture as capture  # noqa:E402
from answer_capture import runner, vr, read, require, file_digest  # noqa:E402

base = runner.base


def pinned(file, expected):
  require(expected and file.is_file() and not file.is_symlink() and file_digest(file) == expected, "Unbound transcript")
  return read(file)


def bounded_plan(raw, *, nested=False):
  """A single data object on the last non-blank line. Never consult a task, score, or other answer."""
  if type(raw) is not str or not 0 < len(raw.encode()) <= 32768 or "\x00" in raw:
    return
  text = raw.strip()
  if text.count("{") != 1 or text.count("}") != 1:
    return
  before, _, line = text.rpartition("\n")
  if re.search(r"\x60|~~~|<[/!]?[a-zA-Z]|\b(?:def|class|import|return|lambda|function)\b|[=;\\]", before):
    return
  if not re.fullmatch(r'\s*\{\s*"plan"\s*:\s*\[[-0-9,\s\[\]]+\]\s*\}\s*', line, re.ASCII):
    return
  if line.count("[") > (33 if nested else 1):
    return
  try:
    obj = json.loads(line, object_pairs_hook=base.unique)
  except (ValueError, RecursionError):
    return
  plan = obj["plan"]

  def ints(row):
    return type(row) is list and all(type(x) is int and abs(x) < 2**53 for x in row)

  if nested:
    if 4 <= len(plan) <= 35 and ints(plan[:3]) and all(ints(v) and len(v) <= 512 for v in plan[3:]):
      return obj
  elif 0 < len(plan) <= 64 and ints(plan):
    return obj


def records(folder, phase, study, method, audit, stamp):
  report = pinned(folder / "audit/review.json", audit)
  archive = pinned(folder / "responses.json", stamp)
  require(
    archive["method"] == file_digest(Path(capture.__file__))
    and archive["controls"] == report["inputs"]
    and report["protocol"] == method,
    "Wrong trial",
  )
  controls = pinned(folder / "input.json", report["inputs"])
  root = folder / "model" / phase
  results = pinned(root / "run.json", archive["trace"])
  prior = report["groups"][phase]
  require(
    results["scripts"] == runner.code_pins(study.proof)
    and results["model"] == vr.paired.MODEL
    and (results["temperature"], results["max_tokens"], results["max_turns"]) == (0, 3072, 3),
    "Changed model or scorer",
  )
  keys = prior["actions"].keys()
  require(
    results["results"].keys() == {"direct", "program"} and keys == controls["links"]["bindings"].keys(),
    "Wrong population",
  )
  index = {(p["role"], p["task"], p["index"]): p for p in archive["requests"]}
  require(len(index) == len(archive["requests"]) and index, "Omitted or duplicated turns")
  for mode, items in results["results"].items():
    require(items.keys() == keys and prior["parents"][mode]["trace"] == archive["trace"], "Missing model action")
  for k in sorted(keys):
    path = folder / "audit/harbor" / phase / "primary/tasks" / k
    public, word, info = runner.binding(path)
    profile = read(path / "tests/contract.json")
    certificate = read(path / "tests/certificate.json")
    require(
      profile == read(path / "environment/public/contract.json")
      and profile["digest"] == controls["links"]["bindings"][k]["contract"] == certificate["contract"]
      and public["observed"] == profile["recipe"]["observed"]
      and public["study"] == profile["recipe"]["study"],
      "Changed task",
    )
    channels = {}
    for mode, items in results["results"].items():
      record = items[k]
      require(all(record[q] == v for q, v in info.items()) and k == record["task"], "Observation drift")
      prompt = runner.program.POLICY if mode == "program" else base.PROTOCOL
      runner.active.prompt_chain(vr.paired.MODEL, prompt, public, word, root / mode, record)
      entries = []
      for i, turn in enumerate(record["turns"], 1):
        mark = index.pop((mode, k, i))
        require(all(turn[q] == mark[q] for q in ("index", "request", "response", "status")), "Changed model history")
        source = folder / "private-answers" / (turn["response"][7:] + ".json")
        raw = read(source)["text"]
        require(
          not source.is_symlink()
          and len(raw.encode()) == mark["bytes"]
          and base.digest(raw.encode()) == mark["response"],
          "Changed answer",
        )
        move = expected = None
        if turn["status"] != "protocol":
          target = root / mode / k / str(i)
          move = read(target / "design.json")
          expected = read(target / "authoritative.json")["digest"]
          require(vr.fingerprint(move) == turn["candidate"], "Altered submission")
        else:
          require(not turn["reward"], "Protocol accepted")
        entries.append(dict(turn=turn, raw=raw, submitted=move, expected=expected))
      channels[mode] = entries
    yield k, profile, certificate, prior["actions"][k], channels
  require(
    not index
    and file_digest(folder / "audit/review.json") == audit
    and file_digest(folder / "responses.json") == stamp,
    "Unused answers or drift",
  )
