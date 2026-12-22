"""Public integer balance for a two-temperature heat service under assumed coincidence and flow."""

from __future__ import annotations

from texsys.environments.contracts import require
from texsys.environments.verify import need
from texsys.evidence import canonical_json_digest as pin

SETTINGS = dict(
  period_h=2000,
  year_h=8760,
  hot_c=[55, 70],
  approach_c=[5, 9],
  maximum_inlet_c=20,
  fractions_pct=[10, 6],
  pump_efficiency_pct=70,
  skid_lh=[90000, 120000],
  spare=1,
  max_active=64,
  max_extra_pue_centi=12,
  charges=[36000, 4500, 6500],
)
PARAMETERS = {
  "it_kw",
  "facility_kw",
  "energy_kwh",
  "pue_centi",
  "released_kwh",
  "reused_kwh",
  "erf_centi_pct",
  "heat_c",
}
DEVICE = {"point", "rate_lh", "pressure_pa"}


def ceil(a, b):
  return -(-a // b)


def conditions(o):
  s = SETTINGS
  energy = o["energy_kwh"]
  raw = o["released_kwh"]
  earlier = o["reused_kwh"]
  pue = o["pue_centi"]
  problems = []
  for label, bad in (
    ("nonpositive_consumption", energy <= 0),
    ("no_rejected_heat", raw <= 0),
    ("outside_annual_balance", earlier < 0 or raw + earlier > energy),
    ("nameplate", o["it_kw"] <= 0 or o["it_kw"] > o["facility_kw"]),
    ("pue_floor", pue < 100),
    ("facility_average", energy > s["year_h"] * o["facility_kw"]),
    ("it_average", 200 * energy > s["year_h"] * o["it_kw"] * max(200, 2 * pue - 1)),
    (
      "reuse_ratio",
      not 0 <= o["erf_centi_pct"] <= 10000 or 2 * abs(energy * o["erf_centi_pct"] - 10000 * earlier) > energy,
    ),
    ("source_temperature", not 19 <= o["heat_c"] <= 80),
  ):
    if bad:
      problems.append(label)
  return problems


def validate(rule):
  require(
    type(rule) is dict
    and set(rule) == {"observed", "study", "family", "field"}
    and rule["family"] == "heat_service"
    and rule["field"] == "aidc",
    "wrong_contract",
  )
  require(pin(rule["study"]) == pin(SETTINGS), "scenario_drift")
  o = rule["observed"]
  require(
    type(o) is dict
    and o.keys() == PARAMETERS | DEVICE
    and all(type(o[k]) is int and 0 <= o[k] <= 10**11 for k in PARAMETERS),
    "missing_measurements",
  )
  require(o["facility_kw"] <= 1000000 and o["pue_centi"] <= 1000 and not conditions(o), "out_of_scope")
  for key in ("rate_lh", "pressure_pa"):
    require(
      type(o[key]) is list and len(o[key]) == 2 and all(type(n) is int and 0 < n <= 1000000 for n in o[key]),
      "invalid_hydraulics",
    )
  points = o["point"]
  require(type(points) is list and len(points) == 4, "incomplete_map")
  seen = {}
  for i, point in enumerate(points):
    require(type(point) is list and len(point) == 4 and all(type(k) is int for k in point), "invalid_water_point")
    inlet, sink, watts, output = point
    expected = min(o["heat_c"] - SETTINGS["approach_c"][i // 2], SETTINGS["maximum_inlet_c"])
    require(inlet == expected and sink == SETTINGS["hot_c"][i % 2] and 0 < watts < output <= 10**7, "map_mismatch")
    require(seen.setdefault((inlet, sink), point) == point, "ambiguous_map")


def circulation(o):
  return ceil(
    100 * sum(a * b for a, b in zip(o["rate_lh"], o["pressure_pa"], strict=True)),
    3600000 * SETTINGS["pump_efficiency_pct"],
  )


def assess(rule, plan):
  s = rule["study"]
  o = rule["observed"]
  need(type(plan) is list and len(plan) == 7 and all(type(x) is int for x in plan), "seven_integer_actions")
  installed = plan[:3]
  dispatch = plan[3:]
  need(
    all(0 <= n <= s["max_active"] + s["spare"] for n in installed) and all(0 <= n <= s["max_active"] for n in dispatch),
    "outside_catalogue",
  )
  checks = []

  def add(test, objects, actual, required, unit, lower=False):
    ok = actual >= required if lower else actual <= required
    checks.append(
      dict(
        rule=test,
        objects=objects,
        actual=actual,
        required=required,
        status="pass" if ok else "fail",
        unit=unit,
        relation=">=" if lower else "<=",
      )
    )

  consumption = 0
  service = [0, 0]
  aux = circulation(o)
  for i in range(2):
    source = power = 0
    active = sum(dispatch[2 * i : 2 * i + 2])
    for j in range(2):
      k = 2 * i + j
      _, _, p, q = o["point"][k]
      n = dispatch[k]
      source += n * (q - p)
      power += n * (p + aux)
      service[j] += s["period_h"] * n * q
    consumption += s["period_h"] * power
    add("machine_reserve", [i], active + s["spare"], installed[0], "machines")
    for k, kind in enumerate(["evaporator_flow", "condenser_flow"]):
      add(kind, [i], active * o["rate_lh"][k], (installed[k + 1] - s["spare"]) * s["skid_lh"][k], "L/h")
    add("available_rejection", [i], source, o["released_kwh"] * 1000 // s["year_h"], "W")
    add("feeder", [i], power + ceil(o["energy_kwh"] * 1000, s["year_h"]), o["facility_kw"] * 1000, "W")
  for j, q in enumerate(service):
    add("useful_delivery", [s["hot_c"][j]], q, o["released_kwh"] * 10 * s["fractions_pct"][j], "Wh", True)
  # IT electricity is inferred as E/PUE. Use the upper end of the rounding interval.
  maximum = o["energy_kwh"] * 1000 * 2 * s["max_extra_pue_centi"] // (2 * o["pue_centi"] + 1)
  add("added_electricity", [], consumption, maximum, "Wh")
  if any(c["status"] != "pass" for c in checks):
    return checks, None
  need(consumption % 1000 == 0, "non_integral_study")
  value = consumption // 1000 + sum(charge * n for charge, n in zip(s["charges"], installed, strict=True))
  return checks, dict(metric="annual_study_index", unit="study_cost", value=value, direction="min")
