"""Assess the aggregate cable corridor. A successful route does not assert surviving network service."""

from __future__ import annotations
from texsys.environments.contracts import require
from texsys.environments.verify import need
from texsys.evidence import canonical_json_digest as digest

STUDY = dict(
  diameter_um=3000,
  diameter_tolerance_um=400,
  linear_mass_g_m=9,
  maximum_fill=[1, 2],
  lengths_m=[12, 15, 18],
  retained=[1, 2],
  stacks=[1, 2, 4, 8],
  section_fields=["clear_width_mm", "clear_height_mm", "payload_g_m", "charge_per_m"],
  sections=[
    [100, 40, 3000, 70],
    [150, 50, 3450, 98],
    [200, 60, 6800, 140],
    [300, 80, 11000, 205],
    [450, 90, 22000, 360],
    [600, 100, 26000, 432],
  ],
  cable_charge_per_m=1,
)


def validate(r):
  require(
    type(r) is dict
    and set(r) == {"family", "field", "observed", "study"}
    and r["family"] == "cable_corridor"
    and r["field"] == "aidc"
    and digest(r["study"]) == digest(STUDY),
    "study terms",
  )
  o = r["observed"]
  require(type(o) is dict and set(o) == {"scale", "populations"}, "raw claims")
  tiers = o["populations"]
  size = o["scale"]
  labels = {"units", "nodes", "gpus", "leaves", "spines"}
  require(
    type(size) is dict
    and labels <= size.keys() <= labels | {"cores"}
    and all(type(x) is int and 1 <= x <= 99999999 for x in size.values()),
    "inventory numbers",
  )
  require(size["gpus"] % size["nodes"] == 0 and size["leaves"] % size["units"] == 0, "incompatible densities")
  require(type(tiers) is list and len(tiers) == 2 + int("cores" in size), "tier count")
  expected = (("compute_ufm", "node_leaf"), ("leaf_spine",), ("spine_core",))
  for i, entry in enumerate(tiers):
    require(
      type(entry) is list
      and len(entry) == 2
      and entry[0] in expected[i]
      and type(entry[1]) is int
      and 2 <= entry[1] <= 100000,
      "cable count",
    )
  require(tiers[1][1] >= max(size["leaves"], size["spines"]), "no uplinks")
  if len(tiers) == 3:
    require(tiers[2][1] >= max(size["cores"], size["spines"]), "no final tier")


def section(terms, code):
  if code == 0:
    return (0, 0, 0, 0, 0)
  repeat, style = divmod(code - 1, len(terms["sections"]))
  return (terms["stacks"][repeat], *terms["sections"][style])


def ceiling(a, b):
  return -(-a // b)


def bank(terms, code, load):
  units, w, h, rating, fee = section(terms, code)
  count = ceiling(load, units) if units else load
  diameter = terms["diameter_um"] + terms["diameter_tolerance_um"]
  area = w * h * 1000000
  # pi lies between these two rationals. A result in the interval is not scored.
  scale = 10**15
  target = 4 * area * scale * terms["maximum_fill"][0]
  amount = diameter**2 * count * terms["maximum_fill"][1]
  low = amount * 3141592653589793
  high = low + amount
  require((high <= target) == (low <= target), "area uncertainty")
  # Report conservative rounded area in square micrometres per most populated tray.
  occupied = ceiling(high, 4 * scale * terms["maximum_fill"][1])
  return dict(
    trays=units,
    peak=count,
    area=occupied,
    allowable=area * terms["maximum_fill"][0] // terms["maximum_fill"][1],
    mass=count * terms["linear_mass_g_m"],
    payload=rating,
    fee=units * fee,
  )


def assess(rule, plan):
  o = rule["observed"]
  terms = rule["study"]
  cable = o["populations"]
  need(type(plan) is list and len(plan) == len(cable) + 1, "one set of banks and all link tiers")
  need(
    all(type(a) is list and len(a) == 3 and all(type(z) is int and 0 <= z <= 100000 for z in a) for a in plan),
    "three integer decisions per row",
  )
  codes, *matrix = plan
  need(all(v <= len(terms["stacks"]) * len(terms["sections"]) for v in codes), "unknown bank")
  rows = []

  def add(key, objects, ok, actual, target):
    rows.append(dict(rule=key, objects=objects, actual=actual, required=target, status="pass" if ok else "fail"))

  for i, ((label, total), assigned) in enumerate(zip(cable, matrix, strict=True)):
    add("inventory_count", [label], sum(assigned) == total, sum(assigned), total)
    least = ceiling(total * terms["retained"][0], terms["retained"][1])
    for k in range(len(codes)):
      remaining = sum(x for j, x in enumerate(assigned) if j != k)
      add("retained_after_loss", [label, k], remaining >= least, remaining, least)
  cost = 0
  for k, (v, length) in enumerate(zip(codes, terms["lengths_m"], strict=True)):
    count = sum(flow[k] for flow in matrix)
    slots = bank(terms, v, count)
    add("area_um2", [k], slots["area"] <= slots["allowable"], slots["area"], slots["allowable"])
    add("load_g_m", [k], slots["mass"] <= slots["payload"], slots["mass"], slots["payload"])
    cost += length * (slots["fee"] + count * terms["cable_charge_per_m"])
  if any(r["status"] != "pass" for r in rows):
    return rows, None
  return rows, dict(metric="installed_cost", direction="min", unit="index", value=cost)
