"""Independent equilibrium over fully enumerated corners. The optimum is recomputed in the isolated verifier."""

from __future__ import annotations
from itertools import product, combinations
from hashlib import sha256
import json


def effort(r, indices, nominal=False, center=False):
  f, o = r["observed"], r["study"]
  radii = [f["sites"][k][2] - o["radius_um"] - o["edge_um"] for k in indices]
  off = 0 if nominal else o["offset_um"]
  if min(radii) < 0 or min(radii) ** 2 < 2 * off * off:
    return None
  nodes = [f["sites"][k][:2] for k in indices]
  for a, b in combinations(nodes, 2):
    if sum(max(abs(a[k] - b[k]) - 2 * off, 0) ** 2 for k in (0, 1)) < o["base_spacing_um"] ** 2:
      return None
  half = [(length + d - 1) // d for length, d in zip(f["span_um"], o["zone_divisors"], strict=True)]
  loads = [(0, 0)] if center else list(product(*[(-w, w) for w in half]))
  # Test nominal positions first. One counterexample is sufficient to exclude a proposed combination.
  offsets = [(0,) * 6]
  if off:
    offsets.extend(product((off, -off), repeat=6))
  largest = 0
  orientation = 0
  for da, db, dc, dd, de, df in offsets:
    ax, ay = nodes[0][0] + da, nodes[0][1] + db
    bx, by = nodes[1][0] + dc, nodes[1][1] + dd
    cx, cy = nodes[2][0] + de, nodes[2][1] + df
    # Eliminate the last unknown from the vertical balance equation and solve the two moment equations.
    u, v = ax - cx, bx - cx
    s, t = ay - cy, by - cy
    det = u * t - v * s
    if det == 0 or orientation * det < 0:
      return None
    orientation = 1 if det > 0 else -1
    den = abs(det)
    for x, y in loads:
      fa = (t * (x - cx) - v * (y - cy)) * orientation
      fb = (u * (y - cy) - s * (x - cx)) * orientation
      fc = den - fa - fb
      if min(fa, fb, fc) * o["load_n"] < o["min_n"] * den or max(fa, fb, fc) * o["load_n"] > o["max_n"] * den:
        return None
      load = max(fa, fb, fc)
      largest = max(largest, (load * o["parts"] + den - 1) // den)
  return largest


def calculate(r, doc):
  if type(doc) is not dict or set(doc) != {"plan"} or type(doc["plan"]) is not list or len(doc["plan"]) != 1:
    return None
  ids = doc["plan"][0]
  if (
    type(ids) is not list
    or len(ids) != 3
    or not all(type(n) is int and 0 <= n < len(r["observed"]["sites"]) for n in ids)
    or len(set(ids)) != 3
  ):
    return None
  return effort(r, ids)


def enumerate_valid(r):
  return {x: v for x in combinations(range(len(r["observed"]["sites"])), 3) if (v := effort(r, x)) is not None}


def signature(items):
  return "sha256:" + sha256(json.dumps(sorted(items.items()), separators=(",", ":")).encode()).hexdigest()


def describe(valid):
  return dict(count=len(valid), lower=min(valid.values()), frontier=signature(valid))


def prove(recipe, proof):
  choices = enumerate_valid(recipe)
  expected = describe(choices)
  if json.dumps(proof, sort_keys=True) != json.dumps(expected, sort_keys=True):
    raise ValueError("Inconsistent set of admissible supports")
  return expected["lower"]
