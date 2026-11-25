"""Clean geometric trimming helpers so generated USD scenes have zero solid clashes."""

from math import dist
from texsys_spatial import Space


def trim_space(
  shape: Space,
  blockers: list[Space],
  axis: int | None = None,
  min_dim: float = 6e-3,
  eps: float = 1e-4,
) -> list[Space]:
  """Trim an axis-aligned Space along its dominant (or given) axis against overlapping blockers."""
  sizes = shape.size_m
  if axis is None:
    axis = max(range(3), key=lambda k: sizes[k])
  o1, o2 = (axis + 1) % 3, (axis + 2) % 3
  pieces: list[tuple[tuple[float, float, float], tuple[float, float, float]]] = [
    (shape.minimum_m, shape.maximum_m)
  ]
  for blocker in blockers:
    blo, bhi = blocker.minimum_m, blocker.maximum_m
    next_pieces = []
    for lo, hi in pieces:
      if (min(hi[o1], bhi[o1]) - max(lo[o1], blo[o1]) <= eps
          or min(hi[o2], bhi[o2]) - max(lo[o2], blo[o2]) <= eps
          or bhi[axis] <= lo[axis] + eps
          or blo[axis] >= hi[axis] - eps):
        next_pieces.append((lo, hi))
        continue
      if blo[axis] > lo[axis] + min_dim:
        hi_a = list(hi)
        hi_a[axis] = blo[axis]
        next_pieces.append((lo, tuple(hi_a)))
      if hi[axis] > bhi[axis] + min_dim:
        lo_b = list(lo)
        lo_b[axis] = bhi[axis]
        next_pieces.append((tuple(lo_b), hi))
    pieces = next_pieces
  return [
    Space(lo, hi)
    for lo, hi in pieces
    if all(hi[k] - lo[k] >= min_dim - 1e-6 for k in range(3))
  ]


def _seg_box_interval(a, b, lo, hi, pad: float = 0.0):
  """Return parametric (t_enter, t_exit) in [0, 1] where segment a->b intersects box [lo-pad, hi+pad]."""
  t0, t1 = 0.0, 1.0
  for k in range(3):
    d = b[k] - a[k]
    mn, mx = lo[k] - pad, hi[k] + pad
    if abs(d) < 1e-12:
      if a[k] <= mn or a[k] >= mx:
        return None
    else:
      inv = 1.0 / d
      ta, tb = (mn - a[k]) * inv, (mx - a[k]) * inv
      if ta > tb:
        ta, tb = tb, ta
      t0 = max(t0, ta)
      t1 = min(t1, tb)
      if t0 >= t1:
        return None
  return (t0, t1)


def trim_segment_to_boxes(
  a: tuple[float, float, float],
  b: tuple[float, float, float],
  blockers: list[Space],
  pad: float = 0.0,
  min_len: float = 6e-3,
) -> list[tuple[tuple[float, float, float], tuple[float, float, float]]]:
  """Subtract blocking Spaces from line segment a->b and return remaining sub-segments."""
  length = dist(a, b)
  if length < min_len:
    return []
  cuts: list[tuple[float, float]] = []
  for blk in blockers:
    hit = _seg_box_interval(a, b, blk.minimum_m, blk.maximum_m, pad=pad)
    if hit is not None:
      cuts.append(hit)
  if not cuts:
    return [(a, b)]
  cuts.sort()
  merged: list[tuple[float, float]] = []
  for s, e in cuts:
    if merged and s <= merged[-1][1]:
      merged[-1] = (merged[-1][0], max(merged[-1][1], e))
    else:
      merged.append((s, e))
  intervals: list[tuple[float, float]] = []
  cur = 0.0
  for s, e in merged:
    if s > cur:
      intervals.append((cur, s))
    cur = max(cur, e)
  if cur < 1.0:
    intervals.append((cur, 1.0))

  def lerp(t: float) -> tuple[float, float, float]:
    return (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]), a[2] + t * (b[2] - a[2]))

  return [(lerp(s), lerp(e)) for s, e in intervals if (e - s) * length >= min_len]


def trim_polyline_corners(
  points: list[tuple[float, float, float]] | tuple[tuple[float, float, float], ...],
  radius: float,
  extra_blockers: list[Space] | None = None,
) -> list[tuple[tuple[float, float, float], tuple[float, float, float]]]:
  """Shorten adjacent polyline segments cleanly at corners and against extra_blockers."""
  pts = [tuple(float(v) for v in p) for p in points]
  segs: list[tuple[tuple[float, float, float], tuple[float, float, float]]] = []
  n = len(pts) - 1
  for idx in range(n):
    a, b = pts[idx], pts[idx + 1]
    length = dist(a, b)
    if length < 1e-4:
      continue
    ux, uy, uz = (b[0] - a[0]) / length, (b[1] - a[1]) / length, (b[2] - a[2]) / length
    # Trim start by radius when continuing from a previous segment
    start_trim = min(radius, length * 0.4) if idx > 0 else 0.0
    p0 = (a[0] + ux * start_trim, a[1] + uy * start_trim, a[2] + uz * start_trim)
    p1 = b
    if extra_blockers:
      segs.extend(trim_segment_to_boxes(p0, p1, extra_blockers, pad=radius))
    elif dist(p0, p1) >= 6e-3:
      segs.append((p0, p1))
  return segs
