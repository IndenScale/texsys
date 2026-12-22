"""Public evaluation of one common dispatch design across multiple cyclic input traces."""

from texsys.environments.contracts import require
from texsys.environments.verify import need
from texsys.evidence import canonical_json_digest as fingerprint


def study(peak):
  ratings = [m * 10**k for k in range(1, 12) for m in (1, 2, 5)]
  p = min(v for v in ratings if 8 * v >= peak)
  return dict(
    modules=[3, 9],
    stores=[0, 8],
    hourly_cost=[10, 16, 32, 26, 17, 11],
    plant_cost=110,
    store_cost=18,
    unavailable=1,
    capacity_s=900,
    transfer_divisor=2,
    net_recovery_pct=90,
    rating_w=p,
  )


def validate(r):
  require(
    type(r) is dict
    and set(r) == {"field", "family", "observed", "study"}
    and r["field"] == "plant"
    and r["family"] == "all_windows",
    "declared plant",
  )
  f = r["observed"]
  require(
    type(f) is dict and set(f) == {"step_s", "kind", "scenarios"} and f["kind"] in ("incident_heat", "electrical_load"),
    "observed series",
  )
  dt = f["step_s"]
  require(type(dt) is int and 60 <= dt <= 900 and 3600 % dt == 0, "time step")
  waves = f["scenarios"]
  require(type(waves) is list and 1 <= len(waves) <= 12, "scenario budget")
  require(
    all(
      type(row) is list and len(row) * dt == 21600 and all(type(v) is int and 0 < v <= 10**10 for v in row)
      for row in waves
    ),
    "scenario support",
  )
  require(len(set(map(tuple, waves))) == len(waves), "duplicate scenario")
  peak = max(max(w) for w in waves)
  require(peak > 10 and fingerprint(study(peak)) == fingerprint(r["study"]), "assumptions or scale")


def surface(r, plan, demand):
  """Run the discrete plant twice. Preserve the energy excursions for engineering reports."""
  n, b, *flags = plan
  p = r["study"]["rating_w"]
  dt = r["observed"]["step_s"]
  cap = 9000 * p * b
  rate = b * p // 2
  q = 0
  cycle = []
  for turn in range(2):
    for i, d in enumerate(demand):
      service = (n - 2 + flags[dt * i // 3600]) * p
      absorb = max(0, d - service)
      cool = min(rate, max(0, service - d))
      previous = q
      recover = min(q, dt * cool * 9)
      q += 10 * dt * absorb - recover
      if turn:
        cycle.append(
          dict(
            tick=i,
            requested_w=d,
            service_w=service,
            storage_w=absorb,
            limit_w=rate,
            begin_dJ=previous,
            end_dJ=q,
            recover_dJ=recover,
            limit_dJ=cap,
          )
        )
  return cycle


def assess(r, plan):
  need(type(plan) is list and len(plan) == 8 and all(type(v) is int for v in plan), "eight integers required")
  n, b, *flags = plan
  need(3 <= n <= 9 and 0 <= b <= 8 and all(v in (0, 1) for v in flags), "equipment or hourly setting out of range")
  dt = r["observed"]["step_s"]
  checks = []
  for num, demand in enumerate(r["observed"]["scenarios"]):
    rows = surface(r, plan, demand)
    start = rows[0]["begin_dJ"]
    end = rows[-1]["end_dJ"]
    received = 10 * dt * sum(row["storage_w"] for row in rows)
    restored = sum(row["recover_dJ"] for row in rows)
    if end - start != received - restored:
      raise ValueError("Storage conservation error")
    checks.append(
      dict(
        rule="periodic",
        objects=[num],
        status="pass" if end == start else "fail",
        actual=dict(begin_dJ=start, end_dJ=end, received_dJ=received, recovered_dJ=restored),
        required=dict(equal=True),
      )
    )
    for label, field, bound in (("instantaneous", "storage_w", "limit_w"), ("inventory", "end_dJ", "limit_dJ")):
      row = max(rows, key=lambda z: z[field])
      checks.append(
        dict(
          rule=label,
          objects=[num, row["tick"]],
          status="pass" if row[field] <= row[bound] else "fail",
          actual={field: row[field], "requested_w": row["requested_w"], "service_w": row["service_w"]},
          required={bound: row[bound]},
        )
      )
  if any(c["status"] != "pass" for c in checks):
    return checks, None
  o = r["study"]
  cost = n * o["plant_cost"] + b * o["store_cost"] + sum(c for c, on in zip(o["hourly_cost"], flags, strict=True) if on)
  return checks, dict(metric="index", direction="min", unit="study_cost", value=cost)
