"""Capacity and resilience templates, compiled exclusively from typed observations and disclosed research choices."""

from __future__ import annotations
from texsys.environments.contracts import require, count
from linear import Problem


def recovery(f, o):
  require(set(f) == {"target_kj", "equipment"} and count(f["target_kj"], 10**13), "annual duty")
  require(
    set(o) == {"concurrent_hours", "max_per_type", "approach_mk", "module_outages"}
    and count(o["concurrent_hours"], 8784)
    and count(o["max_per_type"], 128)
    and count(o["approach_mk"], 20000)
    and count(o["module_outages"], 1),
    "annual conditions",
  )
  items = f["equipment"]
  require(type(items) is list and 2 <= len(items) <= 4, "generator bounds")
  seen = set()
  for v in items:
    require(
      set(v) == {"model", "kw", "approach_mk", "height_mm", "width_mm", "depth_mm"}
      and type(v["model"]) is str
      and 0 < len(v["model"]) <= 80
      and v["model"] not in seen
      and count(v["kw"], 99999)
      and count(v["approach_mk"], 20000)
      and v["approach_mk"] == o["approach_mk"]
      and all(count(v[k], 10000) for k in ["height_mm", "width_mm", "depth_mm"]),
      "missing or incompatible equipment",
    )
    seen.add(v["model"])
  p = Problem([[o["max_per_type"]] * len(items)], "equipment_footprint", "mm2")
  duty = [(i, v["kw"] * o["concurrent_hours"] * 3600) for i, v in enumerate(items)]
  p.add("annual_transfer", "fleet", "normal", duty, ">=", f["target_kj"], "kJ")
  for i, loss in duty:
    p.add("single_module_loss", "fleet", f"lose one module {i}", duty, ">=", f["target_kj"] + loss, "kJ", when=[i])
  p.minimize("installed", [(i, v["width_mm"] * v["depth_mm"]) for i, v in enumerate(items)])
  return p


def ratings(f):
  return [item["va"] for item in f["ups"] for _ in range(item["count"])]


def reserve(f, o):
  require(set(f) == {"racks", "total_w", "ups"} and count(f["total_w"], 10**11), "rated load")
  require(
    set(o) == {"load_pf_pct", "rating_ratio_pct", "parts", "branches"}
    and type(o["branches"]) is int
    and o["branches"] == 2
    and count(o["load_pf_pct"], 100)
    and count(o["rating_ratio_pct"], 100)
    and count(o["parts"], 10**6),
    "power conditions",
  )
  racks = f["racks"]
  require(
    type(racks) is list and 1 <= len(racks) <= 8 and type(f["ups"]) is list and 1 <= len(f["ups"]) <= 8,
    "inventory bounds",
  )
  for v in racks:
    require(
      set(v) == {"count", "w", "cooling"}
      and count(v["count"], 10000)
      and count(v["w"], 10**7)
      and v["cooling"] in ("air", "liquid"),
      "rack nameplate",
    )
  require(
    sum(v["count"] for v in racks) <= 10000 and sum(v["count"] * v["w"] for v in racks) == f["total_w"],
    "rack schedule balance",
  )
  for t in f["ups"]:
    require(set(t) == {"count", "va"} and count(t["count"], 96) and count(t["va"], 10**8), "UPS nameplate")
  units = ratings(f)
  require(2 <= len(units) <= 96, "stock limits")
  n = len(racks)
  caps = [[min(r["count"], va // r["w"] + 1) for r in racks] * 2 for va in units]
  p = Problem(caps, "peak_loading", "ppm" if o["parts"] == 10**6 else "parts")
  for path in range(2):
    for i, rack in enumerate(racks):
      p.add(
        "rack_balance",
        f"tier {i}",
        f"only {'AB'[path]} survives",
        [(j * 2 * n + path * n + i, 1) for j in range(len(units))],
        "=",
        rack["count"],
        "rack",
      )
  for j, va in enumerate(units):
    machine = f"UPS {j}"
    a = [j * 2 * n + i for i in range(n)]
    b = [v + n for v in a]
    p.add("physical_separation", machine, "assigned to A", [(i, 1) for i in b], "=", 0, "rack", when=a)
    # Check the combined count, since only a single supply path can own a unit.
    terms = [(v, 100 * racks[v % n]["w"]) for v in a + b]
    for metric, key, unit in [
      ("active_capacity", "rating_ratio_pct", "W x 100"),
      ("apparent_capacity", "load_pf_pct", "W x 100"),
    ]:
      p.add(metric, machine, "opposite feed lost", terms, "<=", va * o[key], unit)
      p.minimize(machine + " " + metric, [(v, a * o["parts"]) for v, a in terms], va * o[key])
  return p


def compile_recipe(recipe):
  require(
    type(recipe) is dict
    and set(recipe) == {"family", "field", "observed", "study"}
    and recipe["field"] == "capacity"
    and recipe["family"] in ("reserve", "recovery"),
    "unregistered study",
  )
  f, o = recipe["observed"], recipe["study"]
  require(type(f) is dict and type(o) is dict, "typed data required")
  return (recovery if recipe["family"] == "recovery" else reserve)(f, o)
