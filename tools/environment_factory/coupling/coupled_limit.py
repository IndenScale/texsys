"""Standalone evaluator for approved thermal configurations and their protected auxiliary feeder."""

from fractions import Fraction as F
from math import ceil
from texsys.evidence import canonical_json_digest as pin
from texsys.environments.contracts import require
from texsys.environments.verify import need

RATINGS = "sha256:358a9a4ba299b55679683a6204bb1a1966bbbef9f5a3fa4d2bbd13dbe6052b86"
POLICY = "texsys.facility.shared.pump/1"


def validate(rule):
  require(
    type(rule) is dict
    and rule.keys() == {"field", "family", "observed", "study"}
    and rule["field"] == "aidc"
    and rule["family"] == "auxiliary"
    and pin(rule["study"]) == RATINGS,
    "Different feeder specification",
  )
  f = rule["observed"]
  require(
    type(f) is dict
    and f.keys() == {"policy", "rated_w", "half_step_w", "stress_w", "heat_kw", "coolers", "reference", "parents"}
    and f["policy"] == POLICY,
    "Unknown service",
  )
  ratios = []
  for key in ("rated_w", "half_step_w"):
    a = f[key]
    require(
      type(a) is list and len(a) == 2 and all(type(v) is int and 0 < v < 10**15 for v in a), "Power outside domain"
    )
    r = F(*a)
    require(a == [r.numerator, r.denominator], "Unreduced power")
    ratios.append(r)
  peak = sum(ratios)
  require(
    type(f["stress_w"]) is int
    and type(f["heat_kw"]) is int
    and ratios[0] > ratios[1]
    and peak <= 500000000
    and f["stress_w"] == ceil(peak)
    and f["heat_kw"] == ceil(peak / 1000),
    "Inconsistent design loads",
  )
  base = f["reference"]
  require(
    type(base) is list
    and len(base) == 2
    and all(type(x) is int and x > 0 for x in base)
    and base[0] <= 450000
    and base[1] < 10**9,
    "Bad scales",
  )
  keys = f["parents"]
  require(
    type(keys) is list
    and len(keys) == 2
    and all(
      type(x) is str and len(x) == 71 and x.startswith("sha256:") and all(c in "0123456789abcdef" for c in x[7:])
      for x in keys
    )
    and len(set(keys)) == 2,
    "Missing component evidence",
  )
  options = f["coolers"]
  require(type(options) is list and 1 <= len(options) <= 14 * 48 * 2, "Missing performance map")
  last = None
  for row in options:
    require(type(row) is list and len(row) == 5 and all(type(x) is int for x in row), "Unverified operating point")
    m, n, s, pump, cost = row
    require(
      1 <= m <= 14
      and 1 <= n <= 48
      and s in (0, 1)
      and 0 < pump <= 10**8
      and pump % n == 0
      and base[1] <= cost < 10**9
      and (last is None or last < row[:3]),
      "Unverified dispatch",
    )
    last = row[:3]
  require(min(r[-1] for r in options) == base[1], "Invalid cooling reference")


def assess(rule, plan):
  need(type(plan) is list and len(plan) == 8 and all(type(k) is int for k in plan), "Expected eight integers")
  f = rule["observed"]
  t = rule["study"]
  units = t["options"]
  cooler, connection = plan[:2]
  need(1 <= cooler <= len(f["coolers"]) and 1 <= connection <= 3, "Choose one available plant and transfer pair")
  selected = f["coolers"][cooler - 1]
  per = []
  installed = []
  body = 0
  for m, n in zip(plan[2::2], plan[3::2], strict=True):
    need(1 <= m <= len(units) and 1 <= n <= t["maximum_per_zone"], "Unknown UPS rating or count")
    va, w, mass = units[m - 1]
    rating = 30 * min(w, F(t["lagging_pf_pct"] * va, 100))
    require(int(rating) == rating and mass % 1000 == 0, "Inexact units")
    per.append(int(rating))
    installed.append(int(rating) * n)
    body += mass // 1000 * n
  endpoints = (connection - 1, connection % 3)
  draw = selected[3] * 30
  need_it = [s * f["stress_w"] for s in t["portions"]]
  checks = []
  for lost in range(3):
    # i and j survive. Their flexible group can move continuously.
    i, j = (lost + 1) % 3, (lost + 2) % 3
    trials = []
    for zone in endpoints:
      if zone == lost:
        continue
      ri = installed[i] - need_it[lost] - draw * (zone == i)
      rj = installed[j] - need_it[j] - draw * (zone == j)
      lower = max(0, need_it[i] - rj)
      upper = min(ri, need_it[i])
      trials.append(min(per[zone] - draw, upper - lower))
    best = max(trials)
    checks.append(
      dict(
        rule="loss_" + "ABC"[lost] + "/feasible_transfer",
        status="pass" if best >= 0 else "fail",
        value=best,
        minimum=0,
        unit="W/30",
      )
    )
  if any(t["status"] == "fail" for t in checks):
    return checks, None
  # Any of the three allocations is still available with no outage. Fewer running pumps only free capacity.
  mass0, cold0 = f["reference"]
  return checks, dict(value=cold0 * body + mass0 * selected[4], unit="index", metric="joint_index", direction="min")
