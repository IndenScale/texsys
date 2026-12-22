"""Shared dimension-checked finite resource model. A recipe contains data only."""

from __future__ import annotations

from texsys.environments.contracts import require
from texsys.environments.verify import need


def rows(recipe):
  t = recipe["study"]["form"]
  params = recipe["study"]["parameters"]
  units = {**t["units"], **t.get("extra", {})}
  require(set(params) == set(units), "Unresolved parameters")
  count = len(t["labels"])
  require(1 <= count <= 12 and len(set(t["labels"])) == count, "Bad columns")
  require(
    len(t["upper"]) == len(t["tariff"]) == count
    and all(type(k) is int and 0 <= k <= 10000 for k in t["upper"])
    and all(type(k) is int and 1 <= k <= 100000 for k in t["tariff"]),
    "Unknown bounds or tariffs",
  )
  require(1 <= len(t["rows"]) <= 128, "Resource budget")
  consumed = set()
  labels = set()
  for key, unit, vector, offsets, low, high in t["rows"]:
    require(
      type(key) is str
      and key
      and key not in labels
      and type(unit) is str
      and unit
      and len(vector) == count
      and type(offsets) is list
      and len(offsets) <= 12,
      "Resource identifier",
    )
    labels.add(key)

    def term(ref):
      if type(ref) is str:
        require(ref in units and unit == units[ref], "Inconsistent dimension")
        consumed.add(ref)
        ref = params[ref]
      require(type(ref) is int and abs(ref) <= 10**8, "Unknown quantity")
      return ref

    co = [term(v) for v in vector]
    base = sum(term(v) for v in offsets)
    lo = None if low == "*" else term(low)
    hi = None if high == "*" else term(high)
    require(lo is not None or hi is not None, "Empty bound")
    require(lo is None or hi is None or lo <= hi, "Invalid interval")
    yield key, unit, co, base, lo, hi
  require(consumed == set(params), "Unused input")


def validate(recipe):
  require(isinstance(recipe, dict) and set(recipe) == {"field", "family", "study", "observed"}, "Unscoped recipe")
  study = recipe["study"]
  require(
    type(study) is dict
    and set(study) == {"form", "parameters", "terms"}
    and recipe["field"] == study["form"]["field"]
    and recipe["family"] == study["form"]["project"],
    "Wrong scope",
  )
  list(rows(recipe))


def assess(recipe, plan):
  form = recipe["study"]["form"]
  need(
    type(plan) is list
    and len(plan) == len(form["upper"])
    and all(type(n) is int and 0 <= n <= limit for n, limit in zip(plan, form["upper"], strict=True)),
    "Use bounded integer quantities in the stated order",
  )
  checks = []
  for key, unit, vector, offset, low, high in rows(recipe):
    value = offset + sum(x * c for x, c in zip(plan, vector, strict=True))
    valid = (low is None or value >= low) and (high is None or value <= high)
    checks.append(dict(id=key, status="pass" if valid else "fail", unit=unit, value=value, minimum=low, maximum=high))
  if any(c["status"] != "pass" for c in checks):
    return checks, None
  score = sum(x * c for x, c in zip(plan, form["tariff"], strict=True))
  return checks, dict(value=score, metric="index", direction="min")
