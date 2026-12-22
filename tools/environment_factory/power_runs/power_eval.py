"""Public hard decisions on step-exact, input-derived power envelopes. No proposed score enters the input."""

from __future__ import annotations
from texsys.environments.contracts import require
from texsys.environments.verify import need
from texsys.evidence import canonical_json_digest as fingerprint

MODES = {"session": 30, "six_hours": 900}


def parameters(peak, clock):
  require(type(peak) is int and 10_000 < peak <= 10**13 and clock in MODES, "operating range")
  unit = min(m * 10**k for k in range(4 if clock == "six_hours" else 1, 14) for m in (1, 2, 5) if 8 * m * 10**k >= peak)
  return dict(
    modules=[3, 9],
    stores=[0, 8],
    hourly_cost=[10, 16, 32, 26, 17, 11],
    plant_cost=110,
    store_cost=18,
    unavailable=1,
    capacity_s=MODES[clock],
    transfer_divisor=2,
    net_recovery_pct=90,
    rating_mw=unit,
    energy_units_per_joule=60_000_000,
  )


def expand(cell):
  if type(cell) is int:
    return cell, max(cell, 0), max(cell, 0), max(cell, 0)
  return tuple(cell)


def state(item, active, b):
  row = item[1][active - 1]
  return expand(row[min(b, len(row) - 1)])


def validate(r):
  require(
    type(r) is dict
    and r.keys() == {"field", "family", "observed", "study"}
    and r["field"] == "plant"
    and r["family"] == "metered_power",
    "metered supply",
  )
  f = r["observed"]
  require(
    type(f) is dict
    and f.keys() == {"kind", "clock", "waves"}
    and f["kind"] in ("electrical_load", "incident_heat")
    and f["clock"] in MODES,
    "duty scope",
  )
  waves = f["waves"]
  require(type(waves) is list and 1 <= len(waves) <= 16, "wave budget")
  peak = 0
  seen = set()
  for wave in waves:
    require(
      type(wave) is dict
      and wave.keys() == {"span_ms", "quantum", "phases"}
      and type(wave["quantum"]) is int
      and wave["quantum"] > 0,
      "wave structure",
    )
    span = wave["span_ms"]
    require(
      type(span) is int and (60_000 <= span <= 28_800_000 if f["clock"] == "session" else span == 21_600_000),
      "measurement period",
    )
    phases = wave["phases"]
    require(type(phases) is list and len(phases) == 6, "six periods")
    for pair in phases:
      require(type(pair) is list and len(pair) == 2, "one interval")
      demand, curves = pair
      require(
        type(demand) is int and 0 < demand <= 10**13 and type(curves) is list and len(curves) == 8, "power limits"
      )
      peak = max(peak, demand)
      for records in curves:
        require(
          type(records) is list and 1 <= len(records) <= 9 and (len(records) == 1 or records[-1] != records[-2]),
          "storage curves",
        )
        prior = None
        for cell in records:
          require(
            type(cell) is int or type(cell) is list and len(cell) == 4 and all(type(x) is int for x in cell),
            "flow state",
          )
          delta, tail, head, exc = expand(cell)
          require(
            0 <= max(0, delta) <= min(tail, head)
            and max(tail, head) <= exc <= head + tail - delta
            and max(abs(delta), exc) * wave["quantum"] <= 10**22,
            "inadmissible state",
          )
          require(
            prior is None or all(x <= y for x, y in zip((delta, tail, head, exc), prior, strict=True)),
            "nonmonotone buffer rate",
          )
          prior = (delta, tail, head, exc)
    code = fingerprint(wave)
    require(code not in seen, "duplicate wave")
    seen.add(code)
  expected = parameters(peak, f["clock"])
  require(fingerprint(expected) == fingerprint(r["study"]), "equipment setting")
  p = expected["rating_mw"]
  require(all(expected["capacity_s"] * 60000 * p % wave["quantum"] == 0 for wave in waves), "inexact capacity")
  for wave in waves:
    for phase in wave["phases"]:
      for a in range(1, 9):
        cell = state(phase, a, 0)
        require(cell[0] >= 0 and cell[0] == cell[1] == cell[2] == cell[3], "no recovery without stores")
        if phase[0] <= a * p:
          require(all(max(state(phase, a, b)[1:]) == 0 for b in range(9)), "gain with no deficit")


def profile(settings, plan, wave):
  n, b, *modes = plan
  p = settings["rating_mw"]
  limit = settings["capacity_s"] * 60000 * p * b // wave["quantum"]
  flow = p * b // 2
  carried = 0
  peak = 0
  points = []
  for round_id in range(2):
    start = carried
    for i, phase in enumerate(wave["phases"]):
      active = n - 2 + modes[i]
      delta, tail, head, exc = state(phase, active, b)
      need_mw = max(0, phase[0] - active * p)
      high = max(carried + head, exc)
      end = max(tail, carried + delta)
      if round_id:
        points.append(
          dict(
            phase=i,
            service_mw=active * p,
            demand_mw=phase[0],
            supplement_mw=need_mw,
            begin=carried,
            end=end,
            high=high,
            delta=delta,
            spill=end - carried - delta,
          )
        )
        peak = max(peak, high)
      carried = end
  if carried - start != sum(c["delta"] + c["spill"] for c in points) or not all(
    c["spill"] >= 0 and c["high"] >= max(c["begin"], c["end"]) for c in points
  ):
    raise ValueError("Invalid storage balance")
  return dict(start=start, final=carried, peak=peak, flow_mw=flow, capacity=limit, scale=wave["quantum"], path=points)


def assess(r, plan):
  need(type(plan) is list and len(plan) == 8 and all(type(n) is int for n in plan), "expected eight integers")
  n, b, *flags = plan
  need(3 <= n <= 9 and 0 <= b <= 8 and all(k in (0, 1) for k in flags), "invalid equipment or setting")
  o = r["study"]
  checks = []
  for j, wave in enumerate(r["observed"]["waves"]):
    result = profile(o, plan, wave)
    checks.append(
      dict(
        rule="periodic",
        objects=[j],
        status="pass" if result["start"] == result["final"] else "fail",
        actual=dict(start=result["start"], end=result["final"], quantum=result["scale"]),
        required=dict(equal=True),
      )
    )
    for label, field, cap in (("instantaneous", "supplement_mw", "flow_mw"), ("inventory", "high", "capacity")):
      worst = max(result["path"], key=lambda row: row[field])
      checks.append(
        dict(
          rule=label,
          objects=[j, worst["phase"]],
          status="pass" if worst[field] <= result[cap] else "fail",
          actual={
            field: worst[field],
            "demand_mw": worst["demand_mw"],
            "service_mw": worst["service_mw"],
            "quantum": result["scale"],
          },
          required={cap: result[cap]},
        )
      )
  if not all(c["status"] == "pass" for c in checks):
    return checks, None
  value = (
    n * o["plant_cost"]
    + b * o["store_cost"]
    + sum(k * charge for k, charge in zip(flags, o["hourly_cost"], strict=True))
  )
  return checks, dict(metric="index", direction="min", unit="study_cost", value=value)
