"""An independent assignment model and an exhaustive integer certificate must agree before publication."""

from __future__ import annotations
from functools import lru_cache
from math import gcd
from pathlib import Path
import sys
from ortools.sat.python import cp_model

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import operating_table as operating  # noqa:E402
from operating_points import POWER, HEAT, check, traced, fingerprint  # noqa:E402
import coupled_limit as kernel  # noqa:E402
import coupled_bound as proof  # noqa:E402

SCOPE = dict(
  project="auxiliary", family="auxiliary", title="Cold-water auxiliaries during electrical transfer", version="39.1.0"
)


def sources():
  return [
    HERE / "auxiliary.txt",
    Path(operating.__file__),
    Path(operating.op.__file__),
    Path(operating.op.routing.__file__),
    *(Path(t.__file__) for study in (POWER, HEAT) for t in (study, study.kernel, study.proof)),
    *POWER.sources(),
    *HEAT.sources(),
  ]


def prompt(record):
  return sources()[0].read_text().strip()


def recipe(f):
  rule = dict(field="aidc", family=SCOPE["family"], observed=f, study=operating.validate(f))
  kernel.validate(rule)
  return rule


def design_space(r):
  f = r["observed"]
  ratings = r["study"]["options"]
  return (f["stress_w"], tuple(map(tuple, ratings)), tuple((t[3], t[4]) for t in f["coolers"]), tuple(f["reference"]))


@lru_cache(maxsize=256)
def independent(stress, options, rows, weights):
  model = cp_model.CpModel()
  mass0, cold0 = weights
  loads = [p * stress for p in (12, 10, 8)]
  machines = []
  sizes = []
  single = []
  masses = []
  for z in range(3):
    counts = [model.new_int_var(0, 48, "") for _ in options]
    using = [model.new_bool_var("") for _ in options]
    model.add_exactly_one(using)
    limits = []
    for i, (va, w, grams) in enumerate(options):
      model.add(counts[i] >= using[i])
      model.add(counts[i] <= 48 * using[i])
      limits.append(30 * min(w, va * 95 // 100))
      masses.append((grams // 1000) * counts[i])
    machines.append(counts)
    sizes.append(sum(a * b for a, b in zip(counts, limits, strict=True)))
    single.append(sum(a * b for a, b in zip(using, limits, strict=True)))
  # All pre-approved rows are open to the solver. A selected row simultaneously determines power and cost.
  plant = [model.new_bool_var("") for _ in rows]
  model.add_exactly_one(plant)
  charge = sum(c * row[1] for c, row in zip(plant, rows, strict=True))
  watts = model.new_int_var(min(p for p, _ in rows) * 30, max(p for p, _ in rows) * 30, "pumps")
  model.add(watts == sum(v * 30 * cost[0] for v, cost in zip(plant, rows, strict=True)))
  wire = [model.new_bool_var("") for _ in range(3)]
  model.add_exactly_one(wire)
  for lost in (-1, 0, 1, 2):
    supply = [size if k != lost else 0 for k, size in enumerate(sizes)]
    model.add(sum(supply) >= sum(loads) + watts)
    connected = [model.new_bool_var("") for _ in range(3)]
    model.add_exactly_one(connected)
    flow = [model.new_int_var(0, q, "") for q in loads]
    for j in range(3):
      model.add(connected[j] <= wire[j] + wire[j - 1])
      model.add(watts <= single[j]).only_enforce_if(connected[j])
      consumption = flow[j] + loads[j - 1] - flow[j - 1]
      model.add(consumption <= supply[j])
      model.add(consumption + watts <= supply[j]).only_enforce_if(connected[j])
  # The original IT-only optimum remains a valid lower bound for this stricter study.
  model.add(sum(masses) >= mass0)
  objective = cold0 * sum(masses) + mass0 * charge
  model.minimize(objective)
  check(not model.validate(), "Invalid CP program")
  opt = cp_model.CpSolver()
  opt.parameters.num_workers = 1
  opt.parameters.random_seed = 0
  opt.parameters.linearization_level = 2
  opt.parameters.max_deterministic_time = 4.0
  result = opt.solve(model)
  if result == cp_model.INFEASIBLE:
    return None, None
  check(result == cp_model.OPTIMAL, "Joint objective not proven")

  def selected(values):
    active = [j for j, c in enumerate(values, 1) if opt.value(c) > 0]
    check(len(active) == 1, "Invalid assignment")
    return active[0]

  y = [selected(plant), selected(wire)]
  for bank in machines:
    idx = selected(bank)
    y.extend((idx, opt.value(bank[idx - 1])))
  value = opt.value(objective)
  check(value == round(opt.best_objective_bound), "Different CP lower bound")
  return value, tuple(y)


def signature(rule):
  load, options, rows, weights = design_space(rule)
  step = gcd(*(30 * min(r[1], r[0] * 19 // 20) for r in options))

  def ceiling(a):
    return (a + step - 1) // step

  profile = []
  for i, (p, cost) in enumerate(rows):
    first = tuple(ceiling(load * s + p * 30) for s in (12, 10, 8, 30))
    profile.append((*rule["observed"]["coolers"][i][:3], first, ceiling(p * 30), cost))
  return fingerprint([rule["family"], rule["study"], [ceiling(load * s) for s in (12, 10, 8)], weights, profile])


def solve(rule):
  ticket, candidate = proof.solve(rule)
  opt, x = independent(*design_space(rule))
  check(ticket["value"] == opt, "Discrete assignment and independent cuts disagree")
  traced.require(opt is not None, "no_joint_reserve")
  cp = dict(plan=list(x))
  check(proof.prove(rule, ticket) == proof.calculate(rule, cp), "No independent confirmation")
  ref = candidate["plan"]
  rows = rule["observed"]["coolers"]
  expensive = dict(plan=[ref[0], ref[1], 4, 48, 4, 48, 4, 48])
  if proof.calculate(rule, expensive) == opt:
    active = [i for i, row in enumerate(rows, 1) if row[3] <= 1100000]
    expensive["plan"][0] = max(active, key=lambda i: rows[i - 1][-1])
  worse = proof.calculate(rule, expensive)
  traced.require(worse is not None and worse > opt, "no_quality_alternative")
  controls = traced.controls(candidate, cp, expensive, [0] * 8)
  controls.update(
    model=dict(plan=[len(rows) + 1, *ref[1:]]),
    unplug=dict(plan=[ref[0], 0, *ref[2:]]),
    overbook=dict(plan=[*ref[:3], 49, *ref[4:]]),
  )
  metrics = dict(
    value=opt, plan=ref, confirm=list(x), eligible=len(rows), frontier=ticket["tested"], form=signature(rule)
  )
  return metrics, ticket, controls


def equivalence(rule, metrics, ticket):
  check(proof.prove(rule, ticket) == metrics["value"] and signature(rule) == metrics["form"], "Changed decision")
  return metrics["form"]
