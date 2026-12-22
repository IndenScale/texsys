"""Standalone panel checker on authenticated geometric clearances. No candidate supplies offsets or limits."""

from texsys.evidence import canonical_json_digest as pin
from texsys.environments.contracts import require
from texsys.environments.verify import need

TERMS = dict(
  frame_pitch_um=5000,
  inner_edge_um=7050,
  clear_gap_um=2100,
  offset_check_um=2102,
  minimum_mm=50,
  short_limit_mm=420,
  long_limit_mm=580,
  offset_cells=116,
  quarter_turns=[0, 1, 2, 3],
  copies=2,
)


def integer_pair(value):
  return type(value) is list and len(value) == 2 and all(type(v) is int for v in value)


def validate(r):
  require(
    type(r) is dict
    and r.keys() == {"family", "field", "observed", "study"}
    and r["family"] == "clearcut"
    and r["field"] == "keyboard",
    "Unsupported scope",
  )
  require(pin(r["study"]) == pin(TERMS), "Changed fabrication scenario")
  f = r["observed"]
  require(
    type(f) is dict
    and f.keys() == {"frame", "inset_um", "forbidden"}
    and integer_pair(f["frame"])
    and integer_pair(f["inset_um"]),
    "Missing supporting dimensions",
  )
  require(
    all(
      1 <= a <= 132 and 1099 <= b <= 3700 and a * 5000 - 2 * b >= 4998
      for a, b in zip(f["frame"], f["inset_um"], strict=True)
    ),
    "Invalid projected dimension",
  )
  m, n = f["frame"]
  require(type(f["forbidden"]) is list and len(f["forbidden"]) == 4, "Incomplete orientation map")
  for q, steps in enumerate(f["forbidden"]):
    w, h = (n, m) if q % 2 else (m, n)
    require(type(steps) is list and len(steps) <= h + n - 1, "Invalid exclusion range")
    last = -h
    previous = None
    for s in steps:
      require(
        type(s) is list and 4 <= len(s) <= 2 + 2 * (w + m - 1) and len(s) % 2 == 0 and all(type(i) is int for i in s),
        "Invalid exclusion row",
      )
      lo, hi = s[:2]
      require(last < lo <= hi < n and (last + 1 < lo or s[2:] != previous), "Overlapping or repeated rows")
      end = -w - 1
      for left, right in zip(s[2::2], s[3::2], strict=True):
        require(end + 1 < left <= right < m, "Unordered or invalid exclusions")
        end = right
      last, previous = hi, s[2:]
  require(
    any(
      low <= 0 <= high and any(a <= 0 <= b for a, b in zip(x[::2], x[1::2], strict=True))
      for low, high, *x in f["forbidden"][0]
    ),
    "Missing self-overlap",
  )


def assess(recipe, plan):
  need(type(plan) is list and len(plan) == 5 and all(type(v) is int for v in plan), "Expected five integer entries")
  q, dx, dy, a, b = plan
  need(
    0 <= q < 4 and abs(dx) <= 116 and abs(dy) <= 116 and 1 <= a <= 1000 and 1 <= b <= 1000,
    "Rotation or dimensions out of range",
  )
  f = recipe["observed"]
  s = recipe["study"]
  step = s["frame_pitch_um"]
  collision = 0
  for row in f["forbidden"][q]:
    if row[0] <= dy <= row[1]:
      collision = int(any(u <= dx <= v for u, v in zip(row[2::2], row[3::2], strict=True)))
      break
  checks = []

  def test(label, unit, actual, minimum=None, maximum=None):
    good = (minimum is None or actual >= minimum) and (maximum is None or actual <= maximum)
    checks.append(
      dict(status="pass" if good else "fail", rule=label, unit=unit, value=actual, minimum=minimum, maximum=maximum)
    )

  test("interpart", "conflicts", collision, maximum=0)
  for axis, (sheet, d, name) in enumerate(((a, dx, "x"), (b, dy, "y"))):
    j = (axis + q) % 2
    margin = f["inset_um"]
    size = f["frame"]
    left = min(margin[axis], d * step + margin[j])
    right = max(size[axis] * step - margin[axis], (d + size[j]) * step - margin[j])
    test("combined_edge_" + name, "um", sheet * 1000 - (right - left), minimum=s["inner_edge_um"] * 2)
  test("short", "mm", min(a, b), minimum=s["minimum_mm"], maximum=s["short_limit_mm"])
  test("long", "mm", max(a, b), maximum=s["long_limit_mm"])
  if any(c["status"] != "pass" for c in checks):
    return checks, None
  return checks, dict(value=a * b, unit="mm2", metric="area_mm2", direction="min")
