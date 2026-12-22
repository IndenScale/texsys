"""Cross-read a simple, planar, single-piece cut drawing using independent DXF importers.

This recognizes closed projected openings only. An open line is not evidence for a hole.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from math import ceil, floor
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import shapely as sh
from scipy.optimize import linear_sum_assignment

from flat_paths import lab, require, Outside, digest, fingerprint

P = lab.planar
GRID = 0.002
COARSE = 0.003
FINE = 0.00075
READERS = 0.05
MAX_VERTICES = 300000
MAX_ENTITIES = 8000
MAX_HOLES = 220
G_OPTIONS = {
  "DXF_INLINE_BLOCKS": "TRUE",
  "DXF_MERGE_BLOCK_GEOMETRIES": "FALSE",
  "DXF_CLOSED_LINE_AS_POLYGON": "FALSE",
  "OGR_ARC_STEPSIZE": "1",
  "DXF_FEATURE_LIMIT_PER_BLOCK": str(MAX_ENTITIES),
}


@dataclass
class Shape:
  face: object
  holes: list
  bounds: np.ndarray
  metrics: dict


def transformed(doc):
  budget = [MAX_ENTITIES]

  def skipped(entity, reason):
    raise Outside("unsupported_block_transform")

  def expand(items, trail):
    for e in items:
      budget[0] -= 1
      require(budget[0] >= 0, "block_expansion_limit")
      require(not e.dxf.get("invisible", 0), "hidden_edge")
      layer = doc.layers.get(e.dxf.layer) if e.dxf.layer in doc.layers else None
      require(layer is not None and not layer.is_frozen() and not layer.is_off(), "hidden_or_missing_layer")
      t = e.dxftype()
      if t == "INSERT":
        name = e.dxf.name.casefold()
        require(len(trail) < 6 and name not in trail and e.block() is not None, "unbounded_or_missing_block")
        require(e.mcount == 1 and not e.attribs and not e.has_extension_dict, "array_attributes_or_clipping")
        require(
          abs(abs(e.dxf.xscale) - abs(e.dxf.yscale)) < 1e-9 and 1e-4 <= abs(e.dxf.xscale) <= 1e4,
          "non_uniform_block_scale",
        )
        require(abs(e.dxf.insert.z) < 1e-8 and abs(e.dxf.extrusion.z - 1) < 1e-8, "block_off_plane")
        yield from expand(e.virtual_entities(skipped_entity_callback=skipped), (*trail, name))
      else:
        require(t in P.LINEAR | P.CURVED, "unsupported_entity_" + t)
        yield e

  return list(expand(doc.modelspace(), ()))


def curves(entities, scale, precision):
  result = []
  vertices = 0
  for e in entities:
    if e.dxftype() in P.CURVED:
      P.shadow(e)
      sequences = (P.plane(e.flattening(precision / scale, segments=5)),)
    else:
      sequences = P.segments(e, precision / scale)
    for seq in sequences:
      vertices += len(seq)
      require(vertices <= MAX_VERTICES and len(seq) >= 2, "vertex_limit")
      edge = sh.LineString(np.asarray(seq) * scale)
      require(edge.length > 0.000001, "zero_length_edge")
      result.append(edge)
  require(result, "empty_stock")
  return np.asarray(result)


def alternative(raw, scale):
  import pyogrio as ogr
  from pyogrio.raw import read

  prev = {k: ogr.get_gdal_config_option(k) for k in G_OPTIONS}
  try:
    with TemporaryDirectory() as tmp:
      name = Path(tmp) / "raw.dxf"
      name.write_bytes(raw)
      ogr.set_gdal_config_options(G_OPTIONS)
      meta, _, features, fields = read(name, layer="entities")
      require(
        ogr.read_info(name, layer="entities")["driver"] == "DXF" and 0 < len(features) <= MAX_ENTITIES,
        "alternate_driver_or_count",
      )
      paper = fields[list(meta["fields"]).index("PaperSpace")]
      data = sh.from_wkb(features[np.isnan(paper) | (paper == 0)])
  finally:
    ogr.set_gdal_config_options(prev)
  require(len(data) > 0 and np.all(sh.get_type_id(data) == 1) and not np.any(sh.is_empty(data)), "alternate_incomplete")
  pts = sh.get_coordinates(data, include_z=True)
  require(
    len(pts) <= MAX_VERTICES and np.all(np.isnan(pts[:, 2]) | (np.abs(pts[:, 2]) < 1e-7)),
    "alternate_3d_or_vertex_limit",
  )
  require(np.isfinite(pts[:, :2]).all() and np.all(np.abs(pts[:, :2]) <= 1e6), "alternate_coordinate")
  return sh.transform(sh.force_2d(data), lambda x: x * scale)


def project(lines, origin, grid):
  # Anchor on the drawing, not a world-coordinate grid. Preserve all interior curve samples.
  local = sh.transform(lines, lambda x: x - origin)
  ext = sh.total_bounds(local)
  dx, dy = ext[2:] - ext[:2]
  require(5 <= min(dx, dy) and max(dx, dy) <= 650, "outside_flat_stock_size")
  # Preserve single entities which are already closed. Quantise only shared endpoints.
  coords, owners = sh.get_coordinates(local, return_index=True)
  endpoints = np.concatenate([np.array([True]), np.diff(owners) != 0])
  terminals = np.concatenate([np.diff(owners) != 0, np.array([True])])
  ids = terminals | endpoints
  coords[ids] = np.rint(np.round(coords[ids] / grid, 6)) * grid
  normalized = sh.set_coordinates(local.copy(), coords)
  require(
    np.all(sh.length(normalized) > 1e-6) and np.all(sh.is_simple(normalized)), "degenerate_or_self_crossing_trace"
  )
  faces, cuts, tails, invalid = sh.polygonize_full(normalized)
  require(cuts.is_empty and tails.is_empty and invalid.is_empty, "unclosed_or_unused_edge")
  polys = list(faces.geoms)
  require(2 <= len(polys) <= MAX_HOLES + 1, "missing_or_excess_openings")
  require(all(x.is_valid and not x.is_empty for x in polys), "invalid_topology")
  best = max(polys, key=lambda v: len(v.interiors))
  require(
    len(best.interiors) == len(polys) - 1 and all(not v.interiors for v in polys if v is not best),
    "nested_or_multiple_stock",
  )
  holes = [sh.Polygon(r) for r in best.interiors]
  require(all(q.area > 0.01 for q in holes), "unresolved_aperture")
  # A repeated cut, a hidden second piece or non-boundary line must not disappear in polygonization.
  lengths = sh.length(normalized)
  require(abs(float(lengths.sum()) - best.length) < 1e-5, "overlapping_cut_edges")
  require(abs(sh.Polygon(best.exterior).area - best.area - sum(h.area for h in holes)) < 1e-5, "area_conservation")
  require(best.minimum_clearance > 1e-7, "degenerate_topology")
  stats = dict(
    span_um=[round(float(v) * 1000) for v in (dx, dy)],
    holes=len(holes),
    net_area_um2=round(best.area * 1e6),
    edge_um=round(best.length * 1000),
    contours=digest(best.wkb),
  )
  return Shape(best, holes, sh.bounds(holes), stats)


def check_shapes(ref, other, tolerance):
  require(len(ref.holes) == len(other.holes), "aperture_count_disagreement")
  a = np.asarray(ref.face.bounds)
  b = np.asarray(other.face.bounds)
  residual = float(np.max(np.abs(a - b)))
  require(residual <= tolerance, "stock_bounds_disagree")
  loss = np.max(np.abs(ref.bounds[:, None, :] - other.bounds[None, :, :]), axis=2)
  i, j = linear_sum_assignment(loss)
  require(np.array_equal(i, np.arange(len(ref.holes))) and np.all(loss[i, j] <= tolerance), "aperture_bounds_disagree")
  require(np.all((loss <= tolerance).sum(axis=1) == 1), "ambiguous_aperture")
  # Compare complete assigned rings in both directions, not only total extents.
  boundary = sh.hausdorff_distance(ref.face.exterior, other.face.exterior)
  aperture = np.asarray(sh.hausdorff_distance([r.exterior for r in ref.holes], [other.holes[k].exterior for k in j]))
  gap = float(max(np.max(aperture), boundary))
  require(np.all(np.isfinite(aperture)) and np.isfinite(boundary) and gap <= tolerance, "contour_distance_disagreement")
  area = ref.face.symmetric_difference(other.face).area
  require(area <= (ref.face.length + other.face.length) * tolerance * 0.5, "contour_area_disagreement")
  return other.bounds[j], dict(
    max_box_nm=ceil(max(residual, np.max(loss[i, j])) * 1e6), max_sampled_nm=ceil(gap * 1e6), xor_um2=ceil(area * 1e6)
  )


def hulls(boxes):
  all_boxes = np.stack(boxes)
  lo = all_boxes[:, :, :2].min(axis=0)
  hi = all_boxes[:, :, 2:].max(axis=0)

  # Enclose every observed projection on a 0.01 mm grid. Reserve an additional margin in the optical model.
  def low(z):
    return int(floor(round(float(z) * 100, 6))) * 10

  def high(z):
    return int(ceil(round(float(z) * 100, 6))) * 10

  return sorted([low(x), low(y), high(a), high(b)] for (x, y), (a, b) in zip(lo, hi, strict=True))


def observe(raw):
  doc = P.drawing(raw)
  units = doc.header.get("$INSUNITS")
  require(units in (1, 4), "no_explicit_unit")
  scale = 25.4 if units == 1 else 1.0
  entities = transformed(doc)
  primary = curves(entities, scale, COARSE)
  bounds = sh.total_bounds(primary)
  origin = (bounds[:2] + bounds[2:]) / 2
  observed = project(primary, origin, GRID)
  fine = project(curves(entities, scale, FINE), origin, GRID)
  B, precision = check_shapes(observed, fine, 0.012)
  alt = project(alternative(raw, scale), origin, GRID)
  C, alignment = check_shapes(observed, alt, READERS)
  boxes = hulls((observed.bounds, B, C))
  values = dict(units=units, span_um=observed.metrics["span_um"], boxes=boxes)
  audit = dict(
    source=digest(raw),
    facts=fingerprint(values),
    origin_um=[round(float(x) * 1000) for x in origin],
    scale_ppm=round(scale * 1e6),
    types=dict(Counter(e.dxftype() for e in entities)),
    ezdxf=observed.metrics,
    refined=fine.metrics,
    ogr=alt.metrics,
    precision=precision,
    alignment=alignment,
  )
  return values, audit
