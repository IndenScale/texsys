"""Evaluate named facts against ordered, declarative acceptance conditions."""

import math


class MissingFact(KeyError):
  pass


def _operand(binding, facts, parameters):
  if type(binding) in (float, int, bool):
    return binding
  scope, field = binding.split(".", 1)
  if scope == "fact":
    if field not in facts or facts[field] is None:
      raise MissingFact(field)
    return facts[field]
  if scope == "parameter":
    return parameters[field]
  raise ValueError(f"Unknown RC binding {binding}.")


def _matches(condition, facts, parameters):
  left = _operand(condition["left"], facts, parameters)
  right = _operand(condition["right"], facts, parameters)
  relation = condition["relation"]
  if relation == "equals":
    return type(left) is type(right) and left == right
  tolerance = condition.get("tolerance", 0)
  if isinstance(tolerance, str):
    tolerance = _operand(tolerance, facts, parameters)
  if any(type(v) not in (float, int) or not math.isfinite(v) for v in (left, right, tolerance)) or tolerance < 0:
    raise ValueError("Numeric RC conditions require finite quantities and nonnegative tolerance.")
  if relation == "above":
    return left > right + tolerance
  if relation == "below":
    return left < right - tolerance
  if relation == "minimum":
    return left >= right or math.isclose(left, right, abs_tol=tolerance, rel_tol=0)
  if relation == "maximum":
    return left <= right or math.isclose(left, right, abs_tol=tolerance, rel_tol=0)
  if relation == "within":
    return math.isclose(left, right, abs_tol=tolerance, rel_tol=0)
  raise ValueError(f"Unknown RC comparison {relation}.")


def assess(rule, facts):
  """Each condition must hold. A known violation takes precedence over missing evidence."""
  conditions = rule["rc"]["conditions"]
  if not conditions:
    raise ValueError("RC requires at least one acceptance condition.")
  status = "pass"
  for condition in conditions:
    on_violation = condition.get("on_violation", "fail")
    if on_violation not in ("fail", "indeterminate"):
      raise ValueError("Invalid RC violation status.")
    try:
      if _matches(condition, facts, rule):
        continue
      if on_violation == "fail":
        return "fail"
    except MissingFact:
      pass
    status = "indeterminate"
  return status
