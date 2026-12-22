"""A separate CP-SAT circuit formulation, controls and packet authoring for optical coverage studies."""

from __future__ import annotations
from copy import deepcopy
from itertools import product
from ortools.sat.python import cp_model

from flat_paths import require, encode, lab
import imaging as public
import imaging_proof as proof

check = lab.check

INSTRUCTION = """Program a sequence of static inspection exposures for a flat cut part.
The list observed.boxes contains every internal aperture as [left,bottom,right,top].
Use the numeric micrometre coordinates directly. They have already been converted
from the source drawing. The origin is at the nominal centre of the part envelope.
The camera stays axis-aligned. Select distinct indices in study.stops_um, zero based,
in the order of exposures. Submit plan as that list. At most study.capacity images.
Each complete aperture box must fit in at least one individual image. At each stop
the usable field is study.field_um centred on the actual camera position, after
removing study.border_um from EACH edge. Independently on each axis the actual
centre may differ by up to study.offset_um from the commanded stop. The entire
box must fit in the same image for the entire error interval. Boundaries count.
Minimize nominal total cycle time in integer milliseconds. Travel from study.home_um,
stop for each exposure and return home. The independent X and Y axes move concurrently,
starting and ending at rest on each leg. Their common limits are study.speed_um_s V
and study.accel_um_s2 A. For axis distance D, the minimum time in seconds is
2*sqrt(D/A) if D*A<=V*V and D/V + V/A otherwise. Each leg takes the slower axis
time rounded UP to a whole millisecond. Add study.exposure_ms per image.
This study certifies projected coverage and ideal motion only. It does not
certify focus, object identity, dimensional accuracy, or real defect detection."""


def prompt(record):
  return INSTRUCTION


def covered(box, p, o):
  # Independent rectangular corner tests for all extreme camera positions.
  for i in (0, 1):
    for boundary, drift in product((box[i], box[i + 2]), (-o["offset_um"], o["offset_um"])):
      if 2 * (abs(boundary - p[i] - drift) + o["border_um"]) > o["field_um"][i]:
        return False
  return True


def circuit(r):
  o = r["study"]
  pts = o["stops_um"] + [o["home_um"]]
  home = len(pts) - 1
  model = cp_model.CpModel()
  visit = [model.new_bool_var(f"b_{i}") for i in range(home)]
  model.add(sum(visit) <= o["capacity"])
  for box in r["observed"]["boxes"]:
    model.add_bool_or(visit[i] for i in range(home) if covered(box, pts[i], o))
  moves = {(i, j): model.new_bool_var(f"e_{i}_{j}") for i in range(len(pts)) for j in range(len(pts)) if i != j}
  arcs = [(i, i, v.Not()) for i, v in enumerate(visit)]
  arcs.extend((i, j, edge) for (i, j), edge in moves.items())
  model.add_circuit(arcs)
  model.minimize(
    o["exposure_ms"] * sum(visit) + sum(public.travel(pts[i], pts[j], o) * edge for (i, j), edge in moves.items())
  )
  worker = cp_model.CpSolver()
  worker.parameters.num_workers = 1
  worker.parameters.random_seed = 0
  worker.parameters.max_deterministic_time = 6
  worker.parameters.max_time_in_seconds = 35
  state = worker.solve(model)
  if state == cp_model.INFEASIBLE:
    return None
  require(state == cp_model.OPTIMAL, "circuit_proof_budget")
  path = {i: j for (i, j), edge in moves.items() if worker.boolean_value(edge)}
  order = []
  v = path[home]
  while v != home:
    check(v not in order, "Unexpected subcycle")
    order.append(v)
    v = path[v]
  cost = round(worker.objective_value)
  check(worker.best_objective_bound == cost and proof.calculate(r, dict(plan=order)) == cost, "Circuit audit")
  return dict(plan=order, cost=cost)


def combinations_count(r, center=False, drift=True):
  groups = []
  o = r["study"]
  for b in r["observed"]["boxes"]:
    if center:
      x = (b[0] + b[2]) // 2
      y = (b[1] + b[3]) // 2
      b = [x, y, x, y]
    groups.append(
      sum(
        1 << i for i, p in enumerate(o["stops_um"]) if public.surplus(b, p, o if drift else dict(o, offset_um=0)) >= 0
      )
    )
  minimal = sorted(set(groups), key=int.bit_count)
  unique = [m for i, m in enumerate(minimal) if not any(t & m == t for t in minimal[:i])]
  return {s for s in range(1, 1 << len(o["stops_um"])) if s.bit_count() <= o["capacity"] and all(m & s for m in unique)}


def measure(r):
  public.validate(r)
  ticket, design = proof.solve(r)
  solver = circuit(r)
  direct = combinations_count(r)
  check(bool(ticket) == bool(solver) == bool(direct), "Disagreement on existence")
  require(ticket, "no_complete_acquisition")
  check(ticket["value"] == solver["cost"], "Disagreement on optimum")
  minimal = proof.covers(r)
  check(
    set(minimal) == {s for s in direct if not any(s ^ (1 << k) in direct for k in proof.expand(s))},
    "Missing minimal cover",
  )
  for box in r["observed"]["boxes"]:
    for p in r["study"]["stops_um"]:
      check(
        (public.surplus(box, p, r["study"]) >= 0) == proof.inside(box, p, r["study"]) == covered(box, p, r["study"]),
        "Unstable edge",
      )
  center = combinations_count(r, center=True)
  nominal = combinations_count(r, drift=False)
  check(direct <= center and direct <= nominal, "Increasing field lost a solution")
  total = sum(1 for s in range(1, 1 << len(r["study"]["stops_um"])) if s.bit_count() <= r["study"]["capacity"])
  metrics = dict(
    solver=solver,
    subsets=total,
    valid=len(direct),
    center_additional=len(center - direct),
    nominal_additional=len(nominal - direct),
    minimum_images=ticket["smallest"],
    images_at_best=len(design["plan"]),
    optimal_ms=ticket["value"],
    distinct=ticket["solutions"],
  )
  if ticket["smallest"] == 1:
    return metrics, None, None
  choices = dict(
    reference=design, reversed=dict(plan=list(reversed(design["plan"]))), circuit=dict(plan=solver["plan"])
  )
  # Keep a second feasible route on merit, not matching the selected solution.
  for mask in sorted(direct, key=lambda x: (-x.bit_count(), x)):
    alternative = dict(plan=list(proof.expand(mask)))
    if proof.calculate(r, alternative) > ticket["value"]:
      choices["alternative"] = alternative
      break
  require("alternative" in choices, "no_objective_spread")
  for name, over in [("center_only", center - direct), ("nominal_only", nominal - direct)]:
    if over:
      choices[name] = dict(plan=list(proof.expand(min(over))))
  return metrics, ticket, choices


def judge(profile, certificate, candidate):
  hard = lab.qualified.judge(profile, public, None if candidate is None else encode(candidate))
  value = proof.calculate(profile["recipe"], candidate)
  check(hard["reward"] == int(value is not None), "Conflicting judgement")
  check((hard["quality"]["value"] if hard["quality"] else None) == value, "Amount drift")
  extra = lab.qualified.earned(profile, hard, certificate, proof)
  return hard, extra


def packet(code, r, lineage, ticket, answers):
  profile = lab.qualified.bind(r, lineage, public)
  certificate = lab.qualified.certificate(profile, ticket, proof)
  optimum = answers["reference"]
  initial = dict(plan=[])
  boolean = deepcopy(optimum)
  boolean["plan"][0] = True
  limit = r["study"]["capacity"]
  choices = dict(
    **answers,
    initial=initial,
    absent=None,
    invalid=[],
    missing={},
    boolean=boolean,
    over=dict(plan=list(range(limit + 1))),
    duplicate=dict(plan=[0, 0]),
    unknown=dict(plan=[len(r["study"]["stops_um"])]),
    negative=dict(plan=[-1]),
    claim=dict(optimum, quality=1, passed=True),
    compound=dict(plan=[True, 0, 1], reward=1),
    omitted=dict(plan=optimum["plan"][:-1]),
  )
  controls = {}
  grades = {}
  for tag, candidate in choices.items():
    hard, merit = judge(profile, certificate, candidate)
    expected = (
      "pass"
      if tag in ("reference", "alternative", "reversed", "circuit")
      else "error"
      if tag == "invalid"
      else "indeterminate"
      if tag in {"absent", "missing"}
      else "fail"
    )
    check(hard["status"] == expected, "Unexpected control: " + tag)
    check(merit["rewards"]["at_bound"] == int(tag in ("reference", "reversed", "circuit")), "Incorrect merit")
    controls[tag] = {k: hard[k] for k in ("candidate", "digest", "status", "metrics", "reward")}
    grades[tag] = merit
  return dict(
    name=code.lower() + "-survey",
    profile=profile,
    record=lab.delivery.record(profile, "keyboard", code, "Inspection route " + code, initial),
    certificate=certificate,
    choices=choices,
    controls=controls,
    grades=grades,
  )
