"""Compile scoped link schedules into robust aggregate cable-containment exercises."""

from __future__ import annotations
from copy import deepcopy
from math import pi, floor
from pathlib import Path
import sys

from ortools.sat.python import cp_model

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import fabric_tables as ft  # noqa:E402
from fabric_tables import observation as observe, lib, require, fingerprint, Reading  # noqa:E402
import containment as kernel  # noqa:E402
import corridor_bound as proof  # noqa:E402
import dispatch  # noqa:E402

__all__ = ["observe", "Reading"]
SCOPE = dict(
  project="corridor",
  family="cable_corridor",
  title="Protected pathways for published fabric schedules",
  version="23.0.0",
)
check = lib.check


def dependencies():
  return dict(common=lib.file_sha(Path(dispatch.__file__)), tables=lib.file_sha(Path(ft.__file__)))


def recipe(observed):
  return dict(field="aidc", family=SCOPE["family"], observed=observed, study=kernel.STUDY)


def catalog(terms, *, robust=True, mass=True, area=True):
  d = terms["diameter_um"] + terms["diameter_tolerance_um"] * int(robust)
  cross = pi * (d / 2000) ** 2
  items = [(0, 0, 0)]
  for stack in terms["stacks"]:
    for w, h, limit, cost in terms["sections"]:
      ceilings = []
      if area:
        ceilings.append(floor(0.5 * w * h / cross))
      if mass:
        ceilings.append(floor(limit / terms["linear_mass_g_m"]))
      items.append((len(items), stack * min(ceilings), stack * cost))
  return items


def minimum(rule, *, robust=True, mass=True, area=True, retention=True):
  s = rule["study"]
  lots = [qty for _, qty in rule["observed"]["populations"]]
  choices = catalog(s, robust=robust, mass=mass, area=area)
  model = cp_model.CpModel()
  rows = []
  for n in lots:
    amounts = [model.new_int_var(0, n, "") for _ in range(3)]
    model.add(sum(amounts) == n)
    if retention:
      for a, b in ((0, 1), (0, 2), (1, 2)):
        model.add(2 * (amounts[a] + amounts[b]) >= n)
    rows.append(amounts)
  codes = []
  parts = []
  for i, run in enumerate(s["lengths_m"]):
    pos = model.new_int_var(0, len(choices) - 1, "")
    places = model.new_int_var(0, max(c[1] for c in choices), "")
    fees = model.new_int_var(0, max(c[2] for c in choices), "")
    model.add_allowed_assignments([pos, places, fees], choices)
    occupied = sum(row[i] for row in rows)
    model.add(occupied <= places)
    parts.append((fees + s["cable_charge_per_m"] * occupied) * run)
    codes.append(pos)
  model.minimize(sum(parts))
  engine = cp_model.CpSolver()
  engine.parameters.num_workers = 1
  engine.parameters.random_seed = 0
  engine.parameters.max_deterministic_time = 2
  status = engine.solve(model)
  if status == cp_model.INFEASIBLE:
    return None, 0
  require(status == cp_model.OPTIMAL, "routing_solver_budget")
  design = [[engine.value(x) for x in row] for row in [codes, *rows]]
  value = engine.value(sum(parts))
  check(engine.best_objective_bound == value, "No exact integer optimum")
  return dict(plan=design), value


def thirds(q):
  return [(q + i) // 3 for i in range(3)]


def solve(rule):
  kernel.validate(rule)
  optimum = proof.certificate(rule)
  choice, value = minimum(rule)
  check(value == optimum["value"], "Tray enumeration and allocation disagree")
  require(choice, "outside_catalog")
  check(proof.prove(rule, optimum) == proof.calculate(rule, choice), "No witness")
  lots = [r[1] for r in rule["observed"]["populations"]]
  count = len(catalog(rule["study"])) - 1
  large = dict(plan=[[count] * 3, *[thirds(v) for v in lots]])
  alternate = proof.calculate(rule, large)
  require(alternate is not None and value < alternate, "constant_installation_cost")
  initial = dict(plan=[[0, 0, 0], *[[0, 0, 0] for _ in lots]])
  omit = deepcopy(choice)
  row = omit["plan"][1]
  row[row.index(max(row))] -= 1
  loss = deepcopy(large)
  loss["plan"][1] = [lots[0], 0, 0]
  tiny = dict(plan=[[0, 0, 0], *large["plan"][1:]])
  plan = choice["plan"]
  controls = dict(
    reference=choice,
    alternative=large,
    initial=initial,
    absent=None,
    missing={},
    invalid=[],
    loss=loss,
    short=omit,
    no_trays=tiny,
    boolean=dict(plan=[[True, 0, 0], *plan[1:]]),
    fraction=dict(plan=[[1.0, 0, 0], *plan[1:]]),
    unknown=dict(plan=[[count + 1, 0, 0], *plan[1:]]),
    omitted=dict(plan=plan[:-1]),
    claim=dict(plan=plan, passed=True),
  )
  tested = {}
  for name, decl in (
    ("nominal", {"robust": False}),
    ("mass_only", {"area": False}),
    ("area_only", {"mass": False}),
    ("normal_only", {"retention": False}),
  ):
    relaxed, cost = minimum(rule, **decl)
    check(relaxed and cost <= value, "Relaxation increased the optimum")
    rejected = proof.calculate(rule, relaxed) is None
    if rejected:
      controls[name] = relaxed
    else:
      check(cost == value, "Different optimum under identical rules")
    tested[name] = dict(value=cost, rejected=rejected, underpriced=value - cost, choice=fingerprint(relaxed))
  metrics = dict(
    value=value,
    alternative=alternate,
    feasible=optimum["feasible_banks"],
    choices=optimum["considered"],
    optimal=optimum["best_banks"],
    ablations=tested,
  )
  return metrics, optimum, controls


def equivalence(rule, metrics, ticket):
  return fingerprint(dict(study=rule["study"], demand=sorted(v for _, v in rule["observed"]["populations"])))


def judge(profile, certificate, candidate):
  return dispatch.grade(profile, certificate, candidate, kernel, proof)


def packet(code, r, lineage, ticket, answers):
  profile = lib.qualified.bind(r, lineage, kernel)
  cert = lib.qualified.certificate(profile, ticket, proof)
  controls = {}
  grades = {}
  for k, case in answers.items():
    report, score = judge(profile, cert, case)
    wanted = (
      "pass"
      if k in {"reference", "alternative"}
      else "indeterminate"
      if k in {"absent", "missing"}
      else "error"
      if k == "invalid"
      else "fail"
    )
    check(
      report["status"] == wanted and score["rewards"]["at_bound"] == int(k == "reference"), "Control " + k + " failed"
    )
    controls[k] = {a: report[a] for a in ("candidate", "digest", "status", "metrics", "reward")}
    grades[k] = score
  return dict(
    name=code.lower() + "-corridor",
    record=lib.delivery.record(profile, "aidc", code, "Cable corridor " + code, answers["initial"]),
    profile=profile,
    certificate=cert,
    choices=answers,
    controls=controls,
    grades=grades,
  )


def prompt(record):
  return """Design the common crossing of three physically distinct cable routes A, B and C
for the fabric populations in observed.populations. Each [label, quantity] is
a separate tier. Use the given cable counts verbatim, without converting from
switches, GPUs, or nodes. Model one equivalent optical cable for each count.
No operational connectivity or end-to-end reach is guaranteed in this exercise.

Return plan [[kitA,kitB,kitC],[a0,b0,c0],...]. Use only nonnegative integers.
Give one allocation row per tier in order. Each row must sum to its quantity.
After losing any single route retain at least half of each tier, rounded up.
Each path has one kit. Kit 0 has no trays and must be empty. Kit 1+6*i+j gives
study.stacks[i] identical independent trays of type study.sections[j], both
zero-based. Each type specifies clear width and height in mm, net payload in
grams per metre per tray and charge per metre per tray.

Spread a path's load evenly among its trays. Test the most loaded tray (round
up to whole cables). Use maximum cable diameter including the full positive
tolerance. Total circular area on a tray may occupy at most half its clear
rectangular area. Each cable contributes study.linear_mass_g_m to the line
load and must fit the payload rating. Do not round physical capacities up.
The study omits bend geometry, termination, tray self-weight (net rating),
brackets, other services and anchor checks.

Minimize installed cost: for each path multiply its length in study.lengths_m
by (tray count times tray charge plus number of cables times cable_charge_per_m),
then sum over the three paths."""
