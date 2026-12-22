"""Standalone steady peak chiller design evaluator. Each dispatch earns power and heat checks only in its envelope."""

from __future__ import annotations
from fractions import Fraction as F
from math import ceil

from texsys.evidence import canonical_json_digest as pin
from texsys.environments.contracts import require
from texsys.environments.verify import need

MAP = "sha256:c04416b7ccdcfe344e1ae02298694997333ab62eff6cecf321b27bbce1722bfc"
TERMS = dict(
  max_running=48,
  cold_centi_c=667,
  entering_centi_c=[2389, 2944],
  tower_centi_c=3700,
  cold_rise_centi_k=1100,
  density_kg_m3=980,
  density_max_kg_m3=1001,
  heat_j_kg_k=4160,
  pump_dp_pa=[160000, 120000],
  pump_efficiency_pct=70,
  feed_pct=27,
  fixed_charge=50000,
  capital_divisor=5,
  peak_factor=3,
)


def rational(v):
  require(
    type(v) is list and len(v) == 2 and all(type(n) is int and abs(n) < 10**15 for n in v) and v[1] > 0,
    "Unscoped quantity",
  )
  return F(*v)


def demand(v):
  common = {"basis", "branch_upper_w", "design_kw", "max_sum_w"}
  require(type(v) is dict and common <= v.keys(), "Missing heat sinks")
  require(
    type(v["branch_upper_w"]) is list
    and len(v["branch_upper_w"]) == 2
    and type(v["design_kw"]) is list
    and len(v["design_kw"]) == 2,
    "Missing branch duty",
  )
  branch = [rational(a) for a in v["branch_upper_w"]]
  peak = rational(v["max_sum_w"])
  require(
    peak > 0
    and all(0 <= t <= 500000000 for t in branch)
    and all(type(m) is int and m == ceil(t / 1000) for m, t in zip(v["design_kw"], branch, strict=True)),
    "Unproved reserve",
  )
  if v["basis"] == "block":
    require(
      set(v) == common | {"core", "halls"}
      and peak == sum(branch)
      and min(branch) > 0
      and (
        (v["halls"] is None and v["core"] is None)
        or (type(v["halls"]) is int and 1 <= v["halls"] <= 99 and type(v["core"]) is bool)
      ),
      "Different block scopes",
    )
  else:
    require(
      set(v) == common | {"shares_pct", "total_upper_w"}
      and v["basis"] == "it_as_heat"
      and peak == rational(v["total_upper_w"]),
      "Unknown IT heat scope",
    )
    shares = v["shares_pct"]
    require(
      type(shares) is list
      and len(shares) == 2
      and all(type(n) is int and 0 <= n <= 100 for n in shares)
      and sum(shares) == 100,
      "Unclosed cooling shares",
    )
    require(branch == [peak * (2 * n + int(0 < n < 100)) / 200 for n in shares], "Share or precision changed")


def validate(rule):
  require(
    type(rule) is dict
    and set(rule) == {"field", "family", "observed", "study"}
    and rule["field"] == "aidc"
    and rule["family"] == "coldreserve",
    "Unknown equipment study",
  )
  demand(rule["observed"])
  s = rule["study"]
  require(
    type(s) is dict and set(s) == {"options", "terms"} and pin(s["options"]) == MAP and pin(s["terms"]) == pin(TERMS),
    "Different performance records or operating conditions",
  )


def pump(g, head, t):
  return ceil(F(g * head, t["density_kg_m3"] * 10 * t["pump_efficiency_pct"]))


def assess(rule, plan):
  need(type(plan) is list and len(plan) == 5 and all(type(n) is int for n in plan), "Five integers required")
  t = rule["study"]["terms"]
  catalog = rule["study"]["options"]
  units = plan[0:4:2]
  bank = plan[1:4:2]
  selector = plan[-1]
  duty = [1000 * n for n in rule["observed"]["design_kw"]]
  need(
    all(0 <= n <= len(catalog) for n in units)
    and all(0 <= n <= t["max_running"] for n in bank)
    and selector in range(5),
    "Unavailable machine, count or standby choice",
  )
  guarded = [selector in (1, 3, 4), selector in (2, 3, 4)]
  install = 0
  for j, q in enumerate(duty):
    if q == 0:
      need(units[j] == bank[j] == 0 and not guarded[j], "Omit a bank only for an absent load")
    else:
      need(units[j] > 0 and bank[j] > 0, "Both machine and running count needed for each load")
      cost = t["fixed_charge"] + catalog[units[j] - 1][0] // t["capital_divisor"]
      install += cost * (bank[j] + int(guarded[j]))
  if selector == 4:
    need(units[0] == units[1] > 0, "A common spare needs identical installed types")
    install -= cost
  checks = []

  def add(name, unit, value, lo=None, hi=None):
    ok = (lo is None or value >= lo) and (hi is None or value <= hi)
    checks.append(dict(rule=name, status="pass" if ok else "fail", unit=unit, value=value, minimum=lo, maximum=hi))
    return ok

  draw = []
  for zone, enter in enumerate(t["entering_centi_c"]):
    for outage in [-1] + [i for i, q in enumerate(duty) if q]:
      k = f"condition_{zone}/" + ("normal" if outage < 0 else ("drop_air" if outage == 0 else "drop_liquid"))
      power = 0
      known = True
      for j, q in enumerate(duty):
        if not q:
          continue
        prefix = k + "/" + ("air" if j == 0 else "liquid") + "/"
        count = bank[j] - int(j == outage and not guarded[j])
        if not add(prefix + "online", "train", count, 1):
          known = False
          continue
        _, evap, cond, a, b, c, *table = catalog[units[j] - 1]
        lower, upper, base = table[3 * zone : 3 * zone + 3]
        ep = pump(evap, t["pump_dp_pa"][0], t) * count
        cp = pump(cond, t["pump_dp_pa"][1], t) * count
        load = q + ep
        # Lower pump input can drop the machine below the minimum for steady operation.
        cold_min = evap * t["pump_dp_pa"][0] // (10 * t["density_max_kg_m3"] * t["pump_efficiency_pct"])
        stable = add(prefix + "unloading", "W", q + cold_min * count, lo=lower * count)
        thermal = add(prefix + "steady", "W", load, hi=upper * count)
        add(prefix + "return", "W", load, hi=evap * count * t["cold_rise_centi_k"] * t["heat_j_kg_k"] // 100000)
        if not thermal or not stable:
          known = False
          continue
        plr = F(load, count * upper)
        driven = ceil((a + b * plr + c * plr**2) * base * count / 100000000)
        watts = driven + ep + cp
        add(prefix + "motor", "W", driven, 1)
        add(
          prefix + "rejection",
          "W",
          q + watts,
          hi=cond * count * (t["tower_centi_c"] - enter) * t["heat_j_kg_k"] // 100000,
        )
        power += watts
      if known:
        add(k + "/feed", "W", power, hi=sum(duty) * t["feed_pct"] // 100)
        draw.append(power)
  if any(row["status"] == "fail" for row in checks):
    return checks, None
  require(len(draw) == len(t["entering_centi_c"]) * (1 + sum(q > 0 for q in duty)), "Missing dispatch")
  return checks, dict(
    value=install + t["peak_factor"] * max(draw), metric="equipment_index", unit="index", direction="min"
  )
