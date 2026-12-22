"""Retain a conservative physical record in integer mN, micrometres and half nanojoules."""

from __future__ import annotations

from dataclasses import dataclass
import numpy as np
from travel_paths import require, check
from instrument_read import checksum


@dataclass(frozen=True)
class Loop:
  x: np.ndarray
  f: np.ndarray
  travel: int
  split_a: int
  split_b: int
  work: np.ndarray
  meta: dict


DISTANCE = 25


def convert(run):
  """Forces are in milligram-force. Standard gravity 9.80665 m/s^2, half ties round up at zero."""
  x, g = run.positions, run.forces
  require(len(x) == len(g) and len(x) >= 100 and min(x) == x[0] == 0 and x[-1] <= 100, "incomplete_displacement")
  require(1000 <= max(x) <= 7000 and np.max(np.abs(np.diff(x))) <= 50, "stroke_support")
  require(-2000 <= min(g) and 5000 < max(g) <= 400000, "load_support")
  require(max(abs(int(g[0])), abs(int(g[-1]))) <= 2000, "open_cycle_load")
  contact = np.flatnonzero(g >= 5000)
  i, j = int(contact[0]), int(contact[-1])
  top = np.flatnonzero(x == max(x))
  a, b = int(top[0]), int(top[-1])
  require(0 < i < a <= b < j < len(x) - 1 and int(max(x) - x[np.argmax(g)]) <= 50, "ambiguous_turning_point")
  require(np.all(x[a : b + 1] == x[a]), "repeated_stroke")
  reversed_step = np.r_[np.flatnonzero(np.diff(x[: a + 1]) < 0), b + np.flatnonzero(np.diff(x[b:]) > 0)]
  quiet = (x <= 500) & (g <= 5000)
  require(quiet[reversed_step].all() and quiet[reversed_step + 1].all(), "loaded_reversal")
  require(len(np.unique(x[: a + 1])) >= 100 and len(np.unique(x[b:])) >= 100, "undersampled_branch")
  # Clamp sub-zero readings to no load, then add zero-force approach and withdrawal.
  force = np.maximum(0, (g * 980665 + 50000000) // 100000000)
  X = np.r_[0, x, x[-1], 0]
  F = np.r_[0, force, 0, 0]
  # The support above bounds every term well within the signed 64-bit accumulator.
  W = np.r_[0, np.cumsum(np.diff(X) * (F[1:] + F[:-1]), dtype=np.int64)]
  require(0 < W[-1] < W[a + 1] and W.min() >= -20000, "work_or_direction")
  # Each point on the maximum-displacement plateau belongs to both sides.
  audit = dict(
    touch=[i, j],
    plateau=[a, b],
    unloaded_fluctuations=len(reversed_step),
    negative_force=int((g < 0).sum()),
    force_mgf=[int(min(g)), int(max(g))],
    terminal_force_mgf=[int(g[0]), int(g[-1])],
    net_2nj=int(W[-1]),
    input_2nj=int(W[a + 1]),
    returned_2nj=int(W[a + 1] - W[-1]),
    series=checksum(X, F),
  )
  return Loop(X, F, int(max(x)), a + 1, b + 1, W, audit)


def skyline(pairs):
  """Return ascending x and strictly increasing y. The first point at each given x dominates its peers."""
  u, v = pairs
  order = np.lexsort((-v, u))
  ymax = np.maximum.accumulate(v[order])
  keep = order[np.r_[True, ymax[1:] > ymax[:-1]]]
  return [[int(u[k]), int(v[k])] for k in keep]


def maxima(x, y):
  return [[-a, b] for a, b in skyline((-x, y))]


def declines(x, f):
  """For every observed pair at least DISTANCE apart, retain the tightest force drops per distance."""
  z, slots = np.unique(x, return_inverse=True)
  low = np.full(len(z), int(f.max()) + 1, dtype=np.int64)
  high = np.full(len(z), -1, dtype=np.int64)
  np.minimum.at(low, slots, f)
  np.maximum.at(high, slots, f)
  delta = np.arange(int(z.max()) + 1, dtype=np.int64)
  result = np.full_like(delta, -100000)
  for i, j in enumerate(np.searchsorted(z, z + DISTANCE)):
    if j == len(z):
      break
    dx = z[j:] - z[i]
    result[dx] = np.maximum(result[dx], high[i] - low[j:])
  good = result > -100000
  check(good.any(), "No separated station pairs")
  return skyline((delta[good], result[good]))


def supports(loop):
  x, f, w = loop.x, loop.f, loop.work
  rows = declines(x[: loop.split_b + 1], f[: loop.split_b + 1]) + declines(x[loop.split_a :], f[loop.split_a :])
  drops = skyline(np.asarray(rows).T)
  peaks = maxima(x, f)
  storage = maxima(w, f * f)
  require(max(map(len, [peaks, storage, drops])) <= 1024, "support_budget")
  return dict(
    travel_um=loop.travel,
    peak_mn=int(f.max()),
    loss_2nj=int(w[-1]),
    gap_um=DISTANCE,
    stroke=peaks,
    energy=storage,
    separation=drops,
  )
