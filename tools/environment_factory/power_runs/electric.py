"""Size a periodic supply and store from complete groups of measured power records."""

from __future__ import annotations
from pathlib import Path
import sys
from ortools.sat.python import cp_model

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from power_paths import (  # noqa: E402
  services as local,
  grouped,
  source_batch,
  dispatch,
  single,
  file_sha,
  digest,
  fingerprint,
  check,
  require,
  Outside,
)
from texsys.strict_json import loads  # noqa: E402
import power_eval as kernel  # noqa:E402
import power_proof as proof  # noqa:E402
import power_project as project  # noqa:E402
import power_meters as meters  # noqa:E402

SCOPE = dict(
  project="metered-power",
  version="20.0.0",
  title="Capacity and controls over metered operating cycles",
  family="metered_power",
)


def dependencies():
  files = [Path(module.__file__) for module in (grouped, meters, project)] + [HERE / "power_paths.py"]
  return dict(parent=local.batches.freeze(single), power={str(f.relative_to(local.ROOT)): file_sha(f) for f in files})


def recipe(observed):
  peak = max(phase[0] for wave in observed["waves"] for phase in wave["phases"])
  return dict(
    field="plant", family="metered_power", observed=observed, study=kernel.parameters(peak, observed["clock"])
  )


def extract_set(documents):
  report, waves = meters.collect(documents)
  if report.get("blocker"):
    return report, []
  try:
    observed, reduction = project.session(waves)
  except Outside as e:
    return dict(report, blocker=str(e)), []
  report["reduction"] = reduction
  member = reduction["keys"]
  # Keep expensive diagnostic details in the audit ledger. Bind them without granting access to the candidate.
  return report, [(member, dict(observed=observed, coverage=reduction, evidence=fingerprint(report)))]


def observe(raw):
  item = loads(raw.decode())
  data = item["body"]
  coverage = data["coverage"]
  observed = data["observed"]
  check(
    item["format"] == source_batch.FORMAT
    and item["dependency"] == data["evidence"]
    and item["member"] == coverage["keys"]
    and coverage["supports"] == fingerprint(observed)
    and len(coverage["selected"]) == len(observed["waves"])
    and coverage["members"] * 4032 == coverage["pairs"],
    "Invalid sample projection",
  )
  config = recipe(observed)
  kernel.validate(config)
  cert, _ = proof.solve(config)
  check(cert["masks"] == coverage["masks"] and cert["feasible"] == coverage["feasible"], "Lost a feasible-set witness")
  return observed, dict(
    source=digest(raw),
    facts=fingerprint(observed),
    membership=item["source"],
    group=item["member"],
    method=item["engine"],
    evidence=item["dependency"],
    reduction=fingerprint(coverage),
  )


def optimum(r):
  """Minimize with an independent cyclic conservation model over the phase transfers."""
  m = cp_model.CpModel()
  o = r["study"]
  p = o["rating_mw"]
  n = m.new_int_var(3, 9, "N")
  b = m.new_int_var(0, 8, "B")
  flags = [m.new_bool_var("enable_" + str(h)) for h in range(6)]
  active = [m.new_int_var(1, 8, "units_" + str(h)) for h in range(6)]
  for a, t in zip(active, flags, strict=True):
    m.add(a == n + t - 2)
  for j, wave in enumerate(r["observed"]["waves"]):
    cap = 60000 * p * o["capacity_s"] // wave["quantum"]
    require(8 * cap < 2**57, "optimum_budget")
    stock = [m.new_int_var(0, 8 * cap, f"inventory_{j}_{h}") for h in range(6)]
    for h, (a, phase) in enumerate(zip(active, wave["phases"], strict=True)):
      m.add(2 * phase[0] <= (2 * a + b) * p)
      choices = []
      for size in range(1, 9):
        for count in range(9):
          total, lower, front, inside = kernel.state(phase, size, count)
          if inside <= count * cap and 2 * phase[0] <= (2 * size + count) * p:
            choices.append((size, count, total, lower, front))
      check(choices, "No admissible phase")
      terms = [
        m.new_int_var(min(col), max(col), f"transfer_{j}_{h}_{i}")
        for i, col in enumerate(list(zip(*choices, strict=True))[2:])
      ]
      m.add_allowed_assignments([a, b, *terms], choices)
      delta, floor, head = terms
      m.add(stock[h] + head <= cap * b)
      m.add(stock[(h + 1) % 6] >= stock[h] + delta)
      m.add(stock[(h + 1) % 6] >= floor)
  cost = 110 * n + 18 * b + sum(c * v for c, v in zip(o["hourly_cost"], flags, strict=True))
  m.minimize(cost)
  s = cp_model.CpSolver()
  s.parameters.num_workers = 1
  s.parameters.random_seed = 0
  s.parameters.max_deterministic_time = 6.0
  s.parameters.max_time_in_seconds = 60
  require(s.solve(m) == cp_model.OPTIMAL, "optimization_budget")
  check(s.best_objective_bound == s.objective_value == s.value(cost), "Missing proof bound")
  return int(s.value(cost)), [int(s.value(v)) for v in (n, b, *flags)]


def solve(r):
  kernel.validate(r)
  ticket, answer = proof.solve(r)
  value, plan = optimum(r)
  check(ticket["value"] == value == proof.calculate(r, dict(plan=plan)), "Conservation optimum disagreement")
  feasible, _ = proof.feasible(r)
  require(feasible[-1][0] > value, "constant_cost")
  choices = dict(reference=answer, conservation=dict(plan=plan), alternative=dict(plan=list(feasible[-1][1:])))
  first = dict(r, observed=dict(r["observed"], waves=r["observed"]["waves"][:1]))
  singles, _ = proof.feasible(first)
  left = sorted(set(singles) - set(feasible))
  if left:
    choices["peak_only"] = dict(plan=list(left[0][1:]))
  stats = dict(
    plans=4032,
    feasible=len(feasible),
    optimal=ticket["optimal"],
    value=value,
    cp_sat=dict(index=value, plan=plan),
    single_value=singles[0][0],
    single_false_positive=len(left),
    single_optimum_lost=singles[0] in left,
    scenarios=len(r["observed"]["waves"]),
  )
  return stats, ticket, choices


def packet(code, r, lineage, ticket, answers):
  return dispatch.issue(code, r, lineage, ticket, answers, kernel, proof, "power")


def judge(profile, certificate, candidate):
  return dispatch.grade(profile, certificate, candidate, kernel, proof)


equivalence = single.equivalence


def prompt(record):
  return """Choose one supply plant, buffer and schedule to serve every measured cycle
in observed.waves. Each wave repeats separately with its own periodic starting
level. A wave has six equal-duration phases. The same equipment and six flags
apply to all waves. Each retained wave is an actual sample sequence projected
to sufficient statistics at every equipment setting.

Return exactly eight integers in plan [N,B,u0,u1,u2,u3,u4,u5]. Buy N=3..9 plant
units, B=0..8 stores, and choose binary phase flags. One unit is always down.
Active units in phase h are a=N-2+u[h]. One supplies P=study.rating_mw mW.
For every [peak_mw,rows] in wave.phases require peak_mw <= (a+B/2)*P.
A positive power deficit increases the missing-energy level. Surplus reduces
it with 90% recovery. Both directions are limited to B*P/2 mW. Recharge stops
at zero. In this wave the capacity in register units is
C=60000*study.capacity_s*P*B/wave.quantum. Each register unit is
wave.quantum/60000000 joules. Use integer arithmetic throughout.

For this phase select row=rows[a-1], then cell=row[min(B,len(row)-1)].
The last cell repeats up to B=8. A list cell is [net,tail,head,rise].
An integer cell z means [z,max(0,z),max(0,z),max(0,z)].
For entering level x the highest level is max(x+head,rise) and the exiting
level is max(x+net,tail). This transform includes every recorded interval
with recharge saturation, without rounding the level between phases.
Start at zero, run the six phases, save the resulting level. Run the phases
again from there. Each highest level must be <= C and the final level must
equal the saved level. Test every wave.

Minimize 110*N + 18*B + sum(u[h]*study.hourly_cost[h] for h in range(6)).
Costs and equipment are study assumptions. No claims for unmeasured loads,
sub-sample peaks, switching transients, aging, or actual site operation."""


if __name__ == "__main__":
  raise SystemExit(grouped.cli(sys.modules[__name__]))
