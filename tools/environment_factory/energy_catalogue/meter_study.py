"""Independently optimize all primary and alternate assignments using binary CP-SAT variables."""

from functools import lru_cache
from pathlib import Path
import sys
from ortools.sat.python import cp_model

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "scoped")]
import traced  # noqa:E402
from traced import check, require, fingerprint  # noqa:E402
import meter_limit as kernel  # noqa:E402
import meter_bound as proof  # noqa:E402

SCOPE = dict(
  project="metering", family="metering", title="Plan metering sections for three operating points", version="48.1.0"
)


def sources():
  return [HERE / "metering.txt"]


def prompt(record):
  return sources()[0].read_text().strip()


def recipe(f):
  r = dict(family="metering", field="aidc", observed=f, study=dict(kernel.TERMS))
  kernel.validate(r)
  return r


def signature(r):
  f = r["observed"]
  # Ignore device order, stage order and a common unit multiplier in decision counts.
  from itertools import permutations
  from math import gcd

  rows = f["input_mw"]
  scale = gcd(*(x for row in rows for x in row), *f["limits_mw"])
  order = min(
    (
      tuple(f["limits_mw"][j] // scale for j in cols),
      tuple(sorted(tuple(row[j] // scale for j in cols) for row in rows)),
    )
    for cols in permutations(range(3))
  )
  return fingerprint([r["family"], r["study"], order])


@lru_cache(maxsize=1024)
def independent(rows, limits, worst=False):
  model = cp_model.CpModel()
  pairs = [(a, b) for a in range(3) for b in range(3) if a != b]
  options = []
  for i in range(len(rows)):
    variables = {pair: model.new_bool_var("") for pair in pairs}
    model.add_exactly_one(variables.values())
    options.append(variables)
  # A consistent relabeling takes device zero to (0,1) for any feasible plan.
  model.add(options[0][0, 1] == 1)
  campaigns = [[] for _ in range(3)]
  for offline in (-1, 0, 1, 2):
    for zone in range(3):
      if zone == offline:
        continue
      active = [sum(x for (a, b), x in group.items() if (b if a == offline else a) == zone) for group in options]
      model.add(sum(active) <= (3 if offline < 0 else 4))
      if offline < 0:
        model.add(sum(active) >= 2)
      for phase in range(3):
        demand = sum(x * row[phase] for row, x in zip(rows, active, strict=True))
        campaigns[phase].append(demand)
  peaks = []
  for loads, bound in zip(campaigns, limits, strict=True):
    peak = model.new_int_var(0, bound, "")
    model.add_max_equality(peak, loads)
    peaks.append(peak)
  (model.maximize if worst else model.minimize)(sum(peaks))
  check(not model.validate(), "Invalid integer model")
  solver = cp_model.CpSolver()
  solver.parameters.num_workers = 1
  solver.parameters.random_seed = 0
  solver.parameters.max_deterministic_time = 4.0
  result = solver.solve(model)
  if result == cp_model.INFEASIBLE:
    return None, None
  check(
    result == cp_model.OPTIMAL and solver.value(sum(peaks)) == round(solver.best_objective_bound),
    "Unproven isolated assignment",
  )
  plan = tuple(v for group in options for pair, x in group.items() if solver.value(x) for v in pair)
  return solver.value(sum(peaks)), plan


def solve(r):
  f = r["observed"]
  rows = tuple(map(tuple, f["input_mw"]))
  limits = tuple(f["limits_mw"])
  ticket, winner = proof.solve(r)
  value, model = independent(rows, limits)
  check(value == ticket["value"], "Partition proof and CP-SAT disagree")
  require(value is not None, "insufficient_measurement_budget")
  cp = dict(plan=list(model))
  check(proof.prove(r, ticket) == proof.calculate(r, cp), "Mismatched CP solution")
  high, second = independent(rows, limits, True)
  check(high is not None and high >= value, "Alternative disappeared")
  require(high > value, "no_quality_alternative")
  alt = dict(plan=list(second))
  check(high == proof.calculate(r, alt), "Unconfirmed upper extreme")
  ref = winner["plan"]
  controls = traced.controls(winner, cp, alt, [0] * len(ref))
  controls.update(
    same=dict(plan=[ref[0], ref[0], *ref[2:]]),
    wrong_section=dict(plan=[3, *ref[1:]]),
    negative=dict(plan=[-1, *ref[1:]]),
    stranded=dict(plan=[v for a in ref[::2] for v in (a, (a + 1) % 3)]),
    duplicated=dict(plan=[0, 1] * len(rows)),
  )
  # Two-device groups can fit when all six channels in aggregate allow a cycle.
  # Replace a legal cycle with one forcing all primaries onto two sections.
  if proof.calculate(r, controls["stranded"]) is not None:
    controls["stranded"] = dict(plan=[v for j in range(len(rows)) for v in (int(j >= 3), 2)])
  metrics = dict(value=value, plan=ref, confirm=list(model), worst=high, form=signature(r))
  return metrics, ticket, controls


def equivalence(rule, metrics, ticket):
  check(proof.prove(rule, ticket) == metrics["value"] and signature(rule) == metrics["form"], "Changed study")
  return metrics["form"]
