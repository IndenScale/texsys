"""Search for one input-independent decision accepted by as many bounded studies as possible."""

from __future__ import annotations
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from choices import Limit, Study, dot, ensure, cp_model  # noqa:E402


def band(study, optimum, excess=None):
  if excess is None:
    return study
  ensure(
    type(optimum) is int and optimum > 0 and type(excess) is int and 0 <= excess <= 1000, "Invalid resource margin"
  )
  bound = optimum * (100 + excess) // 100
  term = Limit("resource_margin", "index", study.tariff, bound)
  return Study(study.labels, study.upper, study.tariff, (*study.limits, term))


def solve(studies, *, effort=30):
  """A single common feasible vector, with independent acceptance indicators for each experiment."""
  entries = list(studies)
  ensure(1 <= len(entries) <= 2048, "Empty or oversized cohort")
  origin = entries[0]
  ensure(all(r.labels == origin.labels and r.upper == origin.upper for r in entries), "Unaligned decision coordinates")
  model = cp_model.CpModel()
  values = [model.new_int_var(0, n, name) for n, name in zip(origin.upper, origin.labels, strict=True)]
  hits = [model.new_bool_var("use_" + str(i)) for i in range(len(entries))]
  for record, active in zip(entries, hits, strict=True):
    for term in record.limits:
      model.add(dot(term.weights, values) <= term.high).only_enforce_if(active)
  # One additional success outranks the largest possible change in secondary cost.
  unit = 1 + sum(origin.upper)
  objective = sum(values) - unit * sum(hits)
  model.minimize(objective)
  engine = cp_model.CpSolver()
  engine.parameters.num_workers = 1
  engine.parameters.random_seed = 0
  engine.parameters.max_deterministic_time = effort
  verdict = engine.solve(model)
  ensure(verdict == cp_model.OPTIMAL, "Unknown fixed policy bound")
  choice = [int(engine.value(k)) for k in values]
  accepted = [i for i, c in enumerate(hits) if engine.value(c)]
  direct = [i for i, s in enumerate(entries) if s.admits(choice)]
  weight = sum(choice) - unit * len(direct)
  ensure(
    accepted == direct
    and engine.value(objective) == weight
    and weight == engine.response_proto.inner_objective_lower_bound,
    "Unattained policy bound",
  )
  return dict(
    n=len(entries),
    choice=choice,
    covered=accepted,
    value=len(accepted),
    secondary=sum(choice),
    bound=weight,
    scale=unit,
  )
