"""Project every active schedule with integer arrays independently of CP-SAT and the interval enumerator."""

from __future__ import annotations
from fractions import Fraction
from math import ceil
from hashlib import sha256
from itertools import product

import numpy as np


def ensure(test, message):
  if not test:
    raise ValueError(message)


def enumerate_grid(observed, method):
  m = method["max_active"]
  extra = method["spare"]
  installed = m + extra
  h = method["period_h"]
  n = method["year_h"]
  water = observed["rate_lh"]
  head = observed["pressure_pa"]
  aux = ceil(
    sum(Fraction(x * y, 3_600_000) for x, y in zip(water, head, strict=True))
    / Fraction(method["pump_efficiency_pct"], 100)
  )
  allowed_power = 1000 * observed["facility_kw"] - ceil(Fraction(1000 * observed["energy_kwh"], n))
  allowed_draw = Fraction(1000 * observed["energy_kwh"] * method["max_extra_pue_centi"], 100)
  allowed_draw /= Fraction(2 * observed["pue_centi"] + 1, 200)
  rejected = observed["released_kwh"]
  limits = [10 * w * rejected for w in method["fractions_pct"]]

  def period(points):
    (_, _, p, q), (_, _, r, s) = points
    candidates = []
    for i, j in product(range(m + 1), repeat=2):
      # Installed range always leaves one reserve. Uniform source and
      # connection constraints are local to this period.
      count = i + j
      work = i * p + j * r
      charge = work + count * aux
      heat = i * q + j * s
      if count + extra > installed or charge > allowed_power or (heat - work) * n > 1000 * rejected:
        continue
      candidates.append((i, j, count, charge * h, i * q * h, j * s * h))
    return np.array(candidates, dtype=np.int64).reshape(-1, 6)

  left = period(observed["point"][:2])
  right = period(observed["point"][2:])
  count = possibilities = ties = 0
  best = None
  tape = sha256()
  for a in range(0, len(left), 128):
    block = left[a : a + 128]
    tests = block[:, 3, None] + right[:, 3] <= int(allowed_draw)
    tests &= block[:, 4, None] + right[:, 4] >= limits[0]
    tests &= block[:, 5, None] + right[:, 5] >= limits[1]
    first, last = np.nonzero(tests)
    if len(first) == 0:
      continue
    ca = block[first]
    cb = right[last]
    peak = np.maximum(ca[:, 2], cb[:, 2])
    lower = [peak + extra]
    for f, b in zip(water, method["skid_lh"], strict=True):
      lower.append((peak * f + b - 1) // b + extra)
    ensure(all(int(np.max(column)) <= installed for column in lower), "Catalog too small for scan assumption")
    tensor = np.column_stack((ca[:, :2], cb[:, :2]))
    tape.update(tensor.astype("u1").tobytes())
    count += len(first)
    size = np.prod(np.array([installed - x + 1 for x in lower]), axis=0)
    possibilities += int(size.sum())
    electric = ca[:, 3] + cb[:, 3]
    ensure(np.all(electric % 1000 == 0), "Fractional settlement")
    prices = electric // 1000 + sum(c * x for c, x in zip(method["charges"], lower, strict=True))
    peak_value = int(prices.min())
    if best is None or peak_value < best:
      best = peak_value
      ties = 0
    if peak_value == best:
      ties += int((prices == best).sum())
  box = (m + 1) ** 4
  return dict(
    dispatches=count,
    value=best,
    optimal=ties,
    schemes=possibilities,
    actions=box * (1 + installed) ** 3,
    dispatch_domain=box,
    kept_local=[len(left), len(right)],
    full_grid="sha256:" + tape.hexdigest(),
  )


def compare(rule, primary, ticket):
  reference = enumerate_grid(rule["observed"], rule["study"])
  # Compare the entire ordered relation, not only its cardinality or minimum.
  counts = 0
  tape = sha256()
  buf = bytearray()
  for prefix, a, b in primary.runs(3):
    row = bytes(prefix)
    for i in range(a, b + 1):
      buf.extend(row)
      buf.append(i)
    if len(buf) > 65536:
      tape.update(buf)
      buf.clear()
    counts += b - a + 1
  tape.update(buf)
  ensure(
    reference["dispatches"] == counts and "sha256:" + tape.hexdigest() == reference["full_grid"],
    "Candidate set disagreement",
  )
  ensure(
    reference["value"] == ticket["value"] and reference["optimal"] == ticket["optimal"],
    "Optimum or multiplicity disagreement",
  )
  return reference
