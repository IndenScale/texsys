"""Reopen pinned trials and test commitments under unchanged engineering contracts."""

from __future__ import annotations
from argparse import ArgumentParser
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [
  str(ROOT / "tools/assessment_lab/scenarios"),
  str(ROOT / "tools/environment_factory/partial_design"),
  str(HERE),
  str(HERE.parent),
]
import completion as fill  # noqa:E402
import instruments as view  # noqa:E402
import frozen_replies as rp  # noqa:E402
import file_policy  # noqa:E402
from instruments import dump, file_sha, fingerprint, check  # noqa:E402
from outcome import summary  # noqa:E402


def policy():
  files = [
    Path(__file__),
    Path(fill.__file__),
    Path(view.__file__),
    Path(rp.__file__),
    Path(rp.capture.__file__),
    HERE / "outcome.py",
    HERE / "protocol.md",
  ]
  return dict(
    format="texsys.fixed.diagnostic/1",
    code={p.name: file_sha(p) for p in files},
    engine=fingerprint(file_policy.freeze()),
    model=rp.vr.paired.MODEL,
  )


def confirm(scope, profile, cert, move, expected):
  state = view.evaluate(scope, profile, cert, move, visual=False)
  h, m = state["decision"], state["merit"]
  check(
    h["digest"] == expected["decision"]
    and h["status"] == expected["status"]
    and m["rewards"] == expected["rewards"]
    and m["digest"] == expected["merit"],
    "Unconfirmed history",
  )
  return h


def replay(scope, profile, cert, prior, channels):
  rule = profile["recipe"]
  study = fill.model(scope, rule)
  _, ticket, controls = study.solve(rule)
  check(fingerprint(ticket) == fingerprint(cert["proof"]), "Changed objective")
  bank = {}

  def conditional(key):
    if key is None:
      return None
    idx = fingerprint(list(key))
    if idx in bank:
      return idx
    try:
      r = fill.solve(scope, rule, key)
    except view.traced.lib.Outside as e:
      bank[idx] = dict(fixed=list(key), status="indeterminate", reason=str(e))
      return idx
    answer = r["plan"]
    if answer is None:
      check(r["conditional"] is None and scope == "joint", "Unsupported witness")
      r.update(status="infeasible", decision=None)
    else:
      visual = scope == "joint"
      state = view.evaluate(scope, profile, cert, answer, visual=visual)
      h = state["decision"]
      value = h["quality"]["value"] if h["quality"] else None
      check(h["status"] in ("pass", "fail") and r["conditional"] == value, "Disputed completion")
      r.update(
        status=h["status"], decision=h["digest"], merit=state["merit"]["digest"], rewards=state["merit"]["rewards"]
      )
    bank[idx] = r
    return idx

  ref = controls["reference"]
  confirm(scope, profile, cert, ref, prior["oracle"])
  fixed = prior["constant"]["choice"]
  confirm(scope, profile, cert, fixed, prior["constant"])
  base = dict(
    oracle=conditional(fill.prefix(scope, rule, ref)),
    constant=conditional(fill.prefix(scope, rule, fixed)),
    uniform=conditional(fill.control(scope, rule)),
  )
  if base["oracle"]:
    check(bank[base["oracle"]].get("rewards", {}).get("at_bound") == 1, "Original optimum lost")
  else:
    raise ValueError("Original optimum has no choice")
  traces = {}
  for mode, answers in channels.items():
    events = []
    for i, (msg, expected) in enumerate(zip(answers, prior[mode]["history"], strict=True), 1):
      move = msg["submitted"]
      t = msg["turn"]
      check(t["index"] == i and t["status"] == expected["status"] and t["finish"] == expected["finish"], "Wrong event")
      event = dict(
        index=i,
        status=t["status"],
        finish=t["finish"],
        response=t["response"],
        tokens=t["usage"]["completion_tokens"],
        attempt=None,
      )
      if t["status"] != "protocol":
        h = confirm(scope, profile, cert, move, expected)
        check(msg["expected"] == h["digest"] and h["reward"] == t["reward"], "Changed candidate")
        idx = conditional(fill.prefix(scope, rule, move))
        event.update(
          attempt=idx,
          original=h["digest"],
          candidate=t["candidate"],
          reward=h["reward"],
          optimal=expected["rewards"]["at_bound"],
        )
        if h["reward"]:
          check(
            idx and bank[idx].get("conditional") and bank[idx]["conditional"] <= h["quality"]["value"],
            "Forfeited feasible design",
          )
      else:
        check(move is None and msg["expected"] is None and not t["reward"], "Unexpected submission")
      events.append(event)
    check(
      1 <= len(events) <= 3
      and all(v["status"] != "pass" for v in events[:-1])
      and (events[-1]["status"] == "pass") == bool(prior[mode]["rewards"]["reward"]),
      "Lost episode",
    )
    traces[mode] = events
  return dict(
    contract=profile["digest"],
    observation=fingerprint(rule),
    certificate=cert["digest"],
    controls=base,
    bank=bank,
    episodes=traces,
  )


def run(src, scope, phase, audit, stamp):
  method = rp.pinned(src / "audit/review.json", audit)["protocol"]
  tasks = {}
  for key, profile, certificate, prior, channels in rp.records(src, phase, view.MODELS[scope], method, audit, stamp):
    check(key not in tasks, "Duplicated task")
    tasks[key] = replay(scope, profile, certificate, prior, channels)
    if len(tasks) % 10 == 0:
      print(len(tasks), flush=True)
  check(tasks, "No tasks")
  return dict(
    protocol=method, audit=audit, responses=stamp, scope=scope, phase=phase, summary=summary(tasks), tasks=tasks
  )


def cli():
  p = ArgumentParser()
  p.add_argument("out", type=Path)
  a = p.add_subparsers(dest="action", required=True)
  a.add_parser("freeze")
  b = a.add_parser("audit")
  b.add_argument("src", type=Path)
  b.add_argument("scope", choices=fill.SCOPES)
  b.add_argument("phase", choices=("dev", "first", "second"))
  for k in ["method", "audit", "responses"]:
    b.add_argument("--" + k, required=True)
  opt = p.parse_args()
  frozen = policy()
  if opt.action == "freeze":
    print(dump(opt.out, frozen))
    return
  check(rp.pinned(opt.out.parents[1] / "policy.json", opt.method) == frozen, "Diagnostic method changed")
  result = run(opt.src, opt.scope, opt.phase, opt.audit, opt.responses)
  check(policy() == frozen, "Method changed during replay")
  print(dump(opt.out, dict(method=opt.method, **result)))


if __name__ == "__main__":
  cli()
