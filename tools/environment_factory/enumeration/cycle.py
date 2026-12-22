"""Independent finite-domain check from original samples via the maximum sum on a circular interval."""

from __future__ import annotations

from itertools import product
from math import gcd
import numpy as np

ACTIONS = tuple(product(range(3, 10), range(9), *([range(2)] * 6)))
N = len(ACTIONS)
UNITS, STORAGE, *CLOCK = np.array(ACTIONS, dtype=np.int64).T
WEIGHTS = (10, 16, 32, 26, 17, 11)
PRICE = 110 * UNITS + 18 * STORAGE + sum(f * w for f, w in zip(CLOCK, WEIGHTS, strict=True))


def guard(valid, message):
  if not valid:
    raise ValueError(message)


def budget(rating, step_limit, horizon):
  # Bound every intermediate: maximum absolute increment per tick is 80 * rating.
  guard(
    type(rating) is type(step_limit) is type(horizon) is int
    and rating > 0
    and rating % 2 == 0
    and min(step_limit, horizon) > 0
    and max(step_limit * rating * 80, horizon * rating * 80) < 2**60,
    "Non-integral or excessive energy range",
  )


def line(increments):
  """First and last point included. Return net, low, high, largest forward rise and drop."""
  origin = np.zeros((len(increments), 1), dtype=np.int64)
  p = np.hstack((origin, np.cumsum(increments, axis=1, dtype=np.int64)))
  rise = (p - np.minimum.accumulate(p, axis=1)).max(axis=1)
  fall = (np.maximum.accumulate(p, axis=1) - p).max(axis=1)
  return np.stack((p[:, -1], p.min(axis=1), p.max(axis=1), rise, fall), axis=-1)


def table(values, durations, rating, *, initial=None):
  """Build segment bounds directly from raw, right-end energy, in tenths of power-time units."""
  guard(
    values.dtype == np.int64
    and values.ndim == 2
    and values.size > 0
    and 0 < int(values.min()) <= int(values.max()) <= 8 * rating,
    "Unbounded load",
  )
  if type(durations) is int:
    guard(durations > 0, "Empty step")
    width = durations * values.shape[1]
  else:
    guard(
      durations.shape == values.shape and durations.dtype == np.int64 and durations.min() > 0,
      "Missing sampling interval",
    )
    guard(int(durations.max()) * durations.shape[1] < 2**62, "Unbounded sampling interval")
    width = int(durations.sum(axis=1).max())
  budget(rating, 6 * width, width)
  peak = values.max(axis=1)
  if initial is not None:
    guard(type(initial) is int and 0 < initial <= 8 * rating and len(peak) == 1, "Initial point")
    peak[0] = max(peak[0], initial)
  # Row, modules running, energy modules, fields of cumulative trace and overload flag.
  data = np.empty((len(values), 8, 9, 6), dtype=np.int64)
  for online in range(1, 9):
    margin = online * rating - values
    deficit = np.maximum(-margin, 0) * 10
    spare = np.maximum(margin, 0)
    for b in range(9):
      output = b * (rating // 2)
      steps = durations * (deficit - 9 * np.minimum(spare, output))
      data[:, online - 1, b, :5] = line(steps)
      data[:, online - 1, b, 5] = peak > online * rating + output
  return data


def combine(segments, refs, rating, horizon, *, explain=False):
  """Use disjoint intervals within the sequence plus intervals crossing the cycle boundary."""
  guard(
    segments.ndim == 4
    and segments.shape[1:] == (8, 9, 6)
    and segments.dtype == np.int64
    and refs.ndim == 2
    and refs.shape[1] == 6
    and refs.dtype == np.int64
    and 0 < len(refs) <= 20000
    and 0 <= refs.min() <= refs.max() < len(segments),
    "Unexpected phase reference",
  )
  budget(rating, horizon, horizon)
  guard(int(segments.max()) <= 2**57 and int(segments.min()) >= -(2**57), "Unsafe phase arithmetic")
  threshold = STORAGE * (10 * rating * horizon)
  output = np.empty((len(refs), N), dtype=bool)
  if explain:
    guard(len(refs) <= 128, "Diagnostics range")
    notes = []
  for start in range(0, len(refs), 48):
    phases = refs[start : start + 48]
    shape = (len(phases), N)
    lo = hi = total = rise = drop = np.zeros(shape, dtype=np.int64)
    failed = np.zeros(shape, dtype=bool)
    for index, f in enumerate(CLOCK):
      pos = phases[:, index, None]
      vector = segments[pos, UNITS + f - 3, STORAGE]
      delta, a, b, up, down, over = np.moveaxis(vector, 2, 0)
      # New extremes may lie on opposite sides of the join.
      begin_low = total + a
      begin_high = total + b
      rise = np.maximum(np.maximum(rise, up), begin_high - lo)
      drop = np.maximum(np.maximum(drop, down), hi - begin_low)
      lo = np.minimum(lo, begin_low)
      hi = np.maximum(hi, begin_high)
      total = total + delta
      failed |= over != 0
    peak = np.maximum(rise, total + drop)
    output[start : start + len(phases)] = ~failed & (total <= 0) & (peak <= threshold)
    if explain:
      notes.append(np.stack((failed, total, peak, peak - threshold), axis=2))
  return (output, np.concatenate(notes)) if explain else output


def uniform(values, starts, step, rating):
  """Power in W, step in s. Window order supplied by the frozen raw reader is retained."""
  guard(
    type(step) is int
    and step > 0
    and 3600 % step == 0
    and values.ndim == 1
    and values.dtype == np.int64
    and 0 < len(starts) <= 20000
    and all(type(x) is int for x in starts),
    "Unsupported native clock",
  )
  width = 3600 // step
  guard(min(starts) >= 0 and max(starts) + width * 6 <= len(values), "Partial window")
  budget(rating, 21600, 900)
  # Reuse an hour wherever it occurs. No statistics, certificates or projected rows from the evaluated engine.
  bins = {}
  indices = np.array([[bins.setdefault(x + i * width, len(bins)) for i in range(6)] for x in starts], dtype=np.int64)
  guard(len(bins) * width <= 4_000_000, "Observation budget")
  starts_at = np.fromiter(bins, dtype=np.int64)
  stride = max(1, 160000 // width)
  pieces = []
  for i in range(0, len(bins), stride):
    cells = values[starts_at[i : i + stride, None] + np.arange(width)]
    pieces.append(table(cells, step, rating))
  return combine(np.concatenate(pieces), indices, rating, 900)


def session(time, values, rating, *, explain=False):
  """Irregular ms timestamps. Use sixths of a millisecond and conserve every partial interval."""
  guard(
    len(values) == len(time) >= 2
    and len(time) <= 4_000_000
    and time[0] == 0
    and all(type(x) is int for x in time)
    and all(type(v) is int and 0 < v <= 8 * rating for v in values)
    and all(b > a for a, b in zip(time, time[1:])),
    "Nonintegral sequence or unordered time",
  )
  guard(type(rating) is int and 0 < rating < 2**50 and rating % 2 == 0 and time[-1] <= 8 * 3600 * 1000, "Clock budget")
  # Divide load and tick units by exact common factors, keeping even equipment ratings.
  scale = gcd(rating // 2, *values)
  width = time[-1]
  tick = gcd(width, 30 * 6000, *(6 * t for t in time))
  unit = rating // scale
  guard(rating % scale == 0 and unit % 2 == 0 and 30 * 6000 % tick == 0, "Inexact units")
  budget(unit, 6 * width // tick, 30 * 6000 // tick)
  path = np.array(time, dtype=np.int64) * 6
  load = np.asarray(values[1:], dtype=np.int64) // scale
  segments = []
  for i in range(6):
    intersection = np.minimum(path[1:], (i + 1) * width) - np.maximum(path[:-1], i * width)
    present = intersection > 0
    interval = intersection[present]
    guard(int(interval.sum()) == width and not np.any(interval % tick), "Missing phase coverage")
    segments.append(
      table(load[present][None, :], (interval // tick)[None, :], unit, initial=values[0] // scale if i == 0 else None)
    )
  return combine(
    np.concatenate(segments), np.arange(6, dtype=np.int64)[None, :], unit, 30 * 6000 // tick, explain=explain
  )


def aggregate(matrix):
  guard(
    matrix.dtype == np.bool_ and matrix.ndim == 2 and matrix.shape[1] == N and len(matrix) > 0, "Incomplete plan set"
  )
  joint = matrix.all(axis=0)
  packed = np.packbits(joint.reshape(-1, 64), axis=1, bitorder="little")
  masks = [x.tobytes()[::-1].hex() for x in packed]
  return dict(
    masks=masks,
    members=len(matrix),
    feasible=int(joint.sum()),
    accepted_pairs=int(matrix.sum()),
    pairs=int(matrix.size),
    optimum=int(PRICE[joint].min()) if joint.any() else None,
  )
