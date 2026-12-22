"""Synthesize a two-pattern service allocation, prove it by finite bounds and check with independent CP-SAT."""

from functools import lru_cache
from pathlib import Path
import sys
from ortools.sat.python import cp_model

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "scoped")]
import traced  # noqa:E402
from traced import check, require, fingerprint  # noqa:E402
import cabinet_limit as kernel  # noqa:E402
import cabinet_bound as proof  # noqa:E402

SCOPE = dict(
  project="cabinetduty",
  family="cabinetduty",
  title="Preserve two peak equipment services after cabinet loss",
  version="45.0.0",
)


def sources():
  return [HERE / "placement.txt"]


def prompt(record):
  return sources()[0].read_text().strip()


def recipe(facts):
  r = dict(family=SCOPE["family"], field="aidc", observed=facts, study=dict(kernel.TERMS))
  kernel.validate(r)
  return r


@lru_cache(maxsize=4096)
def integer_model(width, draws, lost=True):
  t = kernel.TERMS
  c = t["max_copies"]
  d = t["outlets"]
  model = cp_model.CpModel()
  x = [[model.new_int_var(1, c, f"n{i}"), *[model.new_int_var(0, d, f"p{i}/{j}") for j in range(2)]] for i in range(2)]
  installed = []
  for i, (n, a, b) in enumerate(x):
    model.add_linear_constraint(a + b, 1, d)
    model.add(a * draws[0] + b * draws[1] <= width)
    stock = [model.new_int_var(0, c * d, f"k{i}/{j}") for j in range(2)]
    for v, amount in zip(stock, (a, b), strict=True):
      model.add_multiplication_equality(v, [n, amount])
    installed.append(stock)
  for j, level in enumerate(t["after_loss"]):
    total = sum(y[j] for y in installed)
    for y in x:
      model.add(total - (y[1 + j] if lost else 0) >= level)
  n_all = sum(y[0] for y in x)
  model.add(x[0][0] <= x[1][0])
  model.add((n_all - int(lost)) * width >= sum(p * n for p, n in zip(draws, t["after_loss"], strict=True)))
  model.add((n_all - int(lost)) * d >= sum(t["after_loss"]))
  model.minimize(n_all)
  check(not model.validate(), "Bad independent model")
  s = cp_model.CpSolver()
  s.parameters.num_workers = 1
  s.parameters.random_seed = 0
  s.parameters.max_deterministic_time = 6.0
  status = s.solve(model)
  if status == cp_model.INFEASIBLE:
    return None, None
  check(
    status == cp_model.OPTIMAL and s.value(n_all) == round(s.best_objective_bound),
    "Independent placement optimum unresolved",
  )
  return s.value(n_all), tuple(s.value(v) for row in x for v in row)


def shape(rule):
  f, t = rule["observed"], rule["study"]
  # Same local feasible pairs and same service objective imply the same global decision problem.
  p, q = f["draw_w"]
  w = f["budget_w"]
  limit = t["outlets"]
  return fingerprint([rule["family"], t, [min(limit - x, (w - p * x) // q) for x in range(min(limit, w // p) + 1)]])


def solve(rule):
  f = rule["observed"]
  args = f["budget_w"], tuple(f["draw_w"])
  ticket, winner = proof.solve(rule)
  best, other = integer_model(*args)
  check(best == ticket["value"], "Cabinet count disagreement")
  require(winner is not None, "insufficient_cabinet_power")
  independent = dict(plan=list(other))
  check(proof.prove(rule, ticket) == best == proof.calculate(rule, independent), "Invalid placement witness")
  more = winner["plan"].copy()
  k = 0 if more[0] < kernel.TERMS["max_copies"] else 3
  require(more[k] < kernel.TERMS["max_copies"], "no_quality_range")
  more[k] += 1
  alt = dict(plan=more)
  check(proof.calculate(rule, alt) == best + 1, "Cannot reproduce more expensive task")
  nominal, bad = integer_model(*args, False)
  # Removing the protected copy is checked as an adversarial design, never assumed to be wrong.
  control = traced.controls(winner, independent, alt, [0] * 6)
  control.update(
    nominal=dict(plan=list(bad)), overloaded=dict(plan=[127, 48, 48, 127, 48, 48]), negative=dict(plan=[-1] * 6)
  )
  return (
    dict(
      value=best, plan=winner["plan"], confirm=list(other), unprotected=nominal, relaxed=list(bad), form=shape(rule)
    ),
    ticket,
    control,
  )


def equivalence(rule, metrics, ticket):
  check(metrics["form"] == shape(rule) and metrics["value"] == proof.prove(rule, ticket), "Problem drift")
  return metrics["form"]
