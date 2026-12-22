"""Search all orientations by 2-D correlation and cross-check all placements with exact integer exclusions."""

from __future__ import annotations
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import sys
import numpy as np
from scipy.signal import fftconvolve

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "scoped")]
import traced  # noqa:E402
from traced import check, require, fingerprint  # noqa:E402
import panel_limit as kernel  # noqa:E402
import panel_bound as proof  # noqa:E402

SCOPE = dict(project="twinpanel", family="twinpanel", title="Two-copy stock layout", version="32.0.0")
EDGE = 113
WIDTH = EDGE * 2 + 1
COORD = np.arange(-EDGE, EDGE + 1, dtype=np.int32)


def sources():
  return [HERE / "twinpanel.txt"]


def prompt(record):
  return sources()[0].read_text().strip()


def recipe(obs):
  r = dict(field="keyboard", family=SCOPE["family"], study=kernel.TERMS, observed=obs)
  kernel.validate(r)
  return r


def array(rows):
  m = max(int(s, 16).bit_length() for s in rows)
  return np.array([[(int(r, 16) >> i) & 1 for i in range(m)] for r in rows], dtype=np.int32)


def dimensions(a, b):
  n, m = a.shape
  s, r = b.shape
  width = 5 * (np.maximum(m, COORD + r) - np.minimum(COORD, 0)) + 12
  height = 5 * (np.maximum(n, COORD + s) - np.minimum(COORD, 0)) + 12
  return np.maximum(width, 50)[None, :], np.maximum(height, 50)[:, None]


def image(a, b):
  # All correlations are counts. Validation recomputes every zero/nonzero test with integer scan lines.
  count = fftconvolve(a, b[::-1, ::-1])
  rounded = np.rint(count)
  check(np.all(np.abs(count - rounded) < 1.0e-5) and np.min(rounded) >= 0, "Uncertain correlation")
  cross = np.zeros((WIDTH, WIDTH), dtype=bool)
  y, x = EDGE + 1 - b.shape[0], EDGE + 1 - b.shape[1]
  cross[y : y + rounded.shape[0], x : x + rounded.shape[1]] = rounded > 0
  return cross


def verified(grid, rows):
  claimed = {}
  for q, y, h, m, r, low, free in proof.allowed(rows):
    check((q, y) not in claimed, "Duplicate scanline")
    claimed[q, y] = free << (EDGE + low)
  packed = np.packbits(grid, axis=-1, bitorder="little")
  for q, part in enumerate(packed):
    for j, data in enumerate(part):
      exact = claimed.pop((q, j - EDGE), 0)
      check(int.from_bytes(data.tobytes(), "little") == exact, "Feasible set disagreement")
  check(not claimed, "Unexamined scan line")


def proposal(mark, w, h, turn, metric):
  table = np.where(mark, metric, 10**8)
  y, x = map(int, np.unravel_index(int(np.argmin(table)), table.shape))
  return None if not mark[y, x] else (int(table[y, x]), turn, x - EDGE, y - EDGE, int(w[0, x]), int(h[y, 0]))


@lru_cache(maxsize=1536)
def scan(rows):
  a = array(rows)
  if max(a.shape) > EDGE:
    return None
  patterns = []
  trials = []
  rectangular = []
  overlaps = []
  outside = []
  count = 0
  ties = []
  seal = sha256()
  for q in range(4):
    b = np.rot90(a, -q)
    w, h = dimensions(a, b)
    size = w * h
    fits = (w <= 580) & (h <= 580) & ((w <= 420) | (h <= 420))
    occupied = image(a, b)
    allowed = fits & ~occupied
    count += int(allowed.sum())
    patterns.append(allowed)
    # A zero denotes no possible sheet. Otherwise the two packed minima completely define the accepted sizes and area.
    seal.update(np.asarray(np.where(allowed, w + h * 1024, 0), dtype="<u4").tobytes())
    if candidate := proposal(allowed, w, h, q, size):
      trials.append(candidate)
    boxes = (
      (COORD[None, :] >= a.shape[1])
      | (COORD[None, :] <= -b.shape[1])
      | (COORD[:, None] >= a.shape[0])
      | (COORD[:, None] <= -b.shape[0])
    )
    if rect := proposal(fits & boxes, w, h, q, size):
      rectangular.append(rect)
    if overlap := proposal(fits & occupied, w, h, q, size):
      overlaps.append(overlap)
    if oversize := proposal((~fits) & (~occupied), w, h, q, size):
      outside.append(oversize)
    ties.append(np.where(allowed, size, 0))
  verified(np.stack(patterns), rows)
  if not trials:
    return None
  value, *p = min(trials)
  return dict(
    minimum=value,
    plan=p,
    placements=count,
    classes="sha256:" + seal.hexdigest(),
    optimal=sum(int(np.sum(t == value)) for t in ties),
    box=list(min(rectangular)) if rectangular else None,
    overlap=list(min(overlaps)) if overlaps else None,
    overrun=list(min(outside)) if outside else None,
  )


def solve(rule):
  ticket, first = proof.solve(rule)
  shape = scan(tuple(rule["observed"]["rows"]))
  check(bool(first) == bool(shape), "Inconsistent solvability")
  require(shape, "no_pair_in_stock")
  value = proof.prove(rule, ticket)
  check(shape["minimum"] == value and ticket["placements"] == shape["placements"], "Bound or coverage disagreement")
  p = shape["plan"]
  other = None
  for axis in (3, 4):
    higher = p.copy()
    higher[axis] += 1
    price = proof.calculate(rule, dict(plan=higher))
    if price is not None and price > value:
      other = higher
      break
  require(other is not None, "no_quality_alternative")
  answers = traced.controls(first, dict(plan=p), dict(plan=other), [0, 0, 0, 50, 50])
  for key, variant in [("interference", "overlap"), ("press", "overrun")]:
    if shape[variant] and max(shape[variant][4:]) <= 1000:
      answers[key] = dict(plan=shape[variant][1:])
  for axis in (3, 4):
    lower = p.copy()
    lower[axis] -= 1
    answers["undersize_" + str(axis)] = dict(plan=lower)
  answers["turn"] = dict(plan=[4, *p[1:]])
  answers["reflection"] = dict(plan=p, mirror=True)
  answers["stacked"] = dict(plan=[0, 0, 0, *p[3:]])
  return (
    dict(
      value=value,
      form=shape["classes"],
      placements=shape["placements"],
      ties=shape["optimal"],
      box=shape["box"],
      plan=p,
    ),
    ticket,
    answers,
  )


def equivalence(rule, metrics, ticket):
  check(proof.prove(rule, ticket) == metrics["value"], "Unverified objective")
  return fingerprint([SCOPE["family"], metrics["form"]])
