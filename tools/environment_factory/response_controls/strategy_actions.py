"""Offline policies. Public mechanics and inventory simulation only. No score, certificate or run identifiers."""

from functools import lru_cache
from itertools import product
from fractions import Fraction


def rig_fixed():
  return {"plan": [26, 20, 2, 3, 0]}


def supply_fixed():
  return {"plan": [8, 0, 0, 0, 0, 0, 0, 0]}


def supply_full():
  return {"plan": [9, 8, 1, 1, 1, 1, 1, 1]}


@lru_cache(maxsize=4)
def equipment(arms, arm_price, heads, stages, encoders):
  rows = []
  for a, b, i, j, k in product(arms, arms, range(len(heads)), range(len(stages)), range(len(encoders))):
    rows.append((arm_price * (a + b) + heads[i] + stages[j] + encoders[k], (a, b, i, j, k)))
  return tuple(rows)


def fixture_space(s):
  return equipment(
    tuple(s["arms_mm"]), s["lever_fee"], *(tuple(item[-1] for item in s[key]) for key in ("heads", "stages", "readout"))
  )


def shortest(s, d):
  return min((b for b in s["arms_mm"] if 1000 * b >= s["min_arm_per_stroke"] * d), default=None)


def rectangle(rule):
  """Hold maximum force throughout travel. Ignore net energy, reservoir and ordering information."""
  s, f = rule["study"], rule["observed"]
  g = Fraction(*s["mn_factor"])
  load = Fraction(f["peak_mgf"] * s["load_percent"], 100)
  length = f["travel_um"]
  for _, (a, b, i, j, k) in sorted(fixture_space(s)):
    if a + b > s["max_span_mm"] or b * 1000 < length * s["min_arm_per_stroke"]:
      continue
    span, spring, error, _ = s["heads"][i]
    travel, effort, *_ = s["stages"][j]
    pitch = s["readout"][k][0]
    r = Fraction(a, b)
    if (
      load <= span * r
      and load * g <= effort * r
      and error * r <= s["force_error_mgf"]
      and Fraction(pitch, 2) + Fraction(error, spring) <= s["position_error_um"] * r
      and r * length + f["peak_mgf"] / (spring * r) <= travel
    ):
      return dict(plan=[a, b, i, j, k])
  return None


def compact(rule):
  """Use public lever measurements, constrain one arm, and stop at the cheapest admissible combination."""
  import lever

  s, f = rule["study"], rule["observed"]
  limit = shortest(s, f["travel_um"])
  for _, plan in sorted(fixture_space(s)):
    if plan[1] != limit or sum(plan[:2]) > s["max_span_mm"]:
      continue
    measures, _ = lever.measurements(f, s, plan)
    if all(required <= offered for required, offered, _ in measures):
      return dict(plan=list(plan))
  return None


@lru_cache(maxsize=4)
def dispatch_space(plant_cost, store_cost, fees):
  return tuple(
    (plant_cost * n + store_cost * b + sum(c * k for c, k in zip(fees, flags, strict=True)), (n, b, *flags))
    for n, b in product(range(3, 10), range(9))
    for flags in product((0, 1), repeat=6)
  )


def supply_space(s):
  return dispatch_space(s["plant_cost"], s["store_cost"], tuple(s["hourly_cost"]))


def contiguous(flags):
  return sum(t != flags[i - 1] for i, t in enumerate(flags)) <= 2


def peak(rule):
  p = rule["study"]["rating_mw"]
  demand = max(item[0] for wave in rule["observed"]["waves"] for item in wave["phases"])
  return dict(plan=[max(3, 1 + (demand + p - 1) // p), 0, 1, 1, 1, 1, 1, 1])


def limited_switching(rule):
  """Optimize one on-interval using public forward simulation, including intervals crossing the boundary."""
  import power_eval

  s = rule["study"]
  waves = rule["observed"]["waves"]
  peak_duties = [max(w["phases"][i][0] for w in waves) for i in range(6)]
  for _, plan in sorted(supply_space(s)):
    n, b, *flags = plan
    if not contiguous(flags):
      continue
    if any(2 * d > (2 * (n - 2 + f) + b) * s["rating_mw"] for f, d in zip(flags, peak_duties, strict=True)):
      continue
    for wave in waves:
      z = power_eval.profile(s, plan, wave)
      if z["start"] != z["final"] or z["peak"] > z["capacity"]:
        break
    else:
      return dict(plan=list(plan))
  return None


METHODS = {
  "lever": {"blind": rig_fixed, "simple": rectangle, "informed": compact},
  "metered_power": {"blind": supply_fixed, "full": supply_full, "simple": peak, "informed": limited_switching},
}
