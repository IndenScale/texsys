"""Independent CP-SAT conservation model, negative controls and blind task packets."""

from ortools.sat.python import cp_model
import series_paths as local
import cyclic as public
import cyclic_proof as proof

check = local.check

TEXT = """Size a standby plant and a short-term buffer for repeated six-hour demand.
Each value of observed.duty_w is a positive rectangular load in watts lasting
observed.step_s seconds. Use every sample in order. For incident heat the plant
rejects heat and the buffer stores excess heat. For an electrical load the plant
supplies power and the register tracks missing stored energy. The period repeats
indefinitely. The given nameplate and cost data are study assumptions.

Return plan as exactly eight integers [N,B,u0,u1,u2,u3,u4,u5]. Choose 3 through
9 plant units N and 0 through 8 store units B. The six hourly flags u are 0 or 1.
Each plant unit is rated P = study.rating_w. One unit is unavailable throughout.
At hour h enabled service is (N-2+u[h])*P watts. Excess beyond this must enter the
buffer immediately. Transfer in either direction is limited to B*P/2 watts.
The buffer register cannot go below zero or exceed B*P*900 joules.

For each tick let d be demand less enabled service in watts. If d is positive,
reject the design if d exceeds the transfer limit and otherwise add d*step_s
joules to the register. If d is negative, subtract 0.9*min(-d,B*P/2)*step_s joules,
stopping at zero. Use exact arithmetic. A starting level must exist such that
after a full period the level is unchanged and all tick limits hold. The least
periodic starting level, if it exists, is the result of a full period starting at
zero. Check the next period for closure and bounds.

Minimize 110*N + 18*B + sum(u[h]*study.hourly_cost[h] for h in range(6)).
No demand beyond the stated waveform is guaranteed. Ignore sub-tick peaks,
transition delays, pressure, temperature, voltage, standing losses and aging."""


def prompt(record):
  return TEXT


def independent(r, series):
  """Solve conservation inequalities in decijoules. No guessed boundary charge."""
  dt = r["observed"]["step_s"]
  p = r["study"]["rating_w"]
  m = cp_model.CpModel()
  n = m.new_int_var(3, 9, "plant")
  b = m.new_int_var(0, 8, "stores")
  hours = [m.new_bool_var(f"enable{i}") for i in range(6)]
  for j, demand in enumerate(series):
    state = [m.new_int_var(0, 9_000 * p * 8, f"energy_{j}_{i}") for i in range(len(demand))]
    for i, x in enumerate(state):
      next_level = state[(i + 1) % len(state)]
      gap = demand[i] - (n - 2 + hours[(i * dt) // 3600]) * p
      m.add(gap <= b * (p // 2))
      m.add(x <= b * 9_000 * p)
      m.add(next_level >= x + dt * 10 * gap)
      m.add(next_level >= x + dt * 9 * gap)
      m.add(next_level >= x - dt * 9 * b * (p // 2))
  cost = 110 * n + 18 * b + sum(v * c for v, c in zip(hours, r["study"]["hourly_cost"], strict=True))
  m.minimize(cost)
  solver = cp_model.CpSolver()
  solver.parameters.num_workers = 1
  solver.parameters.random_seed = 0
  solver.parameters.max_time_in_seconds = 30
  solver.parameters.max_deterministic_time = 4.0
  status = solver.solve(m)
  local.require(status == cp_model.OPTIMAL, "periodic_solver_budget")
  solution = [solver.value(v) for v in (n, b, *hours)]
  check(solver.best_objective_bound == solver.objective_value == solver.value(cost), "Nonintegral proof")
  return int(solver.value(cost)), solution


def solve(r):
  public.validate(r)
  ticket, design = proof.solve(r)
  price, schedule = independent(r, [r["observed"]["duty_w"]])
  check(ticket and price == ticket["value"] == proof.judge(r, schedule), "Periodic cost mismatch")
  feasible, _, misses, witnesses = proof.enumerate_all(r)
  local.require(len(feasible) and feasible[-1][0] > price, "constant_cost")
  choices = dict(reference=design, conservation=dict(plan=schedule), alternative=dict(plan=list(feasible[-1][1:])))
  choices.update({"drop_" + k: dict(plan=list(row[1:])) for k, row in witnesses})
  measure = dict(
    plans=4032,
    feasible=len(feasible),
    optimal=ticket["optimal"],
    value=price,
    relaxed_only=dict(misses),
    cp_sat=dict(index=price, plan=schedule),
  )
  return measure, ticket, choices


def grade(profile, certificate, candidate, kernel, checker):
  hard = local.qualified.judge(profile, kernel, None if candidate is None else local.encode(candidate))
  rating = checker.calculate(profile["recipe"], candidate)
  check(hard["reward"] == int(rating is not None), "Inconsistent admission")
  check((hard["quality"]["value"] if hard["quality"] else None) == rating, "Inconsistent cost")
  return hard, local.qualified.earned(profile, hard, certificate, checker)


def judge(profile, certificate, candidate):
  return grade(profile, certificate, candidate, public, proof)


def issue(code, r, lineage, ticket, answers, kernel, checker, kind):
  profile = local.qualified.bind(r, lineage, kernel)
  cert = local.qualified.certificate(profile, ticket, checker)
  initial = dict(plan=[3, 0, 0, 0, 0, 0, 0, 0])
  plan = answers["reference"]["plan"]
  choices = dict(
    **answers,
    initial=initial,
    absent=None,
    missing={},
    invalid=[],
    short=dict(plan=plan[:-1]),
    boolean=dict(plan=plan[:2] + [True] + plan[3:]),
    fraction=dict(plan=[float(plan[0])] + plan[1:]),
    negative=dict(plan=[plan[0], -1] + plan[2:]),
    over=dict(plan=[10, 8] + [1] * 6),
    mode=dict(plan=plan[:-1] + [2]),
    claim=dict(plan=plan, status="pass", reward=1),
    compound=dict(plan=[False] * 8, metrics={}),
  )
  controls = {}
  grades = {}
  for tag, candidate in choices.items():
    hard, merit = grade(profile, cert, candidate, kernel, checker)
    expected = (
      "pass"
      if tag in {"reference", "alternative", "conservation"}
      else "indeterminate"
      if tag in {"absent", "missing"}
      else "error"
      if tag == "invalid"
      else "fail"
    )
    check(hard["status"] == expected, "Unexpected control " + tag)
    check(merit["rewards"]["at_bound"] == int(tag in {"reference", "conservation"}), "Merit inconsistency")
    controls[tag] = {k: hard[k] for k in ("candidate", "digest", "status", "metrics", "reward")}
    grades[tag] = merit
  return dict(
    name=code.lower() + "-" + kind,
    profile=profile,
    record=local.delivery.record(profile, "aidc", code, "Buffer and plant sizing " + code, initial),
    certificate=cert,
    choices=choices,
    controls=controls,
    grades=grades,
  )


def packet(code, r, lineage, ticket, answers):
  return issue(code, r, lineage, ticket, answers, public, proof, "cycle")
