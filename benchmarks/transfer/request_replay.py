"""Repeat only failed interface calls. Preserve the original inference and any divergence."""

from __future__ import annotations

from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import os
import sys
from time import monotonic

HERE = Path(__file__).resolve().parent
WORK = HERE.parents[1] / "tools/environment_factory"
sys.path[:0] = [str(HERE), str(WORK / "linkage"), str(WORK / "plant")]
import verified_runs as vr  # noqa:E402
from verified_runs import require, file_digest, read, sign  # noqa:E402
import panel_study  # noqa:E402
import plant_study  # noqa:E402

runner = vr.paired.runner
base = runner.base
program = runner.program
MODEL = vr.paired.MODEL
PARENTS = {
  "links32": dict(
    dev="sha256:cafdd543b07526d9677e8be22ceaf9a55bd13b6ff976c2f97675b05344b6a1a0",
    first="sha256:66b51579f02633037fe4bd51b458ca7d4ac5438b9ae89c3bd94fc6ed22b6c0c2",
    second="sha256:3a86c4e56a96040581f45db2831d78621a8f08b043497d718281f4ceb918f16c",
  ),
  "survey33": dict(dev="sha256:23195a88bc83dc749202a7dddde8b4ec915656e0bb722db0981f11f528a289f2"),
}
RESOURCE = "Interpreter failed or resource limit reached"


def batches(parent):
  for folder, phases in PARENTS.items():
    study = panel_study if folder == "links32" else plant_study
    for phase, pin in phases.items():
      d = parent / folder / ("trial-" + phase)
      audit = d / "audit/review.json"
      require(file_digest(audit) == pin, "Review changed")
      ref = read(audit)["groups"][phase]["parents"]
      tier = d / "audit/harbor" / phase / "primary"
      path = d / "model" / phase
      require(file_digest(path / "run.json") == ref["program"]["trace"] == ref["direct"]["trace"], "Unbound model log")
      result = read(path / "run.json")
      require(
        result["scripts"] == ref["program"]["program"] == runner.code_pins(study.proof)
        and result["image"] == program.runtime()
        and result["model"] == MODEL
        and (result["temperature"], result["max_tokens"], result["max_turns"]) == (0, 3072, 3),
        "Drifting protocol",
      )
      for mode, rows in result["results"].items():
        for key, row in rows.items():
          task = tier / "tasks" / key
          record, word, info = runner.binding(task)
          require(all(row[k] == v for k, v in info.items()) and key == row["task"], "Observation changed")
          instruction = program.POLICY if mode == "program" else base.PROTOCOL
          runner.active.prompt_chain(MODEL, instruction, record, word, path / mode, row)
          messages = [
            dict(role="system", content=instruction),
            dict(role="user", content=word + "\n" + base.encode(record)),
          ]
          current = record["initial"]
          for i, turn in enumerate(row["turns"], 1):
            part = path / mode / key / str(i)
            if turn["status"] == "protocol":
              response = "[invalid submission]"
              source = None
              if mode == "program":
                tick = row["actions"][i - 1]
                require(tick["index"] == i and turn["response"] == tick["raw"], "Unlinked program transcript")
                source = tick.get("source")
              request = base.digest(
                base.encode(
                  dict(
                    model=MODEL,
                    messages=messages,
                    temperature=0,
                    max_tokens=3072,
                    chat_template_kwargs=dict(enable_thinking=False),
                    stream=False,
                  )
                ).encode()
              )
              require(request == turn["request"], "Different prompt")
              label = dict(
                cohort=folder,
                phase=phase,
                role=mode,
                task=key,
                index=i,
                request=request,
                reason=turn["error"],
                response=turn["response"],
                source=source,
                finish=turn["finish"],
                accepted_later=bool(row["reward"]),
              )
              yield label, messages.copy(), record, task, study, result["image"]
            else:
              response = base.encode(read(part / "action.json"))
              current = read(part / "design.json")
            feedback = read(part / "feedback.json")
            messages.extend(
              [
                dict(role="assistant", content=response),
                dict(
                  role="user", content=base.encode(dict(current=current, feedback=feedback, submissions_left=3 - i))
                ),
              ]
            )


def identify(entry, raw, stats):
  require(
    stats["request"] == entry["request"] and stats["model"] == MODEL and stats["response"] == base.digest(raw.encode()),
    "Model or request changed",
  )
  exact = stats["response"] == entry["response"]
  if exact and entry["source"]:
    require(base.digest(program.extract(raw).encode()) == entry["source"], "Different program extraction")
  return dict(**entry, rerun=stats, exact=exact)


def repeat(parent, cache, validate):
  items = list(batches(parent))
  items.sort(key=lambda t: (t[0]["reason"] != RESOURCE, t[0]["request"]))
  require(items and len({t[0]["request"] for t in items}) == len(items), "Duplicate or empty requests")
  print("planned", len(items), Counter(x[0]["role"] for x in items), flush=True)
  if validate:
    return
  cache.mkdir(parents=True, exist_ok=True)
  pin = file_digest(Path(__file__))
  rows = []
  for i, (label, messages, *_) in enumerate(items, 1):
    key = label["request"][7:]
    path = cache / "responses" / (key + ".json")
    if not path.exists():
      raw, stats = base.complete(MODEL, messages, 180)
      identify(label, raw, stats)
      sign(path, dict(raw=raw, info=stats, reader=pin))
    restored = read(path)
    require(restored["reader"] == pin, "Mixed recovery methods")
    outcome = identify(label, restored["raw"], restored["info"])
    rows.append(outcome)
    if i % 5 == 0 or i == len(items):
      print("repeated", i, sum(x["exact"] for x in rows), round(monotonic() - start, 2), flush=True)
  require(file_digest(Path(__file__)) == pin, "Reader drift")
  body = dict(format="texsys.protocol.repeat/1", parents=PARENTS, reader=pin, model=MODEL, results=rows)
  print(sign(cache / "index.json", body), flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("--validate", action="store_true")
  a = p.parse_args()
  os.umask(0o077)
  start = monotonic()
  repeat(a.home.resolve().parent, a.home.resolve(), a.validate)
