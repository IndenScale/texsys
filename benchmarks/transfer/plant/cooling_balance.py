"""Test whether two printed evaporator readings can describe the same single-phase nominal unit duty."""

from __future__ import annotations
from argparse import ArgumentParser
from collections import Counter
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
import math

import CoolProp
from CoolProp.CoolProp import PropsSI, PhaseSI
from texsys.evidence import canonical_json_digest as digest, write_json, file_digest
from texsys.strict_json import load

ENGINES = ("HEOS::Water", "IF97::Water")
PRESSURE = 300000
REQUIRED = ("fluid", "unit", "supply", "return", "evaporator")


def check(ok, msg):
  if not ok:
    raise ValueError(msg)


def interval(field):
  check(field["compatible"] is True and field["overlap"], "Missing matched quantities")
  return [float(Fraction(*x)) for x in field["overlap"]]


def value(field):
  return float(Fraction(*field["primary"]))


@lru_cache(maxsize=2048)
def water(name, t):
  check(name in ENGINES and 10 < t < 75, "Temperature outside single-phase experiment")
  k = t + 273.15
  check(PhaseSI("T", k, "P", PRESSURE, name) == "liquid", "Two phase")
  h = PropsSI("Hmass", "T", k, "P", PRESSURE, name)
  rho = PropsSI("Dmass", "T", k, "P", PRESSURE, name)
  check(math.isfinite(h) and 940 < rho < 1010, "Water properties")
  return h, rho


def watts(name, litres_min, supply, ret):
  check(litres_min > 0 and ret > supply, "Wrong flow or temperature direction")
  h0, rho = water(name, supply)
  h1, _ = water(name, ret)
  return litres_min * rho * (h1 - h0) / 60_000


def trial(name, duty, flow, low, high):
  # The flow meter is fixed on the cold pipe in this stated experiment.
  first, last = interval(duty)
  q = watts(name, value(flow), value(low), value(high))
  v0, v1 = interval(flow)
  t0, t1 = interval(low)
  t2, t3 = interval(high)
  least = watts(name, v0, t1, t2)
  greatest = watts(name, v1, t0, t3)
  gap = max(0, least - last, first - greatest)
  check(least <= greatest, "Inverted thermal bounds")
  return dict(
    temperature_c=[[t0, t1], [t2, t3]],
    flow_lpm=[v0, v1],
    published_w=[round(first, 6), round(last, 6)],
    nominal_w=round(q, 5),
    difference_w=round(q - value(duty), 5),
    relative_difference=round(q / value(duty) - 1, 9),
    predicted_w=[round(least, 5), round(greatest, 5)],
    separation_w=round(gap, 5),
    overlaps=max(least, first) <= min(greatest, last),
  )


def compare(item, side):
  fields = item["quantities"]
  names = [s + "/" + k for s in REQUIRED for k in ("label", side)]
  missing = [key for key in names if key not in item["cells"]]
  unresolved = {k: v for k, v in item["blocked"].items() if k in names}
  evidence = dict(absent=missing, blocked=unresolved)
  if missing or unresolved:
    return dict(**evidence, status="indeterminate", reason="scope_or_fluid" if missing else "unresolved_units")
  check(fields["fluid/" + side]["fluid"] == "water", "Non-water test")
  duty, flow, low, high = (fields[k + "/" + side] for k in ("unit", "evaporator", "supply", "return"))
  if not (10 < interval(low)[0] <= interval(low)[1] < interval(high)[0] <= interval(high)[1] < 75):
    return dict(**evidence, status="indeterminate", reason="unsupported_state")
  rows = {engine: trial(engine, duty, flow, low, high) for engine in ENGINES}
  a, b = rows.values()
  rel = abs(a["nominal_w"] / b["nominal_w"] - 1)
  # Endpoint agreement of two implementations is required before interpreting the sign of any discrepancy.
  if rel > 0.001 or a["overlaps"] != b["overlaps"]:
    status = "indeterminate"
  elif a["overlaps"]:
    status = "pass"
  else:
    status = "fail"
  return dict(**evidence, status=status, views=rows, relative_backend_gap=round(rel, 10), nominal_load_w=value(duty))


def report(raw):
  check(
    CoolProp.__version__ == "8.1.0" and raw["format"] == "texsys.plant.readings/1",
    "Unsupported property library or data",
  )
  records = {}
  for uid, row in raw["records"].items():
    if "column/air" not in row.get("cells", {}):
      continue
    records[uid] = {s: compare(row, s) for s in ("air", "liquid")}
  return dict(
    format="texsys.plant.energy_overlap/1",
    version=CoolProp.__version__,
    pressure_pa=PRESSURE,
    location="supply",
    phase=raw["phase"],
    tools={p.name: file_digest(p) for p in (Path(__file__), Path(__file__).resolve().parents[3] / "uv.lock")},
    counts=dict(Counter(v["status"] for k in records.values() for v in k.values())),
    circuits=records,
  )


if __name__ == "__main__":
  p = ArgumentParser(description=__doc__)
  p.add_argument("readings", type=Path)
  p.add_argument("pin")
  p.add_argument("out", type=Path)
  a = p.parse_args()
  check(file_digest(a.readings) == a.pin, "Replaced readings")
  result = dict(source=a.pin, **report(load(a.readings)))
  if not a.out.exists():
    write_json(a.out, result)
  check(digest(result) == digest(load(a.out)), "Changed judgement")
  print(result["counts"], file_digest(a.out))
