"""Public hard checks for axis-aligned whole-aperture imaging with bounded registration error."""

from math import isqrt

from texsys.environments.contracts import require, count
from texsys.environments.verify import need

STUDY = dict(
  stops_um=[[x, y] for x in range(-80000, 80001, 40000) for y in (-50000, 0, 50000)],
  home_um=[-100000, -80000],
  field_um=[120000, 90000],
  border_um=3000,
  offset_um=500,
  speed_um_s=250000,
  accel_um_s2=1000000,
  exposure_ms=120,
  capacity=8,
)


def pair(value, positive=False):
  return (
    type(value) is list
    and len(value) == 2
    and all(type(x) is int and abs(x) <= 700000 and (not positive or x > 0) for x in value)
  )


def validate(r):
  require(
    type(r) is dict
    and set(r) == {"field", "family", "observed", "study"}
    and r["field"] == "flatstock"
    and r["family"] == "imaging",
    "imaging recipe",
  )
  f = r["observed"]
  o = r["study"]
  require(
    type(f) is dict
    and set(f) == {"units", "span_um", "boxes"}
    and type(f["units"]) is int
    and f["units"] in (1, 4)
    and pair(f["span_um"], True),
    "unit and stock envelope",
  )
  boxes = f["boxes"]
  require(type(boxes) is list and 1 <= len(boxes) <= 220, "target count")
  for b in boxes:
    require(
      type(b) is list
      and len(b) == 4
      and all(type(x) is int and abs(x) * 2 <= f["span_um"][i % 2] + 140 for i, x in enumerate(b))
      and b[0] < b[2]
      and b[1] < b[3],
      "invalid target envelope",
    )
  require(len(set(map(tuple, boxes))) == len(boxes), "duplicate target")
  require(type(o) is dict and set(o) == set(STUDY) and pair(o["home_um"]) and pair(o["field_um"], True), "camera setup")
  poses = o["stops_um"]
  require(
    type(poses) is list
    and 1 <= len(poses) <= 15
    and all(pair(p) for p in poses)
    and len(set(map(tuple, poses))) == len(poses),
    "unknown stop geometry",
  )
  require(
    all(count(o[k], 10**8) for k in ("speed_um_s", "accel_um_s2", "exposure_ms", "border_um", "offset_um"))
    and count(o["capacity"], min(8, len(poses)))
    and 2 * (o["border_um"] + o["offset_um"]) < min(o["field_um"]),
    "motion or tolerance budget",
  )


def travel(a, b, o):
  # The axes start and stop together, subject to identical independent limits.
  d = max(abs(a[0] - b[0]), abs(a[1] - b[1]))
  if d == 0:
    return 0
  v = o["speed_um_s"]
  acc = o["accel_um_s2"]
  if d * acc <= v * v:
    return isqrt((4000000 * d - 1) // acc) + 1
  return -(-(d * acc + v * v) * 1000 // (v * acc))


def surplus(box, pose, o):
  # Signed, doubled remaining border in each camera coordinate.
  return min(
    o["field_um"][k] - 2 * (max(pose[k] - box[k], box[k + 2] - pose[k]) + o["offset_um"] + o["border_um"])
    for k in (0, 1)
  )


def assess(r, plan):
  o = r["study"]
  poses = o["stops_um"]
  need(type(plan) is list and 0 < len(plan) <= o["capacity"], "exposure count")
  need(all(type(n) is int and 0 <= n < len(poses) for n in plan), "expected integer stop indices")
  need(len(set(plan)) == len(plan), "repeated stop")
  checks = []
  for k, b in enumerate(r["observed"]["boxes"]):
    margins = [surplus(b, poses[n], o) for n in plan]
    margin = max(margins)
    checks.append(
      dict(
        rule="whole_aperture",
        objects=[k],
        status="pass" if margin >= 0 else "fail",
        actual=dict(stop=plan[margins.index(margin)], twice_margin_um=margin),
        required=dict(minimum=0),
      )
    )
  route = [o["home_um"], *[poses[i] for i in plan], o["home_um"]]
  for leg, (p, q) in enumerate(zip(route[:-1], route[1:], strict=True)):
    ms = travel(p, q, o)
    checks.append(
      dict(
        rule="axis_motion_ms",
        objects=[leg],
        status="pass",
        actual=ms,
        required=dict(speed=o["speed_um_s"], acceleration=o["accel_um_s2"]),
      )
    )
  if not all(c["status"] == "pass" for c in checks):
    return checks, None
  t = sum(c["actual"] for c in checks if c["rule"] == "axis_motion_ms") + len(plan) * o["exposure_ms"]
  return checks, dict(metric="cycle", direction="min", unit="ms", value=t)
