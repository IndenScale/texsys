"""Exhaustive separation of complete local six-hour windows using monotonicity of service and storage."""

from __future__ import annotations
from decimal import ROUND_CEILING
from functools import lru_cache
import numpy as np

import series_paths as local
import signals
import single
import robust_set
from native_time import at, lattice
from tabular import table

require = local.require
check = local.check


@lru_cache(maxsize=1)
def plans():
  return robust_set.Lattice(range(3, 10), range(9), *([range(2)] * 6))


def streams(raw, facts, trace):
  """Reconstruct all complete windows from the snapshots using consecutive runs, not resampling."""
  rows, meta = table(raw)
  check(
    meta == trace["reader"] and trace["source"] == local.digest(raw) and trace["facts"] == local.fingerprint(facts),
    "Changed snapshot",
  )
  meter = trace["chosen"]
  body = rows[trace["header_rows"] :]
  slots, one, ambiguous, timing = lattice([r[trace["clock_field"]] for r in body])
  check(timing == trace["clock"], "Clock disagreement")
  original = [signals.measurement(r[meter["column"]], meter["unit"]) for r in body]
  sequence = [int(x.to_integral_value(rounding=ROUND_CEILING)) if x is not None else None for x in original]
  check(local.fingerprint(sequence) == trace["window"]["profile"], "Series disagreement")
  # Scan from the right. A valid run ends at the first gap, duplicate, or invalid reading.
  width = one * 6
  count = 0
  windows = []
  for i in range(len(slots) - 1, -1, -1):
    tick = slots[i]
    if count and tick + 1 != slots[i + 1]:
      count = 0
    if tick in ambiguous or not sequence[i] or sequence[i] <= 0:
      count = 0
    else:
      count += 1
    if count >= width and tick % one == 0:
      windows.append(i)
  windows.reverse()
  check(
    len(windows) == trace["window"]["windows"] and trace["window"]["record_index"] in windows, "Unexpected coverage"
  )
  require(len(windows) <= 20000 and width * len(windows) <= 4000000, "window_volume")
  data = np.array([sequence[i : i + width] for i in windows], dtype=np.int64)
  first = windows.index(trace["window"]["record_index"])
  check(data[first].tolist() == facts["duty_w"] and int(data.max()) == max(facts["duty_w"]), "Peak selection")
  starts = [at(slots[i], one) for i in windows]
  return first, starts, data


def changes(data, dt, p, plan):
  n, b, *flags = plan
  gap = data - np.repeat(np.asarray(flags, dtype=np.int64) + n - 2, 3600 // dt) * p
  # Bound the largest intermediate prefix sum before the vector operations.
  check(
    data.ndim == 2
    and data.dtype == np.int64
    and data.shape[1] * dt == 21600
    and 0 < p <= 2 * 10**9
    and int(data.min()) > 0
    and int(data.max()) <= 10**10,
    "Integer analysis budget",
  )
  rate = b * p // 2
  delta = np.where(gap > 0, 10 * gap, 9 * np.maximum(gap, -rate)) * dt
  return delta, gap.max(axis=1) > rate, 9000 * p * b


def failure_masks(data, dt, p, plan):
  delta, power, limit = changes(data, dt, p, plan)
  cumulative = np.cumsum(delta, axis=1, dtype=np.int64)
  trough = np.minimum(0, np.minimum.accumulate(cumulative, axis=1))
  end = cumulative[:, -1]
  peak = (cumulative - trough).max(axis=1)
  seam = np.maximum(cumulative.max(axis=1), 0) + end - trough[:, -1]
  return dict(rate=power, closure=end > 0, storage=peak > limit, wrap=seam > limit)


def rejected(data, dt, p, plan):
  masks = failure_masks(data, dt, p, plan)
  return np.logical_or.reduce(list(masks.values()))


def simulate(data, dt, p, plan):
  """Independent full-period replay of a fixed design, without prefix or suffix bounds."""
  n, b, *modes = plan
  levels = np.zeros(len(data), dtype=np.int64)
  fault = np.zeros(len(data), dtype=bool)
  for pass_id in (0, 1):
    origin = levels.copy()
    for tick, vector in enumerate(data.T):
      service = (n - 2 + modes[tick * dt // 3600]) * p
      difference = vector - service
      fault |= difference > b * p // 2
      absorb = 10 * np.maximum(difference, 0)
      recover = 9 * np.minimum(np.maximum(-difference, 0), b * p // 2)
      levels = np.maximum(0, levels + (absorb - recover) * dt)
      if pass_id:
        fault |= levels > 9000 * b * p
  return fault | (levels != origin)


def encoded(good):
  return [format(sum(1 << j for j in range(64) if start + j in good), "016x") for start in range(0, 4032, 64)]


def reduce(data, dt, p, first):
  lattice = plans()
  positions = {row: i for i, row in enumerate(lattice.points)}

  def admitted(case):
    feasible = single.proof.grid(tuple(data[case].tolist()), dt, p, tuple(single.kernel.STUDY["hourly_cost"]))[0]
    return {positions[v[1:]] for v in feasible}

  def find(plan):
    return np.flatnonzero(rejected(data, dt, p, plan)).tolist()

  try:
    proof, good = robust_set.reduce_cases(lattice, len(data), first, admitted, find, budget=12)
  except (LookupError, OverflowError) as e:
    raise local.Outside("no_common_envelope_or_scenario_budget") from e
  # More service or storage only decreases the backlog and raises the allowed bounds.
  # Testing all minimal points proves the entire upward closure here.
  for key in proof["minimal"]:
    check(not simulate(data, dt, p, lattice.points[key]).any(), "Replay on all windows failed")
  proof.update(masks=encoded(good), rechecked=len(proof["minimal"]) * len(data))
  return proof


def observe(raw):
  facts, trace = signals.observe(raw)
  first, starts, data = streams(raw, facts, trace)
  r = single.recipe(facts)
  dt = facts["step_s"]
  p = r["study"]["rating_w"]
  proof = reduce(data, dt, p, first)
  ids = proof["cases"]
  f = dict(kind=facts["kind"], step_s=dt, scenarios=data[ids].tolist())
  _, design = single.proof.solve(r)
  failed = rejected(data, dt, p, design["plan"])
  check(np.array_equal(failed, simulate(data, dt, p, design["plan"])), "Single-window audit failed")
  info = dict(
    count=len(data),
    moments=local.fingerprint(starts),
    anchors=[starts[i] for i in ids],
    rows=ids,
    single=design,
    missed=int(failed.sum()),
    first_miss=starts[int(np.argmax(failed))] if failed.any() else None,
  )
  return f, dict(
    format="texsys.meter.envelope/1",
    source=local.digest(raw),
    facts=local.fingerprint(f),
    prior=trace,
    span=info,
    proof=proof,
  )
