"""Out-of-engine replay of all accepted designs against unrounded EIR curves and two water property backends."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from fractions import Fraction as F
from functools import lru_cache
from pathlib import Path
import sys
import math

import CoolProp
from CoolProp.CoolProp import PropsSI
from texsys.evidence import canonical_json_digest as digest, write_json, file_digest
from texsys.strict_json import load

HERE = Path(__file__).resolve().parent
APP = HERE.parents[2] / "tools/environment_factory/plant"
sys.path.insert(0, str(APP))
import plant_bound as proof  # noqa:E402
import rated_slots  # noqa:E402
import plant_limit as kernel  # noqa:E402

CATALOGUE = "sha256:6e34b67e97cbe95c554a81588368e77e87bb64aa8cbb1424b944b0d56f072f61"
BACKENDS = ("HEOS::Water", "IF97::Water")
PRESSURE = 300000


def check(ok, msg):
  if not ok:
    raise ValueError(msg)


@lru_cache(maxsize=32)
def properties(backend, t, limit):
  def prop(key, x):
    return PropsSI(key, "T", x + 273.15, "P", PRESSURE, backend)

  rho = prop("Dmass", t)
  dh = prop("Hmass", limit) - prop("Hmass", t)
  check(980 < rho < 1001 and dh > 4160 * (limit - t), "Conservative water assumption violated")
  return rho, dh


def continuous(q, unit, n, backend, mode):
  if not n:
    return None, "offline"
  a, b, c = (float(F(*x)) for x in unit["electric_curve"])
  cold = unit["evap_g_s"] / 1000
  cond = unit["cond_g_s"] / 1000
  threshold = float(F(*unit["min_ratio"]))
  draws = []
  for point, t in zip(unit["weather"], [23.89, 29.44], strict=True):
    density_e, dh_e = properties(backend, 6.67, 17.67)
    density_c, dh_c = properties(backend, t, 37)
    if mode == "fixed_draw":
      pump_e = math.ceil(unit["evap_g_s"] * 160 / 686)
      pump_c = math.ceil(unit["cond_g_s"] * 120 / 686)
    else:
      pump_e = cold * 160000 / (density_e * 0.70)
      pump_c = cond * 120000 / (density_c * 0.70)
    target = q / n + pump_e
    ratio = target / float(F(*point["capacity_w"]))
    if not threshold <= ratio <= 1:
      return None, "load_ratio"
    if target > cold * dh_e:
      return None, "return"
    power = float(F(*point["power_base_w"])) * (a + b * ratio + c * ratio**2)
    check(power > 0, "Nonpositive compressor")
    draw = n * (power + pump_e + pump_c)
    if (q + draw) > n * cond * dh_c:
      return None, "heat_rejection"
    draws.append(draw)
  return draws, "pass"


def station(q, book, backend, mode):
  if not q:
    return {(0, 0): [0.0, 0.0]}, Counter()
  available, stats = {}, Counter()
  for i, unit in enumerate(book["machines"], 1):
    for n in range(1, 49):
      pair, reason = continuous(q, unit, n, backend, mode)
      stats[reason] += 1
      if pair is not None:
        available[i, n] = pair
  return available, stats


def alternatives(left, right, duty, book):
  limit = sum(duty) * 0.27
  cost = [0] + [50000 + m["reference_w"] // 5 for m in book["machines"]]
  for (i, n), a in left.items():
    for (j, m), b in right.items():
      normal = max(a[0] + b[0], a[1] + b[1])
      if normal > limit:
        continue
      left_loss = left.get((i, n - 1)) if n else a
      right_loss = right.get((j, m - 1)) if m else b
      bare = n * cost[i] + m * cost[j]
      for u in range(2 if n else 1):
        if not u and left_loss is None:
          continue
        air = a if u else left_loss
        for v in range(2 if m else 1):
          if not v and right_loss is None:
            continue
          liquid = b if v else right_loss
          peak = max(normal, air[0] + b[0], air[1] + b[1], liquid[0] + a[0], liquid[1] + a[1])
          if peak <= limit:
            value = bare + u * cost[i] + v * cost[j] + 3 * peak
            yield (i, n, j, m, u + 2 * v), value
            if i == j and u == v == 1:
              yield (i, n, j, m, 4), value - cost[i]


def report(duty, book, backend, mode, official, plan):
  (a, aa), (b, bb) = (station(q, book, backend, mode) for q in duty)
  ref = dict(alternatives(a, b, duty, book))
  common = official.keys() & ref.keys()
  earlier = official.keys() - ref.keys()
  new = ref.keys() - official.keys()
  errors = [official[k] - ref[k] for k in common]
  best = min(ref.values()) if ref else None
  chosen = ref.get(plan)

  def pair(values):
    return dict(n=len(values), example=list(min(values)) if values else None)

  return dict(
    states=dict(aa + bb),
    accepted=len(ref),
    both=len(common),
    admitted_only=pair(earlier),
    reference_only=pair(new),
    index_difference=[round(f(errors), 6) for f in (min, max)] if errors else None,
    largest_relative=max((abs(official[k] / ref[k] - 1) for k in common), default=None),
    selected=chosen,
    reference_minimum=best,
    selected_regret=chosen / best - 1 if chosen else None,
    same_set=digest(sorted(map(list, ref))) if ref else None,
  )


def review(w, phase, pin):
  file = w / "resilient" / (phase + ".json")
  check(file_digest(file) == pin and file_digest(w / "catalogue.json") == CATALOGUE, "Replaced executable set")
  record = load(file)
  data = w / "duties" / (phase + ".json")
  check(file_digest(data) == record["observed"] and record["phase"] == phase, "Replaced source")
  docs = load(data)["records"]
  machines = load(w / "catalogue.json")
  options = rated_slots.equipment(machines)
  results = {}
  joins = {}
  for uid, item in record["group"]["entries"].items():
    if "task" not in item:
      continue
    k, s = uid.split("-", 1)
    obs = docs[k]["scopes"][s]["values"]
    rule = dict(field="aidc", family="coldreserve", observed=obs, study=dict(terms=kernel.TERMS, options=options))
    kernel.validate(rule)
    duty, pool = proof.inputs(rule)
    key = item["form"]
    joins[uid] = key
    if key in results:
      check(results[key]["demand"] == list(duty), "Distinct loads mapped to identical choices")
      continue
    m = item["metrics"]
    plans = dict(proof.feasible(duty, pool))
    plan = tuple(m["plan"])
    check(len(plans) == m["count"] and plans[plan] == min(plans.values()) == m["value"], "Changed solution")
    audit = {}
    for mode in ("fixed_draw", "fixed_head"):
      audit[mode] = {name: report(duty, machines, name, mode, plans, plan) for name in BACKENDS}
    results[key] = dict(demand=list(duty), plan=list(plan), count=len(plans), index=m["value"], comparisons=audit)
  water = {
    b: {str(t): list(properties(b, t, h)) for t, h in ((6.67, 17.67), (23.89, 37.0), (29.44, 37.0))} for b in BACKENDS
  }
  return dict(
    format="texsys.coldreserve.calibration/1",
    version=CoolProp.__version__,
    phase=phase,
    release=pin,
    pressure_pa=PRESSURE,
    software={
      p.name: file_digest(p)
      for p in (
        Path(__file__),
        APP / "plant_limit.py",
        APP / "plant_bound.py",
        APP / "rated_slots.py",
        HERE.parents[2] / "uv.lock",
      )
    },
    source=CATALOGUE,
    water=water,
    joins=joins,
    classes=results,
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("home", type=Path)
  p.add_argument("phase", choices=("dev", "first", "second"))
  p.add_argument("pin")
  p.add_argument("output", type=Path)
  a = p.parse_args()
  check(CoolProp.__version__ == "8.1.0", "Changed property model")
  result = review(a.home.resolve(), a.phase, a.pin)
  if not a.output.exists():
    write_json(a.output, result)
  check(digest(result) == digest(load(a.output)), "Altered comparison")
  print(len(result["classes"]), file_digest(a.output))
