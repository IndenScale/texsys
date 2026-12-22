"""Bounded cyclic heat or load shifting. Only frozen, nonnegative, regularly sampled demands."""

from texsys.environments.contracts import require
from texsys.environments.verify import need

HOURS = 6
STUDY = dict(
  modules=[3, 9],
  stores=[0, 8],
  hourly_cost=[10, 16, 32, 26, 17, 11],
  plant_cost=110,
  store_cost=18,
  unavailable=1,
  capacity_s=900,
  transfer_divisor=2,
  net_recovery_pct=90,
)
KINDS = ("incident_heat", "electrical_load")


def rating(peak):
  # First even integer W on the 1-2-5 scale at or above the eight-unit target.
  return next(p for k in range(1, 12) for m in (1, 2, 5) if 8 * (p := m * 10**k) >= peak)


def validate(r):
  require(
    type(r) is dict
    and set(r) == {"field", "family", "observed", "study"}
    and r["field"] == "plant"
    and r["family"] == "cyclic",
    "study scope",
  )
  f = r["observed"]
  require(type(f) is dict and set(f) == {"step_s", "kind", "duty_w"} and f["kind"] in KINDS, "load identity")
  step = f["step_s"]
  require(type(step) is int and (60 <= step <= 900) and 3600 % step == 0, "native time grid")
  duty = f["duty_w"]
  require(
    type(duty) is list and len(duty) * step == 3600 * HOURS and all(type(x) is int and 0 < x <= 10**10 for x in duty),
    "positive whole watts",
  )
  o = r["study"]
  require(
    type(o) is dict
    and set(o) == set(STUDY) | {"rating_w"}
    and all(
      type(o[k]) is type(v) and o[k] == v and (type(v) is not list or all(type(i) is int for i in o[k]))
      for k, v in STUDY.items()
    )
    and type(o["rating_w"]) is int
    and o["rating_w"] == rating(max(duty)),
    "plant catalogue",
  )


def objective(o, plan):
  n, b, *on = plan
  return n * o["plant_cost"] + b * o["store_cost"] + sum(x * c for x, c in zip(on, o["hourly_cost"], strict=True))


def trajectory(r, plan):
  """Queue in tenths of a joule. Two periods give the minimal periodic state for sustainable loads."""
  o = r["study"]
  n, b, *on = plan
  p = o["rating_w"]
  f = r["observed"]
  dt = f["step_s"]
  power = b * p // o["transfer_divisor"]
  cap = 10 * b * p * o["capacity_s"]
  stream = []
  for i, d in enumerate(f["duty_w"]):
    j = i * dt // 3600
    c = (n - o["unavailable"] - 1 + on[j]) * p
    deficit = d - c
    if deficit >= 0:
      change = 10 * dt * deficit
    else:
      change = -(o["net_recovery_pct"] // 10) * dt * min(-deficit, power)
    stream.append((i, d, c, deficit, change))
  start = 0
  for *_, delta in stream:
    start = max(0, start + delta)
  level = start
  trace = []
  for i, d, c, diff, delta in stream:
    end = max(0, level + delta)
    trace.append(
      dict(
        tick=i,
        demand_w=d,
        dispatch_w=c,
        net_w=diff,
        available_w=power,
        limit_dJ=cap,
        begin_dJ=level,
        end_dJ=end,
        change_dJ=delta,
        curtailed_dJ=end - level - delta,
      )
    )
    level = end
  return trace


def assess(r, plan):
  need(
    type(plan) is list and len(plan) == HOURS + 2 and all(type(i) is int for i in plan),
    "integer [plants,stores,hourly modes...]",
  )
  o = r["study"]
  n, b, *hours = plan
  need(
    o["modules"][0] <= n <= o["modules"][1] and o["stores"][0] <= b <= o["stores"][1] and set(hours) <= {0, 1},
    "count or dispatch limits",
  )
  states = trajectory(r, plan)
  checks = []

  def record(label, ok, actual, required, tick=None):
    checks.append(
      dict(
        rule=label,
        objects=[] if tick is None else [tick],
        status="pass" if ok else "fail",
        actual=actual,
        required=required,
      )
    )

  initial = states[0]["begin_dJ"]
  last = states[-1]["end_dJ"]
  record("periodic", initial == last, dict(initial_dJ=initial, final_dJ=last), dict(equal=True))
  record(
    "energy_balance",
    last - initial == sum(s["change_dJ"] + s["curtailed_dJ"] for s in states),
    dict(stored_dJ=last - initial),
    dict(residual_dJ=0),
  )
  for h in range(HOURS):
    subset = states[h * len(states) // HOURS : (h + 1) * len(states) // HOURS]
    worst = max(subset, key=lambda s: s["net_w"])
    high = max(subset, key=lambda s: s["end_dJ"])
    record(
      "instantaneous",
      worst["net_w"] <= worst["available_w"],
      dict(excess_w=worst["net_w"], dispatch_w=worst["dispatch_w"], demand_w=worst["demand_w"]),
      dict(upper_w=worst["available_w"]),
      worst["tick"],
    )
    record(
      "inventory",
      high["end_dJ"] <= high["limit_dJ"],
      dict(stored_dJ=high["end_dJ"]),
      dict(upper_dJ=high["limit_dJ"]),
      high["tick"],
    )
  if any(c["status"] != "pass" for c in checks):
    return checks, None
  return checks, dict(metric="index", direction="min", unit="study_cost", value=objective(o, plan))
