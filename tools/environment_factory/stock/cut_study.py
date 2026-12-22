"""Validate exact membership and width and height thresholds for the complete orientation and shift domain."""

from __future__ import annotations
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "scoped")]
import traced  # noqa:E402
from traced import check, require, fingerprint  # noqa:E402
import cut_limit as kernel  # noqa:E402
import cut_bound as proof  # noqa:E402

SCOPE = dict(project="clearcut", family="clearcut", title="Clearance-constrained pair layout", version="35.0.0")
LIMIT = 116
SPAN = LIMIT * 2 + 1
CELLS = np.arange(-LIMIT, LIMIT + 1, dtype=np.int32)


def sources():
  return [HERE / "clearcut.txt"]


def prompt(record):
  return sources()[0].read_text().strip()


def recipe(obs):
  data = dict(field="keyboard", family=SCOPE["family"], observed=obs, study=kernel.TERMS)
  kernel.validate(data)
  return data


def minimum(d, i, a, b):
  low = np.minimum(i, CELLS * 5000 + b)
  high = np.maximum(5000 * d - i, (CELLS + a) * 5000 - b)
  return np.maximum(50, (high - low + 14100 + 999) // 1000)


def exclusion(rows):
  cross = np.zeros((SPAN, SPAN), dtype=bool)
  for low, high, *cuts in rows:
    if low > LIMIT or high < -LIMIT:
      continue
    window = cross[max(0, LIMIT + low) : min(SPAN, LIMIT + high + 1)]
    for a, b in zip(cuts[::2], cuts[1::2], strict=True):
      if a <= LIMIT and b >= -LIMIT:
        window[:, max(0, a + LIMIT) : min(SPAN, b + LIMIT + 1)] = True
  return cross


def verify(planes, frame, insets, runs):
  # Reconstruct the solver's thresholds as well as its membership, including all tied levels.
  grid = np.zeros((4, SPAN, SPAN), dtype="<u4")
  width_masks = {}
  for q, y, h, free, groups in proof.allowed(frame, insets, runs):
    check((q, y) not in width_masks, "Repeated scan line")
    width_masks[q, y] = free
    if np.any(grid[q, y + LIMIT]):
      raise ValueError("Duplicate produced dimension")
    if (q, None) not in width_masks:
      codes = np.zeros(SPAN, dtype=np.uint32)
      for w, bits in groups:
        while bits:
          i = (bits & -bits).bit_length() - 1
          check(codes[i] == 0, "Conflicting width")
          codes[i] = w
          bits &= bits - 1
      width_masks[q, None] = codes
    mask = np.unpackbits(np.frombuffer(free.to_bytes((SPAN + 7) // 8, "little"), dtype=np.uint8), bitorder="little")[
      :SPAN
    ].astype(bool)
    check(int(mask.sum()) == free.bit_count() and np.all(width_masks[q, None][mask] > 0), "Invalid complement")
    grid[q, y + LIMIT, mask] = width_masks[q, None][mask] + h * 1024
  check(np.array_equal(grid, planes), "Disagreement in allowed shifts or dimensions")


@lru_cache(maxsize=1536)
def scan(frame, insets, runs):
  m, n = frame
  u, v = insets
  seal = sha256()
  planes = np.zeros((4, SPAN, SPAN), dtype="<u4")
  options = []
  for q, spec in enumerate(runs):
    r, s, a, b = (n, m, v, u) if q % 2 else (m, n, u, v)
    w = minimum(m, u, r, a)[None, :]
    h = minimum(n, v, s, b)[:, None]
    use = (w <= 580) & (h <= 580) & ((w <= 420) | (h <= 420)) & ~exclusion(spec)
    codes = planes[q]
    codes[:] = np.where(use, w + h * 1024, 0)
    seal.update(codes.tobytes())
    if use.any():
      area = np.where(use, w * h, 10**8)
      size = int(np.min(area))
      y, x = map(int, np.argwhere(area == size)[-1])
      options.append((size, q, x - LIMIT, y - LIMIT, int(w[0, x]), int(h[y, 0])))
  verify(planes, frame, insets, runs)
  if not options:
    return None
  value = min(r[0] for r in options)
  chosen = max(r for r in options if r[0] == value)
  return dict(
    value=value,
    form="sha256:" + seal.hexdigest(),
    plan=list(chosen[1:]),
    placements=int((planes != 0).sum()),
    ties=int(((planes % 1024) * (planes // 1024) == value).sum()),
  )


def solve(rule):
  metrics = scan(*proof.key(rule["observed"]))
  cert, winner = proof.solve(rule)
  check(bool(winner) == bool(metrics), "Inconsistent feasibility")
  require(metrics, "no_pair_in_stock")
  best = proof.prove(rule, cert)
  check(all(metrics[k] == cert[k] for k in ("value", "placements", "ties")), "Bound or count mismatch")
  optimum = dict(plan=metrics["plan"].copy())
  check(proof.calculate(rule, optimum) == best and (metrics["ties"] == 1 or optimum != winner), "Optimal witness drift")
  other = None
  for i in (3, 4):
    p = optimum["plan"].copy()
    p[i] += 1
    if proof.calculate(rule, dict(plan=p)) is not None:
      other = dict(plan=p)
      break
  require(other is not None, "no_quality_alternative")
  answers = traced.controls(winner, optimum, other, [0, 0, 0, 50, 50])
  q, x, y, w, h = metrics["plan"]
  answers.update(
    trim_3=dict(plan=[q, x, y, w - 1, h]),
    trim_4=dict(plan=[q, x, y, w, h - 1]),
    turn=dict(plan=[4, x, y, w, h]),
    reflection=dict(plan=[q, x, y, w, h], mirror=True),
    stacked=dict(plan=[0, 0, 0, w, h]),
    both_long=dict(plan=[q, x, y, 421, 421]),
    inflated=dict(plan=[q, x, y, 581, 420]),
  )
  return metrics, cert, answers


def equivalence(rule, metrics, ticket):
  check(proof.prove(rule, ticket) == metrics["value"], "Inconsistent bound")
  return fingerprint([SCOPE["family"], metrics["form"]])
