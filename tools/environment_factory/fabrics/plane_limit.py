"""Evaluate logical reservations and every correlated loss, with no access to a reference solution."""

from texsys.evidence import canonical_json_digest as pin
from texsys.environments.contracts import require
from texsys.environments.verify import need

TERMS = dict(
  planes=["A", "B"],
  max_ends=24,
  normal_gbps=200,
  after_loss_gbps=100,
  index_per_end=100,
  index_per_gbps=1,
  correlated_loss="one_plane_plus_one_block",
)


def validate(r):
  require(
    type(r) is dict
    and r.keys() == {"field", "family", "observed", "study"}
    and r["family"] == "planes"
    and r["field"] == "aidc"
    and pin(r["study"]) == pin(TERMS),
    "Changed reservation study",
  )
  f = r["observed"]
  require(
    type(f) is dict
    and f.keys() == {"kind", "classes"}
    and f["kind"] in ("interface", "panel")
    and type(f["classes"]) is list
    and 1 <= len(f["classes"]) <= 6,
    "unsupported_group_space",
  )
  previous = ()
  total = 0
  for c in f["classes"]:
    require(
      type(c) is list
      and len(c) == 2
      and type(c[0]) is list
      and 1 <= len(c[0]) <= 32
      and type(c[1]) is int
      and 1 <= c[1] <= 4096,
      "Invalid group multiplicity",
    )
    speeds, n = c
    require(
      all(type(v) is int and v in (10, 25, 40, 50, 100, 200, 400, 800, 1600) for v in speeds)
      and sorted(speeds) == speeds
      and (f["kind"] == "panel" or len(speeds) == 1),
      "Invalid termination type",
    )
    key = (sum(speeds), len(speeds), tuple(speeds))
    require(previous < key, "Repeated or unordered groups")
    previous = key
    total += n * len(speeds)
  require(total <= 4096, "Excessive termination count")


def assess(r, plan):
  rows = r["observed"]["classes"]
  t = r["study"]
  need(
    type(plan) is list and len(plan) == 2 * len(rows) and all(type(v) is int and 0 <= v <= t["max_ends"] for v in plan),
    "Give one nonnegative integer pair per class, each at most 24",
  )
  checks = []

  def test(label, value, unit, lo=None, hi=None):
    ok = (lo is None or value >= lo) and (hi is None or value <= hi)
    checks.append(dict(rule=label, status="pass" if ok else "fail", value=value, unit=unit, minimum=lo, maximum=hi))

  for i, (_, available) in enumerate(rows):
    test("inventory_" + str(i + 1), plan[2 * i] + plan[2 * i + 1], "blocks", hi=available)

  index = 0
  for j, name in enumerate(t["planes"]):
    assigned = plan[j::2]
    ends = sum(n * len(c[0]) for n, c in zip(assigned, rows, strict=True))
    rate = sum(n * sum(c[0]) for n, c in zip(assigned, rows, strict=True))
    test(name + "/ends", ends, "ends", hi=t["max_ends"])
    test(name + "/nominal", rate, "Gb/s", lo=t["normal_gbps"])
    # After the other plane is lost, all siblings of any occupied block disappear together.
    for i, count in enumerate(assigned):
      if count:
        test(name + "/after_loss_" + str(i + 1), rate - sum(rows[i][0]), "Gb/s", lo=t["after_loss_gbps"])
    index += t["index_per_end"] * ends + t["index_per_gbps"] * rate
  if any(v["status"] != "pass" for v in checks):
    return checks, None
  return checks, dict(value=index, unit="index", metric="reservation_index", direction="min")
