"""Re-score only saved responses with a single explicit terminal plan. Never generate, run or edit code."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
FACTORY = HERE.parents[1] / "tools/environment_factory"
sys.path[:0] = [str(HERE), str(FACTORY / "observations"), str(FACTORY / "stock")]
import terminal_design as terminal  # noqa:E402
from terminal_design import replay, base, require, file_digest, read, sign  # noqa:E402
import answer_capture as capture  # noqa:E402
import dualfeed_study  # noqa:E402
import cut_study  # noqa:E402
import plant_study  # noqa:E402

STUDIES = dict(central=plant_study, dualfeed=dualfeed_study, clearcut=cut_study)
METHODS = {
  "34": "sha256:e1d791815e802ec9c4c9e0366b0859f071f2756fb0d3aeabd77fea5982a2552d",
  "34x": "sha256:38805f7323fc48cb4bd7cda4b4bd8db1a02e907142eb93da67dc96759ddd5ccc",
  "35": "sha256:be1caeabc1c94b256f12b8d711cd48bc65a371adf8ac019ff3bb95db9aa4817e",
}


def closure():
  paths = [Path(m.__file__) for m in (terminal, replay, capture, terminal.paired_resource, sys.modules[__name__])]
  return {p.name: file_digest(p) for p in paths}


def signed(path, pin):
  require(pin and file_digest(path) == pin and not path.is_symlink(), "Unbound transcript")
  return read(path)


def diagnose(raw, protocol, mode, reason):
  shape = terminal.paired_resource.shape(raw)
  if not protocol:
    return dict(shape=shape, problem=None), None
  plan = terminal.terminal(raw)
  if mode == "direct":
    problem = "terminal_plan" if plan else "action_schema" if shape == "structured" else "other_text"
  else:
    problem = (
      "syntax"
      if reason.startswith(("SyntaxError", "IndentationError"))
      else (
        "interpreter"
        if reason == replay.RESOURCE
        else "missing_function"
        if reason.startswith("Expected function")
        else "other_interface"
      )
    )
  return dict(shape=shape, problem=problem), plan


def measure(d, era, name, phase, review, stamp):
  study = STUDIES[name]
  head = signed(d / "audit/review.json", review)
  archive = signed(d / "responses.json", stamp)
  require(
    archive["method"] == file_digest(Path(capture.__file__))
    and archive["controls"] == head["inputs"]
    and head["protocol"] == METHODS[era],
    "Mismatched trial",
  )
  controls = signed(d / "input.json", head["inputs"])
  root = d / "model" / phase
  results = signed(root / "run.json", archive["trace"])
  previous = head["groups"][phase]
  require(
    results["scripts"] == replay.runner.code_pins(study.proof)
    and results["model"] == replay.MODEL
    and (results["temperature"], results["max_tokens"], results["max_turns"]) == (0, 3072, 3),
    "Model or evaluator changed",
  )
  received = {(p["role"], p["task"], p["index"]): p for p in archive["requests"]}
  require(len(received) == len(archive["requests"]), "Duplicate model turn")
  table = {}
  summaries = {}
  for mode, records in results["results"].items():
    require(
      records.keys() == previous["actions"].keys() and previous["parents"][mode]["trace"] == archive["trace"],
      "Lost task",
    )
    events = Counter()
    causes = Counter()
    original = 0
    optima = 0
    recovered = Counter()
    rows = {}
    for k, record in records.items():
      task = d / "audit/harbor" / phase / "primary/tasks" / k
      public, word, info = replay.runner.binding(task)
      profile = read(task / "tests/contract.json")
      require(
        profile == read(task / "environment/public/contract.json")
        and profile["digest"] == controls["links"]["bindings"][k]["contract"]
        and public["observed"] == profile["recipe"]["observed"]
        and public["study"] == profile["recipe"]["study"]
        and all(record[n] == v for n, v in info.items())
        and k == record["task"],
        "Changed observation",
      )
      instructions = replay.program.POLICY if mode == "program" else base.PROTOCOL
      replay.runner.active.prompt_chain(replay.MODEL, instructions, public, word, root / mode, record)
      seq = []
      for idx, turn in enumerate(record["turns"], 1):
        key = (mode, k, idx)
        mark = received.pop(key)
        require(all(turn[q] == mark[q] for q in ("index", "request", "response", "status")), "Mismatched commitment")
        path = d / "private-answers" / (turn["response"][7:] + ".json")
        raw = read(path)["text"]
        require(
          not path.is_symlink()
          and base.digest(raw.encode()) == turn["response"]
          and len(raw.encode()) == mark["bytes"],
          "Changed response",
        )
        status = turn["status"]
        meta, plan = diagnose(raw, status == "protocol", mode, turn.get("error", ""))
        if status != "protocol":
          submitted = read(root / mode / k / str(idx) / "design.json")
          require(study.traced.lib.fingerprint(submitted) == turn["candidate"], "Different submitted design")
          grade = terminal.rescore(submitted, profile, study)
          require(grade["status"] == status, "Different original judgement")
        else:
          grade = terminal.rescore(plan, profile, study) if plan is not None else None
        events[status] += 1
        if meta["problem"]:
          causes[meta["problem"]] += 1
          if grade:
            recovered[grade["status"]] += 1
            recovered["optimal"] += grade["optimal"]
        seq.append(
          dict(
            index=idx,
            request=mark["request"],
            response=mark["response"],
            status=status,
            **meta,
            score=None if grade is None else {name: grade[name] for name in ("status", "optimal", "verdict")},
          )
        )
      action = previous["actions"][k][mode]
      original += int(action["status"] == "pass")
      optima += action["rewards"]["at_bound"]
      fixes = [v for v in seq if v["status"] == "protocol" and v["score"]]
      rows[k] = dict(
        original=action["status"],
        optimal=action["rewards"]["at_bound"],
        turns=seq,
        recovered_first=bool(fixes and fixes[0]["score"]["status"] == "pass"),
        recovered_any=any(v["score"]["status"] == "pass" for v in fixes),
        recovered_best=any(v["score"]["optimal"] for v in fixes),
      )
    table[mode] = rows
    summary = head["results"][phase]["summary"][mode]
    require((original, optima, len(rows)) == (summary["passed"], summary["optimal"], summary["n"]), "Result mismatch")
    failed = [r for r in rows.values() if r["original"] != "pass"]
    summaries[mode] = dict(
      tasks=len(rows),
      passed=original,
      optimal=optima,
      attempts=dict(events),
      errors=dict(causes),
      explicit=dict(recovered),
      failed=len(failed),
      any_explicit=sum(r["recovered_any"] for r in failed),
      first_explicit=sum(r["recovered_first"] for r in failed),
      any_optimal=sum(r["recovered_best"] for r in failed),
    )
  require(not received, "Unreviewed answer")
  return dict(
    format="texsys.original.replay/1",
    name=name,
    version=era,
    phase=phase,
    review=review,
    method=closure(),
    protocol=METHODS[era],
    manifest=stamp,
    summary=summaries,
    results=table,
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("folder", type=Path)
  p.add_argument("era", choices=METHODS)
  p.add_argument("name", choices=STUDIES)
  p.add_argument("phase")
  p.add_argument("review")
  p.add_argument("manifest")
  args = p.parse_args()
  trial = args.folder.resolve()
  data = measure(trial, args.era, args.name, args.phase, args.review, args.manifest)
  print(sign(trial / "diagnosis.json", data), data["summary"], flush=True)
