"""Compute relative exclusion windows for two imaged planar parts. No board IDs or file heuristics."""

from __future__ import annotations
from math import floor
from pathlib import Path
import sys

import numpy as np
from scipy.signal import fftconvolve
import pyclipper as pc
import shapely as sh
from shapely.affinity import rotate

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "linkage"))
from verified_profile import require, fingerprint  # noqa:E402
import panel_bound as lines  # noqa:E402

GEOS_MM = 2.100
OFFSET_NM = 2_102_000
LIMIT_MM = 2.106
CELL = 5
MAX_POINTS = 60_000
MAX_COMPARISONS = 15_000


def bitrows(array):
  return [int.from_bytes(row.tobytes(), "little") for row in np.packbits(array, axis=1, bitorder="little")]


def correlation(a, b):
  # Full x and y extents depend on the two rotations. No circular convolution.
  score = fftconvolve(a.astype(np.int32), b[::-1, ::-1].astype(np.int32))
  cells = np.rint(score)
  require(np.all(np.abs(score - cells) < 1e-5) and np.min(cells) >= 0, "invalid_raster_correlation")
  overlap = cells > 0
  reference = [0] * len(overlap)
  right = bitrows(b)
  for j, u in enumerate(bitrows(a)):
    for k, v in enumerate(right):
      reference[j + len(right) - 1 - k] |= lines.conflict(u, v, b.shape[1] - 1)
  require(reference == bitrows(overlap), "raster_disagreement")
  return overlap


def bounds(faces, mask):
  h, w = mask.shape
  require(1 <= h <= 132 and 1 <= w <= 132 and len(faces) == 3, "invalid_profile_count")
  require(
    all(g.geom_type == "Polygon" and g.is_valid and g.area > 0 and not g.interiors for g in faces),
    "unsupported_outline",
  )
  require(sum(sh.get_num_coordinates(f) for f in faces) <= MAX_POINTS, "too_many_vertices")
  # Rebuild the supplied conservative mask in the normalized coordinate frame, including its exterior gap.
  pieces = []
  for j, bits in enumerate(bitrows(mask)):
    for u, v in lines.spans(bits):
      pieces.append(sh.box(CELL * (u - w / 2), CELL * (j - h / 2), CELL * (1 + v - w / 2), CELL * (1 + j - h / 2)))
  box = sh.union_all(pieces)
  require(not box.is_empty and box.is_valid and abs(box.area - CELL**2 * int(mask.sum())) < 1.0e-5, "bad_outer_mask")
  require(all(box.covers(g) and sh.distance(g, box.boundary) >= 1.09999 for g in faces), "uncertified_outer_mask")
  y, x = np.indices(mask.shape)
  core = sh.buffer(faces[0], -0.001)
  xx = (x + 0.5 - w / 2) * CELL
  yy = (y + 0.5 - h / 2) * CELL
  inner = sh.contains_xy(core, xx, yy)
  require(np.all(~inner | mask) and np.all(sh.contains_xy(faces[0], xx[inner], yy[inner])), "invalid_inner_samples")
  # The tighter box is centered on the existing reference center. Round each inset outwards for the solid.
  x0, y0, x1, y1 = sh.total_bounds(faces)
  inset = [
    floor((size * CELL / 2 - max(abs(lo), abs(hi))) * 1000 - 0.001) for size, lo, hi in ((w, x0, x1), (h, y0, y1))
  ]
  require(all(1099 <= k <= 3700 for k in inset), "outside_registered_frame")
  return inner, inset


def outline(faces):
  union = pc.Pyclipper()
  for shape in faces:
    vertices = np.rint(sh.get_coordinates(shape) * 1e6).astype(np.int64).tolist()
    if not pc.Orientation(vertices):
      vertices.reverse()
    union.AddPath(vertices, pc.PT_SUBJECT, True)
  paths = union.Execute(pc.CT_UNION, pc.PFT_NONZERO, pc.PFT_NONZERO)
  require(paths and sum(map(len, paths)) <= MAX_POINTS * 3, "no_integer_outline")
  op = pc.PyclipperOffset(arc_tolerance=200)
  op.AddPaths(paths, pc.JT_ROUND, pc.ET_CLOSEDPOLYGON)
  layer = op.Execute(OFFSET_NM)
  require(layer and sum(map(len, layer)) <= MAX_POINTS * 3, "offset_limit")
  return paths, layer


def interference(layer, moving, dx, dy):
  c = pc.Pyclipper()
  c.AddPaths(layer, pc.PT_SUBJECT, True)
  c.AddPaths([[[x + dx, y + dy] for x, y in segment] for segment in moving], pc.PT_CLIP, True)
  return bool(c.Execute(pc.CT_INTERSECTION, pc.PFT_NONZERO, pc.PFT_NONZERO))


def classify(fixed, other, paths, shell, samples):
  blocked = []
  disputed = 0
  # Center offsets in nm are exact integer multiples of 2.5 millimeters.
  for k in range(0, len(samples), 48):
    moves = samples[k : k + 48]
    copies = np.repeat(other, len(moves))
    coords, owner = sh.get_coordinates(copies, return_index=True)
    copies = sh.set_coordinates(copies, coords + moves[owner] / 1e6)
    a = sh.dwithin(fixed, copies, GEOS_MM)
    b = np.array([interference(shell, paths, int(x), int(y)) for x, y in moves], dtype=bool)
    diff = a != b
    if diff.any():
      require(np.all(~a | b) and np.all(sh.dwithin(fixed, copies[diff], LIMIT_MM)), "distance_backend_disagreement")
      disputed += int(diff.sum())
    blocked.extend((a | b).tolist())
  return np.array(blocked, dtype=bool), disputed


def compress(mask, dx0, dy0):
  # A row may have several separated forbidden spans. Combine only identical consecutive rows.
  runs = []
  for j, bits in enumerate(bitrows(mask)):
    if not bits:
      continue
    spans = [x + dx0 for pair in lines.spans(bits) for x in pair]
    pos = j + dy0
    if runs and runs[-1][1] + 1 == pos and runs[-1][2:] == spans:
      runs[-1][1] = pos
    else:
      runs.append([pos, pos, *spans])
  return runs


def project(faces, rows):
  h = len(rows)
  w = max(int(v, 16).bit_length() for v in rows)
  require(1 <= w <= 132 and 1 <= h <= 132, "unsupported_frame")
  mask = np.array([[(int(r, 16) >> i) & 1 for i in range(w)] for r in rows], dtype=bool)
  inner, inset = bounds(faces, mask)
  fixed = sh.GeometryCollection(faces)
  sh.prepare(fixed)
  paths, shell = outline(faces)
  moves = []
  layers = []
  total = 0
  for q in range(4):
    rotated = np.rot90(mask, -q)
    s, r = rotated.shape
    high = correlation(mask, rotated)
    certain = correlation(inner, np.rot90(inner, -q))
    require(np.all(~certain | high), "raster_conflict")
    y, x = np.nonzero(high & ~certain)
    total += len(y)
    require(total <= MAX_COMPARISONS, "frontier_limit")
    samples = np.column_stack(((x + 1 - r) * 2 + r - w, (y + 1 - s) * 2 + s - h)) * 2_500_000
    other = rotate(fixed, q * 90, origin=(0, 0))
    blocked, margin = classify(fixed, other, paths, shell, samples)
    exact = certain.copy()
    exact[y, x] = blocked
    runs = compress(exact, 1 - r, 1 - s)
    moves.append(runs)
    layers.append(
      dict(
        broad=int(high.sum()),
        coincident=int(certain.sum()),
        tested=len(y),
        blocked=int(exact.sum()),
        released=int((high & ~exact).sum()),
        near=margin,
        exclusions=fingerprint(runs),
      )
    )
    paths = [[[-b, a] for a, b in path] for path in paths]
  facts = dict(frame=[w, h], inset_um=inset, forbidden=moves)
  return facts, dict(orientations=layers, record=fingerprint(facts), mask=fingerprint(list(rows)), tested=total)
