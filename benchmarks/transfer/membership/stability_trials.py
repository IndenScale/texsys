"""Re-evaluate every sampled action, then compare three fixed presentations per task and interface."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from itertools import combinations, zip_longest
from pathlib import Path
from statistics import mean
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from transfer.membership import repetition as rep  # noqa:E402
from transfer.membership.repetition import paired as q, check, file_sha, digest, sign, pack  # noqa:E402

STUDY = "sha256:bd7822c94d4a63ee0d7cbef7f92710c330402f51eaa689a12aee26227597f659"
CONTROL = ("constant", "oracle", "nop")
ROLES = q.SLOTS


def difference(a, b):
  for i, (x, y) in enumerate(zip_longest(a, b), 1):
    if x is None or y is None:
      return dict(at=i, event="length", left=x, right=y)
    for key in ("request", "response", "finish", "decoder", "candidate", "judgement", "feedback"):
      if x[key] != y[key]:
        return dict(at=i, event=key, left=x, right=y)
  return dict(event="none")


def grade(value):
  return {name: value[name] for name in ("status", "decision", "merit", "rewards", "gap", "value", "issue", "failed")}


def add(cache, key, candidate, result):
  identity = (key, candidate)
  old = cache.setdefault(identity, grade(result))
  check(old == grade(result), "Different judgements for the same input")


def authenticate(w, iteration, pin):
  path = w / ("round-" + iteration) / "audit"
  memo = q.enriched.verified(path / "review.json", pin)
  check(
    memo["format"] == rep.MODE and memo["iteration"] == iteration and memo["experiment"] == STUDY, "Unpaired repetition"
  )
  for name, seal in memo["archives"].items():
    kind = name.removeprefix("transfer-30-repeat-").removesuffix("-" + iteration + ".tar.gz")
    check(kind in ("model", "harbor") and file_sha(path / name) == seal["archive"], "Altered sealed outputs")
    src = path.parent / kind if kind == "model" else path / kind
    with TemporaryDirectory(dir=w) as folder:
      check(pack(src, Path(folder) / name) == seal, "Detached trial tree")
  check(len(memo["archives"]) == 2, "Incomplete archive")
  return memo["groups"]


def trace(home, task, packet, driver, role, run, registry, decision, seen):
  record, instruction, link = q.runner.binding(task)
  entry = registry["bindings"][task.name]
  check(all(entry[k] == v for k, v in link.items()), "Unregistered presentation")
  _, hard, merit, detail = q.action(record, instruction, entry, task, home, run, role, packet, driver.judge)
  check(decision == dict(**q.ledgers.tagged(hard, merit), **detail), "Changed action transcript")
  if role == "program":
    check(len(run["actions"]) == len(run["turns"]), "Lost program action")
  steps = []
  for i, (turn, item) in enumerate(zip(run["turns"], detail["history"], strict=True)):
    loc = home / task.name / str(i + 1)
    tick = run["actions"][i] if role == "program" else None
    if tick is not None:
      check(tick["raw"] == turn["response"], "Detached program")
    flag = turn["status"] == "protocol"
    candidate = None if flag else turn["candidate"]
    if not flag:
      add(seen, task.name, candidate, item)
    decoder = dict(
      code=tick.get("source") if tick else None,
      error=turn.get("error"),
      accepted=not flag,
      action=None if flag else file_sha(loc / "action.json"),
    )
    steps.append(
      dict(
        request=turn["request"],
        response=turn["response"],
        finish=turn["finish"],
        decoder=decoder,
        candidate=candidate,
        judgement=None if flag else digest(grade(item)),
        feedback=file_sha(loc / "feedback.json"),
      )
    )
  return dict(
    steps=steps,
    chosen=run.get("submission"),
    record=grade(decision),
    chain=detail["chain"],
    tokens=[detail["prompt_tokens"], detail["completion_tokens"]],
  )


def evaluate(w, name, group, driver, packets, trials):
  snapshots = {}
  seen = {}
  source = w / "sample/tasks" / name
  for index, data in trials.items():
    model = w / ("round-" + index) / "model" / name
    public = group["registration"]
    logs = q.verified(source, model, group["settings"], public)
    actions = data[name]["actions"]
    check(
      actions.keys() == packets.keys()
      and all(file_sha(model / "run.json") == data[name]["parents"][r]["trace"] for r in ROLES),
      "Detached sample",
    )
    current = {}
    for key, packet in packets.items():
      task = source / "tasks" / key
      frozen = {}
      for role, choice in (
        ("oracle", packet["choices"]["reference"]),
        ("nop", packet["choices"]["absent"]),
        ("constant", group["constant"]["choice"]),
      ):
        pair = driver.judge(packet["profile"], packet["certificate"], choice)
        stamp = q.ledgers.tagged(*pair)
        check(stamp == grade(actions[key][role]), "Control drift")
        add(seen, key, q.runner.base.digest(q.runner.base.encode(choice).encode()), stamp)
        frozen[role] = stamp
      rows = {r: trace(model / r, task, packet, driver, r, logs[r][key], public, actions[key][r], seen) for r in ROLES}
      current[key] = dict(controls=frozen, runs=rows)
    snapshots[index] = current
  results = {}
  for key in packets:
    fixed = snapshots[rep.NAMES[0]][key]["controls"]
    check(all(snapshot[key]["controls"] == fixed for snapshot in snapshots.values()), "Control changed across runs")
    item = results[key] = dict(controls=fixed, arms={})
    for role in ROLES:
      events = {index: v[key]["runs"][role] for index, v in snapshots.items()}
      check(len({r["steps"][0]["request"] for r in events.values()}) == 1, "Different first presentation")
      pairs = {i + j: difference(events[i]["steps"], events[j]["steps"]) for i, j in combinations(events, 2)}
      for (i, j), d in pairs.items():
        if d["event"] == "none":
          check(events[i]["record"] == events[j]["record"], "Score changed without different actions")
      item["arms"][role] = dict(history=events, pairs=pairs)
  return results, len(seen)


def variability(rows, key):
  successes = [sum(run["record"]["rewards"][key] for run in row["history"].values()) for row in rows]
  return dict(
    all=sum(v == len(rep.NAMES) for v in successes),
    any=sum(v > 0 for v in successes),
    changed=sum(0 < v < len(rep.NAMES) for v in successes),
    distribution=dict(Counter(str(v) for v in successes)),
  )


def measure(results):
  count = len(results)
  summary = dict(
    tasks=count, controls={r: sum(x["controls"][r]["rewards"]["reward"] for x in results) for r in CONTROL}, arms={}
  )
  for role in ROLES:
    rows = [x["arms"][role] for x in results]
    rounds = {}
    for index in rep.NAMES:
      histories = [r["history"][index] for r in rows]
      trials = [event for row in histories for event in row["steps"]]
      scores = [r["record"]["rewards"] for r in histories]
      rounds[index] = dict(
        passed=sum(s["reward"] for s in scores),
        optimal=sum(s["at_bound"] for s in scores),
        efficiency=mean(s["efficiency"] for s in scores),
        submitted=sum(r["chosen"] is not None for r in histories),
        turns=len(trials),
        protocol=sum(not e["decoder"]["accepted"] for e in trials),
        truncated=sum(e["finish"] == "length" for e in trials),
        decisions=dict(Counter(r["record"]["status"] for r in histories)),
        prompt_tokens=sum(r["tokens"][0] for r in histories),
        completion_tokens=sum(r["tokens"][1] for r in histories),
      )
    first = [comparison for r in rows for comparison in r["pairs"].values()]
    summary["arms"][role] = dict(
      rounds=rounds,
      passed=variability(rows, "reward"),
      optimal=variability(rows, "at_bound"),
      pairs=len(first),
      divergence=dict(Counter(p["event"] for p in first)),
      shared_initial_response=sum(len({t["steps"][0]["response"] for t in r["history"].values()}) == 1 for r in rows),
      shared_decision=sum(len({t["record"]["decision"] for t in r["history"].values()}) == 1 for r in rows),
      divergence_step=dict(Counter(str(p.get("at", "none")) for p in first)),
    )
  return summary


def run(w, pins):
  check(len(set(pins.values())) == len(rep.NAMES), "Expected distinct observations")
  data = {k: authenticate(w, k, v) for k, v in pins.items()}
  groups = {}
  detail = {}
  total = 0
  for name, group, driver, packets in rep.checked(w, STUDY):
    detail[name], n = evaluate(w, name, group, driver, packets, data)
    total += n
    groups[name] = measure(list(detail[name].values()))
    print(name, len(packets), n, flush=True)
  check(all(row.keys() == groups.keys() for row in data.values()), "Dropped a task family")
  summary = measure([r for group in detail.values() for r in group.values()])
  study = dict(
    format="texsys.trial-stability/1",
    method=file_sha(Path(__file__)),
    input=STUDY,
    reviews=pins,
    summary=summary,
    distinct_scored_inputs=total,
    groups=groups,
    records=detail,
  )
  print(sign(w / "repeatability.json", study), summary, flush=True)


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("work", type=Path)
  p.add_argument("reviews", nargs=len(rep.NAMES))
  args = p.parse_args()
  run(args.work.resolve(), dict(zip(rep.NAMES, args.reviews, strict=True)))
