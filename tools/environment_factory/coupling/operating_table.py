"""Compose the full admitted response set of the thermal study with an independently metered auxiliary port."""

from __future__ import annotations
from functools import lru_cache
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import operating_points as op  # noqa:E402
import coupled_limit as contract  # noqa:E402
from cluster import check, traced, fingerprint  # noqa:E402


@lru_cache(maxsize=256)
def table(encoded):
  c = traced.loads(encoded)
  th = op.HEAT
  proof, first = th.proof.solve(c)
  feasible = dict(th.proof.feasible(*th.proof.inputs(c)))
  rows = []
  for m, option in enumerate(c["study"]["options"], 1):
    for n in range(1, 49):
      for s in (0, 1):
        plan = [0, 0, m, n, 2 * s]
        checks, value = th.kernel.assess(c, plan)
        expected = feasible.pop(tuple(plan), None)
        check(checks and (None if value is None else value["value"]) == expected, "Inconsistent plant simulation")
        if expected is None:
          continue
        qty = op.pump(c, plan)
        check(qty == n * ((160 * option[1] + 685) // 686), "Independent pump load mismatch")
        rows.append([m, n, s, qty, expected])
  check(not feasible and len(rows) == proof["choices"], "Thermal portfolio incomplete")
  traced.require(rows and first, "no_eligible_cooling_service")
  check(min(r[-1] for r in rows) == th.proof.prove(c, proof), "Wrong thermal minimum")
  return traced.lib.encode(rows)


def compose(load):
  p, c = op.inputs(load)
  ticket, design = op.POWER.proof.solve(p)
  traced.require(design is not None, "no_eligible_ups_design")
  grams = op.POWER.proof.prove(p, ticket)
  check(grams % 1000 == 0, "Fractional mass")
  rows = traced.loads(table(traced.lib.encode(c).decode()).decode())
  f = dict(
    policy=contract.POLICY,
    rated_w=load["rated_w"],
    half_step_w=load["half_step_w"],
    stress_w=load["stress_w"],
    heat_kw=c["observed"]["design_kw"][1],
    coolers=rows,
    reference=[grams // 1000, min(r[-1] for r in rows)],
    parents=list(map(fingerprint, (p, c))),
  )
  rule = dict(field="aidc", family="auxiliary", observed=f, study=p["study"])
  contract.validate(rule)
  return f


def validate(f):
  load = dict(kind="facility", **{k: f[k] for k in ("rated_w", "half_step_w", "stress_w")})
  check(fingerprint(f) == fingerprint(compose(load)), "Operating map changed")
  return op.POWER.recipe(load)["study"]
