"""Standalone, sealed two-source transfer check. Every required loss is reconstructed from split intervals."""

from __future__ import annotations
from math import ceil
from fractions import Fraction as F

from texsys.evidence import canonical_json_digest as pin
from texsys.environments.contracts import require
from texsys.environments.verify import need

TERMS = {
  "equipment": "sha256:e6674b713de82f60848326dbbc0c82f53a6641925d85f1a02030a0299564486b",
  "facility": "sha256:358a9a4ba299b55679683a6204bb1a1966bbbef9f5a3fa4d2bbd13dbe6052b86",
}


def ratio(x):
  require(
    type(x) is list and len(x) == 2 and all(type(e) is int and 0 < e < 10**15 for e in x), "Positive rational needed"
  )
  v = F(*x)
  require([v.numerator, v.denominator] == x, "Noncanonical quantity")
  return v


def validate(rule):
  require(
    type(rule) is dict
    and set(rule) == {"family", "field", "observed", "study"}
    and rule["field"] == "aidc"
    and rule["family"] == "dualfeed",
    "Unknown transfer scope",
  )
  f = rule["observed"]
  require(
    type(f) is dict
    and set(f) == {"kind", "rated_w", "half_step_w", "stress_w"}
    and type(f["kind"]) is str
    and f["kind"] in TERMS,
    "Unknown power role",
  )
  kind = f["kind"]
  require(pin(rule["study"]) == TERMS[kind], "Unregistered equipment or assumptions")
  w, d = ratio(f["rated_w"]), ratio(f["half_step_w"])
  require(
    type(f["stress_w"]) is int
    and w > d
    and f["stress_w"] == ceil(w + d)
    and w + d <= (50_100 if kind == "equipment" else 500_000_000),
    "Bad power stress",
  )


def envelope(rule):
  f, t = rule["observed"], rule["study"]
  discrete = f["kind"] == "equipment"
  # For divisible load keep one watt as 30 exact shares. For equipment count clients per single UPS.
  shares = sum(t["portions"])
  scale = 1 if discrete else f["stress_w"]
  demand = [s * scale for s in t["portions"]]
  caps = []
  for va, w, _ in t["options"]:
    pf = t["lagging_pf_pct"]
    line = F(va * pf, 100)
    if discrete:
      draw = f["stress_w"]
      live = draw * 100 <= t["line_voltage"] * t["per_outlet_a"] * pf
      n = min(t["outlets"], w // draw, line // draw) if live else 0
    else:
      n = min(w * shares, line * shares)
      require(int(n) == n, "Inexact electrical capacity")
    caps.append(int(n))
  return demand, caps


def assess(rule, plan):
  t = rule["study"]
  options = t["options"]
  need(type(plan) is list and len(plan) == 6 and all(type(x) is int for x in plan), "Six integer entries required")
  pairs = list(zip(plan[::2], plan[1::2], strict=True))
  need(
    all(1 <= i <= len(options) and 1 <= n <= t["maximum_per_zone"] for i, n in pairs), "Rating or count outside policy"
  )
  demand, options_cap = envelope(rule)
  capacity = [options_cap[i - 1] * n for i, n in pairs]
  checks = []

  def observe(label, x, y):
    ok = x >= y
    checks.append(
      dict(
        rule=label,
        status="pass" if ok else "fail",
        unit="device" if rule["observed"]["kind"] == "equipment" else "W/30",
        value=x,
        minimum=y,
      )
    )

  # A surviving pair directly serves the two forced loads. Both may take the intact pair's flexible load.
  # With no outage, any allocation meeting one of the outages remains available.
  for i in range(3):
    j = (i + 1) % 3
    k = (i + 2) % 3
    ra, rb = capacity[i] - demand[k], capacity[j] - demand[j]
    prefix = "loss_" + ("ABC"[k]) + "/"
    observe(prefix + "forced_" + "ABC"[i], capacity[i], demand[k])
    observe(prefix + "forced_" + "ABC"[j], capacity[j], demand[j])
    least = max(0, demand[i] - rb)
    most = min(ra, demand[i])
    observe(prefix + "split_range", most, least)
  if not all(r["status"] == "pass" for r in checks):
    return checks, None
  return checks, dict(value=sum(options[i - 1][2] * n for i, n in pairs), unit="g", metric="ups_mass", direction="min")
