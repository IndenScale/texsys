"""Portable checker for a two-position head. The public execution trace contains no optimizer."""

from __future__ import annotations
from texsys.environments.contracts import require
from texsys.environments.verify import need
from texsys.evidence import canonical_json_digest as fingerprint

STUDY = dict(
  base_x_eighths=[-24, 24],
  elevation_eighths=[0, 8, 16],
  index_eighths=[0, 2, 4, 6, 8],
  minimum_pitch_eighths=8,
  contact_radius_eighths=1,
  change_cost=1,
  maximum_fraction=[9, 10],
)


def mount(dx, dy, step):
  return (
    all(type(x) is int for x in (dx, dy, step))
    and dy in (0, 8, 16)
    and step in (0, 2, 4, 6, 8)
    and (-24 if dy else 8) <= dx <= dx + step <= 24
  )


def validate(rule):
  require(
    type(rule) is dict
    and set(rule) == {"field", "family", "observed", "study"}
    and rule["field"] == "keyboard"
    and rule["family"] == "indexed_head"
    and fingerprint(rule["study"]) == fingerprint(STUDY),
    "different fixture specification",
  )
  o = rule["observed"]
  require(type(o) is dict and set(o) == {"matrix", "ticks_per_u", "variants"}, "unbound observation")
  s = o["ticks_per_u"]
  require(type(s) is int and 0 < s <= 20000 and not s % 8 and not 20000 % s, "pitch scale")
  size = o["matrix"]
  require(type(size) is list and len(size) == 2 and all(type(x) is int and 1 <= x <= 128 for x in size), "matrix size")
  layouts = o["variants"]
  require(type(layouts) is list and 1 <= len(layouts) <= 32, "lot size")
  seen = set()
  total = 0
  for keys in layouts:
    require(type(keys) is list and 1 <= len(keys) <= 256, "key count")
    total += len(keys)
    addresses = []
    regions = []
    for key in keys:
      require(type(key) is list and len(key) == 6 and all(type(n) is int for n in key), "malformed key")
      r, c, x, y, w, h = key
      require(0 <= r < size[0] and 0 <= c < size[1], "matrix address")
      require(
        s <= 2 * w <= 40 * s and s <= 2 * h <= 12 * s and w <= 2 * x <= 1024 * s and h <= 2 * y <= 1024 * s,
        "cap envelope",
      )
      addresses.append((r, c))
      regions.append((2 * x - w, 2 * x + w, 2 * y - h, 2 * y + h))
    require(addresses == sorted(set(addresses)), "nonunique or unordered addresses")
    require(min(a for a, _, _, _ in regions) == min(c for _, _, c, _ in regions) == 0, "unregistered datum")
    open_rects = []
    for left, right, top, bottom in sorted(regions):
      open_rects = [(x, a, b) for x, a, b in open_rects if x > left]
      require(all(a >= bottom or b <= top for _, a, b in open_rects), "overlap")
      open_rects.append((right, top, bottom))
    key = tuple(map(tuple, keys))
    require(key not in seen, "repeated layout")
    seen.add(key)
  require(total <= 4096, "lot capacity")


def execute(keys, scale, base, commands):
  dx, dy, step = base
  n = len(keys)
  need(
    type(commands) is list and len(commands) <= 2 * n and all(type(k) is int and 0 <= k < 2 * n for k in commands),
    "stroke encoding",
  )
  need(len(set(commands)) == len(commands), "repeated paired command")
  table = {(x, y): i for i, (_, _, x, y, _, _) in enumerate(keys)}
  signatures = [0] * n
  trace = []
  last = None
  changes = 0
  for code in commands:
    i, k = divmod(code, 2)
    need(not k or step > 0, "second detent disabled")
    r, c, x, y, _, _ = keys[i]
    j = table.get((x + (dx + k * step) * (scale // 8), y + dy * (scale // 8)))
    need(j is not None, "second tip misses the target center")
    need(r != keys[j][0] and c != keys[j][1], "shared scan conductor")
    bit = 1 << len(trace)
    signatures[i] |= bit
    signatures[j] |= bit
    changes += int(last is not None and last != k)
    trace.append((k, i, j))
    last = k
  for i, bits in enumerate(signatures):
    if not bits:
      signatures[i] = 1 << len(trace)
      trace.append((None, i, None))
  return trace, changes, signatures


def assess(rule, plan):
  o = rule["observed"]
  groups = o["variants"]
  need(type(plan) is list and len(plan) == 3 + len(groups), "mount and one command list per configuration")
  need(mount(*plan[:3]), "invalid two-position mount")
  checks = []
  price = 0
  for ix, (keys, commands) in enumerate(zip(groups, plan[3:], strict=True)):
    trace, changes, sigs = execute(keys, o["ticks_per_u"], plan[:3], commands)
    distinct = len(set(sigs) - {0})
    cost = len(trace) + changes * STUDY["change_cost"]
    price += cost
    maximum = 9 * len(keys) // 10
    for key, ok, actual, limit in (
      ("unique_response", distinct == len(keys), distinct, len(keys)),
      ("cycle_budget", cost <= maximum, cost, maximum),
    ):
      checks.append(dict(rule=key, objects=[ix], status="pass" if ok else "fail", actual=actual, required=limit))
  if any(c["status"] != "pass" for c in checks):
    return checks, None
  return checks, dict(metric="cycles", direction="min", unit="cycle", value=price)
