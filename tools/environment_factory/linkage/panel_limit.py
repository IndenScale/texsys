"""Public two-copy planar packing judge on machine-independent conservative occupation cells."""

from __future__ import annotations
import re

from texsys.evidence import canonical_json_digest as pin
from texsys.environments.contracts import require
from texsys.environments.verify import need

TERMS = dict(
  trim_mm=6, minimum_mm=50, short_limit_mm=420, long_limit_mm=580, copies=2, rotation_degrees=[0, 90, 180, 270]
)


def validate(recipe):
  require(
    type(recipe) is dict
    and set(recipe) == {"family", "field", "observed", "study"}
    and recipe["family"] == "twinpanel"
    and recipe["field"] == "keyboard",
    "Unregistered study",
  )
  require(pin(recipe["study"]) == pin(TERMS), "Unknown process limits")
  o = recipe["observed"]
  require(
    type(o) is dict
    and set(o) == {"rows", "cols", "pitch_mm"}
    and type(o["pitch_mm"]) is int
    and o["pitch_mm"] == 5
    and type(o["cols"]) is int
    and 1 <= o["cols"] <= 132,
    "Unknown machine lattice",
  )
  rows = o["rows"]
  require(
    type(rows) is list
    and 1 <= len(rows) <= 132
    and all(type(t) is str and re.fullmatch(r"[1-9a-f][0-9a-f]{0,32}", t) for t in rows),
    "Missing silhouette",
  )
  union = 0
  for v in rows:
    union |= int(v, 16)
  require(union == 2 ** o["cols"] - 1, "Unoccupied or undeclared column")


def vertices(o, turn):
  n = o["cols"]
  for j, bits in enumerate(o["rows"]):
    value = int(bits, 16)
    while value:
      bit = value & -value
      i = bit.bit_length() - 1
      x, y = i, j
      w, h = n, len(o["rows"])
      for _ in range(turn):
        x, y = h - 1 - y, x
        w, h = h, w
      yield x, y
      value ^= bit


def occupied(o, turn):
  w, h = o["cols"], len(o["rows"])
  if turn % 2:
    w, h = h, w
  out = [0] * h
  for x, y in vertices(o, turn):
    out[y] |= 1 << x
  return w, out


def assess(recipe, plan):
  need(type(plan) is list and len(plan) == 5 and all(type(x) is int for x in plan), "Use five integer entries")
  turn, x, y, a, b = plan
  need(
    turn in range(4) and abs(x) <= 116 and abs(y) <= 116 and 1 <= a <= 1000 and 1 <= b <= 1000,
    "Rotation or dimensions outside the supported range",
  )
  o = recipe["observed"]
  s = recipe["study"]
  fixed = [int(v, 16) for v in o["rows"]]
  n, moving = occupied(o, turn)
  overlap = 0
  for i, v in enumerate(moving):
    if 0 <= i + y < len(fixed):
      overlap += ((v << max(0, x)) & (fixed[i + y] << max(0, -x))).bit_count()
  dx = max(o["cols"], x + n) - min(0, x)
  dy = max(len(fixed), y + len(moving)) - min(0, y)
  checks = []

  def row(key, unit, value, minimum=None, maximum=None):
    good = (minimum is None or minimum <= value) and (maximum is None or value <= maximum)
    checks.append(
      dict(rule=key, status="pass" if good else "fail", unit=unit, value=value, minimum=minimum, maximum=maximum)
    )

  row("intersection", "cells", overlap, maximum=0)
  row("trim_x", "mm", a - dx * o["pitch_mm"], minimum=2 * s["trim_mm"])
  row("trim_y", "mm", b - dy * o["pitch_mm"], minimum=2 * s["trim_mm"])
  row("short", "mm", min(a, b), minimum=s["minimum_mm"], maximum=s["short_limit_mm"])
  row("long", "mm", max(a, b), maximum=s["long_limit_mm"])
  if any(r["status"] != "pass" for r in checks):
    return checks, None
  return checks, dict(value=a * b, metric="area_mm2", unit="mm2", direction="min")
