"""Offline evaluator for dual connections and automatic single-bank transfer."""

from __future__ import annotations
from texsys.environments.contracts import require
from texsys.environments.verify import need
from texsys.evidence import canonical_json_digest as fingerprint

SERVICE = {"thermal_input": "kWth", "electrical_output": "kWe"}
ROUTES = [(main, alternate) for main in range(3) for alternate in range(3) if main != alternate]
STUDY = dict(
  banks=3,
  pairs=[list(x) for x in ROUTES],
  normal_percent=40,
  transfer_percent=60,
  normal_ports="ceil(N/3)",
  connected_ports="ceil(2N/3)",
  transfer="primary_unavailable_only",
)


def validate(rule):
  require(
    type(rule) is dict
    and set(rule) == {"field", "family", "observed", "study"}
    and rule["field"] == "facility"
    and rule["family"] == "changeover"
    and fingerprint(rule["study"]) == fingerprint(STUDY),
    "unregistered duty",
  )
  facts = rule["observed"]
  require(
    type(facts) is dict
    and set(facts) == {"boundary", "tiers"}
    and type(facts["boundary"]) is str
    and facts["boundary"] in SERVICE,
    "power boundary",
  )
  tiers = facts["tiers"]
  require(type(tiers) is list and 1 <= len(tiers) <= 10, "inventory size")
  previous = 0
  for tier in tiers:
    require(
      type(tier) is list and len(tier) == 2 and all(type(a) is int for a in tier), "expected [quantity, kilowatts]"
    )
    n, kw = tier
    require(1 <= n <= 128 and previous < kw <= 50000, "ratings must be positive, increasing and unique")
    previous = kw
  require(3 <= sum(n for n, _ in tiers) <= 128 and sum(n * kw for n, kw in tiers) <= 1000000, "outside study budget")


def assess(rule, plan):
  validate(rule)
  data = rule["observed"]
  tiers = data["tiers"]
  unit = SERVICE[data["boundary"]]
  count = sum(n for n, _ in tiers)
  total = sum(n * w for n, w in tiers)
  need(type(plan) is list and len(plan) == len(tiers), "one allocation row per tier")
  checks = []

  def check(key, where, when, x, b, units, equality=False):
    margin = -abs(x - b) if equality else b - x
    checks.append(
      dict(
        rule=key,
        target=where,
        case=when,
        unit=units,
        op="=" if equality else "<=",
        value=x,
        limit=b,
        margin=margin,
        status="pass" if margin >= 0 else "fail",
      )
    )

  normal = [0] * 3
  connections = [0] * 3
  # Each column is one directed connection. Build an explicit incidence table for each installed source.
  items = []
  for t, ((n, kw), row) in enumerate(zip(tiers, plan, strict=True)):
    need(type(row) is list and len(row) == 6 and all(type(x) is int and 0 <= x <= n for x in row), "invalid pair count")
    check("inventory", t, "installed", sum(row), n, "units", True)
    for (p, b), amount in zip(ROUTES, row, strict=True):
      normal[p] += amount
      connections[p] += amount
      connections[b] += amount
      items.extend([(p, b, kw)] * amount)
  for i in range(3):
    check("primary_ports", i, "installed", normal[i], (count + 2) // 3, "ports")
    check("connected_ports", i, "installed", connections[i], (2 * count + 2) // 3, "ports")
  peak = 0
  for down in (None, 0, 1, 2):
    state = "normal" if down is None else "loss_of_" + str(down)
    supply = [0, 0, 0]
    for p, b, w in items:
      supply[b if p == down else p] += w
    pct = STUDY["normal_percent" if down is None else "transfer_percent"]
    check("power_balance", "all", state, sum(supply), total, unit, True)
    for i, x in enumerate(supply):
      check("demand", i, state, x, 0 if i == down else total * pct // 100, unit)
      peak = max(peak, x)
  if any(c["status"] != "pass" for c in checks):
    return checks, None
  return checks, dict(direction="min", metric="common_bank_rating", value=peak, unit=unit)
