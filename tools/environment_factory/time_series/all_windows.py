"""Qualify the full declared sampler using a finite set of measured counterexamples."""

from __future__ import annotations
from pathlib import Path
import sys

HOME = Path(__file__).resolve().parent
sys.path.insert(0, str(HOME))
import series_paths as local  # noqa: E402
import separation  # noqa: E402
import envelope as kernel  # noqa: E402
import envelope_proof as proof  # noqa: E402
import dispatch  # noqa: E402
import single  # noqa: E402

check = local.check
SCOPE = dict(
  project="observed-windows",
  version="12.1.0",
  title="Periodic plant design over all intact observed windows",
  family="all_windows",
)


def dependencies():
  files = [HOME / p for p in ("single.py", "separation.py", "cyclic.py", "cyclic_proof.py")]
  files.append(HOME.parent / "delivery/robust_set.py")
  return dict(
    earlier=single.dependencies(), separation={str(p.relative_to(local.ROOT)): local.file_sha(p) for p in files}
  )


def prompt(record):
  return """Choose ONE common plan for ALL six-hour input sequences in observed.scenarios.
Each sequence starts at hour 0, is repeated by itself, and may have its own
periodic initial inventory. The same six hourly flags apply to every sequence.
They are separate duty scenarios, not consecutive segments of one long trace.
The retained samples give the same feasible set as all complete source windows
for this discrete study. Check every listed sequence.\n\n""" + dispatch.TEXT.replace(
    "observed.duty_w", "each listed sequence"
  )


def recipe(observed):
  peak = max(max(v) for v in observed["scenarios"])
  return dict(field="plant", family="all_windows", observed=observed, study=kernel.study(peak))


def observe(raw):
  facts, trace = separation.observe(raw)
  r = recipe(facts)
  kernel.validate(r)
  ticket, _ = proof.solve(r)
  check(
    ticket["masks"] == trace["proof"]["masks"] and ticket["feasible"] == trace["proof"]["passing"],
    "Incomplete separation",
  )
  return facts, trace


def one(r, demand):
  f = r["observed"]
  # Retain the common equipment rating when computing a relaxation on a single row.
  return dict(
    family="cyclic",
    field=r["field"],
    study=r["study"],
    observed=dict(step_s=f["step_s"], kind=f["kind"], duty_w=demand),
  )


def solve(r):
  kernel.validate(r)
  vectors = r["observed"]["scenarios"]
  ticket, design = proof.solve(r)
  price, schedule = dispatch.independent(r, vectors)
  check(ticket["value"] == price == proof.calculate(r, dict(plan=schedule)), "Independent optimum conflict")
  feasible, _ = proof.feasible(r)
  local.require(feasible[-1][0] > price, "constant_cost")
  choices = dict(reference=design, conservation=dict(plan=schedule), alternative=dict(plan=list(feasible[-1][1:])))
  selected = set(feasible)
  agreements = None
  prior = None
  skipped = {}
  for i, row in enumerate(vectors):
    items, _, misses, witnesses = single.proof.enumerate_all(one(r, row))
    accepted = set(items)
    agreements = accepted if agreements is None else agreements & accepted
    if i == 0:
      prior = items
      skipped = dict(misses)
      choices.update({"drop_" + k: dict(plan=list(v[1:])) for k, v in witnesses})
  check(selected == agreements, "Independent feasible sets differ")
  lost = set(prior) - selected
  if lost:
    choices["peak_only"] = dict(plan=list(min(lost)[1:]))
  stats = dict(
    plans=4032,
    feasible=len(feasible),
    optimal=ticket["optimal"],
    value=price,
    cp_sat=dict(index=price, plan=schedule),
    single_value=prior[0][0],
    single_false_positive=len(lost),
    single_optimum_lost=prior[0] in lost,
    first_relaxations=skipped,
    scenarios=len(vectors),
  )
  return stats, ticket, choices


def packet(code, r, lineage, ticket, answers):
  return dispatch.issue(code, r, lineage, ticket, answers, kernel, proof, "envelope")


def judge(profile, certificate, candidate):
  return dispatch.grade(profile, certificate, candidate, kernel, proof)


def equivalence(rule, measurement, certificate):
  return single.equivalence(rule, measurement, certificate)


if __name__ == "__main__":
  raise SystemExit(local.batches.cli(sys.modules[__name__]))
