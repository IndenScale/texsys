"""Independent post-cut test using packaged maximum flow at the granularity of individual UPS outputs."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from fractions import Fraction as F
from math import ceil
from pathlib import Path
from random import Random
import sys
import tomllib
import ortools
from ortools.graph.python import max_flow

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import study_inputs as compiler  # noqa:E402
from study_inputs import read, seal, check, file_sha, fingerprint  # noqa:E402
import dualfeed_limit as judge  # noqa:E402
import dualfeed_bound as proof  # noqa:E402

PLATES = compiler.capture.APP / "nameplate.toml"
SCHEDULE = tomllib.loads(PLATES.read_text())


def supply(data, design):
  kind = data["kind"]
  fixed = kind == "equipment"
  # Read the independent nameplate table in original units. Only ratings with named body masses are available.
  sheet = SCHEDULE[kind]
  options = []
  masses = dict(sheet["mass_kg"])
  watt = ceil(F(*data["rated_w"]) + F(*data["half_step_w"]))
  for volt, current in sheet["ratings"]:
    if volt not in masses:
      continue
    body = int(F(masses[volt]) * 1000)
    if fixed:
      units = 0
      for clients in range(1, 9):
        if F(watt * clients) * 20 / 19 > volt or watt * clients > current or F(watt, 230) * 20 / 19 > 10:
          break
        units = clients
    else:
      units = min(current * 30000, volt * 28500)
    options.append((units, body))
  alive = []
  weight = 0
  for domain, (part, how_many) in enumerate(zip(design[::2], design[1::2], strict=True)):
    n, m = options[part - 1]
    alive.extend([(domain, n)] * how_many)
    weight += m * how_many
  clients = [12, 10, 8]
  return alive, weight, clients if fixed else [n * watt for n in clients]


def totals(data, plan):
  units, mass, requirement = supply(data, plan)
  flow = []
  for outage in [-1, 0, 1, 2]:
    graph = max_flow.SimpleMaxFlow()
    for i, r in enumerate(requirement, 1):
      graph.add_arc_with_capacity(i, 4, r)
    for index, (zone, available) in enumerate(units, 5):
      if zone == outage:
        continue
      graph.add_arc_with_capacity(0, index, available)
      for group, neighbors in enumerate([(0, 1), (1, 2), (2, 0)], 1):
        if zone in neighbors:
          graph.add_arc_with_capacity(index, group, available)
    check(graph.solve(0, 4) == graph.OPTIMAL, "Flow solver interrupted")
    flow.append(sum(requirement) - graph.optimal_flow())
  return flow, mass


def probes(rule, metrics):
  digest = fingerprint(rule)
  rng = Random(int(digest[7:], 16))
  t = rule["study"]
  n = len(t["options"])
  upper = t["maximum_per_zone"]
  ref = metrics["plan"]
  chosen = {tuple(ref): "least_mass", tuple([n, upper] * 3): "maximum"}
  for name, entry in metrics["attacks"].items():
    chosen[tuple(entry["plan"])] = name
  for slot in range(6):
    for step in (-1, 1):
      x = ref.copy()
      x[slot] += step
      if 1 <= x[slot] <= (upper if slot % 2 else n):
        chosen.setdefault(tuple(x), "neighbor")
  for _ in range(36):
    plan = tuple(rng.randint(1, upper if i % 2 else n) for i in range(6))
    chosen.setdefault(plan, "random")
  return sorted(chosen.items())


def review(w, phase, pin):
  source = w / "release/dualfeed" / (phase + ".json")
  check(file_sha(source) == pin, "Untrusted portfolio")
  report = read(source)
  check(
    report["phase"] == phase and report["sensor"] == compiler.SENSOR and report["name"] == "dualfeed",
    "Unknown service test",
  )
  root = source.parent / phase / "batch/release"
  logs = {}
  inputs = {}
  count = Counter()
  for tag, entry in report["group"]["entries"].items():
    if not entry.get("task"):
      continue
    packet = read(root / "parts" / entry["subject"] / "packet.json")
    rule = packet["profile"]["recipe"]
    check(
      entry["contract"] == packet["profile"]["digest"]
      and fingerprint(rule["study"]) == judge.TERMS[rule["observed"]["kind"]],
      "Unregistered assumptions",
    )
    judge.validate(rule)
    key = fingerprint(rule)
    inputs[tag] = key
    if key in logs:
      continue
    rows = []
    for proposal, kind in probes(rule, entry["metrics"]):
      plan = list(proposal)
      missing, weight = totals(rule["observed"], plan)
      outcome, quality = judge.assess(rule, plan)
      cost = proof.calculate(rule, {"plan": plan})
      good = not any(missing)
      check(
        all(x["status"] == "pass" for x in outcome) == good
        and (quality["value"] if quality else None) == cost == (weight if good else None)
        and (not good or weight >= entry["metrics"]["value"]),
        "Unserved loss case or mass contradiction",
      )
      count["accepted" if good else "refused"] += 1
      if not missing[0] and not good:
        count["only_after_loss"] += 1
      rows.append([plan, kind, missing, weight])
    logs[key] = dict(witness=fingerprint(rows), samples=len(rows), blocked=sum(any(row[2]) for row in rows))
  check(file_sha(source) == pin, "Portfolio changed")
  return dict(
    format="texsys.transfer.maxflow/1",
    release=pin,
    phase=phase,
    engine=ortools.__version__,
    controls={
      p.name: file_sha(p)
      for p in [
        Path(__file__),
        Path(judge.__file__),
        Path(proof.__file__),
        PLATES,
        compiler.capture.TOOLS / "time_series/uv.lock",
      ]
    },
    inputs=inputs,
    rules=logs,
    counts=dict(count),
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("phase", choices=compiler.PHASES)
  p.add_argument("pin")
  a = p.parse_args()
  w = a.home.resolve()
  result = review(w, a.phase, a.pin)
  path = w / "release/dualfeed" / (a.phase + "-review.json")
  print(seal(path, result), result["counts"], flush=True)
