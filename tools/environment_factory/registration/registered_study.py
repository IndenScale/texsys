"""Route position-verified declarations into the previously published two-detent testing task."""

from pathlib import Path
import sys
from collections import Counter

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "scoped"), str(HERE.parent / "crossviews")]
import traced  # noqa:E402
import indexed  # noqa:E402
from indexed import kernel, proof  # noqa:E402
import fixture_faults as faults  # noqa:E402

SCOPE = dict(indexed.SCOPE, project="registered", version="37.0.0")
__all__ = ["kernel", "proof", "SCOPE", "solve", "recipe", "equivalence", "prompt", "sources"]


def sources():
  return [Path(p.__file__) for p in [indexed, indexed.press, indexed.press.proof, faults]]


def recipe(obs):
  return indexed.recipe(obs)


def prompt(record):
  return indexed.prompt(record)


def inject(obs, choices):
  checks = Counter()
  for label, obj in choices.items():
    full = label in {"reference", "conservation", "alternative", "alias"}
    simulation = faults.simulate(obs, obj, full=full)
    cost = proof.calculate(recipe(obs), obj)
    traced.check(simulation["admitted"] == (cost is not None), "Fault simulator disagrees")
    if simulation["admitted"]:
      traced.check(simulation["cost"] == cost, "Simulator cost differs")
      checks["accepted"] += 1
    else:
      checks["refused"] += 1
    if full:
      for one in simulation.get("layouts", []):
        for k in ("opens", "transpositions", "missed_opens", "collisions"):
          checks[label + "_" + k] += one["faults"][k]
  return dict(checks)


def solve(rule):
  metrics, ticket, choices = indexed.solve(rule)
  choices["conservation"] = choices.pop("permutation")
  metrics = dict(metrics, tests=inject(rule["observed"], choices))
  return metrics, ticket, choices


def equivalence(rule, metrics, ticket):
  return indexed.equivalence(rule, metrics, ticket)
