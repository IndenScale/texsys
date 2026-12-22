"""Local power and indivisible service under correlated cabinet loss, independent of a submitted objective."""

from fractions import Fraction
from math import floor
from texsys.environments.contracts import require
from texsys.environments.verify import need
from texsys.evidence import canonical_json_digest as pin

TERMS = dict(after_loss=[48, 96], outlets=48, max_copies=128, lost="one_whole_cabinet", demand="simultaneous_peak")


def validate(r):
  require(
    type(r) is dict
    and set(r) == {"family", "field", "observed", "study"}
    and r["field"] == "aidc"
    and r["family"] == "cabinetduty"
    and pin(r["study"]) == pin(TERMS),
    "unknown_cabinet_scope",
  )
  f = r["observed"]
  require(type(f) is dict and f.keys() == {"ceiling_w", "half_step_w", "budget_w", "draw_w"}, "missing_service_duty")
  step = f["half_step_w"]
  require(
    type(step) is list
    and len(step) == 2
    and all(type(x) is int for x in step)
    and step in ([500, 1], [50, 1], [5, 1], [1, 2]),
    "not_kw_precision",
  )
  half = Fraction(*step)
  require(
    type(f["ceiling_w"]) is int
    and type(f["budget_w"]) is int
    and half < f["ceiling_w"] <= 200000
    and f["ceiling_w"] % (2 * half) == 0
    and f["budget_w"] == floor(f["ceiling_w"] - half),
    "wrong_limit_or_rounding",
  )
  draws = f["draw_w"]
  require(
    type(draws) is list
    and len(draws) == 2
    and all(type(x) is int and 0 < x <= 50000 for x in draws)
    and draws[0] > draws[1],
    "invalid_reference_peak",
  )


def assess(r, plan):
  f, t = r["observed"], r["study"]
  need(
    type(plan) is list and len(plan) == 6 and all(type(x) is int and 0 <= x <= t["max_copies"] for x in plan),
    "Expected six bounded whole counts",
  )
  checks = []

  def check(label, value, unit, minimum=None, maximum=None):
    ok = (minimum is None or value >= minimum) and (maximum is None or value <= maximum)
    checks.append(
      dict(rule=label, status="pass" if ok else "fail", value=value, unit=unit, minimum=minimum, maximum=maximum)
    )

  profiles = (plan[:3], plan[3:])
  for i, (n, a, b) in enumerate(profiles, 1):
    check(f"copies_{i}", n, "cabinets", 1, t["max_copies"])
    check(f"outlets_{i}", a + b, "devices", 1, t["outlets"])
    check(f"peak_{i}", sum(w * c for w, c in zip(f["draw_w"], (a, b), strict=True)), "W", maximum=f["budget_w"])
  for name, j in (("A", 1), ("B", 2)):
    total = sum(row[0] * row[j] for row in profiles)
    for i, row in enumerate(profiles, 1):
      check(f"{name}/after_loss_{i}", total - row[j], "devices", t["after_loss"][j - 1])
  if not all(v["status"] == "pass" for v in checks):
    return checks, None
  return checks, dict(value=plan[0] + plan[3], unit="cabinets", metric="cabinet_count", direction="min")
