"""Exploratory audit of the finite rule surfaces, development-only blind controls and full-cohort scores."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter, defaultdict
from fractions import Fraction
from itertools import product
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import replay  # noqa:E402
from replay import x, check, read, POLICY, TRIALS  # noqa:E402

proof = x.study.proof


def description(family, values):
  if family == "directbanks":
    count, bodies = values
    facts = dict(small=count, large=count, bodies=bodies)
    spec = x.study.bind(facts, x.study.tables())
    check(proof.describe(spec) == (family, *values), "Channels do not match")
    ticket, _, _ = x.study.inspected(x.study.formulation(spec), (family, *values))
  else:
    ticket = proof.summary((family, *values))
  if not ticket["feasible"]:
    return "infeasible", None
  if ticket["minimum"] == ticket["maximum"]:
    return "no_quality_separation", None
  return "graded", x.fingerprint([family, ticket["classes"]])


def bounds(family):
  if family == "directbanks":
    return product(range(1, 257), (1, 2))
  check(family == "racksteps", "Unsupported task")
  # Final service enforces <=14, a negative residual capacity is infeasible.
  # Position C has the most free height and the largest rating for both through states.
  return ((a, b, c) for a, b, c in product(range(15), repeat=3) if max(a, b) <= c)


def envelope(family):
  counts = Counter()
  forms = defaultdict(list)
  for code in bounds(family):
    kind, stamp = description(family, code)
    counts[kind] += 1
    if stamp:
      forms[stamp].append(list(code))
  return dict(counts=dict(counts), effective=len(forms), classes=dict(forms))


def index(home, family, phase, ledger):
  session, receipt = replay.batch(home, phase + "/" + family)
  session.inputs(receipt)
  records = read(session.path / "input.json")["units"]
  folders = session.source / "parts"
  data = {}
  for key, r in records.items():
    packet = read(folders / r["source"] / "packet.json")
    recipe = packet["profile"]["recipe"]
    typ, *values = proof.describe(recipe)
    if typ == "racksteps":
      values = [min(v, 14) for v in values]
    check(
      typ == family
      and key == packet["name"]
      and r["form"] in ledger["classes"]
      and values in ledger["classes"][r["form"]],
      "Out-of-envelope exercise",
    )
    data[key] = (r["form"], packet)
  check(data, "Empty cohort")
  return data, session.evaluator


def blind(records, balanced):
  unique = {}
  weights = Counter()
  for form, packet in records.values():
    unique[form] = packet
    weights[form] += 1
  support = defaultdict(int)
  grade = defaultdict(Fraction)
  for form, packet in unique.items():
    spec = packet["profile"]["recipe"]
    code = proof.describe(spec)
    ticket = packet["certificate"]["proof"]
    target = proof.prove(spec, ticket)
    weight = 1 if balanced else weights[form]
    for plan in proof.alternatives(code):
      support[plan] += weight
      grade[plan] += weight * Fraction(target, proof.price(code[0], plan))

  def pick(v):
    return dict(plan=list(v))

  return dict(
    support=pick(min(support, key=lambda p: (-support[p], -grade[p], p))),
    efficiency=pick(min(support, key=lambda p: (-grade[p], -support[p], p))),
  )


def count(rows):
  if not rows:
    return dict(total=0, passed=0, optimal=0, efficiency=None)
  return dict(
    total=len(rows),
    passed=sum(r["pass"] for r in rows),
    optimal=sum(r["optimal"] for r in rows),
    efficiency=sum(r["ratio"] for r in rows) / len(rows),
  )


def evaluate(data, driver, policy, prior):
  rows = {}
  distinct = {}
  for key, (form, packet) in data.items():
    hard, merit = driver.judge(packet["profile"], packet["certificate"], policy)
    r = merit["rewards"]
    stamp = {"pass": r["reward"], "optimal": r["at_bound"], "ratio": r["efficiency"]}
    check(
      hard["status"] in ("pass", "fail")
      and stamp["pass"] == hard["reward"]
      and distinct.setdefault(form, stamp) == stamp,
      "Task class not decision-equivalent",
    )
    rows[key] = dict(form=form, decision=hard["digest"], merit=merit["digest"], **stamp)
  return dict(
    records=count(list(rows.values())),
    classes=count(list(distinct.values())),
    new=count([row for k, row in distinct.items() if k not in prior]),
    choices=x.fingerprint(rows),
  )


def measure(home, family):
  universe = envelope(family)
  observed = set()
  results = {}
  for phase in x.STAGES:
    data, driver = index(home, family, phase, universe)
    if phase == "dev":
      controls = {}
      for label, weight in [("frequency", False), ("distinct", True)]:
        controls.update({label + "_" + k: p for k, p in blind(data, weight).items()})
      controls["original"] = x.confirmed(home, POLICY)["controls"][family]["plan"]
    results[phase] = {k: evaluate(data, driver, policy, observed) for k, policy in controls.items()}
    observed.update(form for form, _ in data.values())
    print(family, phase, len(data), len(observed), universe["effective"], flush=True)
  check(observed <= universe["classes"].keys(), "Outside registered study")
  return dict(
    universe=universe,
    observed=len(observed),
    remaining=sorted(universe["classes"].keys() - observed),
    decisions=controls,
    phases=results,
  )


def main(home):
  x.confirmed(home, POLICY)
  report = {k: measure(home, k) for k in x.KINDS}
  for k in report:
    print(k, report[k]["decisions"])
  print(
    x.paired.sign(
      home / "blind.json",
      dict(
        format="texsys.blind-control/1",
        policy=POLICY,
        trials=TRIALS,
        script=x.file_sha(Path(__file__)),
        adapter=x.file_sha(Path(replay.__file__)),
        report=report,
      ),
    )
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  main(p.parse_args().home.resolve())
