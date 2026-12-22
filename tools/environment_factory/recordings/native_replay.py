"""Independent full-rate replay. Hourly sufficient statistics over native samples at every equipment setting."""

from __future__ import annotations
from itertools import product
import numpy as np

from record_paths import check, require


def hours(values, lines, step):
  width = 3600 // step
  check(3600 % step == 0 and max(lines) + 6 * width <= len(values), "Misaligned hourly rates")
  indices = np.array(lines, dtype=np.int64)[:, None] + width * np.arange(6, dtype=np.int64)
  unique, join = np.unique(indices.ravel(), return_inverse=True)
  require(len(unique) * width <= 4000000, "sufficient_statistics_volume")
  matrix = values[unique[:, None] + np.arange(width)]
  check(matrix.dtype == np.int64 and 0 < int(matrix.min()) <= int(matrix.max()) <= 10**10, "Invalid raw hourly load")
  return matrix, join.reshape(-1, 6)


def derive(matrix, step, rating, active, stores):
  # For any admissible starting level x, final=max(x+net,lower), peak=max(x+prefix,excursion).
  load = matrix - active * rating
  limit = stores * rating // 2
  change = step * np.maximum(np.maximum(10 * load, 9 * load), -9 * limit)
  charge = change.cumsum(axis=1, dtype=np.int64)
  trough = np.minimum.accumulate(np.minimum(charge, 0), axis=1)
  return np.stack(
    (
      load.max(axis=1),
      charge[:, -1],
      charge[:, -1] - trough[:, -1],
      np.maximum(0, charge.max(axis=1)),
      (charge - trough).max(axis=1),
    ),
    axis=1,
  )


def program(matrix, step, rating):
  check(10 <= rating <= 2 * 10**9 and rating % 2 == 0 and 3600 == matrix.shape[1] * step, "Integer envelope")
  cube = np.empty((9, 8, len(matrix), 5), dtype=np.int64)
  for b, a in product(range(9), range(1, 9)):
    cube[b, a - 1] = derive(matrix, step, rating, a, b)
  return cube


def replay(cube, lookup, p, n, b, flags):
  # Evaluate all scenario clocks in parallel.
  modes = np.array(flags, dtype=np.int64) + n - 3
  trace = cube[b, modes, lookup]
  rate = trace[:, :, 0].max(axis=1)
  allowed = rate <= b * p // 2
  if not allowed.any():
    return allowed
  # Start at zero and use a second pass to certify steady periodic operation.
  levels = np.zeros(len(lookup), dtype=np.int64)
  bound = 9000 * p * b
  for phase in range(2):
    initial = levels
    for h in range(6):
      net, floor, front, inner = trace[:, h, 1:].T
      if phase:
        allowed &= np.maximum(levels + front, inner) <= bound
      levels = np.maximum(levels + net, floor)
  return allowed & (levels == initial)


def frontier(values, lines, step, study):
  p = study["rating_w"]
  samples, index = hours(values, lines, step)
  table = program(samples, step, p)
  valid = []
  masks = []
  hits = []
  for n, b in product(range(3, 10), range(9)):
    block = 0
    for i, flags in enumerate(product(range(2), repeat=6)):
      ok = replay(table, index, p, n, b, flags)
      hits.append(int(ok.sum()))
      if ok.all():
        cost = 110 * n + 18 * b + sum(a * c for a, c in zip(flags, study["hourly_cost"], strict=True))
        valid.append((cost, n, b, *flags))
        block |= 1 << i
    masks.append(format(block, "016x"))
  check(valid, "No native solution")
  return dict(
    masks=masks,
    feasible=len(valid),
    optimum=min(valid)[0],
    proposal=list(min(valid)[1:]),
    complete_windows=len(lines),
    hours=len(samples),
    passing_pairs=sum(hits),
    pairs=len(hits) * len(lines),
  )
