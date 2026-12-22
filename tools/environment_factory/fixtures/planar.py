"""Admit a bounded planar aperture field, never a bounding box, a sheet frame or a presumed solid."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory

import ezdxf
import numpy as np
from scipy.spatial.distance import pdist
import shapely as geos
from shapely.geometry import LineString, Polygon

from fixture_paths import Outside, require, digest

PITCH = 19.05
SNAP = 0.001
SAG = 0.004
LIMIT = 64 * 1024**2
GRAPHICS = {"DIMENSION", "MTEXT", "TEXT", "LEADER", "MULTILEADER", "POINT"}
LINEAR = {"LINE", "ARC", "CIRCLE", "POLYLINE", "LWPOLYLINE"}
CURVED = {"SPLINE", "ELLIPSE"}
MAX_EDGES = 100000
MAX_VERTICES = 1200000


@dataclass
class Panel:
  face: Polygon
  centers: np.ndarray
  scale: float
  pitch: float
  dimensions: tuple[float, float]
  origin: np.ndarray
  units: str
  votes: int

  def geometry(self):
    return dict(
      apertures=len(self.centers),
      pitch_um=round(self.pitch * 1000),
      span_um=[round(v * self.scale * 1000) for v in self.dimensions],
      datum=[round(float(v) * 1000) for v in self.origin],
      unit_case=self.units,
      votes=self.votes,
      projection=digest(self.face.wkb),
      scaled_ppb=round(self.scale * 10**9),
    )

  def local(self, coords):
    return (coords - self.origin) * self.scale

  def source(self, coords):
    return coords / self.scale + self.origin


@dataclass
class Drawing:
  panels: list[Panel]
  lines: list
  forbidden: list
  report: dict


def plane(points):
  points = list(points)
  require(0 < len(points) <= 20000, "path_size")
  require(
    all(isfinite(p.x) and isfinite(p.y) and max(abs(p.x), abs(p.y)) <= 10**6 and abs(p.z) < 1e-7 for p in points),
    "non_planar_or_outside_coordinate_limits",
  )
  return [(p.x, p.y) for p in points]


def segments(item, precision):
  kind = item.dxftype()
  require(abs(item.dxf.get("thickness", 0)) < 1e-9 if item.dxf.is_supported("thickness") else True, "swept_geometry")
  if kind in ("POLYLINE", "LWPOLYLINE"):
    require(len(item) <= 20000 and not item.has_width, "band_or_oversized_polyline")
    if kind == "POLYLINE":
      require(item.is_2d_polyline, "non_planar_polyline")
    children = list(item.virtual_entities())
    require(len(children) == len(item) - int(not item.is_closed), "incomplete_polyline")
    for sub in children:
      yield from segments(sub, precision)
  elif kind == "LINE":
    yield plane((item.dxf.start, item.dxf.end))
  elif kind in {"ARC", "CIRCLE"}:
    require(0 < item.dxf.radius <= 50000, "unsupported_radius")
    yield plane(item.flattening(precision))
  else:
    raise Outside("unsupported_path")


def shadow(entity):
  # Do not use splines or ellipses to close the stock. Exclude a conservative envelope around each.
  if entity.dxftype() == "SPLINE":
    require(len(entity.control_points) > 0 and all(0 < v < 1e8 for v in entity.weights), "uncertified_spline")
    pts = plane(ezdxf.math.Vec3(v) for v in entity.control_points)
    x, y = zip(*pts, strict=True)
    bounds = (min(x), min(y), max(x), max(y))
  else:
    center = entity.dxf.center
    radius = entity.dxf.major_axis.magnitude * max(1, entity.dxf.ratio)
    require(0 < radius < 50000 and abs(center.z) < 1e-7 and abs(entity.dxf.major_axis.z) < 1e-7, "nonplanar_ellipse")
    bounds = (center.x - radius, center.y - radius, center.x + radius, center.y + radius)
  a, b, c, d = bounds
  return geos.box(a - SNAP, b - SNAP, c + SNAP, d + SNAP)


def drawing(raw):
  require(0 < len(raw) <= LIMIT and b"SECTION" in raw[:32768] and b"ENTITIES" in raw, "not_text_dxf")
  require(raw.rstrip().endswith(b"EOF"), "incomplete_drawing")
  with TemporaryDirectory() as directory:
    f = Path(directory) / "source.dxf"
    f.write_bytes(raw)
    try:
      result = ezdxf.readfile(f)
    except (ezdxf.DXFError, ValueError, UnicodeError, OSError) as exc:
      raise Outside("unreadable_dxf") from exc
  require(not any(bool(b.block.dxf.flags & 12) for b in result.blocks), "external_block")
  require(len(result.modelspace()) <= 30000, "entity_budget")
  return result


def paths(dxf, precision):
  lines = []
  exclusion = []
  count = 0
  kinds = Counter()
  for entry in dxf.modelspace():
    kind = entry.dxftype()
    kinds[kind] += 1
    if kind in GRAPHICS:
      continue
    if kind in CURVED:
      exclusion.append(shadow(entry))
      continue
    require(kind in LINEAR, "unsupported_entity_" + kind)
    for seq in segments(entry, precision):
      count += len(seq)
      require(count <= MAX_VERTICES and len(lines) < MAX_EDGES, "complexity_limit")
      require(len(seq) >= 2, "empty_edge")
      # Only the two ends are quantised. Never add joining lines or silently buffer invalid rings.
      for n in (0, -1):
        seq[n] = tuple(round(round(q, 9), 3) for q in seq[n])
      curve = LineString(seq)
      require(curve.length > 1e-9, "zero_length_edge")
      lines.append(curve)
  require(lines, "empty_model")
  return lines, exclusion, dict(kinds)


def window(ring):
  if not 177 <= geos.area(geos.Polygon(ring)) <= 238:
    return None
  shape = Polygon(ring)
  if not shape.is_valid:
    return None
  # GEOS can emit an intermediate floating warning for axis-parallel edges. Validate the result explicitly.
  with np.errstate(divide="ignore", invalid="ignore"):
    corners = geos.oriented_envelope(shape)
  if not isinstance(corners, Polygon) or not corners.is_valid or not isfinite(corners.area):
    return None
  xy = np.asarray(corners.exterior.coords)[:4]
  sizes = np.linalg.norm(xy[:2] - xy[1:3], axis=1)
  if not (
    min(sizes) >= 13.5 and max(sizes) <= 15.2 and max(sizes) / min(sizes) <= 1.035 and shape.area >= 0.94 * corners.area
  ):
    return None
  return np.mean(xy, axis=0)


def identify(face, insunits):
  x, y, u, v = face.bounds
  width = u - x
  height = v - y
  if not (
    50 <= width <= 650
    and 50 <= height <= 400
    and 0.2 < face.area / (width * height) < 0.82
    and 10 <= len(face.interiors) <= 500
  ):
    return None
  points = [p for r in face.interiors if (p := window(r)) is not None]
  if len(points) < 10:
    return None
  centers = np.asarray(points)
  span = np.ptp(centers, axis=0)
  if span[0] < width * 0.5 or span[1] < height * 0.45:
    return None
  require(face.is_valid and face.exterior.is_simple, "invalid_perforated_face")
  gaps = pdist(centers)
  nearest = gaps[(18.85 < gaps) & (gaps < 19.25)]
  require(len(nearest) >= len(centers) * 0.42 and min(gaps) > 13.4, "unconfirmed_array_pitch")
  votes = Counter(round(float(v), 2) for v in nearest)
  pitch, support = max(votes.items(), key=lambda kv: (kv[1], -abs(kv[0] - PITCH), kv[0]))
  require(support >= max(6, len(centers) * 0.28), "weak_pitch_cluster")
  # INSUNITS is a unit indication. No inch header is ever silently changed into mm.
  require(insunits in (1, 4), "ambiguous_unit_metadata")
  case = "declared_mm" if insunits == 4 else "pitch_study_only"
  factor = 1.0 if insunits == 4 else PITCH / pitch
  origin = np.array([(x + u) * 0.5, (y + v) * 0.5])
  # Coordinates of nominally coplanar rows can differ by a few ulps after translation.
  quantized = np.rint((centers - origin) * 1e5).astype(np.int64)
  order = np.lexsort((quantized[:, 1], quantized[:, 0]))
  return Panel(face, centers[order], factor, pitch, (width, height), origin, case, support)


def extract(raw, precision=SAG):
  dxf = drawing(raw)
  units = dxf.header.get("$INSUNITS")
  lines, exclusion, entities = paths(dxf, precision)
  faces, cuts, dangles, invalid = geos.polygonize_full(lines)
  panels = [p for poly in faces.geoms if (p := identify(poly, units)) is not None]
  require(len(panels) > 0, "no_certified_perforated_face")
  require(len(panels) <= 3, "too_many_views")
  panels.sort(key=lambda p: (-len(p.centers), *p.origin))
  a = panels[0]
  require(
    all(
      max(abs(x - y) for x, y in zip(a.dimensions, t.dimensions, strict=True)) < 0.12
      and abs(t.pitch - a.pitch) < 0.012
      and t.face.disjoint(a.face)
      for t in panels[1:]
    ),
    "unregistered_multiple_parts",
  )
  report = dict(
    source=digest(raw),
    insunits=units,
    entities=entities,
    edges=len(lines),
    envelopes=len(exclusion),
    faces=len(faces.geoms),
    cut=len(cuts.geoms),
    dangling=len(dangles.geoms),
    invalid=len(invalid.geoms),
    sag_nm=round(precision * 1e6),
    snap_nm=round(SNAP * 1e6),
    views=[p.geometry() for p in panels],
  )
  return Drawing(panels, lines, exclusion, report)
