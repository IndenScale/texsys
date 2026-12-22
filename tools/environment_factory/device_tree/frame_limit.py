"""Expose the original matrix contract and verifier to the shared qualified runner."""

from texsys.environments.contracts import bind, require
from texsys.environments.verify import fixture, quality
from texsys.evidence import canonical_json_digest as digest


def recipe(facts):
  return bind("fixture", {"matrix": facts})


def validate(rule):
  require(type(rule) is dict and type(rule.get("observed")) is dict, "missing_matrix")
  require(digest(recipe(rule["observed"])) == digest(rule), "wrong_limit")
  obs = rule["observed"]
  require(
    (obs["scan"], obs["variant"], obs["layout"]) == ("isolated-controllers", "startup", "ordered-keymap"),
    "unsupported_wiring",
  )


def assess(rule, plan):
  checks = []

  def record(label, part, phase, value, bound, unit):
    checks.append(
      dict(
        rule=label,
        objects=[part, phase],
        actual=value,
        required=bound,
        unit=unit,
        relation="<=",
        status="pass" if value <= bound else "fail",
      )
    )

  metrics = fixture(rule["observed"], rule["study"], plan, record)
  if any(row["status"] != "pass" for row in checks):
    return checks, None
  return checks, dict(quality(rule, metrics), direction="min", unit="frames")
