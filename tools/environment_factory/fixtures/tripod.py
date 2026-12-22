"""Integer, robust static reactions for exactly three vertical supports and a bounded resultant."""

from __future__ import annotations
from itertools import product, combinations
from math import isqrt

from texsys.environments.contracts import require, count
from texsys.environments.verify import need

PARTS = 10**6
MODE = "support"
CONDITION = dict(
  load_n=200,
  min_n=10,
  max_n=130,
  radius_um=1500,
  edge_um=200,
  offset_um=100,
  base_spacing_um=12000,
  pitch_um=19050,
  parts=PARTS,
  zone_divisors=[10, 12],
)


def validate(recipe):
  f = recipe["observed"]
  o = recipe["study"]
  require(
    set(recipe) == {"family", "field", "observed", "study"}
    and recipe["field"] == "fixture"
    and recipe["family"] == MODE,
    "study scope",
  )
  require(
    set(f) == {"sites", "span_um", "units", "pitch_um", "apertures"}
    and f["units"] in ("declared_mm", "pitch_study_only")
    and count(f["pitch_um"], 19250)
    and f["pitch_um"] >= 18850
    and count(f["apertures"], 500)
    and f["apertures"] >= 10,
    "unrecognised frame",
  )
  require(
    type(f["span_um"]) is list
    and len(f["span_um"]) == 2
    and all(count(x, 680000) and x >= 48000 for x in f["span_um"]),
    "unsupported envelope",
  )
  sites = f["sites"]
  require(type(sites) is list and 4 <= len(sites) <= 24, "site count")
  seen = set()
  for s in sites:
    require(type(s) is list and len(s) == 3 and all(type(x) is int for x in s), "site format")
    x, y, c = s
    require(
      800 <= c <= 6000
      and 2 * abs(x) + 2 * c <= f["span_um"][0]
      and 2 * abs(y) + 2 * c <= f["span_um"][1]
      and (x, y) not in seen,
      "site extent or duplicate",
    )
    seen.add((x, y))
  require(
    set(o) == set(CONDITION)
    and all(count(v, PARTS) for k, v in o.items() if k != "zone_divisors")
    and o["parts"] == PARTS
    and o["pitch_um"] == 19050
    and o["min_n"] * 3 < o["load_n"] < 3 * o["max_n"]
    and o["max_n"] < o["load_n"]
    and o["offset_um"] <= 1000
    and o["radius_um"] <= 3000
    and o["base_spacing_um"] > 2 * (o["radius_um"] + 2 * o["offset_um"])
    and type(o["zone_divisors"]) is list
    and len(o["zone_divisors"]) == 2
    and all(count(v, 100) and v >= 4 for v in o["zone_divisors"]),
    "support policy",
  )


def ceil_ratio(x, y):
  return -(-x // y)


def zone(r):
  return tuple(ceil_ratio(z, q) for z, q in zip(r["observed"]["span_um"], r["study"]["zone_divisors"], strict=True))


def clearance(o):
  return o["radius_um"] + o["edge_um"] + isqrt(2 * o["offset_um"] ** 2 - 1) + 1


def observation(key, who, actual, passed, wanted):
  return dict(rule=key, objects=who, status="pass" if passed else "fail", actual=actual, required=wanted)


def side(b, c, rx, ry):
  # Signed numerator for support A. For a fixed triangle it is affine over the load rectangle.
  x, y = b
  u, v = c
  mid = x * v - y * u
  half = abs(y - v) * rx + abs(u - x) * ry
  return mid, half


def bounds(points, rx, ry, t):
  # Signed areas are affine separately in every scalar position. Check the box vertices, including
  # a consistent non-zero sign for the denominator, before dividing to get reaction shares.
  cases = [[(x + a, y + b) for a, b in product((-t, t), repeat=2)] for x, y in points]
  low = [(2, 1, None) for _ in range(3)]
  high = [(-1, 1, None) for _ in range(3)]
  small = None
  sign = 0
  for index, (a, b, c) in enumerate(product(*cases)):
    values = [side(b, c, rx, ry), side(c, a, rx, ry), side(a, b, rx, ry)]
    determinant = sum(v[0] for v in values)
    if determinant == 0 or sign * determinant < 0:
      return None
    sign = 1 if determinant > 0 else -1
    d = abs(determinant)
    small = d if small is None else min(small, d)
    for j, (mid, half) in enumerate(values):
      a0, b0 = sign * mid - half, sign * mid + half
      if index == 0 or a0 * low[j][1] < d * low[j][0]:
        low[j] = (a0, d, index)
      if index == 0 or b0 * high[j][1] > d * high[j][0]:
        high[j] = (b0, d, index)
  return small, low, high


def assess(r, plan):
  need(type(plan) is list and len(plan) == 1 and type(plan[0]) is list and len(plan[0]) == 3, "one triple required")
  o = r["study"]
  sites = r["observed"]["sites"]
  ids = plan[0]
  need(all(type(k) is int and 0 <= k < len(sites) for k in ids), "unknown or non-integral site")
  need(len(set(ids)) == 3, "distinct positions required")
  checks = []
  req = clearance(o)
  for i in ids:
    c = sites[i][2]
    checks.append(observation("edge_clearance_um", [i], c, c >= req, dict(minimum=req)))
  t = o["offset_um"]
  for i, j in combinations(ids, 2):
    dx, dy = [max(0, abs(sites[i][k] - sites[j][k]) - 2 * t) for k in (0, 1)]
    gap = isqrt(dx * dx + dy * dy)
    checks.append(
      observation("stem_separation_um", [i, j], gap, gap >= o["base_spacing_um"], dict(minimum=o["base_spacing_um"]))
    )
  result = bounds([sites[i][:2] for i in ids], *zone(r), t)
  checks.append(
    observation(
      "nondegenerate_triangle", ids, result[0] if result else 0, result is not None, dict(min_twice_area_um2=1)
    )
  )
  if not result:
    return checks, None
  values = []
  for key, w, goal in [("preload", result[1], o["min_n"]), ("capacity", result[2], o["max_n"])]:
    for k, (n, d, index) in zip(ids, w, strict=True):
      force = n * o["load_n"]
      ok = force >= d * goal if key == "preload" else force <= d * goal
      checks.append(
        observation(
          "reaction_" + key + "_n",
          [k],
          dict(numerator=force, denominator=d, corner=index),
          ok,
          {"min" if key == "preload" else "max": goal},
        )
      )
      if key == "capacity":
        values.append(ceil_ratio(n * PARTS, d))
  if not all(row["status"] == "pass" for row in checks):
    return checks, None
  return checks, dict(metric="peak_fraction", direction="min", unit="ppm", value=max(values))
