"""Assess active input allocations during planned isolation, at three distinct operating points."""

from texsys.evidence import canonical_json_digest as pin
from texsys.environments.contracts import require
from texsys.environments.verify import need

TERMS = dict(
  sections=3,
  minimum_normal=2,
  normal_channels=3,
  isolation_channels=4,
  max_multiple=[5, 4],
  loss="one_planned_isolation",
  unit="mW",
)
POINTS = {"idle": ["low", "typical", "high"], "ups": ["50", "75", "100"]}


def validate(r):
  require(
    type(r) is dict
    and r.keys() == {"field", "family", "observed", "study"}
    and r["field"] == "aidc"
    and r["family"] == "metering"
    and pin(r["study"]) == pin(TERMS),
    "Changed test conditions",
  )
  f = r["observed"]
  require(
    type(f) is dict
    and f.keys() == {"series", "input_mw", "limits_mw"}
    and type(f["series"]) is str
    and f["series"] in POINTS,
    "Unspecified operating points",
  )
  rows = f["input_mw"]
  require(
    type(rows) is list
    and 6 <= len(rows) <= 8
    and all(
      type(row) is list and len(row) == 3 and all(type(x) is int and 1 <= x <= 10**10 for x in row) for row in rows
    ),
    "Bad power table",
  )
  require(pin(f["limits_mw"]) == pin(allowances(rows)), "Invalid allowances")


def allowances(rows):
  return [(max(max(values), (sum(values) + 1) // 2) * 5 + 3) // 4 for values in zip(*rows, strict=True)]


def assess(r, plan):
  f = r["observed"]
  rows = f["input_mw"]
  t = r["study"]
  need(
    type(plan) is list and len(plan) == 2 * len(rows) and all(type(x) is int and 0 <= x < t["sections"] for x in plan),
    "Need a primary and an alternate index per device",
  )
  checks = []

  def test(label, value, unit, lo=None, hi=None):
    ok = (lo is None or value >= lo) and (hi is None or value <= hi)
    checks.append(dict(rule=label, status="pass" if ok else "fail", value=value, unit=unit, minimum=lo, maximum=hi))

  peak = [0, 0, 0]
  for j, (a, b) in enumerate(zip(plan[::2], plan[1::2], strict=True)):
    test(f"device{j}/separate", int(a != b), "boolean", lo=1)
  for offline in (None, 0, 1, 2):
    state = "normal" if offline is None else f"offline{offline}"
    assigned = [b if a == offline else a for a, b in zip(plan[::2], plan[1::2], strict=True)]
    for k in range(t["sections"]):
      picked = [row for row, v in zip(rows, assigned, strict=True) if v == k]
      if k == offline:
        test(state + "/isolated", len(picked), "devices", hi=0)
        continue
      prefix = state + f"/section{k}/"
      normal = offline is None
      test(
        prefix + "channels",
        len(picked),
        "devices",
        lo=t["minimum_normal"] if normal else None,
        hi=t["normal_channels"] if normal else t["isolation_channels"],
      )
      for i, (name, limit) in enumerate(zip(POINTS[f["series"]], f["limits_mw"], strict=True)):
        load = sum(row[i] for row in picked)
        test(prefix + name, load, "mW", hi=limit)
        peak[i] = max(peak[i], load)
  if any(c["status"] != "pass" for c in checks):
    return checks, None
  return checks, dict(value=sum(peak), unit="mW", metric="sum_of_stage_peaks", direction="min")
