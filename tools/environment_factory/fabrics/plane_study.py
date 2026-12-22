"""Cross-check integer block assignment against a separate finite certificate."""

from functools import lru_cache
from pathlib import Path
import sys
from ortools.sat.python import cp_model

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "scoped")]
import traced  # noqa:E402
from traced import check, require, fingerprint  # noqa:E402
import plane_limit as kernel  # noqa:E402
import plane_bound as proof  # noqa:E402

SCOPE = dict(project="planes", family="planes", title="Fault-contained dual-plane port reservation", version="43.1.0")


def sources():
  return [HERE / "planes.txt"]


def prompt(record):
  return sources()[0].read_text().strip()


def recipe(f):
  rule = dict(family="planes", field="aidc", observed=f, study=dict(kernel.TERMS))
  kernel.validate(rule)
  return rule


def inventory(rule):
  return tuple((tuple(links), n) for links, n in rule["observed"]["classes"])


@lru_cache(maxsize=1024)
def independent(stock, above=None):
  model = cp_model.CpModel()
  vectors = []
  objective = 0
  for plane in ("A", "B"):
    jobs = [model.new_int_var(0, n, plane + str(j)) for j, (_, n) in enumerate(stock)]
    ends = sum(len(links) * n for (links, _), n in zip(stock, jobs, strict=True))
    model.add(ends <= 24)
    # One block of every represented class is removed in the corresponding scenario.
    rate = sum(speed * n for (links, _), n in zip(stock, jobs, strict=True) for speed in links)
    model.add(rate >= 200)
    for (links, _), qty in zip(stock, jobs, strict=True):
      uses = model.new_bool_var("")
      model.add(qty == 0).only_enforce_if(uses.Not())
      model.add(qty >= 1).only_enforce_if(uses)
      model.add(rate >= 100 + sum(links)).only_enforce_if(uses)
    objective += 100 * ends + rate
    vectors.append(jobs)
  for a, b, (_, stock_count) in zip(*vectors, stock, strict=True):
    model.add(a + b <= stock_count)
  if above is not None:
    model.add(objective > above)
  model.minimize(objective)
  check(not model.validate(), "Invalid reservation model")
  solver = cp_model.CpSolver()
  solver.parameters.num_workers = 1
  solver.parameters.random_seed = 0
  solver.parameters.max_deterministic_time = 2.0
  result = solver.solve(model)
  if result == cp_model.INFEASIBLE:
    return None, None
  check(
    result == cp_model.OPTIMAL and solver.value(objective) == round(solver.best_objective_bound),
    "Unproven reservation objective",
  )
  return solver.value(objective), tuple(solver.value(v) for pair in zip(*vectors, strict=True) for v in pair)


def signature(rule):
  return fingerprint([rule["family"], rule["study"], proof.key(rule["observed"])])


def solve(rule):
  ticket, candidate = proof.solve(rule)
  stock = inventory(rule)
  opt, vector = independent(stock)
  check(ticket["value"] == opt, "Block assignment and finite frontier disagree")
  require(opt is not None, "insufficient_resilient_capacity")
  cp = dict(plan=list(vector))
  check(proof.prove(rule, ticket) == proof.calculate(rule, cp), "Unconfirmed reservation")
  second, step = independent(stock, opt)
  require(step is not None, "no_quality_alternative")
  alt = dict(plan=list(step))
  check(proof.calculate(rule, alt) == second and second > opt, "Unconfirmed alternative")
  ref = candidate["plan"]
  controls = traced.controls(candidate, cp, alt, [0] * len(ref))
  less = ref.copy()
  less[next(j for j, x in enumerate(less) if x)] -= 1
  controls.update(
    deficit=dict(plan=less),
    single=dict(plan=[x if j % 2 else 0 for j, x in enumerate(ref)]),
    negative=dict(plan=[-1, *ref[1:]]),
    overflow=dict(plan=[25, *ref[1:]]),
  )
  metrics = dict(
    value=opt, plan=ref, confirm=list(vector), next=second, frontier=ticket["frontier"], form=signature(rule)
  )
  return metrics, ticket, controls


def equivalence(rule, metrics, ticket):
  check(proof.prove(rule, ticket) == metrics["value"] and signature(rule) == metrics["form"], "Changed reservation")
  return metrics["form"]
