"""Public hard checks for a rigid twin-head matrix acceptance test. No optimum is stored here."""

from __future__ import annotations
from texsys.environments.contracts import require
from texsys.environments.verify import need

STUDY = dict(
  horizontal_eighths=[-24, 24],
  vertical_eighths=[0, 8, 16],
  minimum_pitch_eighths=8,
  stroke_fraction=[9, 10],
  contact_radius_eighths=1,
)


def valid_vector(x, y):
  return type(x) is int and type(y) is int and -24 <= x <= 24 and y in (0, 8, 16) and (y != 0 or x >= 8)


def validate(rule):
  require(
    type(rule) is dict
    and set(rule) == {"field", "family", "observed", "study"}
    and rule["field"] == "keyboard"
    and rule["family"] == "twin_head",
    "wrong fixture family",
  )
  study = rule["study"]
  require(type(study) is dict and set(study) == set(STUDY), "study terms")
  for key, x in STUDY.items():
    value = study[key]
    require(
      type(value) is type(x) and value == x and (type(x) is int or all(type(i) is int for i in value)), "study settings"
    )
  o = rule["observed"]
  require(type(o) is dict and set(o) == {"ticks_per_u", "variants", "matrix"}, "fixture observations")
  scale = o["ticks_per_u"]
  require(type(scale) is int and scale in range(8, 20001, 8) and 20000 % scale == 0, "key pitch")
  size = o["matrix"]
  require(
    type(size) is list and len(size) == 2 and all(type(i) is int and 1 <= i <= 128 for i in size), "matrix limits"
  )
  layouts = o["variants"]
  require(type(layouts) is list and 1 <= len(layouts) <= 32, "layout count")
  seen = set()
  total = 0
  for keys in layouts:
    require(type(keys) is list and 1 <= len(keys) <= 256, "switch count")
    cells = set()
    total += len(keys)
    xs = ys = 1 << 60
    for key in keys:
      require(type(key) is list and len(key) == 6 and all(type(v) is int for v in key), "key coordinates")
      r, c, x, y, w, h = key
      require(0 <= r < size[0] and 0 <= c < size[1] and (r, c) not in cells, "matrix site")
      require(scale <= 2 * w <= 40 * scale and scale <= 2 * h <= 12 * scale, "cap size")
      require(w <= 2 * x <= 1024 * scale and h <= 2 * y <= 1024 * scale, "cap location")
      xs = min(xs, 2 * x - w)
      ys = min(ys, 2 * y - h)
      cells.add((r, c))
    require(xs == ys == 0 and sorted(keys) == keys, "unregistered origin or ordering")
    active = []
    for key in sorted(keys, key=lambda site: 2 * site[2] - site[4]):
      _, _, x, y, w, h = key
      active = [t for t in active if 2 * t[2] + t[4] > 2 * x - w]
      require(all(2 * abs(y - t[3]) >= h + t[5] for t in active), "overlapping profiles")
      active.append(key)
    token = tuple(map(tuple, keys))
    require(token not in seen, "duplicate configuration")
    seen.add(token)
  require(total <= 4096, "fixture size")


def execute(keys, delta, starts):
  need(
    type(starts) is list and len(starts) <= len(keys) and all(type(j) is int and 0 <= j < len(keys) for j in starts),
    "invalid start index",
  )
  need(len(set(starts)) == len(starts), "repeated command")
  table = {(x, y): i for i, (_, _, x, y, _, _) in enumerate(keys)}
  signatures = [0] * len(keys)
  strokes = []
  for i in starts:
    r, c, x, y, _, _ = keys[i]
    j = table.get((x + delta[0], y + delta[1]))
    need(j is not None, "second tip misses a key center")
    need(r != keys[j][0] and c != keys[j][1], "shared electrical terminal")
    bit = 1 << len(strokes)
    signatures[i] |= bit
    signatures[j] |= bit
    strokes.append([i, j])
  for i, bits in enumerate(signatures):
    if bits == 0:
      signatures[i] = 1 << len(strokes)
      strokes.append([i])
  return strokes, signatures


def assess(rule, plan):
  observed = rule["observed"]
  variants = observed["variants"]
  need(type(plan) is list and len(plan) == len(variants) + 2, "one common vector and one starting list per variant")
  dx, dy, *work = plan
  need(valid_vector(dx, dy), "offset outside mounting grid")
  step = observed["ticks_per_u"] // 8
  checks = []
  price = 0
  for i, (keys, starts) in enumerate(zip(variants, work, strict=True)):
    strokes, codes = execute(keys, (step * dx, step * dy), starts)
    unique = len(set(codes) - {0})
    n = len(keys)
    price += len(strokes)
    for key, ok, actual, spec in (
      ("unique_response", unique == n, unique, n),
      ("stroke_budget", 10 * len(strokes) <= 9 * n, len(strokes), 9 * n // 10),
    ):
      checks.append(dict(rule=key, objects=[i], status="pass" if ok else "fail", actual=actual, required=spec))
  if not all(c["status"] == "pass" for c in checks):
    return checks, None
  return checks, dict(metric="strokes", direction="min", unit="stroke", value=price)
