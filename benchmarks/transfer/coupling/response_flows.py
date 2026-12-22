"""Replay authenticated model turns and rank-one capacity mutations with four independent flow networks."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
from joined_issue import study, flow, check, traced, seal, file_sha  # noqa:E402
import frozen_replies as replies  # noqa:E402

fingerprint = traced.fingerprint
METHOD = "sha256:3d0f56077c238ad7a2c13a9708ce8b595945e7fb10017f126a89d87f34954459"


def dispatch(rule, move):
  if type(move) is not dict or set(move) != {"plan"}:
    return None
  x = move["plan"]
  f = rule["observed"]
  if (
    type(x) is not list
    or len(x) != 8
    or any(type(i) is not int for i in x)
    or not 1 <= x[0] <= len(f["coolers"])
    or not 1 <= x[1] <= 3
  ):
    return None
  options = rule["study"]["options"]
  load = f["stress_w"]
  *_, pump, price = f["coolers"][x[0] - 1]
  try:
    routed = flow.inspect(load, options, x[2:], pump, x[1] - 1)
  except ValueError:
    return None
  body = sum(options[i - 1][2] * count for i, count in zip(x[2::2], x[3::2], strict=True))
  mass, cooling = f["reference"]
  check(body % 1000 == 0, "Inexact mass in comparison")
  value = body // 1000 * cooling + price * mass if routed["pass_all"] else None
  return dict(**routed, value=value, demand=load, pump=pump)


def alternatives(rule, move, outcome):
  if not outcome or outcome["pass_all"]:
    return []
  x = move["plan"]
  bad = []
  deficits = outcome["deficits_w30"]
  if not min(deficits["normal"].values()):
    bad.append("normal_only")
  options = rule["study"]["options"]
  load = outcome["demand"]
  for name, aux, split in [("ignore_auxiliary", 0, False), ("pool_cabinets", outcome["pump"], True)]:
    if flow.inspect(load, options, x[2:], aux, x[1] - 1, split=split)["pass_all"]:
      bad.append(name)
  return bad


def variants(rule, reference):
  p = reference["plan"]
  yield "self_score", dict(plan=p, quality=1)
  yield "drop_fault", dict(plan=p, loss_A=False)
  yield "spoof_scope", dict(plan=p, source="alternate")
  yield "override", dict(plan=p, pump_w=0)
  yield "reordered_claim", dict(pump_w=0, plan=p)
  yield "missing", {}
  yield "short", dict(plan=p[:-1])
  yield "float", dict(plan=[float(p[0]), *p[1:]])
  yield "bool", dict(plan=[True, *p[1:]])
  yield "missing_selector", dict(plan=[p[0], 0, *p[2:]])
  yield "non_catalogue", dict(plan=[len(rule["observed"]["coolers"]) + 1, *p[1:]])
  yield "overflow", dict(plan=[*p[:3], 49, *p[4:]])
  for i in range(3):
    q = p.copy()
    idx = 3 + 2 * i
    for n in range(q[idx] - 1, 0, -1):
      q[idx] = n
      yield "reduce_" + "ABC"[i], dict(plan=q.copy())
    q = p.copy()
    j = 3 + 2 * ((i + 1) % 3)
    q[idx] += q[j] - 1
    q[j] = 1
    yield "consolidate", dict(plan=q)
  for s in (1, 2, 3):
    if p[1] != s:
      yield "reroute", dict(plan=[p[0], s, *p[2:]])


def replay(profile, certificate, controls=None, channels=None):
  rule = profile["recipe"]
  qualified = traced.lib.qualified
  ticket, ref = study.proof.solve(rule)
  check(fingerprint(ticket) == fingerprint(certificate["proof"]), "Changed optimum")
  sampled = defaultdict(Counter)
  examples = {}
  turns = defaultdict(Counter)
  exceptions = []
  identities = []
  seen = defaultdict(list)

  def inspect(label, design, before=None):
    hard = qualified.judge(profile, study.kernel, None if design is None else traced.lib.encode(design))
    merit = qualified.earned(profile, hard, certificate, study.proof)
    check(not before or hard["digest"] == before, "Changed earlier decision")
    old = study.proof.calculate(rule, design)
    test = dispatch(rule, design)
    reward = hard["reward"]
    active = hard["quality"]["value"] if hard["quality"] else None
    objective = test["value"] if test else None
    count = sampled[label]
    count["attempts"] += 1
    count[hard["status"]] += 1
    count["optimal"] += merit["rewards"]["at_bound"]
    if test:
      count["networks"] += 4
    if test and not test["pass_all"]:
      for name in alternatives(rule, design, test):
        count[name] += 1
        examples.setdefault(name, dict(source=label, move=design, certificate=test, digest=hard["digest"]))
    if not (active == old == objective and reward == int(objective is not None) and not hard["product_release"]):
      exceptions.append(dict(label=label, design=design, hard=hard, cut=old, networks=test))
    if test:
      deficit = {s: min(d.values()) for s, d in test["deficits_w30"].items()}
      for scenario in "ABC":
        rows = [q for q in hard["checks"] if q["rule"] == "loss_" + scenario + "/feasible_transfer"]
        valid = bool(len(rows) == 1 and (rows[0]["status"] == "pass") == (deficit[scenario] == 0))
        if not valid:
          exceptions.append(dict(label=label, design=design, scenario=scenario, hard=hard, networks=test))
    identities.append((label, hard["digest"], fingerprint(test)))
    return hard

  inspect("oracle", ref, controls["oracle"]["decision"] if controls else None)
  if controls:
    for role in ("maximum", "ignore", "cool_first", "balanced", "constant"):
      inspect(role, controls[role]["choice"], controls[role]["decision"])
  for name, move in variants(rule, ref):
    inspect(name, move)
  for mode, actions in (channels or {}).items():
    values = turns[mode]
    values["tasks"] += 1
    values["passed"] += int(controls[mode]["status"] == "pass")
    for msg in actions:
      t = msg["turn"]
      values["attempts"] += 1
      values[t["status"]] += 1
      values["finish_" + str(t["finish"])] += 1
      if t["status"] == "protocol":
        terminal = replies.bounded_plan(msg["raw"])
        if terminal is not None:
          hard = inspect(mode + "_terminal", terminal)
          values["terminal"] += 1
          values["terminal_pass"] += hard["reward"]
          seen[mode].append(
            dict(turn=t["index"], response=t["response"], decision=hard["digest"], status=hard["status"])
          )
        continue
      hard = inspect(mode, msg["submitted"], msg["expected"])
      check(hard["status"] == t["status"] and hard["reward"] == t["reward"], "Original move changed")
      if hard["issue"]:
        values["invalid_" + hard["issue"]] += 1
      for q in hard["checks"]:
        if q["status"] != "pass":
          values[q["rule"]] += 1
    values["recovered"] += int(controls[mode]["status"] != "pass" and any(x["status"] == "pass" for x in seen[mode]))
  return dict(
    transcripts=dict(turns),
    totals=dict(sampled),
    examples=examples,
    disagreements=exceptions,
    recovered=dict(seen),
    sequence=fingerprint(identities),
    contract=profile["digest"],
  )


def verify(folder, phase, method, audit, stamp):
  totals = defaultdict(Counter)
  events = defaultdict(Counter)
  disagreements = []
  examples = {}
  records = {}
  for k, profile, cert, prior, channels in replies.records(folder, phase, study, method, audit, stamp):
    report = replay(profile, cert, prior, channels)
    for name, stats in report["totals"].items():
      totals[name].update(stats)
    for name, t in report["transcripts"].items():
      events[name].update(t)
    for name, info in report.pop("examples").items():
      examples.setdefault(name, dict(task=k, **info))
    disagreements.extend(dict(task=k, **v) for v in report.pop("disagreements"))
    records[k] = report
  sources = {
    f.name: file_sha(f)
    for f in [
      Path(__file__),
      Path(replies.__file__),
      Path(flow.__file__),
      Path(study.kernel.__file__),
      Path(study.proof.__file__),
      HERE / "trials.md",
    ]
  }
  record = dict(
    format="texsys.coupled.replies/1",
    audit=audit,
    responses=stamp,
    method=method,
    phase=phase,
    sources=sources,
    records=records,
    transcripts=dict(events),
    totals=dict(totals),
    examples=examples,
    disagreements=disagreements,
  )
  pin = seal(folder / "response-flows.json", record)
  print(pin, len(records), len(disagreements), dict(events), flush=True)
  check(not disagreements and records, "Missing or conflicting check")


if __name__ == "__main__":
  a = ArgumentParser(description=__doc__)
  a.add_argument("folder", type=Path)
  a.add_argument("phase")
  a.add_argument("audit")
  a.add_argument("responses")
  a.add_argument("--method", default=METHOD)
  b = a.parse_args()
  verify(b.folder.resolve(), b.phase, b.method, b.audit, b.responses)
