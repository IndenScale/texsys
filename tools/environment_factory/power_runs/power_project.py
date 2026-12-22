"""Lossless reduction at the recorded sample rate, on the declared finite hardware and dispatch domain."""

from __future__ import annotations
from itertools import product
from math import gcd
import numpy as np

from power_paths import require, check, fingerprint
import power_eval as kernel

FLAGS = tuple(product(range(2), repeat=6))
OPTIONS = tuple(product(range(3, 10), range(9)))
AXES = np.asarray([(n, b, *s) for n, b in OPTIONS for s in FLAGS], dtype=np.int64).T
D = 4032
MAX_UNITS = 2**57


def split(dt, loads):
  """Each tick is one sixth of a millisecond. End-point samples are the average of the preceding interval."""
  check(len(dt) + 1 == len(loads) and min(dt) > 0 and min(loads) > 0, "Invalid positive samples")
  width = sum(dt)
  groups = [[] for _ in range(6)]
  i = 0
  for ms, load in zip(dt, loads[1:], strict=True):
    end = i + 6 * ms
    while i < end:
      stage, offset = divmod(i, width)
      duration = min(end - i, width - offset)
      groups[stage].append((duration, load))
      i += duration
  check(i == 6 * width and all(sum(x for x, _ in seq) == width for seq in groups), "Time drift across phases")
  check(
    sum(x * y for part in groups for x, y in part) == 6 * sum(t * p for t, p in zip(dt, loads[1:], strict=True)),
    "Energy drift across phases",
  )
  return groups


def envelope(load, duration, p):
  """Vectorized over equal-length input records. Bound every prefix before entering NumPy."""
  check(
    load.ndim == 2
    and load.dtype == np.int64
    and p % 2 == 0
    and p > 0
    and 0 < int(load.min()) <= int(load.max()) <= 8 * p,
    "Power projection range",
  )
  if type(duration) is int:
    check(duration > 0, "Duration must be positive")
    span = load.shape[1] * duration
  else:
    check(duration.dtype == np.int64 and duration.shape == load.shape and int(duration.min()) > 0, "Duration mismatch")
    span = int(duration.sum(axis=1).max())
  require(span * 80 * p <= MAX_UNITS, "integer_projection_budget")
  # Peak electronic power is checked separately, always in unscaled mW.
  result = np.empty((len(load), 8, 9, 4), dtype=np.int64)
  for act in range(1, 9):
    gap = load - act * p
    rate = np.maximum(9 * gap, 10 * gap)
    for b in range(9):
      path = np.cumsum(np.maximum(rate, -9 * b * (p // 2)) * duration, axis=1)
      low = np.minimum.accumulate(np.minimum(path, 0), axis=1)
      result[:, act - 1, b] = np.column_stack(
        (path[:, -1], path[:, -1] - low[:, -1], np.maximum(path.max(axis=1), 0), (path - low).max(axis=1))
      )
  return result


def pack(table, peak):
  def cell(row):
    x, *other = row
    return x if other == [max(0, x)] * 3 else row

  output = []
  for a in table.tolist():
    v = [cell(x) for x in a]
    while len(v) > 1 and v[-1] == v[-2]:
      v.pop()
    output.append(v)
  return [int(peak), output]


def blocks(trace, p, cap):
  stages = split(trace.ticks, trace.mw)
  t_scale = gcd(sum(trace.ticks), *(6 * t for t in trace.ticks))
  l_scale = gcd(p // 2, *trace.mw)
  t_scale = gcd(t_scale, cap // l_scale)
  quantum = t_scale * l_scale
  check(cap % quantum == 0 and max(trace.mw) <= 8 * p, "Unrepresentable equipment bound")
  phases = []
  peaks = []
  for i, seq in enumerate(stages):
    dt, watts = np.asarray(seq, dtype=np.int64).T
    check(not np.any(dt % t_scale) and not np.any(watts % l_scale), "Lossy scale")
    peaks.append(max(int(watts.max()), trace.mw[0] if not i else 0))
    phases.append(envelope((watts // l_scale)[None, :], (dt // t_scale)[None, :], p // l_scale)[0])
  return np.stack(phases), np.array(peaks, dtype=np.int64), quantum


def grid(load, starts, step, study):
  """Share equal hourly slices instead of materializing overlapping six-hour windows."""
  require(step > 0 and 3600 % step == 0 and 1 <= len(starts) <= 20000, "unsupported_window")
  width = 3600 // step
  check(
    load.dtype == np.int64 and min(starts) >= 0 and max(starts) + 6 * width <= len(load), "Outside calibrated hours"
  )
  rows, indices = np.unique(np.asarray(starts)[:, None] + np.arange(6)[None, :] * width, return_inverse=True)
  require(len(rows) * width <= 4000000, "window_budget")
  locations = rows[:, None] + np.arange(width)
  matrix = load[locations]
  p = study["rating_mw"]
  quantum = 6_000_000
  check(p % 2000 == 0 and study["capacity_s"] == 900 and len(rows) > 0, "Clock mismatch")
  tables = np.empty((len(rows), 8, 9, 4), dtype=np.int64)
  chunk = max(1, 150000 // width)
  for j in range(0, len(rows), chunk):
    tables[j : j + chunk] = envelope(matrix[j : j + chunk], step, p // 1000)
  return (
    tables,
    matrix.max(axis=1) * 1000,
    indices.reshape(-1, 6),
    np.full(len(indices.reshape(-1, 6)), quantum, dtype=np.int64),
  )


def decisions(tables, peaks, indices, scales, study):
  """Evaluate the full domain. Pair outcomes are retained even for rejected equipment."""
  p = study["rating_mw"]
  cap = p * study["capacity_s"] * 60000
  check(
    len(indices) == len(scales) and not np.any(cap % scales) and int((cap // scales).max()) * 8 < 2**62,
    "Inexact capacities",
  )
  results = np.empty((len(indices), D), dtype=np.bool_)
  # A bounded tile permits irregular waveforms and uniformly sampled windows on the same route.
  n, b, *flags = AXES
  for j in range(0, len(indices), 32):
    group = indices[j : j + 32]
    limits = (cap // scales[j : j + 32, None]) * b
    level = np.zeros_like(limits)
    good = np.ones_like(limits, dtype=np.bool_)
    for traversed in range(2):
      incoming = level
      for h, flag in enumerate(flags):
        loc = group[:, h, None]
        active = n - 2 + flag
        total, floor, front, excursion = tables[loc, active - 1, b].transpose(2, 0, 1)
        if traversed:
          good &= peaks[loc] <= (2 * active + b) * (p // 2)
          good &= (level + front <= limits) & (excursion <= limits)
        level = np.maximum(floor, level + total)
    results[j : j + len(group)] = good & (level == incoming)
  return results


def mask(row):
  check(row.shape == (D,), "Incomplete domain")
  return [
    format(int.from_bytes(x, "little"), "016x") for x in np.packbits(row.reshape(-1, 64), axis=1, bitorder="little")
  ]


def basis(good, peaks):
  """Always retain the global peak. Every further witness must change at least one verdict."""
  first = int(np.argmax(peaks))
  common = good.all(axis=0)
  keep = good[first].copy()
  subset = [first]
  gains = [int((~keep).sum())]
  while not np.array_equal(keep, common):
    require(len(subset) < 16, "response_volume")
    missing = keep & ~common
    # First maximum is stable because input references are sorted.
    misses = np.count_nonzero(~good[:, missing], axis=1)
    at = int(np.argmax(misses))
    check(misses[at] > 0 and at not in subset, "No separating measurement")
    subset.append(at)
    gains.append(int(misses[at]))
    keep &= good[at]
  check(bool(keep.any()) and not keep[0] and sum(gains) == D - int(keep.sum()), "Degenerate response")
  return subset, dict(
    plans=D,
    feasible=int(keep.sum()),
    masks=mask(keep),
    gains=gains,
    pairs=int(good.size),
    accepted_pairs=int(good.sum()),
    pair_digest=fingerprint([fingerprint(np.packbits(r, bitorder="little").tolist()) for r in good]),
    peak_only_excess=sum(gains[1:]),
  )


def reduce_set(tables, peaks, indices, scales, study, names, spans, clock, kind):
  check(len(names) == len(spans) == len(indices) and len(set(names)) == len(names), "Lost source reference")
  good = decisions(tables, peaks, indices, scales, study)
  chosen, result = basis(good, peaks[indices].max(axis=1))
  waves = [
    dict(span_ms=int(spans[i]), quantum=int(scales[i]), phases=[pack(tables[k], peaks[k]) for k in indices[i]])
    for i in chosen
  ]
  facts = dict(kind=kind, clock=clock, waves=waves)
  result.update(
    members=len(names), keys=fingerprint(names), selected=[names[i] for i in chosen], supports=fingerprint(facts)
  )
  return facts, result


def session(waves):
  names = sorted(waves)
  require(1 <= len(names) <= 4096 and sum(len(v.mw) for v in waves.values()) <= 4000000, "meter_envelope_budget")
  peak = max(max(v.mw) for v in waves.values())
  require(peak > 10000, "below_power_model")
  study = kernel.parameters(peak, "session")
  p = study["rating_mw"]
  raw = [blocks(waves[k], p, study["capacity_s"] * 60000 * p) for k in names]
  tables, peaks, scales = zip(*raw, strict=True)
  return reduce_set(
    np.concatenate(tables),
    np.concatenate(peaks),
    np.arange(6 * len(names)).reshape(-1, 6),
    np.asarray(scales, dtype=np.int64),
    study,
    names,
    [sum(waves[k].ticks) for k in names],
    "session",
    "electrical_load",
  )
