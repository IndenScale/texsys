"""From native, plotted and independently decoded outlines to a conservative masked solid for planar layout."""

from __future__ import annotations
from math import ceil, isclose
from pathlib import Path
import sys

import numpy as np
import pyclipper
import shapely as sh

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "flatstock"), str(HERE)]
import contours as cf  # noqa:E402
from flat_paths import Outside, digest, fingerprint, require  # noqa:E402

CELL = 5
SHELL = 1.1
TOL = 0.05


def topology(rings, scale):
  require(1 <= len(rings) <= 1001 and sum(map(len, rings)) <= 60000, "unbounded_rings")
  require(
    all(
      len(r) >= 3 and all(len(v) == 2 and all(type(a) is int and abs(a) <= 2200000000 for a in v) for v in r)
      for r in rings
    ),
    "wrong_coordinates",
  )
  poly = sh.Polygon(rings[0], rings[1:])
  require(
    poly.is_valid and not poly.is_empty and poly.area > 0 and poly.minimum_clearance > 0, "invalid_native_topology"
  )
  require(all(q.is_simple and q.is_ring and poly.exterior.disjoint(q) for q in poly.interiors), "invalid_cutout")
  # Clipper separately reassembles all rings with orientation-independent odd parity.
  engine = pyclipper.Pyclipper()
  engine.AddPaths(rings, pyclipper.PT_SUBJECT, True)
  tree = engine.Execute2(pyclipper.CT_UNION, pyclipper.PFT_EVENODD, pyclipper.PFT_EVENODD)
  require(
    len(tree.Childs) == 1
    and len(tree.Childs[0].Childs) == len(rings) - 1
    and all(not h.Childs for h in tree.Childs[0].Childs),
    "clipper_topology_disagrees",
  )
  expected = abs(pyclipper.Area(tree.Childs[0].Contour)) - sum(
    abs(pyclipper.Area(c.Contour)) for c in tree.Childs[0].Childs
  )
  require(isclose(poly.area, expected, abs_tol=1e-8, rel_tol=1e-10), "clipper_area_disagrees")
  return sh.transform(poly, lambda x: x * np.array([scale, -scale]))


def as_shape(polygon):
  parts = [sh.Polygon(h) for h in polygon.interiors]
  return cf.Shape(
    polygon,
    parts,
    sh.bounds(parts),
    dict(holes=len(parts), area_um2=round(polygon.area * 1e6), boundary=digest(polygon.wkb)),
  )


def projected(edges, n_holes):
  origin = np.array([0.0, 0.0])
  if n_holes:
    return cf.project(edges, origin, cf.GRID)
  require(len(edges) > 0 and np.isfinite(sh.total_bounds(edges)).all(), "missing_edge")
  # The original fixture scanner requires holes. A single blank uses the same snap and forbids every unused edge.
  coords, owner = sh.get_coordinates(edges, return_index=True)
  boundary = np.diff(owner) != 0
  endpoints = np.r_[True, boundary] | np.r_[boundary, True]
  coords[endpoints] = np.rint(np.round(coords[endpoints] / cf.GRID, 6)) * cf.GRID
  lines = sh.set_coordinates(edges.copy(), coords)
  require(np.all(sh.length(lines) > 1e-6) and np.all(sh.is_simple(lines)), "degenerate_or_self_crossing_trace")
  result, *rest = sh.polygonize_full(lines)
  require(len(result.geoms) == 1 and all(v.is_empty for v in rest), "open_or_multiple_stock")
  face = result.geoms[0]
  require(
    face.is_valid and not face.interiors and abs(sum(sh.length(lines)) - face.length) < 1e-5, "invalid_dxf_topology"
  )
  return as_shape(face)


def compare(a, b, tol):
  if a.holes:
    return cf.check_shapes(a, b, tol)[1]
  require(not b.holes, "missing_cutout")
  gap = sh.hausdorff_distance(a.face.exterior, b.face.exterior, densify=0.25)
  delta = float(max(abs(np.array(a.face.bounds) - np.array(b.face.bounds))))
  loss = a.face.symmetric_difference(b.face).area
  require(delta <= tol and gap <= tol and loss <= (a.face.length + b.face.length) * tol / 2, "outline_mismatch")
  return dict(max_box_nm=ceil(delta * 1e6), max_sampled_nm=ceil(gap * 1e6), xor_um2=ceil(loss * 1e6))


def exact_cover(faces, grid, xc, yc):
  # Only the region bounded by the largest exterior is allowed here. A cutout cannot be used as stock.
  h, w = grid.shape
  rows = []
  for i, row in enumerate(grid):
    changes = np.flatnonzero(np.diff(np.r_[False, row, False]))
    for left, right in changes.reshape(-1, 2):
      rows.append(sh.box(xc + left * CELL, yc + i * CELL, xc + right * CELL, yc + (i + 1) * CELL))
  # Integer translations relative to a common origin are used in every interval above.
  cover = sh.union_all(rows)
  require(
    cover.is_valid and cover.area > 0 and abs(cover.area - CELL**2 * int(grid.sum())) < 1e-5, "mask_area_disagrees"
  )
  require(all(cover.covers(p) for p in faces), "missed_material")
  measured = min(sh.distance(v, cover.boundary) for v in faces)
  require(measured >= SHELL - 1e-7, "insufficient_coverage_margin")
  return measured


def encoded(mask):
  # A bit per occupied cell, least significant bit on the left. Hex avoids JSON integer truncation.
  return [format(sum(1 << int(k) for k in np.flatnonzero(row)), "x") for row in mask]


def envelope(faces):
  full = [sh.Polygon(p.exterior) for p in faces]
  x0, y0, x1, y1 = sh.total_bounds(full)
  dx = x1 - x0
  dy = y1 - y0
  require(5 <= min(dx, dy) and max(dx, dy) <= 650, "outside_stock_size")
  nx, ny = [ceil((v + 2 * (SHELL + 0.10)) / CELL) for v in (dx, dy)]
  x, y = (x0 + x1 - CELL * nx) / 2, (y0 + y1 - CELL * ny) / 2
  yy, xx = np.indices((ny, nx))
  bins = sh.box(x + CELL * xx, y + CELL * yy, x + CELL * (xx + 1), y + CELL * (yy + 1))
  mark = np.zeros((ny, nx), dtype=bool)
  for p in full:
    sh.prepare(p)
    mark |= sh.dwithin(p, bins, SHELL)
  require(np.all(mark.any(axis=0)) and np.all(mark.any(axis=1)), "empty_mask_axis")
  margin = exact_cover(full, mark, x, y)
  h, w, rows, angle = min((r.shape[0], r.shape[1], encoded(r), i) for i in range(4) for r in [np.rot90(mark, -i)])
  meta = dict(
    origin_nm=[round(x * 1e6), round(y * 1e6)],
    quarter_ccw=angle,
    occupied=int(mark.sum()),
    verified_shell_nm=int(margin * 1e6),
    area_um2=[round(p.area * 1e6) for p in full],
    span_um=[round(dx * 1e3), round(dy * 1e3)],
  )
  return dict(pitch_mm=CELL, cols=w, rows=rows), meta


def compute(item, raw):
  require(item["status"] == "pass" and item["projected"] == digest(raw), "unwitnessed_projection")
  require(0 < item["error_nm"] <= 50000, "native_precision_unknown")
  native = topology([item["outer"], *item["holes"]], 1e-6)
  require(isclose(item["area_mm2"], native.area, abs_tol=0.00001, rel_tol=1e-8), "native_area_disagrees")
  doc = cf.P.drawing(raw)
  require(doc.header.get("$INSUNITS") in (None, 4) and doc.header.get("$MEASUREMENT") == 1, "conflicting_plot_units")
  entities = cf.transformed(doc)
  n = len(item["holes"])
  primary = projected(cf.curves(entities, 1, cf.FINE), n)
  alternate = projected(cf.alternative(raw, 1), n)
  assembly = as_shape(native)
  checks = {
    "plot": compare(assembly, primary, TOL),
    "second": compare(assembly, alternate, TOL),
    "readers": compare(primary, alternate, TOL),
  }
  faces = [assembly.face, primary.face, alternate.face]
  layout, evidence = envelope(faces)
  return layout, dict(
    holes=n, comparisons=checks, views=[digest(p.wkb) for p in faces], features=evidence, contract=fingerprint(layout)
  )


def inspect(item, raw):
  try:
    bounds, trace = compute(item, raw)
    return dict(status="pass", facts=bounds, audit=trace)
  except Outside as exc:
    return dict(status="indeterminate", reason=str(exc))
