"""Parametric steel-frame industrial/data-center hall SimReady OpenUSD Shell generator and verifier.

Produces a multi-layer OpenUSD SimReady asset package with watertight structural steel
meshes (H-columns, sloped H-rafters, haunch/splice plates, anchor bolts, crane runway
girders & rails, C-purlins, wall girts, CHS tie struts, X-bracing, corrugated metal roof
and wall cladding with real cutouts for doors/daylight/MEP sleeves), UsdShade PBR
materials, UsdPhysics static colliders, AIF properties, hall-level ConnectionPoints,
Pynite 3D P-Delta structural + ISO 834 fire verification, IFC4X3 export with EXPRESS
validation, and real piece-count / SKU BOM derived directly from generated entities.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import hashlib
import math
from pathlib import Path
import re
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from Pynite import FEModel3D
from pxr import Gf, Sdf, Usd, UsdGeom, UsdPhysics, UsdShade, Vt

from texsys.evidence import canonical_digest, file_digest, write_json
from texsys_structure.projection_checks import finding, merge_projection, projection_result, verify_ifc_projection
from texsys.formal import _load_json
from texsys.simready_adapter import inspect_simready_usd
from texsys_structure.shell import _ec3_ky, _iso834_protected_steel_temp

STEEL_DENSITY_KG_M3 = 7850.0
CONCRETE_DENSITY_KG_M3 = 2400.0
ALUMINUM_ZINC_SHEET_KG_M2 = 12.5
INSULATED_WALL_PANEL_KG_M2 = 18.0


@dataclass(frozen=True)
class SteelSection:
  """Doubly symmetric H/I steel section in meters."""

  name: str
  depth_m: float
  width_m: float
  web_m: float
  flange_m: float

  @property
  def area_m2(self) -> float:
    return 2.0 * self.width_m * self.flange_m + self.web_m * (self.depth_m - 2.0 * self.flange_m)

  @property
  def ix_m4(self) -> float:
    hw = self.depth_m - 2.0 * self.flange_m
    return (self.width_m * (self.depth_m ** 3 - hw ** 3) + self.web_m * (hw ** 3)) / 12.0

  @property
  def iy_m4(self) -> float:
    hw = self.depth_m - 2.0 * self.flange_m
    return (2.0 * self.flange_m * (self.width_m ** 3) + hw * (self.web_m ** 3)) / 12.0

  @property
  def wx_m3(self) -> float:
    return self.ix_m4 / (self.depth_m / 2.0)

  @property
  def j_m4(self) -> float:
    hw = self.depth_m - 2.0 * self.flange_m
    return (2.0 * self.width_m * (self.flange_m ** 3) + hw * (self.web_m ** 3)) / 3.0

  @property
  def perimeter_m(self) -> float:
    return 2.0 * self.depth_m + 4.0 * self.width_m - 2.0 * self.web_m

  @property
  def section_factor_per_m(self) -> float:
    return self.perimeter_m / max(self.area_m2, 1e-9)

  def profile_2d(self) -> list[tuple[float, float]]:
    """Counter-clockwise 12-vertex H-section polygon in local (u=width, v=depth)."""
    hw = self.width_m / 2.0
    hd = self.depth_m / 2.0
    tw = self.web_m / 2.0
    tf = self.flange_m
    return [
      (-hw, -hd),
      (hw, -hd),
      (hw, -hd + tf),
      (tw, -hd + tf),
      (tw, hd - tf),
      (hw, hd - tf),
      (hw, hd),
      (-hw, hd),
      (-hw, hd - tf),
      (-tw, hd - tf),
      (-tw, -hd + tf),
      (-hw, -hd + tf),
    ]


@dataclass(frozen=True)
class CChannelSection:
  """Cold-formed lipped C-channel purlin/girt section in meters."""

  name: str
  depth_m: float
  flange_m: float
  lip_m: float
  thickness_m: float

  @property
  def area_m2(self) -> float:
    return self.thickness_m * (self.depth_m + 2.0 * self.flange_m + 2.0 * self.lip_m - 4.0 * self.thickness_m)

  @property
  def ix_m4(self) -> float:
    t = self.thickness_m
    h = self.depth_m
    b = self.flange_m
    c = self.lip_m
    i_web = t * (h ** 3) / 12.0
    i_flanges = 2.0 * (b * (t ** 3) / 12.0 + b * t * ((h / 2.0 - t / 2.0) ** 2))
    i_lips = 2.0 * (t * (c ** 3) / 12.0 + t * c * ((h / 2.0 - c / 2.0) ** 2))
    return i_web + i_flanges + i_lips

  @property
  def wx_m3(self) -> float:
    return self.ix_m4 / (self.depth_m / 2.0)

  def profile_2d(self) -> list[tuple[float, float]]:
    """Counter-clockwise closed C-channel polygon in local (u=flange, v=depth)."""
    t = self.thickness_m
    b = self.flange_m
    hd = self.depth_m / 2.0
    lip = min(self.lip_m, self.depth_m * 0.35)
    return [
      (-b / 2.0, -hd),
      (b / 2.0, -hd),
      (b / 2.0, -hd + lip),
      (b / 2.0 - t, -hd + lip),
      (b / 2.0 - t, -hd + t),
      (-b / 2.0 + t, -hd + t),
      (-b / 2.0 + t, hd - t),
      (b / 2.0 - t, hd - t),
      (b / 2.0 - t, hd - lip),
      (b / 2.0, hd - lip),
      (b / 2.0, hd),
      (-b / 2.0, hd),
    ]


@dataclass
class MeshData:
  """Watertight triangulated 3D mesh with UVs and metadata."""

  points: list[tuple[float, float, float]]
  indices: list[int]  # triangles (3 ints per face)
  uvs: list[tuple[float, float]]  # faceVarying UVs (1 per face vertex)


@dataclass(frozen=True)
class PartRecord:
  """Single fabricated / field-assembled physical element for BOM and IFC projection."""

  part_id: str
  sku: str
  name: str
  category: str
  ifc_class: str
  material_key: str
  prim_path: str
  payload: str  # "external" | "internal"
  quantity: int
  unit: str
  mass_kg: float
  volume_m3: float
  is_fastener: bool
  collider: bool
  aabb_min: tuple[float, float, float]
  aabb_max: tuple[float, float, float]


@dataclass(frozen=True)
class ConnectionPointSpec:
  """Standardized SimReady hall-level physical interface point."""

  name: str
  connection_type: str
  position_m: tuple[float, float, float]
  normal: tuple[float, float, float]
  attrs: dict[str, Any]


# ---------------------------------------------------------------------------
# Pure Python Watertight Procedural 3D Mesh Builders
# ---------------------------------------------------------------------------

def _v_sub(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
  return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _v_add(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
  return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _v_scale(a: tuple[float, float, float], s: float) -> tuple[float, float, float]:
  return (a[0] * s, a[1] * s, a[2] * s)


def _v_dot(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
  return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _v_cross(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
  return (
    a[1] * b[2] - a[2] * b[1],
    a[2] * b[0] - a[0] * b[2],
    a[0] * b[1] - a[1] * b[0],
  )


def _v_norm(a: tuple[float, float, float]) -> tuple[float, float, float]:
  ln = math.sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2])
  if ln <= 1e-12:
    return (0.0, 0.0, 1.0)
  return (a[0] / ln, a[1] / ln, a[2] / ln)


def _polygon_area_2d(poly: list[tuple[float, float]]) -> float:
  area = 0.0
  n = len(poly)
  for i in range(n):
    x0, y0 = poly[i]
    x1, y1 = poly[(i + 1) % n]
    area += x0 * y1 - x1 * y0
  return 0.5 * area


def _point_in_tri_2d(
  p: tuple[float, float],
  a: tuple[float, float],
  b: tuple[float, float],
  c: tuple[float, float],
) -> bool:
  def _sign(p1: tuple[float, float], p2: tuple[float, float], p3: tuple[float, float]) -> float:
    return (p1[0] - p3[0]) * (p2[1] - p3[1]) - (p2[0] - p3[0]) * (p1[1] - p3[1])

  d1 = _sign(p, a, b)
  d2 = _sign(p, b, c)
  d3 = _sign(p, c, a)
  has_neg = (d1 < -1e-12) or (d2 < -1e-12) or (d3 < -1e-12)
  has_pos = (d1 > 1e-12) or (d2 > 1e-12) or (d3 > 1e-12)
  return not (has_neg and has_pos)


def _ear_clip_2d(poly: list[tuple[float, float]]) -> list[tuple[int, int, int]]:
  """Ear-clipping triangulation of a simple CCW 2D polygon."""
  n = len(poly)
  if n < 3:
    return []
  idx = list(range(n))
  if _polygon_area_2d(poly) < 0.0:
    idx.reverse()
  tris: list[tuple[int, int, int]] = []
  guard = 0
  while len(idx) > 3 and guard < n * n:
    guard += 1
    ear_found = False
    m = len(idx)
    for k in range(m):
      i_prev = idx[(k - 1) % m]
      i_curr = idx[k]
      i_next = idx[(k + 1) % m]
      a, b, c = poly[i_prev], poly[i_curr], poly[i_next]
      cross = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
      if cross <= 1e-12:
        continue
      contains_other = False
      for other in idx:
        if other in (i_prev, i_curr, i_next):
          continue
        if _point_in_tri_2d(poly[other], a, b, c):
          contains_other = True
          break
      if not contains_other:
        tris.append((i_prev, i_curr, i_next))
        idx.pop(k)
        ear_found = True
        break
    if not ear_found:
      break
  if len(idx) == 3:
    tris.append((idx[0], idx[1], idx[2]))
  return tris


def _compute_box_uvs(
  points: list[tuple[float, float, float]],
  indices: list[int],
) -> list[tuple[float, float]]:
  """Tri-planar UV projection per triangle for crisp PBR material mapping."""
  uvs: list[tuple[float, float]] = []
  for i in range(0, len(indices), 3):
    p0, p1, p2 = points[indices[i]], points[indices[i + 1]], points[indices[i + 2]]
    n = _v_cross(_v_sub(p1, p0), _v_sub(p2, p0))
    ax, ay, az = abs(n[0]), abs(n[1]), abs(n[2])
    for p in (p0, p1, p2):
      if az >= ax and az >= ay:
        uvs.append((p[0], p[1]))
      elif ax >= ay and ax >= az:
        uvs.append((p[1], p[2]))
      else:
        uvs.append((p[0], p[2]))
  return uvs


def _extrude_profile_segment(
  profile_2d: list[tuple[float, float]],
  p0: tuple[float, float, float],
  p1: tuple[float, float, float],
  u_axis_hint: tuple[float, float, float],
) -> MeshData:
  """Extrude a closed CCW 2D profile (u, v) cleanly from p0 to p1 as a watertight mesh."""
  poly = list(profile_2d)
  if _polygon_area_2d(poly) < 0.0:
    poly.reverse()

  w_axis = _v_norm(_v_sub(p1, p0))
  # Orthogonalize u_axis against w_axis
  dot_uw = _v_dot(u_axis_hint, w_axis)
  u_raw = _v_sub(u_axis_hint, _v_scale(w_axis, dot_uw))
  if math.sqrt(_v_dot(u_raw, u_raw)) < 1e-6:
    fallback = (1.0, 0.0, 0.0) if abs(w_axis[0]) < 0.9 else (0.0, 1.0, 0.0)
    u_raw = _v_sub(fallback, _v_scale(w_axis, _v_dot(fallback, w_axis)))
  u_axis = _v_norm(u_raw)
  v_axis = _v_norm(_v_cross(w_axis, u_axis))  # right-handed: u x v = w

  n = len(poly)
  pts: list[tuple[float, float, float]] = []
  for u, v in poly:
    offset = _v_add(_v_scale(u_axis, u), _v_scale(v_axis, v))
    pts.append(_v_add(p0, offset))
  for u, v in poly:
    offset = _v_add(_v_scale(u_axis, u), _v_scale(v_axis, v))
    pts.append(_v_add(p1, offset))

  tris = _ear_clip_2d(poly)
  indices: list[int] = []
  # Start cap (outward normal = -w -> reverse winding)
  for a, b, c in tris:
    indices.extend([a, c, b])
  # End cap (outward normal = +w -> keep CCW winding)
  for a, b, c in tris:
    indices.extend([n + a, n + b, n + c])
  # Side quads (each edge i -> j extruded along +w has outward normal = edge x (-w))
  for i in range(n):
    j = (i + 1) % n
    indices.extend([i, j, n + j])
    indices.extend([i, n + j, n + i])

  return MeshData(points=pts, indices=indices, uvs=_compute_box_uvs(pts, indices))


def _make_box_mesh(
  origin: tuple[float, float, float],
  size: tuple[float, float, float],
) -> MeshData:
  x0, y0, z0 = origin
  dx, dy, dz = size
  rect = [(-dx / 2.0, -dy / 2.0), (dx / 2.0, -dy / 2.0), (dx / 2.0, dy / 2.0), (-dx / 2.0, dy / 2.0)]
  return _extrude_profile_segment(
    rect,
    (x0 + dx / 2.0, y0 + dy / 2.0, z0),
    (x0 + dx / 2.0, y0 + dy / 2.0, z0 + dz),
    (1.0, 0.0, 0.0),
  )


def _make_regular_polygon_profile(radius_m: float, sides: int = 12) -> list[tuple[float, float]]:
  return [
    (radius_m * math.cos(2.0 * math.pi * i / sides), radius_m * math.sin(2.0 * math.pi * i / sides))
    for i in range(sides)
  ]


def _make_corrugated_sheet_mesh(
  origin: tuple[float, float, float],
  u_dir: tuple[float, float, float],
  v_dir: tuple[float, float, float],
  length_u: float,
  length_v: float,
  *,
  thickness_m: float = 0.018,
  rib_pitch_m: float = 0.25,
  rib_height_m: float = 0.032,
) -> MeshData:
  """Generate a watertight corrugated trapezoidal sheet panel extruded along v_dir.

  Corrugation ribs vary along ``u_dir`` and run continuously along ``v_dir``.
  """
  u_axis = _v_norm(u_dir)
  v_axis = _v_norm(v_dir)
  # Build 2D trapezoidal corrugated profile in (u, n) plane, then extrude along v_dir!
  # Because u x n = -v, use (u, -n) or extrude along v_dir with u_axis_hint = u_axis:
  # With w = v_axis, u = u_axis -> v_local = w x u = v_axis x u_axis = -n_axis.
  # So local +v_local points toward -n_axis; invert sign so ribs protrude along +n_axis.
  pitch = max(0.15, rib_pitch_m)
  n_waves = max(1, int(round(length_u / pitch)))
  actual_pitch = length_u / n_waves

  top_pts: list[tuple[float, float]] = []
  for k in range(n_waves):
    u0 = k * actual_pitch
    # Trapezoidal wave: trough -> slope up -> crest -> slope down -> trough
    segs = [
      (u0 + 0.00 * actual_pitch, 0.0),
      (u0 + 0.20 * actual_pitch, 0.0),
      (u0 + 0.32 * actual_pitch, rib_height_m),
      (u0 + 0.68 * actual_pitch, rib_height_m),
      (u0 + 0.80 * actual_pitch, 0.0),
    ]
    top_pts.extend(segs)
  top_pts.append((length_u, 0.0))

  # Closed corrugated polygon: top surface forward, bottom surface backward offset by -thickness
  # Map (u, h) -> (u, -h) so ribs protrude along +n_axis (since local v_local = -n_axis)
  poly_top = [(u, -(h + thickness_m)) for u, h in top_pts]
  poly_bot = [(u, -h) for u, h in reversed(top_pts)]
  poly = poly_top + poly_bot
  p0 = origin
  p1 = _v_add(origin, _v_scale(v_axis, length_v))
  return _extrude_profile_segment(poly, p0, p1, u_axis)


def _merge_meshes(meshes: list[MeshData]) -> MeshData:
  pts: list[tuple[float, float, float]] = []
  idx: list[int] = []
  uvs: list[tuple[float, float]] = []
  for m in meshes:
    offset = len(pts)
    pts.extend(m.points)
    idx.extend(i + offset for i in m.indices)
    uvs.extend(m.uvs)
  return MeshData(points=pts, indices=idx, uvs=uvs)


def _mesh_volume_and_watertight(mesh: MeshData) -> tuple[float, bool, tuple[float, float, float], tuple[float, float, float]]:
  """Compute signed volume, verify closed 2-manifold edge pairing, and compute AABB."""
  pts = mesh.points
  idx = mesh.indices
  if not pts or len(idx) < 12 or len(idx) % 3 != 0:
    return 0.0, False, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)

  signed_vol6 = 0.0
  edge_counts: dict[tuple[int, int], int] = defaultdict(int)
  for k in range(0, len(idx), 3):
    i0, i1, i2 = idx[k], idx[k + 1], idx[k + 2]
    a, b, c = pts[i0], pts[i1], pts[i2]
    signed_vol6 += _v_dot(a, _v_cross(b, c))
    edge_counts[(i0, i1)] += 1
    edge_counts[(i1, i2)] += 1
    edge_counts[(i2, i0)] += 1

  # Check every directed edge has an exact opposite directed edge (2-manifold closed)
  watertight = all(edge_counts.get((v, u), 0) == cnt for (u, v), cnt in edge_counts.items())
  vol = signed_vol6 / 6.0
  xs = [p[0] for p in pts]
  ys = [p[1] for p in pts]
  zs = [p[2] for p in pts]
  return vol, (watertight and vol > 0.0), (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))


# ---------------------------------------------------------------------------
# 2D Rectangle Subtraction (Clean Wall Cutouts for Doors / Windows / Sleeves)
# ---------------------------------------------------------------------------

def _subtract_rects_2d(
  base: tuple[float, float, float, float],
  holes: list[tuple[float, float, float, float]],
) -> list[tuple[float, float, float, float]]:
  """Subtract axis-aligned 2D hole rectangles (u0, u1, z0, z1) from base rectangle."""
  rects = [base]
  for hu0, hu1, hz0, hz1 in holes:
    next_rects: list[tuple[float, float, float, float]] = []
    for u0, u1, z0, z1 in rects:
      iu0, iu1 = max(u0, hu0), min(u1, hu1)
      iz0, iz1 = max(z0, hz0), min(z1, hz1)
      if iu1 - iu0 <= 1e-4 or iz1 - iz0 <= 1e-4:
        next_rects.append((u0, u1, z0, z1))
        continue
      if iu0 - u0 > 1e-4:
        next_rects.append((u0, iu0, z0, z1))
      if u1 - iu1 > 1e-4:
        next_rects.append((iu1, u1, z0, z1))
      if iz0 - z0 > 1e-4:
        next_rects.append((iu0, iu1, z0, iz0))
      if z1 - iz1 > 1e-4:
        next_rects.append((iu0, iu1, iz1, z1))
    rects = next_rects
  return rects


def _subtract_intervals_1d(
  base: tuple[float, float],
  cuts: list[tuple[float, float]],
) -> list[tuple[float, float]]:
  segs = [base]
  for c0, c1 in cuts:
    nxt: list[tuple[float, float]] = []
    for a, b in segs:
      ia, ib = max(a, c0), min(b, c1)
      if ib - ia <= 1e-4:
        nxt.append((a, b))
        continue
      if ia - a > 1e-4:
        nxt.append((a, ia))
      if b - ib > 1e-4:
        nxt.append((ib, b))
    segs = nxt
  return segs


# ---------------------------------------------------------------------------
# Spec Validation
# ---------------------------------------------------------------------------

def _is_num(v: Any) -> bool:
  return type(v) in (int, float) and math.isfinite(float(v))


def _req_pos(obj: dict[str, Any], key: str, path: str, unresolved: list[dict[str, Any]]) -> float | None:
  if key not in obj or obj[key] is None:
    unresolved.append({"reason": "missing-parameter", "target": f"{path}.{key}", "message": f"Missing {path}.{key}."})
    return None
  if not _is_num(obj[key]) or float(obj[key]) <= 0.0:
    unresolved.append({"reason": "invalid-parameter", "target": f"{path}.{key}", "message": f"{path}.{key} must be > 0."})
    return None
  return float(obj[key])


def _req_nonneg(obj: dict[str, Any], key: str, path: str, unresolved: list[dict[str, Any]]) -> float | None:
  if key not in obj or obj[key] is None:
    unresolved.append({"reason": "missing-parameter", "target": f"{path}.{key}", "message": f"Missing {path}.{key}."})
    return None
  if not _is_num(obj[key]) or float(obj[key]) < 0.0:
    unresolved.append({"reason": "invalid-parameter", "target": f"{path}.{key}", "message": f"{path}.{key} must be >= 0."})
    return None
  return float(obj[key])


def _parse_h_section(obj: dict[str, Any], path: str, unresolved: list[dict[str, Any]]) -> SteelSection | None:
  if not isinstance(obj, dict):
    unresolved.append({"reason": "missing-section", "target": path, "message": f"Missing section object {path}."})
    return None
  d = _req_pos(obj, "depth_mm", path, unresolved)
  w = _req_pos(obj, "width_mm", path, unresolved)
  tw = _req_pos(obj, "web_mm", path, unresolved)
  tf = _req_pos(obj, "flange_mm", path, unresolved)
  if None in (d, w, tw, tf):
    return None
  assert d is not None and w is not None and tw is not None and tf is not None
  if tw >= w or 2.0 * tf >= d:
    unresolved.append({"reason": "invalid-section", "target": path, "message": f"{path}: web/flange exceed section envelope."})
    return None
  name = str(obj.get("name") or f"H{int(d)}x{int(w)}x{int(tw)}x{int(tf)}")
  return SteelSection(name=name, depth_m=d / 1000.0, width_m=w / 1000.0, web_m=tw / 1000.0, flange_m=tf / 1000.0)


def _parse_c_section(obj: dict[str, Any], path: str, unresolved: list[dict[str, Any]]) -> CChannelSection | None:
  if not isinstance(obj, dict):
    unresolved.append({"reason": "missing-section", "target": path, "message": f"Missing C-section {path}."})
    return None
  d = _req_pos(obj, "depth_mm", path, unresolved)
  fl = _req_pos(obj, "flange_mm", path, unresolved)
  lip = _req_pos(obj, "lip_mm", path, unresolved)
  t = _req_pos(obj, "thickness_mm", path, unresolved)
  if None in (d, fl, lip, t):
    return None
  assert d is not None and fl is not None and lip is not None and t is not None
  if 2.0 * t >= d or 2.0 * t >= fl:
    unresolved.append({"reason": "invalid-section", "target": path, "message": f"{path}: wall thickness exceeds envelope."})
    return None
  name = str(obj.get("name") or f"C{int(d)}x{int(fl)}x{int(lip)}x{t:g}")
  return CChannelSection(name=name, depth_m=d / 1000.0, flange_m=fl / 1000.0, lip_m=lip / 1000.0, thickness_m=t / 1000.0)


# ---------------------------------------------------------------------------
# Pynite 3D Portal Frame + Purlin + Crane + ISO 834 Fire Structural Verifier
# ---------------------------------------------------------------------------

def verify_portal_equilibrium(data: dict[str, Any]) -> dict[str, Any]:
  """Recompute SLS vertical equilibrium from independent load takeoff and unrounded nodal reactions."""
  rule = "HALL-STEEL-003"
  target = "portal_frame"
  row = {"rule": rule, "domain": "STEEL-HALL", "target": target}
  report = {"status": "indeterminate", "violations": [], "unresolved": [], "error_pct": None}
  try:
    reactions, loads = data["reactions_kn"], data["gravity_kn"]
    if (data["combination"] != "SLS_GRAV" or set(reactions) != {"N_LB", "N_RB"}
        or set(loads) != {"roof_dead", "roof_live_or_snow", "mep", "columns", "rafters"}
        or any(type(v) not in (float, int) or not math.isfinite(v) for v in [*reactions.values(), *loads.values()])
        or any(v < 0 for v in loads.values()) or sum(loads.values()) <= 0):
      raise ValueError
  except (KeyError, TypeError, ValueError, AttributeError):
    report["unresolved"].append({**row, "reason": "missing-portal-equilibrium-basis",
                                 "message": "SLS_GRAV requires both signed base reactions and the complete gravity takeoff."})
    return report
  load, reaction = math.fsum(loads.values()), math.fsum(reactions.values())
  residual = reaction - load
  error = abs(residual) / load * 100
  report.update(status="pass", applied_kn=load, reaction_kn=reaction, residual_kn=residual, error_pct=error,
                input_digest=canonical_digest(data))
  if error >= 1.0:
    report["status"] = "fail"
    report["violations"].append({**row, "message": f"Vertical equilibrium error {error:.6g}% >= 1.0%."})
  return report


def _solve_portal_frame_pynite(
  *,
  span_m: float,
  bay_spacing_m: float,
  eave_height_m: float,
  roof_slope: float,
  col: SteelSection,
  raf: SteelSection,
  e_gpa: float,
  fy_mpa: float,
  dead_kpa: float,
  live_kpa: float,
  snow_kpa: float,
  wind_kpa: float,
  mep_point_kn: float,
  mep_points_per_frame: int,
  fire_coat_mm: float,
  fire_lambda_w_mk: float,
  fire_hours: float,
  rafter_defl_ratio: float,
) -> dict[str, Any]:
  """Solve a full double-pitch 2D/3D portal frame bay using Pynite FEModel3D with P-Delta."""
  e_kpa = e_gpa * 1e6  # kN/m^2
  g_kpa = e_kpa / (2.0 * (1.0 + 0.3))
  z_ridge = eave_height_m + (span_m / 2.0) * roof_slope
  half_span = span_m / 2.0
  rafter_len = math.hypot(half_span, z_ridge - eave_height_m)

  # Distributed line loads on rafters (kN/m) — project vertically onto sloped member
  # Note: Pynite member distributed load in global FY (vertical) applies per unit member length;
  # scale by cos(theta) so total vertical load equals kPa * bay_spacing_m * horizontal_span!
  cos_th = half_span / rafter_len
  q_dead_member = dead_kpa * bay_spacing_m * cos_th
  q_live_member = max(live_kpa, snow_kpa) * bay_spacing_m * cos_th
  q_wind_col = wind_kpa * bay_spacing_m

  # Add equivalent MEP hanging load onto rafters as dead/superimposed gravity load
  total_mep_frame_kn = mep_point_kn * mep_points_per_frame
  q_mep_member = total_mep_frame_kn / (2.0 * rafter_len)

  m = FEModel3D()
  m.add_material("Q355B", E=e_kpa, G=g_kpa, nu=0.3, rho=STEEL_DENSITY_KG_M3 * 9.80665 / 1000.0)
  # Use Pynite X = horizontal span, Y = vertical elevation, Z = out-of-plane
  m.add_node("N_LB", 0.0, 0.0, 0.0)
  m.add_node("N_LT", 0.0, eave_height_m, 0.0)
  m.add_node("N_RD", half_span, z_ridge, 0.0)
  m.add_node("N_RT", span_m, eave_height_m, 0.0)
  m.add_node("N_RB", span_m, 0.0, 0.0)

  # Fixed column bases (industrial portal with crane/rigid base plates)
  for nid in ("N_LB", "N_RB"):
    m.def_support(nid, support_DX=True, support_DY=True, support_DZ=True, support_RX=True, support_RY=True, support_RZ=True)
  # Out-of-plane lateral restraint at eaves and ridge from eave/ridge struts & bracing
  for nid in ("N_LT", "N_RD", "N_RT"):
    m.def_support(nid, support_DZ=True, support_RX=True, support_RY=True)

  # In Pynite local member axes for XY-plane frames: Iz resists in-plane bending about Z!
  m.add_section("COL", A=col.area_m2, Iy=col.iy_m4, Iz=col.ix_m4, J=col.j_m4)
  m.add_section("RAF", A=raf.area_m2, Iy=raf.iy_m4, Iz=raf.ix_m4, J=raf.j_m4)

  m.add_member("M_CL", "N_LB", "N_LT", "Q355B", "COL")
  m.add_member("M_RL", "N_LT", "N_RD", "Q355B", "RAF")
  m.add_member("M_RR", "N_RD", "N_RT", "Q355B", "RAF")
  m.add_member("M_CR", "N_RB", "N_RT", "Q355B", "COL")

  # Self-weight of steel frame (kN/m)
  sw_col = col.area_m2 * STEEL_DENSITY_KG_M3 * 9.80665 / 1000.0
  sw_raf = raf.area_m2 * STEEL_DENSITY_KG_M3 * 9.80665 / 1000.0

  for mid in ("M_RL", "M_RR"):
    m.add_member_dist_load(mid, "FY", -(q_dead_member + q_mep_member + sw_raf), -(q_dead_member + q_mep_member + sw_raf), case="D")
    m.add_member_dist_load(mid, "FY", -q_live_member, -q_live_member, case="L")
  for mid in ("M_CL", "M_CR"):
    m.add_member_dist_load(mid, "FY", -sw_col, -sw_col, case="D")
  # Lateral wind on windward column (0.8 pressure) + leeward suction (0.5)
  m.add_member_dist_load("M_CL", "FX", 0.8 * q_wind_col, 0.8 * q_wind_col, case="W")
  m.add_member_dist_load("M_CR", "FX", 0.5 * q_wind_col, 0.5 * q_wind_col, case="W")

  m.add_load_combo("ULS_GRAV", {"D": 1.3, "L": 1.5})
  m.add_load_combo("ULS_WIND", {"D": 1.2, "L": 0.7, "W": 1.4})
  m.add_load_combo("SLS_GRAV", {"D": 1.0, "L": 1.0})
  m.add_load_combo("SLS_WIND", {"D": 1.0, "W": 1.0})
  m.add_load_combo("FIRE", {"D": 1.0, "L": 0.5})

  m.analyze_PDelta()

  def _max_member_util(mnames: tuple[str, ...], sec: SteelSection, combo: str, fy_eff_mpa: float) -> tuple[float, float, float]:
    max_util = 0.0
    max_m = 0.0
    max_n = 0.0
    for name in mnames:
      mem = m.members[name]
      m_abs = max(abs(mem.max_moment("Mz", combo)), abs(mem.min_moment("Mz", combo)))
      n_abs = max(abs(mem.max_axial(combo)), abs(mem.min_axial(combo)))
      sigma_mpa = (n_abs * 1e-3) / sec.area_m2 + (m_abs * 1e-3) / sec.wx_m3
      util = sigma_mpa / max(fy_eff_mpa, 1e-6)
      max_util = max(max_util, util)
      max_m = max(max_m, m_abs)
      max_n = max(max_n, n_abs)
    return max_util, max_m, max_n

  # Design yield strength f = fy / gamma_R (GB 50017 ~ 1.12)
  fd_mpa = fy_mpa / 1.12
  col_u_grav, col_m_grav, col_n_grav = _max_member_util(("M_CL", "M_CR"), col, "ULS_GRAV", fd_mpa)
  col_u_wind, col_m_wind, col_n_wind = _max_member_util(("M_CL", "M_CR"), col, "ULS_WIND", fd_mpa)
  raf_u_grav, raf_m_grav, raf_n_grav = _max_member_util(("M_RL", "M_RR"), raf, "ULS_GRAV", fd_mpa)
  raf_u_wind, raf_m_wind, raf_n_wind = _max_member_util(("M_RL", "M_RR"), raf, "ULS_WIND", fd_mpa)

  col_util = max(col_u_grav, col_u_wind)
  raf_util = max(raf_u_grav, raf_u_wind)

  # SLS deflections
  ridge_dy_mm = abs(m.nodes["N_RD"].DY["SLS_GRAV"]) * 1000.0
  eave_dx_mm = max(abs(m.nodes["N_LT"].DX["SLS_WIND"]), abs(m.nodes["N_RT"].DX["SLS_WIND"])) * 1000.0
  rafter_defl_limit_mm = (span_m * 1000.0) / rafter_defl_ratio
  col_drift_limit_mm = (eave_height_m * 1000.0) / 180.0

  # Independent takeoff on horizontal projected area. No reuse of the FE element line loads.
  steel_kn_m3 = STEEL_DENSITY_KG_M3 * 9.80665 / 1000
  equilibrium_input = {
    "combination": "SLS_GRAV",
    "gravity_kn": {
      "roof_dead": span_m * bay_spacing_m * dead_kpa,
      "roof_live_or_snow": span_m * bay_spacing_m * max(live_kpa, snow_kpa),
      "mep": mep_point_kn * mep_points_per_frame,
      "columns": 2 * eave_height_m * col.area_m2 * steel_kn_m3,
      "rafters": span_m * math.hypot(1, roof_slope) * raf.area_m2 * steel_kn_m3,
    },
    "reactions_kn": {},
  }
  for support in ("N_LB", "N_RB"):
    reaction = m.nodes[support].RxnFY.get("SLS_GRAV")
    if reaction is not None and math.isfinite(reaction):
      equilibrium_input["reactions_kn"][support] = float(reaction)
  equilibrium = verify_portal_equilibrium(equilibrium_input)

  # ISO 834 protected steel fire temperature & EN 1993-1-2 strength reduction
  governing_apv = max(col.section_factor_per_m, raf.section_factor_per_m)
  steel_temp_c = _iso834_protected_steel_temp(
    duration_hours=fire_hours,
    ap_v_per_m=governing_apv,
    dp_mm=fire_coat_mm,
    lambda_p_w_mk=fire_lambda_w_mk,
  )
  ky = _ec3_ky(steel_temp_c)
  fy_fire_mpa = fy_mpa * ky
  col_u_fire, _, _ = _max_member_util(("M_CL", "M_CR"), col, "FIRE", max(fy_fire_mpa, 1e-6))
  raf_u_fire, _, _ = _max_member_util(("M_RL", "M_RR"), raf, "FIRE", max(fy_fire_mpa, 1e-6))
  fire_util = max(col_u_fire, raf_u_fire)

  return {
    "solver": "PyniteFEA-FEModel3D-PDelta",
    "column_uls_utilization": round(float(col_util), 4),
    "column_max_moment_kn_m": round(float(max(col_m_grav, col_m_wind)), 2),
    "column_max_axial_kn": round(float(max(col_n_grav, col_n_wind)), 2),
    "rafter_uls_utilization": round(float(raf_util), 4),
    "rafter_max_moment_kn_m": round(float(max(raf_m_grav, raf_m_wind)), 2),
    "rafter_max_axial_kn": round(float(max(raf_n_grav, raf_n_wind)), 2),
    "ridge_sls_deflection_mm": round(float(ridge_dy_mm), 2),
    "rafter_defl_limit_mm": round(float(rafter_defl_limit_mm), 2),
    "eave_sls_drift_mm": round(float(eave_dx_mm), 2),
    "column_drift_limit_mm": round(float(col_drift_limit_mm), 2),
    "equilibrium_input": equilibrium_input,
    "equilibrium": equilibrium,
    "equilibrium_applied_kn": equilibrium.get("applied_kn"),
    "equilibrium_reaction_kn": equilibrium.get("reaction_kn"),
    "equilibrium_error_pct": equilibrium["error_pct"],
    "equilibrium_conserved": equilibrium["status"] == "pass",
    "fire_duration_hours": float(fire_hours),
    "fire_steel_temp_c": round(float(steel_temp_c), 1),
    "fire_ky": round(float(ky), 4),
    "fire_utilization": round(float(fire_util), 4),
  }


# ---------------------------------------------------------------------------
# Procedural Full Steel Hall Assembly (Watertight Meshes + BOM Ledger + CPs)
# ---------------------------------------------------------------------------

def _roof_z(y: float, span_m: float, eave_h: float, slope: float) -> float:
  return eave_h + (span_m / 2.0 - abs(y - span_m / 2.0)) * slope


def _prim_token(raw: str) -> str:
  cleaned = re.sub(r"[^A-Za-z0-9_]", "_", raw)
  if not cleaned or not re.match(r"^[A-Za-z_]", cleaned):
    cleaned = f"P_{cleaned}"
  return cleaned


def _define_usd_mesh(stage: Usd.Stage, path: str, mesh: MeshData, mat_path: str | None = None) -> UsdGeom.Mesh:
  prim = UsdGeom.Mesh.Define(stage, path)
  prim.CreatePointsAttr(Vt.Vec3fArray([Gf.Vec3f(*p) for p in mesh.points]))
  n_tris = len(mesh.indices) // 3
  prim.CreateFaceVertexCountsAttr(Vt.IntArray([3] * n_tris))
  prim.CreateFaceVertexIndicesAttr(Vt.IntArray(mesh.indices))
  prim.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
  prim.CreateOrientationAttr(UsdGeom.Tokens.rightHanded)
  # Explicit crisp faceVarying normals for sharp architectural steel & corrugated edges in Omniverse/Blender
  face_normals: list[Gf.Vec3f] = []
  pts = mesh.points
  idx = mesh.indices
  for k in range(0, len(idx), 3):
    n = _v_norm(_v_cross(_v_sub(pts[idx[k + 1]], pts[idx[k]]), _v_sub(pts[idx[k + 2]], pts[idx[k]])))
    nf = Gf.Vec3f(n[0], n[1], n[2])
    face_normals.extend((nf, nf, nf))
  prim.CreateNormalsAttr(Vt.Vec3fArray(face_normals))
  prim.SetNormalsInterpolation(UsdGeom.Tokens.faceVarying)
  primvars_api = UsdGeom.PrimvarsAPI(prim)
  st = primvars_api.CreatePrimvar("st", Sdf.ValueTypeNames.TexCoord2fArray, UsdGeom.Tokens.faceVarying)
  st.Set(Vt.Vec2fArray([Gf.Vec2f(*uv) for uv in mesh.uvs]))
  if mat_path:
    UsdShade.MaterialBindingAPI.Apply(prim.GetPrim()).Bind(
      UsdShade.Material(stage.OverridePrim(mat_path))
    )
  return prim


MATERIAL_SPECS: dict[str, dict[str, Any]] = {
  "SteelPrimary": {"color": (0.24, 0.30, 0.36), "metallic": 0.55, "roughness": 0.42, "opacity": 1.0},
  "SteelFireproof": {"color": (0.64, 0.67, 0.70), "metallic": 0.08, "roughness": 0.78, "opacity": 1.0},
  "SteelGalvanized": {"color": (0.68, 0.72, 0.75), "metallic": 0.85, "roughness": 0.32, "opacity": 1.0},
  "SteelCraneYellow": {"color": (0.86, 0.64, 0.08), "metallic": 0.25, "roughness": 0.38, "opacity": 1.0},
  "SteelRailDark": {"color": (0.16, 0.17, 0.19), "metallic": 0.90, "roughness": 0.28, "opacity": 1.0},
  "SteelBoltDark": {"color": (0.12, 0.13, 0.15), "metallic": 0.85, "roughness": 0.35, "opacity": 1.0},
  "ConcreteSlab": {"color": (0.56, 0.57, 0.56), "metallic": 0.00, "roughness": 0.86, "opacity": 1.0},
  "ConcreteDado": {"color": (0.64, 0.65, 0.63), "metallic": 0.00, "roughness": 0.88, "opacity": 1.0},
  "CladdingWall": {"color": (0.28, 0.34, 0.40), "metallic": 0.45, "roughness": 0.46, "opacity": 1.0},
  "CladdingRoof": {"color": (0.72, 0.75, 0.78), "metallic": 0.72, "roughness": 0.36, "opacity": 1.0},
  "ParapetTrim": {"color": (0.16, 0.20, 0.25), "metallic": 0.50, "roughness": 0.40, "opacity": 1.0},
  "RollupDoor": {"color": (0.78, 0.80, 0.82), "metallic": 0.40, "roughness": 0.42, "opacity": 1.0},
  "DoorFrame": {"color": (0.18, 0.21, 0.24), "metallic": 0.55, "roughness": 0.45, "opacity": 1.0},
  "EgressDoor": {"color": (0.18, 0.34, 0.48), "metallic": 0.35, "roughness": 0.45, "opacity": 1.0},
  "DaylightPolycarb": {"color": (0.78, 0.89, 0.95), "metallic": 0.05, "roughness": 0.18, "opacity": 0.52},
  "LouverDark": {"color": (0.22, 0.25, 0.28), "metallic": 0.65, "roughness": 0.42, "opacity": 1.0},
  "MepSleeve": {"color": (0.14, 0.48, 0.68), "metallic": 0.70, "roughness": 0.34, "opacity": 1.0},
  "SafetyBollard": {"color": (0.90, 0.68, 0.06), "metallic": 0.20, "roughness": 0.36, "opacity": 1.0},
}


def _write_materials_layer(path: Path) -> None:
  stage = Usd.Stage.CreateInMemory()
  UsdGeom.SetStageMetersPerUnit(stage, 1.0)
  UsdGeom.SetStageUpAxis(stage, "Z")
  world = UsdGeom.Xform.Define(stage, "/World")
  stage.SetDefaultPrim(world.GetPrim())
  UsdGeom.Scope.Define(stage, "/World/Materials")

  for mat_name, spec in MATERIAL_SPECS.items():
    mat_path = f"/World/Materials/{mat_name}"
    mat = UsdShade.Material.Define(stage, mat_path)
    shader = UsdShade.Shader.Define(stage, f"{mat_path}/PreviewSurface")
    shader.CreateIdAttr("UsdPreviewSurface")
    shader.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*spec["color"]))
    shader.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(float(spec["metallic"]))
    shader.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(float(spec["roughness"]))
    shader.CreateInput("opacity", Sdf.ValueTypeNames.Float).Set(float(spec["opacity"]))
    mat.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), "surface")

  path.parent.mkdir(parents=True, exist_ok=True)
  path.write_text(stage.GetRootLayer().ExportToString(), encoding="utf-8")


def _write_connection_points_layer(path: Path, cps: list[ConnectionPointSpec]) -> None:
  stage = Usd.Stage.CreateInMemory()
  UsdGeom.SetStageMetersPerUnit(stage, 1.0)
  UsdGeom.SetStageUpAxis(stage, "Z")
  world = UsdGeom.Xform.Define(stage, "/World")
  stage.SetDefaultPrim(world.GetPrim())
  UsdGeom.Scope.Define(stage, "/World/ConnectionPoints")

  for cp in cps:
    cp_path = f"/World/ConnectionPoints/{_prim_token(cp.name)}"
    xf = UsdGeom.Xform.Define(stage, cp_path)
    xf.CreatePurposeAttr(UsdGeom.Tokens.guide)
    xf.AddTranslateOp().Set(Gf.Vec3d(*cp.position_m))
    prim = xf.GetPrim()
    prim.CreateAttribute("aif:connectionType", Sdf.ValueTypeNames.String, custom=True).Set(cp.connection_type)
    prim.CreateAttribute("texsys:normal", Sdf.ValueTypeNames.Double3, custom=True).Set(Gf.Vec3d(*cp.normal))
    for ak, av in cp.attrs.items():
      if isinstance(av, bool):
        prim.CreateAttribute(ak, Sdf.ValueTypeNames.Bool, custom=True).Set(av)
      elif isinstance(av, int):
        prim.CreateAttribute(ak, Sdf.ValueTypeNames.Int, custom=True).Set(av)
      elif isinstance(av, float):
        prim.CreateAttribute(ak, Sdf.ValueTypeNames.Float, custom=True).Set(av)
      else:
        prim.CreateAttribute(ak, Sdf.ValueTypeNames.String, custom=True).Set(str(av))

  path.parent.mkdir(parents=True, exist_ok=True)
  path.write_text(stage.GetRootLayer().ExportToString(), encoding="utf-8")


def _write_properties_layer(
  path: Path,
  *,
  manufacturer: str,
  model_number: str,
  version: str,
  dims_mm: tuple[float, float, float],
  total_weight_kg: float,
  aif_spec: dict[str, Any],
) -> None:
  stage = Usd.Stage.CreateInMemory()
  UsdGeom.SetStageMetersPerUnit(stage, 1.0)
  UsdGeom.SetStageUpAxis(stage, "Z")
  world = UsdGeom.Xform.Define(stage, "/World")
  w = world.GetPrim()
  stage.SetDefaultPrim(w)
  w.CreateAttribute("aif:core:manufacturer", Sdf.ValueTypeNames.String, custom=True).Set(manufacturer)
  w.CreateAttribute("aif:core:modelNumber", Sdf.ValueTypeNames.String, custom=True).Set(model_number)
  w.CreateAttribute("aif:core:assetClass", Sdf.ValueTypeNames.String, custom=True).Set("Industrial-Steel-Hall-Shell")
  w.CreateAttribute("aif:core:assetVersion", Sdf.ValueTypeNames.String, custom=True).Set(version)
  w.CreateAttribute("aif:core:overallGeometryDimensions", Sdf.ValueTypeNames.Float3, custom=True).Set(
    Gf.Vec3f(float(dims_mm[0]), float(dims_mm[1]), float(dims_mm[2]))
  )
  w.CreateAttribute("aif:core:weight", Sdf.ValueTypeNames.Float, custom=True).Set(float(round(total_weight_kg, 2)))

  for k, v in aif_spec.items():
    attr_name = f"aif:spec:{k}"
    if isinstance(v, bool):
      w.CreateAttribute(attr_name, Sdf.ValueTypeNames.Bool, custom=True).Set(v)
    elif isinstance(v, int):
      w.CreateAttribute(attr_name, Sdf.ValueTypeNames.Int, custom=True).Set(v)
    elif isinstance(v, float):
      w.CreateAttribute(attr_name, Sdf.ValueTypeNames.Float, custom=True).Set(v)
    else:
      w.CreateAttribute(attr_name, Sdf.ValueTypeNames.String, custom=True).Set(str(v))

  path.parent.mkdir(parents=True, exist_ok=True)
  path.write_text(stage.GetRootLayer().ExportToString(), encoding="utf-8")


def _write_physics_layer(path: Path, collider_prim_paths: list[str]) -> None:
  stage = Usd.Stage.CreateInMemory()
  UsdGeom.SetStageMetersPerUnit(stage, 1.0)
  UsdGeom.SetStageUpAxis(stage, "Z")
  world = stage.OverridePrim("/World")
  stage.SetDefaultPrim(world)
  scene = UsdPhysics.Scene.Define(stage, "/World/PhysicsScene")
  scene.CreateGravityDirectionAttr().Set(Gf.Vec3f(0.0, 0.0, -1.0))
  scene.CreateGravityMagnitudeAttr().Set(9.80665)

  for ppath in collider_prim_paths:
    prim = stage.OverridePrim(ppath)
    UsdPhysics.CollisionAPI.Apply(prim)
    mesh_col = UsdPhysics.MeshCollisionAPI.Apply(prim)
    mesh_col.CreateApproximationAttr().Set("none")

  path.parent.mkdir(parents=True, exist_ok=True)
  path.write_text(stage.GetRootLayer().ExportToString(), encoding="utf-8")


def _generate_hall_geometry(
  spec: dict[str, Any],
  col: SteelSection,
  raf: SteelSection,
  gable_post: SteelSection,
  crane_beam: SteelSection,
  purlin: CChannelSection,
  girt: CChannelSection,
) -> tuple[
  list[tuple[str, MeshData, str, str]],  # (prim_path, mesh, material_key, payload)
  list[PartRecord],
  list[ConnectionPointSpec],
  dict[str, Any],
]:
  """Procedurally construct every watertight 3D mesh, BOM part record, and ConnectionPoint."""
  geo = spec["geometry"]
  loads = spec["loads_and_fire"]
  span_m = float(geo["span_m"])
  bay_m = float(geo["bay_spacing_m"])
  bay_count = int(geo["bay_count"])
  length_m = bay_m * bay_count
  eave_h = float(geo["eave_height_m"])
  slope = float(geo["roof_slope"])
  ridge_h = eave_h + (span_m / 2.0) * slope
  parapet_h = float(geo.get("parapet_height_m", 0.55))
  slab_t = float(geo.get("slab_thickness_m", 0.25))
  dado_h = float(geo.get("wall_dado_height_m", 1.2))
  include_crane = bool(geo.get("include_crane_runway", True))
  crane_rail_h = float(geo.get("crane_rail_height_m", 6.8))
  mep_load_kn = float(loads.get("mep_hanging_load_kn_per_point", 15.0))

  openings_cfg = geo.get("openings") or {}
  rollup_doors = list(openings_cfg.get("rollup_doors") or [])
  egress_doors = list(openings_cfg.get("egress_doors") or [])
  mep_sleeves = list(openings_cfg.get("mep_sleeves") or [])
  louvers = list(openings_cfg.get("louvers") or [])
  daylight_cfg = openings_cfg.get("daylight_band") or {"enabled": True, "z_bottom_m": eave_h - 2.0, "height_m": 1.1}

  mesh_entries: list[tuple[str, MeshData, str, str]] = []
  parts: list[PartRecord] = []
  cps: list[ConnectionPointSpec] = []
  non_watertight: list[str] = []

  def _add_part(
    *,
    part_id: str,
    sku: str,
    name: str,
    category: str,
    ifc_class: str,
    material_key: str,
    prim_path: str,
    payload: str,
    mesh: MeshData,
    density_kg_m3: float | None = None,
    fixed_mass_kg: float | None = None,
    quantity: int = 1,
    unit: str = "件",
    is_fastener: bool = False,
    collider: bool = True,
  ) -> None:
    vol, ok, bb_min, bb_max = _mesh_volume_and_watertight(mesh)
    if not ok:
      non_watertight.append(prim_path)
    mass = fixed_mass_kg if fixed_mass_kg is not None else (max(vol, 0.0) * (density_kg_m3 or STEEL_DENSITY_KG_M3))
    mesh_entries.append((prim_path, mesh, material_key, payload))
    parts.append(PartRecord(
      part_id=part_id,
      sku=sku,
      name=name,
      category=category,
      ifc_class=ifc_class,
      material_key=material_key,
      prim_path=prim_path,
      payload=payload,
      quantity=quantity,
      unit=unit,
      mass_kg=round(mass, 3),
      volume_m3=round(vol, 6),
      is_fastener=is_fastener,
      collider=collider,
      aabb_min=bb_min,
      aabb_max=bb_max,
    ))

  # 1. Concrete Foundation Slab + Column Pedestals (External payload so base is always grounded)
  slab_pad = 0.75
  slab_mesh = _make_box_mesh((-slab_pad, -slab_pad, -slab_t), (length_m + 2 * slab_pad, span_m + 2 * slab_pad, slab_t))
  _add_part(
    part_id="RC_Floor_Slab",
    sku="RC-SLAB-C35-250",
    name=f"C35 工业地坪混凝土板 ({slab_t*1000:.0f} mm)",
    category="concrete",
    ifc_class="IfcSlab",
    material_key="ConcreteSlab",
    prim_path="/World/Envelope/Concrete/FloorSlab",
    payload="external",
    mesh=slab_mesh,
    density_kg_m3=CONCRETE_DENSITY_KG_M3,
    unit="块",
    collider=True,
  )

  # 2. Portal Steel Frames (Internal payload: real H-columns, base plates + bolts, sloped H-rafters, haunch/ridge plates)
  bp_t = 0.028
  bp_x = col.width_m + 0.16
  bp_y = col.depth_m + 0.16
  bolt_profile = _make_regular_polygon_profile(0.020, 6)  # M24 hex nut
  bolt_z_h = 0.045
  half_span = span_m / 2.0
  eave_raf_z = eave_h - raf.depth_m / 2.0
  ridge_raf_z = ridge_h - raf.depth_m / 2.0

  for i in range(bay_count + 1):
    x = i * bay_m
    for side_idx, (side_label, y_col, inward_y) in enumerate((("S", 0.0, 1.0), ("N", span_m, -1.0))):
      # Column pedestal pier below slab
      ped_mesh = _make_box_mesh((x - 0.45, y_col - 0.55, -0.85), (0.90, 1.10, 0.85 - slab_t))
      _add_part(
        part_id=f"PED_F{i}_{side_label}",
        sku="RC-PED-900x1100",
        name="C40 独立基础短柱",
        category="concrete",
        ifc_class="IfcFooting",
        material_key="ConcreteDado",
        prim_path=f"/World/Structure/Foundations/Pedestal_F{i}_{side_label}",
        payload="internal",
        mesh=ped_mesh,
        density_kg_m3=CONCRETE_DENSITY_KG_M3,
        collider=False,
      )
      # Steel Base Plate
      bp_mesh = _make_box_mesh((x - bp_x / 2.0, y_col - bp_y / 2.0, 0.0), (bp_x, bp_y, bp_t))
      _add_part(
        part_id=f"BP_F{i}_{side_label}",
        sku=f"STL-BP-{int(round(bp_x*1000))}x{int(round(bp_y*1000))}x{int(round(bp_t*1000))}",
        name=f"柱脚锚栓底板 ({int(round(bp_x*1000))}×{int(round(bp_y*1000))}×{int(round(bp_t*1000))} mm)",
        category="steel-connection",
        ifc_class="IfcPlate",
        material_key="SteelPrimary",
        prim_path=f"/World/Structure/PortalFrames/F{i}/BasePlate_{side_label}",
        payload="internal",
        mesh=bp_mesh,
        collider=False,
      )
      # 8×M24 Anchor Bolts on each base plate (merged per plate for clean USD hierarchy, qty=8 in BOM)
      bolt_meshes: list[MeshData] = []
      for bx in (-bp_x * 0.36, bp_x * 0.36):
        for by in (-bp_y * 0.38, -bp_y * 0.14, bp_y * 0.14, bp_y * 0.38):
          bolt_meshes.append(
            _extrude_profile_segment(
              bolt_profile,
              (x + bx, y_col + by, bp_t),
              (x + bx, y_col + by, bp_t + bolt_z_h),
              (1.0, 0.0, 0.0),
            )
          )
      _add_part(
        part_id=f"ABOLTS_F{i}_{side_label}",
        sku="FAST-ANCHOR-M24x600-8.8",
        name="M24×600 8.8级柱脚地脚螺栓副",
        category="fastener",
        ifc_class="IfcMechanicalFastener",
        material_key="SteelBoltDark",
        prim_path=f"/World/Structure/PortalFrames/F{i}/AnchorBolts_{side_label}",
        payload="internal",
        mesh=_merge_meshes(bolt_meshes),
        quantity=8,
        unit="套",
        is_fastener=True,
        collider=False,
      )
      # Real H-Section Portal Column (u_axis = X width, v_axis = Y depth!)
      col_mesh = _extrude_profile_segment(
        col.profile_2d(),
        (x, y_col, bp_t),
        (x, y_col, eave_h),
        (1.0, 0.0, 0.0),
      )
      _add_part(
        part_id=f"COL_F{i}_{side_label}",
        sku=f"STL-COL-{col.name}-L{int((eave_h - bp_t)*1000)}",
        name=f"Q355B 门刚钢柱 {col.name}",
        category="primary-steel",
        ifc_class="IfcColumn",
        material_key="SteelFireproof",
        prim_path=f"/World/Structure/PortalFrames/F{i}/Column_{side_label}",
        payload="internal",
        mesh=col_mesh,
        collider=True,
      )
      # Column-to-Rafter Knee End-Plate + High-Strength Bolt Assembly
      ep_t = 0.024
      ep_y = y_col + inward_y * (col.depth_m / 2.0 + ep_t / 2.0)
      ep_mesh = _make_box_mesh(
        (x - (raf.width_m + 0.04) / 2.0, ep_y - ep_t / 2.0, eave_h - raf.depth_m - 0.14),
        (raf.width_m + 0.04, ep_t, raf.depth_m + 0.14),
      )
      _add_part(
        part_id=f"KNEE_EP_F{i}_{side_label}",
        sku=f"STL-EP-KNEE-{int((raf.width_m+0.04)*1000)}x{int((raf.depth_m+0.14)*1000)}",
        name="门刚梁柱节点端板",
        category="steel-connection",
        ifc_class="IfcPlate",
        material_key="SteelPrimary",
        prim_path=f"/World/Structure/PortalFrames/F{i}/KneeEndPlate_{side_label}",
        payload="internal",
        mesh=ep_mesh,
        collider=False,
      )
      # Knee joint 10.9S M24 bolt group (12 bolts per knee)
      knee_bolts: list[MeshData] = []
      for bx in (-raf.width_m * 0.36, raf.width_m * 0.36):
        for bz in range(6):
          z_b = eave_h - raf.depth_m - 0.08 + bz * ((raf.depth_m + 0.04) / 5.0)
          knee_bolts.append(
            _extrude_profile_segment(
              bolt_profile,
              (x + bx, ep_y - 0.035, z_b),
              (x + bx, ep_y + 0.035, z_b),
              (1.0, 0.0, 0.0),
            )
          )
      _add_part(
        part_id=f"KNEE_BOLTS_F{i}_{side_label}",
        sku="FAST-HSB-M24-10.9S",
        name="10.9S M24 扭剪型高强螺栓副",
        category="fastener",
        ifc_class="IfcMechanicalFastener",
        material_key="SteelBoltDark",
        prim_path=f"/World/Structure/PortalFrames/F{i}/KneeBolts_{side_label}",
        payload="internal",
        mesh=_merge_meshes(knee_bolts),
        quantity=12,
        unit="套",
        is_fastener=True,
        collider=False,
      )

      # Crane Corbel Bracket on inner column face
      if include_crane:
        corbel_z = crane_rail_h - crane_beam.depth_m - 0.09
        corbel_len = 0.58
        cy0 = (y_col + col.depth_m / 2.0) if side_idx == 0 else (y_col - col.depth_m / 2.0 - corbel_len)
        corbel_mesh = _make_box_mesh((x - 0.14, cy0, corbel_z - 0.42), (0.28, corbel_len, 0.42))
        _add_part(
          part_id=f"CORBEL_F{i}_{side_label}",
          sku="STL-CORBEL-CRANE-580",
          name="吊车梁牛腿牛角支架",
          category="crane-steel",
          ifc_class="IfcMember",
          material_key="SteelPrimary",
          prim_path=f"/World/Structure/CraneRunway/Corbel_F{i}_{side_label}",
          payload="internal",
          mesh=corbel_mesh,
          collider=True,
        )

    # Sloped H-Rafters (South half + North half meeting cleanly at ridge splice)
    y_start_s = col.depth_m / 2.0 + 0.024
    y_end_n = span_m - col.depth_m / 2.0 - 0.024
    raf_s_mesh = _extrude_profile_segment(
      raf.profile_2d(),
      (x, y_start_s, eave_raf_z + y_start_s * slope),
      (x, half_span - 0.014, ridge_raf_z),
      (1.0, 0.0, 0.0),
    )
    _add_part(
      part_id=f"RAF_F{i}_S",
      sku=f"STL-RAF-{raf.name}-L{int(math.hypot(half_span, ridge_h - eave_h)*1000)}",
      name=f"Q355B 门刚坡屋面钢梁 {raf.name}",
      category="primary-steel",
      ifc_class="IfcBeam",
      material_key="SteelFireproof",
      prim_path=f"/World/Structure/PortalFrames/F{i}/Rafter_S",
      payload="internal",
      mesh=raf_s_mesh,
      collider=True,
    )
    raf_n_mesh = _extrude_profile_segment(
      raf.profile_2d(),
      (x, half_span + 0.014, ridge_raf_z),
      (x, y_end_n, eave_raf_z + (span_m - y_end_n) * slope),
      (1.0, 0.0, 0.0),
    )
    _add_part(
      part_id=f"RAF_F{i}_N",
      sku=f"STL-RAF-{raf.name}-L{int(math.hypot(half_span, ridge_h - eave_h)*1000)}",
      name=f"Q355B 门刚坡屋面钢梁 {raf.name}",
      category="primary-steel",
      ifc_class="IfcBeam",
      material_key="SteelFireproof",
      prim_path=f"/World/Structure/PortalFrames/F{i}/Rafter_N",
      payload="internal",
      mesh=raf_n_mesh,
      collider=True,
    )
    # Ridge Splice End-Plate
    ridge_sp = _make_box_mesh(
      (x - (raf.width_m + 0.04) / 2.0, half_span - 0.014, ridge_raf_z - raf.depth_m / 2.0 - 0.03),
      (raf.width_m + 0.04, 0.028, raf.depth_m + 0.06),
    )
    _add_part(
      part_id=f"RIDGE_SP_F{i}",
      sku="STL-EP-RIDGE",
      name="屋脊梁对接端板",
      category="steel-connection",
      ifc_class="IfcPlate",
      material_key="SteelPrimary",
      prim_path=f"/World/Structure/PortalFrames/F{i}/RidgeSplice",
      payload="internal",
      mesh=ridge_sp,
      collider=False,
    )

    # Hall-level MEP Roof Hanger ConnectionPoints under interior portal frames (i = 1 .. bay_count - 1)
    if 0 < i < bay_count:
      for row_idx, frac in enumerate((0.20, 0.40, 0.60, 0.80), start=1):
        y_cp = span_m * frac
        z_cp = _roof_z(y_cp, span_m, eave_h, slope) - raf.depth_m - 0.05
        cps.append(ConnectionPointSpec(
          name=f"mep_hanger_F{i}_R{row_idx}",
          connection_type="mep-roof-hanger",
          position_m=(round(x, 4), round(y_cp, 4), round(z_cp, 4)),
          normal=(0.0, 0.0, -1.0),
          attrs={
            "aif:spec:allowableLoadKn": float(mep_load_kn),
            "aif:spec:frameIndex": int(i),
            "aif:spec:steelHost": f"/World/Structure/PortalFrames/F{i}",
          },
        ))

  # 3. Gable Wind Columns (at X = 0 and X = length_m, skipping door spans)
  gable_doors_by_end: dict[str, list[tuple[float, float]]] = {"west": [], "east": []}
  for d in rollup_doors + egress_doors:
    wall = str(d.get("wall", "")).lower()
    if wall in gable_doors_by_end:
      u_c = float(d["center_m"])
      w_d = float(d["width_m"])
      gable_doors_by_end[wall].append((u_c - w_d / 2.0 - 0.35, u_c + w_d / 2.0 + 0.35))

  post_ys = [span_m * 0.25, span_m * 0.50, span_m * 0.75]
  for wall_name, x_end in (("west", 0.0), ("east", length_m)):
    for pidx, py in enumerate(post_ys, start=1):
      if any(a <= py <= b for a, b in gable_doors_by_end[wall_name]):
        continue
      top_z = _roof_z(py, span_m, eave_h, slope) - raf.depth_m
      gp_mesh = _extrude_profile_segment(
        gable_post.profile_2d(),
        (x_end, py, 0.0),
        (x_end, py, top_z),
        (0.0, 1.0, 0.0),
      )
      _add_part(
        part_id=f"GPOST_{wall_name}_{pidx}",
        sku=f"STL-GPOST-{gable_post.name}",
        name=f"Q355B 山墙抗风柱 {gable_post.name}",
        category="primary-steel",
        ifc_class="IfcColumn",
        material_key="SteelFireproof",
        prim_path=f"/World/Structure/GablePosts/Post_{wall_name}_{pidx}",
        payload="internal",
        mesh=gp_mesh,
        collider=True,
      )

  # 4. Crane Runway Girders & Steel Rails (when enabled)
  if include_crane:
    rail_h = 0.09
    rail_w = 0.075
    crane_beam_z_mid = crane_rail_h - rail_h - crane_beam.depth_m / 2.0
    for side_label, y_crane in (("S", col.depth_m / 2.0 + 0.34), ("N", span_m - col.depth_m / 2.0 - 0.34)):
      for b in range(bay_count):
        x0 = b * bay_m + 0.02
        x1 = (b + 1) * bay_m - 0.02
        # u_axis = Y (flange width), w_axis = X -> v_axis = X x Y = Z (depth)
        cb_mesh = _extrude_profile_segment(
          crane_beam.profile_2d(),
          (x0, y_crane, crane_beam_z_mid),
          (x1, y_crane, crane_beam_z_mid),
          (0.0, 1.0, 0.0),
        )
        _add_part(
          part_id=f"CRANE_BEAM_B{b}_{side_label}",
          sku=f"STL-CRANE-{crane_beam.name}-L{int(bay_m*1000)}",
          name=f"Q355B 吊车梁 {crane_beam.name}",
          category="crane-steel",
          ifc_class="IfcBeam",
          material_key="SteelCraneYellow",
          prim_path=f"/World/Structure/CraneRunway/Girder_B{b}_{side_label}",
          payload="internal",
          mesh=cb_mesh,
          collider=True,
        )
        rail_mesh = _make_box_mesh((x0, y_crane - rail_w / 2.0, crane_rail_h - rail_h), (x1 - x0, rail_w, rail_h))
        _add_part(
          part_id=f"CRANE_RAIL_B{b}_{side_label}",
          sku="STL-RAIL-QU70",
          name="QU70 吊车钢轨与压板",
          category="crane-steel",
          ifc_class="IfcMember",
          material_key="SteelRailDark",
          prim_path=f"/World/Structure/CraneRunway/Rail_B{b}_{side_label}",
          payload="internal",
          mesh=rail_mesh,
          collider=False,
        )

  # 5. Roof C-Channel Purlins (sitting flush atop rafters on both slopes)
  purlin_spacing = float(geo.get("purlin_spacing_m", 1.5))
  n_purlins_side = max(3, int(round(half_span / purlin_spacing)))
  purlin_prof = purlin.profile_2d()
  for side_idx, side_label in enumerate(("S", "N")):
    for k in range(n_purlins_side + 1):
      frac = k / n_purlins_side
      y_p = (0.35 + frac * (half_span - 0.55)) if side_idx == 0 else (span_m - 0.35 - frac * (half_span - 0.55))
      z_p = _roof_z(y_p, span_m, eave_h, slope) + purlin.depth_m / 2.0 + 0.01
      for b in range(bay_count):
        x0 = b * bay_m + 0.015
        x1 = (b + 1) * bay_m - 0.015
        pm = _extrude_profile_segment(purlin_prof, (x0, y_p, z_p), (x1, y_p, z_p), (0.0, 1.0, 0.0))
        _add_part(
          part_id=f"PURLIN_{side_label}_R{k}_B{b}",
          sku=f"STL-PURLIN-{purlin.name}-L{int(bay_m*1000)}",
          name=f"镀锌冷弯C型屋面檩条 {purlin.name}",
          category="secondary-steel",
          ifc_class="IfcMember",
          material_key="SteelGalvanized",
          prim_path=f"/World/Structure/RoofPurlins/Purlin_{side_label}_R{k}_B{b}",
          payload="internal",
          mesh=pm,
          collider=False,
        )

  # 6. Longitudinal CHS Tie Struts (eaves & ridge) + X-Bracing Rods (end bays)
  chs_prof = _make_regular_polygon_profile(0.057, 10)  # CHS 114 mm OD
  rod_prof = _make_regular_polygon_profile(0.014, 8)   # 28 mm bracing rod
  tie_lines = [
    ("EaveS", 0.0, eave_h - 0.25),
    ("EaveN", span_m, eave_h - 0.25),
    ("Ridge", half_span, ridge_h - raf.depth_m * 0.55),
  ]
  for tname, ty, tz in tie_lines:
    for b in range(bay_count):
      x0 = b * bay_m + col.width_m / 2.0
      x1 = (b + 1) * bay_m - col.width_m / 2.0
      tm = _extrude_profile_segment(chs_prof, (x0, ty, tz), (x1, ty, tz), (0.0, 1.0, 0.0))
      _add_part(
        part_id=f"TIE_{tname}_B{b}",
        sku=f"STL-CHS114x4-L{int(round((x1-x0)*1000))}",
        name="CHS114×4.0 刚性系杆",
        category="secondary-steel",
        ifc_class="IfcMember",
        material_key="SteelPrimary",
        prim_path=f"/World/Structure/Bracing/Tie_{tname}_B{b}",
        payload="internal",
        mesh=tm,
        collider=False,
      )

  # X-Bracing in roof & side walls for first and last bays (and middle bay if bay_count >= 5)
  braced_bays = sorted({0, bay_count - 1} | ({bay_count // 2} if bay_count >= 5 else set()))
  side_door_bays: dict[str, set[int]] = {"south": set(), "north": set()}
  for d in rollup_doors + egress_doors:
    wl = str(d.get("wall", "")).lower()
    if wl in side_door_bays:
      c_m = float(d["center_m"])
      side_door_bays[wl].add(max(0, min(bay_count - 1, int(c_m // bay_m))))

  for b in braced_bays:
    x0, x1 = b * bay_m + 0.15, (b + 1) * bay_m - 0.15
    # Roof slope X-bracing (2 diagonals per slope)
    for s_idx, (s_lbl, ya, yb) in enumerate((("S", 0.6, half_span - 0.4), ("N", half_span + 0.4, span_m - 0.6))):
      za = _roof_z(ya, span_m, eave_h, slope) - raf.depth_m * 0.4
      zb = _roof_z(yb, span_m, eave_h, slope) - raf.depth_m * 0.4
      for d_idx, (pa, pb) in enumerate((((x0, ya, za), (x1, yb, zb)), ((x0, yb, zb), (x1, ya, za))), start=1):
        rm = _extrude_profile_segment(rod_prof, pa, pb, (0.0, 0.0, 1.0))
        _add_part(
          part_id=f"RBRACE_B{b}_{s_lbl}_{d_idx}",
          sku="STL-BRACE-ROD24-ROOF",
          name="Ø24 屋面水平交叉支撑拉杆",
          category="bracing",
          ifc_class="IfcMember",
          material_key="SteelGalvanized",
          prim_path=f"/World/Structure/Bracing/RoofX_B{b}_{s_lbl}_{d_idx}",
          payload="internal",
          mesh=rm,
          collider=False,
        )
    # Wall column X-bracing (skip bays containing a door)
    for w_name, y_w in (("south", 0.0), ("north", span_m)):
      if b in side_door_bays[w_name]:
        continue
      z_lo = dado_h + 0.35
      z_hi = eave_h - 0.6
      for d_idx, (pa, pb) in enumerate((((x0, y_w, z_lo), (x1, y_w, z_hi)), ((x0, y_w, z_hi), (x1, y_w, z_lo))), start=1):
        wm = _extrude_profile_segment(rod_prof, pa, pb, (0.0, 1.0, 0.0))
        _add_part(
          part_id=f"WBRACE_B{b}_{w_name}_{d_idx}",
          sku="STL-BRACE-ROD24-WALL",
          name="Ø24 柱间垂直交叉支撑拉杆",
          category="bracing",
          ifc_class="IfcMember",
          material_key="SteelGalvanized",
          prim_path=f"/World/Structure/Bracing/WallX_B{b}_{w_name}_{d_idx}",
          payload="internal",
          mesh=wm,
          collider=False,
        )

  # 7. Exterior Envelope: Openings Ledger per Wall + Concrete Dado + Wall Girts + Corrugated Cladding + Doors/Daylight/Sleeves
  # Wall local coords:
  #   south: u in [0, length_m] along +X, outward normal (0, -1, 0), wall plane y = -col.depth_m/2 - 0.14
  #   north: u in [0, length_m] along +X, outward normal (0, +1, 0), wall plane y = span_m + col.depth_m/2 + 0.14
  #   west:  u in [0, span_m]   along +Y, outward normal (-1, 0, 0), wall plane x = -col.width_m/2 - 0.14
  #   east:  u in [0, span_m]   along +Y, outward normal (+1, 0, 0), wall plane x = length_m + col.width_m/2 + 0.14
  wall_holes: dict[str, list[tuple[float, float, float, float]]] = {"south": [], "north": [], "west": [], "east": []}
  dado_cuts: dict[str, list[tuple[float, float]]] = {"south": [], "north": [], "west": [], "east": []}

  dl_enabled = bool(daylight_cfg.get("enabled", True))
  dl_z0 = float(daylight_cfg.get("z_bottom_m", eave_h - 2.0))
  dl_h = float(daylight_cfg.get("height_m", 1.1))
  if dl_enabled:
    for w_side in ("south", "north"):
      for b in range(bay_count):
        u0 = b * bay_m + 0.45
        u1 = (b + 1) * bay_m - 0.45
        wall_holes[w_side].append((u0, u1, dl_z0, dl_z0 + dl_h))

  for d in rollup_doors:
    wl = str(d["wall"]).lower()
    u_c = float(d["center_m"])
    wd = float(d["width_m"])
    hd = float(d["height_m"])
    wall_holes[wl].append((u_c - wd / 2.0, u_c + wd / 2.0, 0.0, hd))
    dado_cuts[wl].append((u_c - wd / 2.0 - 0.06, u_c + wd / 2.0 + 0.06))

  for d in egress_doors:
    wl = str(d["wall"]).lower()
    u_c = float(d["center_m"])
    wd = float(d["width_m"])
    hd = float(d["height_m"])
    wall_holes[wl].append((u_c - wd / 2.0, u_c + wd / 2.0, 0.0, hd))
    dado_cuts[wl].append((u_c - wd / 2.0 - 0.05, u_c + wd / 2.0 + 0.05))

  for lv in louvers:
    wl = str(lv["wall"]).lower()
    u_c = float(lv["center_m"])
    wd = float(lv["width_m"])
    z0 = float(lv["z_bottom_m"])
    hd = float(lv["height_m"])
    wall_holes[wl].append((u_c - wd / 2.0, u_c + wd / 2.0, z0, z0 + hd))

  wall_outer_y_s = -col.depth_m / 2.0 - 0.16
  wall_outer_y_n = span_m + col.depth_m / 2.0 + 0.16
  wall_outer_x_w = -col.width_m / 2.0 - 0.16
  wall_outer_x_e = length_m + col.width_m / 2.0 + 0.16

  def _wall_box(wall: str, u0: float, u1: float, z0: float, z1: float, thickness: float, offset_out: float = 0.0) -> MeshData:
    if wall == "south":
      return _make_box_mesh((u0, wall_outer_y_s - offset_out - thickness, z0), (u1 - u0, thickness, z1 - z0))
    if wall == "north":
      return _make_box_mesh((u0, wall_outer_y_n + offset_out, z0), (u1 - u0, thickness, z1 - z0))
    if wall == "west":
      return _make_box_mesh((wall_outer_x_w - offset_out - thickness, u0, z0), (thickness, u1 - u0, z1 - z0))
    return _make_box_mesh((wall_outer_x_e + offset_out, u0, z0), (thickness, u1 - u0, z1 - z0))

  def _wall_corrugated(wall: str, u0: float, u1: float, z0: float, z1: float) -> MeshData:
    if wall == "south":
      return _make_corrugated_sheet_mesh(
        (u0, wall_outer_y_s, z0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0), u1 - u0, z1 - z0,
        thickness_m=0.055, rib_pitch_m=0.30, rib_height_m=0.024,
      )
    if wall == "north":
      return _make_corrugated_sheet_mesh(
        (u1, wall_outer_y_n, z0), (-1.0, 0.0, 0.0), (0.0, 0.0, 1.0), u1 - u0, z1 - z0,
        thickness_m=0.055, rib_pitch_m=0.30, rib_height_m=0.024,
      )
    if wall == "west":
      return _make_corrugated_sheet_mesh(
        (wall_outer_x_w, u1, z0), (0.0, -1.0, 0.0), (0.0, 0.0, 1.0), u1 - u0, z1 - z0,
        thickness_m=0.055, rib_pitch_m=0.30, rib_height_m=0.024,
      )
    return _make_corrugated_sheet_mesh(
      (wall_outer_x_e, u0, z0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0), u1 - u0, z1 - z0,
      thickness_m=0.055, rib_pitch_m=0.30, rib_height_m=0.024,
    )

  # Concrete Dado Curb Walls (cleanly broken at doors, extended to exterior corners) + Corrugated Wall Panels + Wall Girts
  girt_prof = girt.profile_2d()
  wall_defs = [
    ("south", wall_outer_x_w, wall_outer_x_e, 0.0, length_m, eave_h + parapet_h),
    ("north", wall_outer_x_w, wall_outer_x_e, 0.0, length_m, eave_h + parapet_h),
    ("west", wall_outer_y_s, wall_outer_y_n, 0.0, span_m, eave_h),
    ("east", wall_outer_y_s, wall_outer_y_n, 0.0, span_m, eave_h),
  ]
  for wl, u_ext0, u_ext1, u_girt0, u_girt1, w_top in wall_defs:
    # Concrete dado segments (extended to corners so no corner gaps exist)
    for seg_i, (a, b_seg) in enumerate(_subtract_intervals_1d((u_ext0, u_ext1), dado_cuts[wl])):
      dm = _wall_box(wl, a, b_seg, 0.0, dado_h, 0.24, offset_out=-0.12)
      _add_part(
        part_id=f"DADO_{wl}_{seg_i}",
        sku="RC-DADO-240",
        name="C30 室外混凝土踢脚矮墙 (1.2 m)",
        category="concrete",
        ifc_class="IfcWall",
        material_key="ConcreteDado",
        prim_path=f"/World/Envelope/Concrete/Dado_{wl}_{seg_i}",
        payload="external",
        mesh=dm,
        density_kg_m3=CONCRETE_DENSITY_KG_M3,
        collider=True,
      )
    # Corrugated wall panels (extended to corners, cleanly cut out around all doors/daylight/louvers!)
    panel_rects = _subtract_rects_2d((u_ext0, u_ext1, dado_h, w_top), wall_holes[wl])
    for r_idx, (u0, u1, z0, z1) in enumerate(panel_rects):
      cm = _wall_corrugated(wl, u0, u1, z0, z1)
      area = (u1 - u0) * (z1 - z0)
      _add_part(
        part_id=f"CLAD_{wl}_{r_idx}",
        sku="ENV-WALL-PIR100",
        name="100 mm 岩棉/PIR 压型夹芯金属墙板",
        category="cladding",
        ifc_class="IfcCovering",
        material_key="CladdingWall",
        prim_path=f"/World/Envelope/Walls/Cladding_{wl}_{r_idx}",
        payload="external",
        mesh=cm,
        fixed_mass_kg=area * INSULATED_WALL_PANEL_KG_M2,
        collider=True,
      )
    # Horizontal Wall Girts (inside cladding, segmented around openings)
    girt_z = dado_h + 1.35
    g_lvl = 0
    while girt_z < eave_h - 0.35:
      cuts_at_z = [(hu0, hu1) for hu0, hu1, hz0, hz1 in wall_holes[wl] if hz0 - 0.12 <= girt_z <= hz1 + 0.12]
      for s_i, (a, b_seg) in enumerate(_subtract_intervals_1d((u_girt0, u_girt1), cuts_at_z)):
        if b_seg - a < 0.3:
          continue
        if wl == "south":
          gm = _extrude_profile_segment(girt_prof, (a, wall_outer_y_s + 0.08, girt_z), (b_seg, wall_outer_y_s + 0.08, girt_z), (0.0, 1.0, 0.0))
        elif wl == "north":
          gm = _extrude_profile_segment(girt_prof, (a, wall_outer_y_n - 0.08, girt_z), (b_seg, wall_outer_y_n - 0.08, girt_z), (0.0, 1.0, 0.0))
        elif wl == "west":
          gm = _extrude_profile_segment(girt_prof, (wall_outer_x_w + 0.08, a, girt_z), (wall_outer_x_w + 0.08, b_seg, girt_z), (1.0, 0.0, 0.0))
        else:
          gm = _extrude_profile_segment(girt_prof, (wall_outer_x_e - 0.08, a, girt_z), (wall_outer_x_e - 0.08, b_seg, girt_z), (1.0, 0.0, 0.0))
        _add_part(
          part_id=f"GIRT_{wl}_L{g_lvl}_{s_i}",
          sku=f"STL-GIRT-{girt.name}",
          name=f"镀锌冷弯C型墙面檩条 {girt.name}",
          category="secondary-steel",
          ifc_class="IfcMember",
          material_key="SteelGalvanized",
          prim_path=f"/World/Structure/WallGirts/Girt_{wl}_L{g_lvl}_{s_i}",
          payload="internal",
          mesh=gm,
          collider=False,
        )
      girt_z += 1.55
      g_lvl += 1

  # Vertical Exterior Corner Flashing Trims (seal all 4 corners cleanly)
  corner_specs = [
    ("SW", wall_outer_x_w - 0.10, wall_outer_y_s - 0.10),
    ("NW", wall_outer_x_w - 0.10, wall_outer_y_n - 0.08),
    ("SE", wall_outer_x_e - 0.08, wall_outer_y_s - 0.10),
    ("NE", wall_outer_x_e - 0.08, wall_outer_y_n - 0.08),
  ]
  for clbl, cx, cy in corner_specs:
    ctrim = _make_box_mesh((cx, cy, 0.0), (0.18, 0.18, eave_h + parapet_h + 0.06))
    _add_part(
      part_id=f"CORNER_TRIM_{clbl}",
      sku="ENV-TRIM-CORNER",
      name="外墙阳角彩钢包边收口泛水",
      category="cladding",
      ifc_class="IfcCovering",
      material_key="ParapetTrim",
      prim_path=f"/World/Envelope/Walls/CornerTrim_{clbl}",
      payload="external",
      mesh=ctrim,
      fixed_mass_kg=(eave_h + parapet_h) * 3.8,
      collider=False,
    )

  # Gable triangular top cladding above eave_h (west & east ends, spanning full corner-to-corner width!)
  for wl, x_plane, x_dir in (("west", wall_outer_x_w, -1.0), ("east", wall_outer_x_e, 1.0)):
    gable_poly = [
      (wall_outer_y_s, eave_h),
      (wall_outer_y_n, eave_h),
      (wall_outer_y_n, eave_h + parapet_h),
      (half_span, ridge_h + parapet_h),
      (wall_outer_y_s, eave_h + parapet_h),
    ]
    p_a = (x_plane, 0.0, 0.0) if x_dir > 0 else (x_plane - 0.065, 0.0, 0.0)
    p_b = (x_plane + 0.065, 0.0, 0.0) if x_dir > 0 else (x_plane, 0.0, 0.0)
    gtri_mesh = _extrude_profile_segment(gable_poly, p_a, p_b, (0.0, 1.0, 0.0))
    area_tri = (wall_outer_y_n - wall_outer_y_s) * parapet_h + 0.5 * span_m * (ridge_h - eave_h)
    _add_part(
      part_id=f"CLAD_GABLE_TOP_{wl}",
      sku="ENV-WALL-GABLE-PIR100",
      name="山墙屋脊段压型夹芯封板",
      category="cladding",
      ifc_class="IfcCovering",
      material_key="CladdingWall",
      prim_path=f"/World/Envelope/Walls/GableTop_{wl}",
      payload="external",
      mesh=gtri_mesh,
      fixed_mass_kg=area_tri * INSULATED_WALL_PANEL_KG_M2,
      collider=True,
    )
    # Sloped gable parapet coping caps (South & North slopes)
    cop_prof = [(-0.10, -0.045), (0.10, -0.045), (0.10, 0.045), (-0.10, 0.045)]
    xc = x_plane + (0.03 if x_dir > 0 else -0.03)
    for sl_lbl, y0, z0, y1, z1 in (
      ("S", wall_outer_y_s - 0.05, eave_h + parapet_h + 0.03, half_span, ridge_h + parapet_h + 0.03),
      ("N", half_span, ridge_h + parapet_h + 0.03, wall_outer_y_n + 0.05, eave_h + parapet_h + 0.03),
    ):
      gcop = _extrude_profile_segment(cop_prof, (xc, y0, z0), (xc, y1, z1), (1.0, 0.0, 0.0))
      _add_part(
        part_id=f"GABLE_CAP_{wl}_{sl_lbl}",
        sku="ENV-PARAPET-GABLE-CAP",
        name="山墙女儿墙斜向压顶泛水",
        category="cladding",
        ifc_class="IfcCovering",
        material_key="ParapetTrim",
        prim_path=f"/World/Envelope/Roof/GableCap_{wl}_{sl_lbl}",
        payload="external",
        mesh=gcop,
        fixed_mass_kg=half_span * 4.2,
        collider=False,
      )

  # 8. Corrugated Double-Pitch Metal Roof Panels + Ridge Cap + Parapet Coping + Eave Box Gutters
  z_roof_eave_top = eave_h + purlin.depth_m + 0.02
  y_eave_roof_s = wall_outer_y_s + 0.02
  y_eave_roof_n = wall_outer_y_n - 0.02
  half_roof_run = half_span - y_eave_roof_s
  slope_len = math.hypot(half_roof_run, half_roof_run * slope)
  v_south = _v_norm((0.0, half_span, ridge_h - eave_h))
  v_north = _v_norm((0.0, -half_span, ridge_h - eave_h))
  # Split roof panels per bay so BOM counts real modular roof sheets AND allows clean cutaway!
  for b in range(bay_count):
    bx0 = wall_outer_x_w + 0.02 if b == 0 else b * bay_m
    bx1 = wall_outer_x_e - 0.02 if b == bay_count - 1 else (b + 1) * bay_m
    rs_mesh = _make_corrugated_sheet_mesh(
      (bx0, y_eave_roof_s, z_roof_eave_top + y_eave_roof_s * slope),
      (1.0, 0.0, 0.0),
      v_south,
      bx1 - bx0,
      slope_len,
      thickness_m=0.025,
      rib_pitch_m=0.33,
      rib_height_m=0.042,
    )
    _add_part(
      part_id=f"ROOF_S_B{b}",
      sku=f"ENV-ROOF-ALZN-B{int(bay_m*1000)}",
      name="直立锁边镀铝锌压型屋面板 (含保温棉)",
      category="roofing",
      ifc_class="IfcRoof",
      material_key="CladdingRoof",
      prim_path=f"/World/Envelope/Roof/RoofPanel_S_B{b}",
      payload="external",
      mesh=rs_mesh,
      fixed_mass_kg=(bx1 - bx0) * slope_len * ALUMINUM_ZINC_SHEET_KG_M2,
      collider=True,
    )
    rn_mesh = _make_corrugated_sheet_mesh(
      (bx1, y_eave_roof_n, z_roof_eave_top + y_eave_roof_s * slope),
      (-1.0, 0.0, 0.0),
      v_north,
      bx1 - bx0,
      slope_len,
      thickness_m=0.025,
      rib_pitch_m=0.33,
      rib_height_m=0.042,
    )
    _add_part(
      part_id=f"ROOF_N_B{b}",
      sku=f"ENV-ROOF-ALZN-B{int(bay_m*1000)}",
      name="直立锁边镀铝锌压型屋面板 (含保温棉)",
      category="roofing",
      ifc_class="IfcRoof",
      material_key="CladdingRoof",
      prim_path=f"/World/Envelope/Roof/RoofPanel_N_B{b}",
      payload="external",
      mesh=rn_mesh,
      fixed_mass_kg=(bx1 - bx0) * slope_len * ALUMINUM_ZINC_SHEET_KG_M2,
      collider=True,
    )

  # Ridge Flashing Cap, Side Parapet Coping Caps & Eave Box Gutters (seal eave light leak completely)
  roof_full_x = wall_outer_x_e - wall_outer_x_w
  ridge_cap = _make_box_mesh((wall_outer_x_w, half_span - 0.30, ridge_h + purlin.depth_m + 0.06), (roof_full_x, 0.60, 0.08))
  _add_part(
    part_id="ROOF_RIDGE_CAP",
    sku="ENV-FLASH-RIDGE",
    name="屋脊镀铝锌防水泛水盖板",
    category="roofing",
    ifc_class="IfcCovering",
    material_key="ParapetTrim",
    prim_path="/World/Envelope/Roof/RidgeCap",
    payload="external",
    mesh=ridge_cap,
    fixed_mass_kg=roof_full_x * 6.5,
    collider=False,
  )
  for s_lbl, y_par, y_gut in (
    ("S", wall_outer_y_s - 0.11, wall_outer_y_s + 0.01),
    ("N", wall_outer_y_n - 0.05, wall_outer_y_n - 0.42),
  ):
    coping = _make_box_mesh((wall_outer_x_w - 0.06, y_par, eave_h + parapet_h), (roof_full_x + 0.12, 0.18, 0.07))
    _add_part(
      part_id=f"PARAPET_CAP_{s_lbl}",
      sku="ENV-PARAPET-COPING",
      name="女儿墙压顶收边泛水",
      category="cladding",
      ifc_class="IfcCovering",
      material_key="ParapetTrim",
      prim_path=f"/World/Envelope/Roof/ParapetCap_{s_lbl}",
      payload="external",
      mesh=coping,
      fixed_mass_kg=(roof_full_x + 0.12) * 4.5,
      collider=False,
    )
    gutter = _make_box_mesh((wall_outer_x_w + 0.02, y_gut, eave_h - 0.04), (roof_full_x - 0.04, 0.41, 0.28))
    _add_part(
      part_id=f"EAVE_GUTTER_{s_lbl}",
      sku="ENV-GUTTER-SS304",
      name="不锈钢天沟与檐口密封泛水",
      category="roofing",
      ifc_class="IfcCovering",
      material_key="SteelGalvanized",
      prim_path=f"/World/Envelope/Roof/EaveGutter_{s_lbl}",
      payload="external",
      mesh=gutter,
      fixed_mass_kg=roof_full_x * 9.5,
      collider=False,
    )

  # 9. Architectural Openings: Daylight Bands, Roll-Up Doors + Bollards, Egress Doors, Louvers, MEP Wall Sleeves
  if dl_enabled:
    for w_side in ("south", "north"):
      for b in range(bay_count):
        u0, u1 = b * bay_m + 0.45, (b + 1) * bay_m - 0.45
        dl_mesh = _wall_box(w_side, u0, u1, dl_z0, dl_z0 + dl_h, 0.04, offset_out=0.01)
        _add_part(
          part_id=f"DAYLIGHT_{w_side}_B{b}",
          sku="ENV-DAYLIGHT-PC16",
          name="高窗聚碳酸酯(PC)采光带",
          category="glazing",
          ifc_class="IfcWindow",
          material_key="DaylightPolycarb",
          prim_path=f"/World/Envelope/Openings/Daylight_{w_side}_B{b}",
          payload="external",
          mesh=dl_mesh,
          fixed_mass_kg=(u1 - u0) * dl_h * 5.2,
          collider=False,
        )

  for idx, d in enumerate(rollup_doors, start=1):
    did = str(d.get("id") or f"rollup_{idx}")
    wl = str(d["wall"]).lower()
    u_c = float(d["center_m"])
    wd = float(d["width_m"])
    hd = float(d["height_m"])
    # Door frame jambs + lintel
    frame_parts = [
      _wall_box(wl, u_c - wd / 2.0 - 0.12, u_c - wd / 2.0, 0.0, hd + 0.16, 0.24, offset_out=-0.06),
      _wall_box(wl, u_c + wd / 2.0, u_c + wd / 2.0 + 0.12, 0.0, hd + 0.16, 0.24, offset_out=-0.06),
      _wall_box(wl, u_c - wd / 2.0 - 0.12, u_c + wd / 2.0 + 0.12, hd, hd + 0.22, 0.26, offset_out=-0.06),
    ]
    _add_part(
      part_id=f"DOOR_FRAME_{did}",
      sku=f"OPEN-FRAME-{int(wd*1000)}x{int(hd*1000)}",
      name=f"工业大门钢门框 ({wd:.1f}×{hd:.1f} m)",
      category="doors",
      ifc_class="IfcDoor",
      material_key="DoorFrame",
      prim_path=f"/World/Envelope/Openings/RollupFrame_{_prim_token(did)}",
      payload="external",
      mesh=_merge_meshes(frame_parts),
      collider=True,
    )
    # Recessed industrial sectional shutter curtain (horizontal slatted panels!)
    n_slats = max(4, int(round(hd / 0.55)))
    slat_h = (hd - 0.08) / n_slats
    slat_meshes = [
      _wall_box(
        wl,
        u_c - wd / 2.0 + 0.02,
        u_c + wd / 2.0 - 0.02,
        0.04 + k * slat_h + 0.015,
        0.04 + (k + 1) * slat_h - 0.015,
        0.06,
        offset_out=-0.04,
      )
      for k in range(n_slats)
    ]
    _add_part(
      part_id=f"DOOR_SHUTTER_{did}",
      sku=f"OPEN-ROLLUP-{int(wd*1000)}x{int(hd*1000)}",
      name=f"电动工业滑升/卷帘大门 ({wd:.1f}×{hd:.1f} m)",
      category="doors",
      ifc_class="IfcDoor",
      material_key="RollupDoor",
      prim_path=f"/World/Envelope/Openings/RollupShutter_{_prim_token(did)}",
      payload="external",
      mesh=_merge_meshes(slat_meshes),
      fixed_mass_kg=wd * hd * 22.0,
      collider=False,
    )
    # Pair of safety yellow steel bollards flanking the logistics door outside
    bollard_prof = _make_regular_polygon_profile(0.085, 10)
    b_meshes: list[MeshData] = []
    for side_sign in (-1.0, 1.0):
      u_b = u_c + side_sign * (wd / 2.0 + 0.35)
      if wl == "south":
        bpos = (u_b, wall_outer_y_s - 0.45, 0.0)
      elif wl == "north":
        bpos = (u_b, wall_outer_y_n + 0.45, 0.0)
      elif wl == "west":
        bpos = (wall_outer_x_w - 0.45, u_b, 0.0)
      else:
        bpos = (wall_outer_x_e + 0.45, u_b, 0.0)
      b_meshes.append(_extrude_profile_segment(bollard_prof, bpos, (bpos[0], bpos[1], 1.10), (1.0, 0.0, 0.0)))
    _add_part(
      part_id=f"BOLLARDS_{did}",
      sku="SAFE-BOLLARD-DN168",
      name="大门防撞警示钢柱",
      category="safety",
      ifc_class="IfcBuildingElementProxy",
      material_key="SafetyBollard",
      prim_path=f"/World/Envelope/Openings/Bollards_{_prim_token(did)}",
      payload="external",
      mesh=_merge_meshes(b_meshes),
      quantity=2,
      unit="根",
      collider=True,
    )
    # Logistics Portal ConnectionPoint
    if wl == "south":
      pos_cp, n_cp = (u_c, wall_outer_y_s, 0.0), (0.0, -1.0, 0.0)
    elif wl == "north":
      pos_cp, n_cp = (u_c, wall_outer_y_n, 0.0), (0.0, 1.0, 0.0)
    elif wl == "west":
      pos_cp, n_cp = (wall_outer_x_w, u_c, 0.0), (-1.0, 0.0, 0.0)
    else:
      pos_cp, n_cp = (wall_outer_x_e, u_c, 0.0), (1.0, 0.0, 0.0)
    cps.append(ConnectionPointSpec(
      name=f"logistics_portal_{did}",
      connection_type="equipment-logistics-portal",
      position_m=pos_cp,
      normal=n_cp,
      attrs={"aif:spec:clearWidthM": wd, "aif:spec:clearHeightM": hd},
    ))

  for idx, d in enumerate(egress_doors, start=1):
    did = str(d.get("id") or f"egress_{idx}")
    wl = str(d["wall"]).lower()
    u_c = float(d["center_m"])
    wd = float(d["width_m"])
    hd = float(d["height_m"])
    em = _wall_box(wl, u_c - wd / 2.0, u_c + wd / 2.0, 0.0, hd, 0.09, offset_out=-0.02)
    _add_part(
      part_id=f"EGRESS_{did}",
      sku=f"OPEN-FIREDOOR-{int(wd*1000)}x{int(hd*1000)}",
      name=f"甲级钢质防火疏散门 ({wd:.1f}×{hd:.1f} m)",
      category="doors",
      ifc_class="IfcDoor",
      material_key="EgressDoor",
      prim_path=f"/World/Envelope/Openings/EgressDoor_{_prim_token(did)}",
      payload="external",
      mesh=em,
      fixed_mass_kg=85.0,
      collider=False,
    )

  for idx, lv in enumerate(louvers, start=1):
    lid = str(lv.get("id") or f"louver_{idx}")
    wl = str(lv["wall"]).lower()
    u_c = float(lv["center_m"])
    wd = float(lv["width_m"])
    z0 = float(lv["z_bottom_m"])
    hd = float(lv["height_m"])
    lm = _wall_box(wl, u_c - wd / 2.0, u_c + wd / 2.0, z0, z0 + hd, 0.14, offset_out=0.01)
    _add_part(
      part_id=f"LOUVER_{lid}",
      sku=f"ENV-LOUVER-{int(wd*1000)}x{int(hd*1000)}",
      name="防雨电动排风百叶窗",
      category="ventilation",
      ifc_class="IfcWindow",
      material_key="LouverDark",
      prim_path=f"/World/Envelope/Openings/Louver_{_prim_token(lid)}",
      payload="external",
      mesh=lm,
      fixed_mass_kg=wd * hd * 18.0,
      collider=False,
    )
    if wl == "south":
      pos_cp, n_cp = (u_c, wall_outer_y_s, z0 + hd / 2.0), (0.0, -1.0, 0.0)
    elif wl == "north":
      pos_cp, n_cp = (u_c, wall_outer_y_n, z0 + hd / 2.0), (0.0, 1.0, 0.0)
    elif wl == "west":
      pos_cp, n_cp = (wall_outer_x_w, u_c, z0 + hd / 2.0), (-1.0, 0.0, 0.0)
    else:
      pos_cp, n_cp = (wall_outer_x_e, u_c, z0 + hd / 2.0), (1.0, 0.0, 0.0)
    cps.append(ConnectionPointSpec(
      name=f"ventilation_{lid}",
      connection_type="ventilation-louver",
      position_m=pos_cp,
      normal=n_cp,
      attrs={"aif:spec:widthM": wd, "aif:spec:heightM": hd},
    ))

  # MEP Wall Penetration Sleeves (Flanged Steel Wall Thimbles + ConnectionPoints)
  for idx, sl in enumerate(mep_sleeves, start=1):
    sid = str(sl.get("id") or f"sleeve_{idx}")
    wl = str(sl["wall"]).lower()
    u_c = float(sl["center_m"])
    z_c = float(sl["z_center_m"])
    dn_mm = float(sl["dn_mm"])
    ctype = str(sl.get("connection_type", "fws-pipe-sleeve"))
    rad = (dn_mm / 1000.0) / 2.0
    s_prof = _make_regular_polygon_profile(rad, 12)
    if wl == "south":
      p_in, p_out, n_cp = (u_c, wall_outer_y_s + 0.25, z_c), (u_c, wall_outer_y_s - 0.25, z_c), (0.0, -1.0, 0.0)
    elif wl == "north":
      p_in, p_out, n_cp = (u_c, wall_outer_y_n - 0.25, z_c), (u_c, wall_outer_y_n + 0.25, z_c), (0.0, 1.0, 0.0)
    elif wl == "west":
      p_in, p_out, n_cp = (wall_outer_x_w + 0.25, u_c, z_c), (wall_outer_x_w - 0.25, u_c, z_c), (-1.0, 0.0, 0.0)
    else:
      p_in, p_out, n_cp = (wall_outer_x_e - 0.25, u_c, z_c), (wall_outer_x_e + 0.25, u_c, z_c), (1.0, 0.0, 0.0)
    sm = _extrude_profile_segment(s_prof, p_in, p_out, (0.0, 0.0, 1.0))
    _add_part(
      part_id=f"MEP_SLEEVE_{sid}",
      sku=f"MEP-SLEEVE-DN{int(dn_mm)}",
      name=f"机电穿墙刚性防水套管 DN{int(dn_mm)}",
      category="mep-interface",
      ifc_class="IfcPipeSegment",
      material_key="MepSleeve",
      prim_path=f"/World/Envelope/Openings/MepSleeve_{_prim_token(sid)}",
      payload="external",
      mesh=sm,
      fixed_mass_kg=max(8.0, dn_mm * 0.09),
      collider=False,
    )
    cps.append(ConnectionPointSpec(
      name=sid,
      connection_type=ctype,
      position_m=p_out,
      normal=n_cp,
      attrs={"aif:spec:pipeDnMm": dn_mm},
    ))

  # Floor Equipment Bay Datums (one per bay centerline at FFL z=0)
  for b in range(bay_count):
    cps.append(ConnectionPointSpec(
      name=f"equipment_bay_B{b}",
      connection_type="equipment-floor-bay",
      position_m=(round((b + 0.5) * bay_m, 4), round(half_span, 4), 0.0),
      normal=(0.0, 0.0, 1.0),
      attrs={"aif:spec:baySpanM": span_m, "aif:spec:bayWidthM": bay_m, "aif:spec:allowableFloorLoadKpa": 25.0},
    ))

  mesh_stats = {
    "mesh_count": len(mesh_entries),
    "all_watertight": len(non_watertight) == 0,
    "non_watertight_prims": non_watertight,
    "total_triangles": sum(len(m.indices) // 3 for _, m, _, _ in mesh_entries),
  }
  return mesh_entries, parts, cps, mesh_stats


# ---------------------------------------------------------------------------
# SimReady Multi-Layer USD Package Writer + IFC4X3 Exporter + BOM Aggregator
# ---------------------------------------------------------------------------

def _write_simready_hall_package(
  out_dir: Path,
  hall_id: str,
  spec: dict[str, Any],
  mesh_entries: list[tuple[str, MeshData, str, str]],
  parts: list[PartRecord],
  cps: list[ConnectionPointSpec],
  struct_res: dict[str, Any],
  bom: dict[str, Any],
) -> dict[str, str]:
  """Write a full SimReady OpenUSD multi-layer package with Payloads, Materials, Physics, AIF, and VariantSet."""
  pkg_dir = out_dir / hall_id
  payload_dir = pkg_dir / "payloads"
  payload_dir.mkdir(parents=True, exist_ok=True)

  geo = spec["geometry"]
  length_m = float(geo["bay_spacing_m"]) * int(geo["bay_count"])
  span_m = float(geo["span_m"])
  eave_h = float(geo["eave_height_m"])
  ridge_h = eave_h + (span_m / 2.0) * float(geo["roof_slope"])
  parapet_h = float(geo.get("parapet_height_m", 0.55))

  # 1. External & Internal Payload USD stages
  ext_path = payload_dir / "external.usda"
  int_path = payload_dir / "internal.usda"
  ext_stage = Usd.Stage.CreateInMemory()
  int_stage = Usd.Stage.CreateInMemory()
  for st in (ext_stage, int_stage):
    UsdGeom.SetStageMetersPerUnit(st, 1.0)
    UsdGeom.SetStageUpAxis(st, "Z")
    w = UsdGeom.Xform.Define(st, "/World")
    st.SetDefaultPrim(w.GetPrim())

  for ppath, mesh, mat_key, payload_kind in mesh_entries:
    target_stage = ext_stage if payload_kind == "external" else int_stage
    _define_usd_mesh(target_stage, ppath, mesh, f"/World/Materials/{mat_key}")

  ext_path.write_text(ext_stage.GetRootLayer().ExportToString(), encoding="utf-8")
  int_path.write_text(int_stage.GetRootLayer().ExportToString(), encoding="utf-8")

  # 2. SubLayers: Materials, Physics, ConnectionPoints, Properties
  mat_path = pkg_dir / f"{hall_id}_Materials.usda"
  phys_path = pkg_dir / f"{hall_id}_Physics.usda"
  cp_path = pkg_dir / f"{hall_id}_ConnectionPoints.usda"
  prop_path = pkg_dir / f"{hall_id}_Properties.usda"

  _write_materials_layer(mat_path)
  _write_physics_layer(phys_path, [p.prim_path for p in parts if p.collider])
  _write_connection_points_layer(cp_path, cps)

  aif_spec = {
    "spanM": span_m,
    "lengthM": length_m,
    "baySpacingM": float(geo["bay_spacing_m"]),
    "bayCount": int(geo["bay_count"]),
    "eaveHeightM": eave_h,
    "ridgeHeightM": round(ridge_h, 3),
    "roofSlope": float(geo["roof_slope"]),
    "craneCapacityT": float(geo.get("crane_capacity_t", 0.0)) if geo.get("include_crane_runway", True) else 0.0,
    "fireRatingHours": float(spec["loads_and_fire"]["fire_duration_hours"]),
    "steelMassKg": float(bom["summary"]["steel_mass_kg"]),
    "concreteVolumeM3": float(bom["summary"]["concrete_volume_m3"]),
    "fieldPieceCount": int(bom["summary"]["field_pieces_excl_fasteners"]),
    "totalPieceCountInclFasteners": int(bom["summary"]["total_pieces_incl_fasteners"]),
    "uniqueSkuCount": int(bom["summary"]["unique_sku_count"]),
    "columnUlsUtilization": float(struct_res["column_uls_utilization"]),
    "rafterUlsUtilization": float(struct_res["rafter_uls_utilization"]),
    "ifcClass": "IfcBuilding",
  }
  _write_properties_layer(
    prop_path,
    manufacturer=str(spec.get("manufacturer", "TexSys-Structure-PDK")),
    model_number=str(spec.get("model_number", hall_id)),
    version=str(spec.get("version", "0.1.0")),
    dims_mm=(length_m * 1000.0, span_m * 1000.0, (ridge_h + parapet_h) * 1000.0),
    total_weight_kg=float(bom["summary"]["total_mass_kg"]),
    aif_spec=aif_spec,
  )

  # 3. Root SimReady Stage composing SubLayers + Payloads + shellDisplay VariantSet
  root_path = pkg_dir / f"{hall_id}.usda"
  if root_path.exists():
    root_path.unlink()
  root_stage = Usd.Stage.CreateNew(str(root_path))
  UsdGeom.SetStageMetersPerUnit(root_stage, 1.0)
  UsdGeom.SetStageUpAxis(root_stage, "Z")
  root_layer = root_stage.GetRootLayer()
  root_layer.subLayerPaths = [
    f"./{prop_path.name}",
    f"./{cp_path.name}",
    f"./{mat_path.name}",
    f"./{phys_path.name}",
  ]
  world = UsdGeom.Xform.Define(root_stage, "/World")
  w_prim = world.GetPrim()
  w_prim.CreateAttribute("texsys:sourceDigest", Sdf.ValueTypeNames.String, custom=True).Set(bom["input_digest"])
  w_prim.CreateAttribute("texsys:representation", Sdf.ValueTypeNames.Token, custom=True).Set("promo_mesh")
  w_prim.CreateAttribute("texsys:engineeringValid", Sdf.ValueTypeNames.Bool, custom=True).Set(False)
  root_stage.SetDefaultPrim(w_prim)
  w_prim.GetPayloads().AddPayload("./payloads/external.usda", "/World")
  w_prim.GetPayloads().AddPayload("./payloads/internal.usda", "/World")

  # Add shellDisplay VariantSet for effortless inspection (assembled / cutaway_structure / frame_only / exterior_envelope)
  vset = w_prim.GetVariantSets().AddVariantSet("shellDisplay")
  south_wall_prims = [p.prim_path for p in parts if p.prim_path.startswith("/World/Envelope/Walls/Cladding_south")]
  front_roof_prims = [
    p.prim_path for p in parts
    if p.prim_path.startswith("/World/Envelope/Roof/RoofPanel_S_B")
    or p.prim_path in ("/World/Envelope/Roof/ParapetCap_S", "/World/Envelope/Roof/EaveGutter_S", "/World/Envelope/Walls/CornerTrim_SW", "/World/Envelope/Walls/CornerTrim_SE")
  ]
  south_opening_prims = [p.prim_path for p in parts if "/Daylight_south_" in p.prim_path]

  for variant_name in ("assembled", "cutaway_structure", "frame_only", "exterior_envelope"):
    vset.AddVariant(variant_name)
    vset.SetVariantSelection(variant_name)
    with vset.GetVariantEditContext():
      if variant_name == "cutaway_structure":
        for ppath in south_wall_prims + front_roof_prims + south_opening_prims:
          UsdGeom.Imageable(root_stage.OverridePrim(ppath)).MakeInvisible()
      elif variant_name == "frame_only":
        for ppath in ("/World/Envelope/Walls", "/World/Envelope/Roof", "/World/Envelope/Openings"):
          UsdGeom.Imageable(root_stage.OverridePrim(ppath)).MakeInvisible()
      elif variant_name == "exterior_envelope":
        UsdGeom.Imageable(root_stage.OverridePrim("/World/Structure")).MakeInvisible()
  vset.SetVariantSelection("assembled")

  root_layer.Save()
  return {
    "root_usd": str(root_path),
    "properties_usd": str(prop_path),
    "connection_points_usd": str(cp_path),
    "materials_usd": str(mat_path),
    "physics_usd": str(phys_path),
    "payload_external_usd": str(ext_path),
    "payload_internal_usd": str(int_path),
  }


def _aggregate_bom(parts: list[PartRecord], input_digest: str) -> dict[str, Any]:
  grouped: dict[str, dict[str, Any]] = {}
  for p in parts:
    entry = grouped.setdefault(p.sku, {
      "sku": p.sku,
      "name": p.name,
      "category": p.category,
      "unit": p.unit,
      "is_fastener": p.is_fastener,
      "quantity": 0,
      "mass_kg": 0.0,
      "volume_m3": 0.0,
    })
    entry["quantity"] += p.quantity
    entry["mass_kg"] = round(entry["mass_kg"] + p.mass_kg, 2)
    entry["volume_m3"] = round(entry["volume_m3"] + p.volume_m3, 4)

  items = sorted(grouped.values(), key=lambda x: (x["category"], x["sku"]))
  steel_cats = {"primary-steel", "secondary-steel", "crane-steel", "bracing", "steel-connection", "fastener"}
  steel_mass = sum(p.mass_kg for p in parts if p.category in steel_cats)
  concrete_vol = sum(p.volume_m3 for p in parts if p.category == "concrete")
  total_mass = sum(p.mass_kg for p in parts)
  field_excl = sum(p.quantity for p in parts if not p.is_fastener)
  total_incl = sum(p.quantity for p in parts)

  return {
    "schema_version": 1,
    "input_digest": input_digest,
    "summary": {
      "unique_sku_count": len(items),
      "field_pieces_excl_fasteners": field_excl,
      "total_pieces_incl_fasteners": total_incl,
      "steel_mass_kg": round(steel_mass, 1),
      "concrete_volume_m3": round(concrete_vol, 2),
      "total_mass_kg": round(total_mass, 1),
    },
    "items": items,
  }


def hall_stage_basis(spec, cps, bom):
  return {
    "model_number": str(spec.get("model_number", spec.get("hall_id", "steel-hall-shell"))),
    "weight_kg": bom["summary"]["total_mass_kg"],
    "interfaces": {_prim_token(c.name): {"connection_type": c.connection_type, "position_m": list(c.position_m),
                                         "normal": list(c.normal)} for c in cps},
  }


def review_hall_stage(path, input_digest, basis):
  """Check the delivered stack, including missing layers and world-space service interfaces."""
  check = projection_result("HALL-SIMREADY-001", "STEEL-HALL", path.name, input_digest, "hall-simready")
  check.update(aif_compliant=False, payload_count=0, sublayer_count=0, connection_point_count=0)
  if not input_digest or not basis.get("interfaces") or not path.is_file():
    return finding(check, "indeterminate", "missing-stage-basis", "Missing source, interfaces or stage.")
  stem = path.stem
  layers = [f"{stem}_{kind}.usda" for kind in ("Properties", "ConnectionPoints", "Materials", "Physics")]
  payloads = ["payloads/external.usda", "payloads/internal.usda"]
  files = [path.name, *layers, *payloads]
  check["schedule_digest"] = canonical_digest(basis)
  try:
    for rel in files:
      f = path.parent / rel
      if f.resolve() != f.absolute():
        return finding(check, "fail", "linked-stage-layer", f"Linked USD layer: {rel}.")
      if not f.is_file():
        return finding(check, "indeterminate", "missing-stage-layer", f"Missing USD layer: {rel}.", layer=rel)
    check["files"] = {rel: file_digest(path.parent / rel) for rel in files}
    check["artifact_digest"] = canonical_digest(check["files"])
    data = inspect_simready_usd(path)
    if data["status"] == "error":
      return finding(check, "error", "usd-inspection-error", str(data["issues"]))
    check.update(aif_compliant=data["aif_compliant"], payload_count=len(data["payloads"]),
                 sublayer_count=len(data["sublayers"]), connection_point_count=len(data["connection_points"]))
    if not data["aif_compliant"]:
      finding(check, "fail", "invalid-stage-aif", f"Invalid SimReady metadata: {data['issues']}")
    if (data["representation"] != "promo_mesh" or data["engineering_valid"] is not False
        or data["source_digest"] != input_digest):
      finding(check, "fail", "stage-source-drift", "Incorrect stage source or representation.")
    if (data["sublayers"] != ["./" + name for name in layers]
        or sorted((p["asset_path"], p["target_path"]) for p in data["payloads"]) !=
        sorted(("./" + name, "/World") for name in payloads)):
      finding(check, "fail", "stage-composition-drift", "Layer or payload identity differs from projection.")
    core = data["aif_core"]
    if core.get("aif:core:modelNumber") != basis["model_number"]:
      finding(check, "fail", "stage-model-drift", "AIF model number differs from source.")
    weight = core.get("aif:core:weight")
    if not isinstance(weight, (int, float)) or not math.isclose(weight, basis["weight_kg"], rel_tol=1e-7, abs_tol=0.005):
      finding(check, "fail", "stage-mass-drift", "AIF weight differs from source takeoff.")
    expected = basis["interfaces"]
    actual = {c["name"]: c for c in data["connection_points"]}
    if len(actual) != check["connection_point_count"] or actual.keys() != expected.keys():
      finding(check, "fail", "stage-interface-inventory", "Exported interface identities differ from the design.")
    for key in sorted(actual.keys() & expected.keys()):
      item, ref = actual[key], expected[key]
      if (item["connection_type"] != ref["connection_type"] or item["purpose"] != "guide"
          or item["prim_path"] != "/World/ConnectionPoints/" + key
          or any(not isinstance(item.get(k), list) or len(item[k]) != 3
                 or not math.dist(item[k], ref[k]) <= 1e-6 for k in ("normal", "position_m"))):
        finding(check, "fail", "stage-interface-drift", f"{key}: wrong interface type, position or normal.", member=key)
    if any(file_digest(path.parent / rel) != dg for rel, dg in check["files"].items()):
      finding(check, "error", "stage-changed-during-validation", "Stage changed during verification.")
  except Exception as exc:
    finding(check, "error", "stage-validation-error", f"{type(exc).__name__}: {exc}")
  return check


def hall_ifc_basis(parts):
  return [{"id": p.part_id, "sku": p.sku, "ifc_class": p.ifc_class, "origin_m": list(p.aabb_min),
           "size_m": [b - a for a, b in zip(p.aabb_min, p.aabb_max, strict=True)]} for p in parts if not p.is_fastener]


def review_hall_ifc(path, input_digest, schedule):
  return verify_ifc_projection(path, input_digest, schedule, "HALL-IFC-001", "STEEL-HALL")


def _export_hall_ifc4x3(ifc_path: Path, hall_id: str, input_digest: str, parts: list[PartRecord]) -> dict[str, Any]:
  import ifcopenshell
  import ifcopenshell.api

  project_key = hashlib.sha256(input_digest.encode("utf-8")).hexdigest()[:16]
  f = ifcopenshell.file(schema="IFC4X3")
  f.header.file_name.name = ifc_path.name
  f.header.file_name.time_stamp = "2000-01-01T00:00:00"
  f.header.file_name.author = ("texsys-structure",)
  f.header.file_name.organization = ("texsys",)

  def _guid(tag: str) -> str:
    return ifcopenshell.guid.compress(uuid5(NAMESPACE_URL, f"{project_key}:{tag}").hex)

  proj = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcProject", name=hall_id)
  proj.GlobalId = _guid("project")
  proj.Description = input_digest
  ifcopenshell.api.run("unit.assign_unit", f, length={"is_metric": True, "raw": "METRE"})
  ctx = ifcopenshell.api.run("context.add_context", f, context_type="Model")
  body = ifcopenshell.api.run("context.add_context", f, context_type="Model", context_identifier="Body", target_view="MODEL_VIEW", parent=ctx)
  site = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcSite", name="Industrial-Site")
  site.GlobalId = _guid("site")
  bldg = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcBuilding", name=hall_id)
  bldg.GlobalId = _guid("building")
  storey = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcBuildingStorey", name="FFL-0.000")
  storey.GlobalId = _guid("storey")
  ifcopenshell.api.run("aggregate.assign_object", f, relating_object=proj, products=[site])
  ifcopenshell.api.run("aggregate.assign_object", f, relating_object=site, products=[bldg])
  ifcopenshell.api.run("aggregate.assign_object", f, relating_object=bldg, products=[storey])

  created_entities: list[Any] = []
  for p in parts:
    if p.is_fastener:
      continue
    ox, oy, oz = float(p.aabb_min[0]), float(p.aabb_min[1]), float(p.aabb_min[2])
    dx, dy, dz = (float(b) - float(a) for a, b in zip(p.aabb_min, p.aabb_max, strict=True))
    if min(dx, dy, dz) <= 0 or not all(math.isfinite(v) for v in (dx, dy, dz)):
      raise ValueError(f"Missing positive coordination bounds for {p.part_id}")
    ent = ifcopenshell.api.run("root.create_entity", f, ifc_class=p.ifc_class, name=p.part_id)
    ent.GlobalId = _guid(p.part_id)
    ent.Tag = p.sku
    created_entities.append(ent)
    rect = f.create_entity(
      "IfcRectangleProfileDef",
      ProfileType="AREA",
      XDim=dx,
      YDim=dy,
      Position=f.create_entity(
        "IfcAxis2Placement2D",
        Location=f.create_entity("IfcCartesianPoint", Coordinates=(dx / 2.0, dy / 2.0)),
      ),
    )
    solid = f.create_entity(
      "IfcExtrudedAreaSolid",
      SweptArea=rect,
      Position=f.create_entity(
        "IfcAxis2Placement3D",
        Location=f.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0)),
        Axis=f.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0)),
        RefDirection=f.create_entity("IfcDirection", DirectionRatios=(1.0, 0.0, 0.0)),
      ),
      ExtrudedDirection=f.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0)),
      Depth=dz,
    )
    rep = f.create_entity(
      "IfcShapeRepresentation",
      ContextOfItems=body,
      RepresentationIdentifier="Body",
      RepresentationType="SweptSolid",
      Items=[solid],
    )
    ent.Representation = f.create_entity("IfcProductDefinitionShape", Representations=[rep])
    ifcopenshell.api.run(
      "geometry.edit_object_placement",
      f,
      product=ent,
      matrix=[[1.0, 0.0, 0.0, ox], [0.0, 1.0, 0.0, oy], [0.0, 0.0, 1.0, oz], [0.0, 0.0, 0.0, 1.0]],
    )
  if created_entities:
    ifcopenshell.api.run("spatial.assign_container", f, relating_structure=storey, products=created_entities)

  ifc_path.parent.mkdir(parents=True, exist_ok=True)
  f.write(str(ifc_path))

  return review_hall_ifc(ifc_path, input_digest, hall_ifc_basis(parts))


# ---------------------------------------------------------------------------
# Public Check & Build Entry Points
# ---------------------------------------------------------------------------

def _evaluate_steel_hall_core(
  project_root: Path,
  *,
  spec_file: str = "src/steel-hall.spec.json",
) -> tuple[dict[str, Any], dict[str, Any] | None, list[tuple[str, MeshData, str, str]], list[PartRecord], list[ConnectionPointSpec], dict[str, Any]]:
  root = project_root.expanduser().resolve()
  spec_path = root / spec_file
  if not spec_path.is_file():
    return {
      "schema_version": 1,
      "status": "error",
      "project_root": str(root),
      "spec_file": spec_file,
      "violations": [],
      "unresolved": [{"reason": "missing-spec-file", "target": spec_file, "message": f"Spec file not found: {spec_path}"}],
    }, None, [], [], [], {}

  try:
    spec = _load_json(spec_path.read_text(encoding="utf-8"))
  except Exception as exc:
    return {
      "schema_version": 1,
      "status": "error",
      "project_root": str(root),
      "spec_file": spec_file,
      "violations": [],
      "unresolved": [{"reason": "invalid-json", "target": spec_file, "message": f"Failed to parse JSON: {exc}"}],
    }, None, [], [], [], {}

  input_digest = canonical_digest(spec)
  unresolved: list[dict[str, Any]] = []
  violations: list[dict[str, Any]] = []

  def _viol(rule: str, target: str, msg: str, **extra: Any) -> None:
    violations.append({"rule": rule, "domain": "STEEL-HALL", "target": target, "message": msg, **extra})

  geo = spec.get("geometry")
  secs = spec.get("sections")
  loads = spec.get("loads_and_fire")
  if not isinstance(geo, dict) or not isinstance(secs, dict) or not isinstance(loads, dict):
    unresolved.append({"reason": "missing-top-section", "target": spec_file, "message": "Spec must define geometry, sections, and loads_and_fire."})
    return {
      "schema_version": 1,
      "status": "indeterminate",
      "input_digest": input_digest,
      "violations": violations,
      "unresolved": unresolved,
    }, spec, [], [], [], {}

  span_m = _req_pos(geo, "span_m", "geometry", unresolved)
  bay_m = _req_pos(geo, "bay_spacing_m", "geometry", unresolved)
  bay_count_f = _req_pos(geo, "bay_count", "geometry", unresolved)
  eave_h = _req_pos(geo, "eave_height_m", "geometry", unresolved)
  slope = _req_nonneg(geo, "roof_slope", "geometry", unresolved)

  col = _parse_h_section(secs.get("column"), "sections.column", unresolved)
  raf = _parse_h_section(secs.get("rafter"), "sections.rafter", unresolved)
  gable_post = _parse_h_section(secs.get("gable_post"), "sections.gable_post", unresolved)
  crane_beam = _parse_h_section(secs.get("crane_beam"), "sections.crane_beam", unresolved)
  purlin = _parse_c_section(secs.get("purlin"), "sections.purlin", unresolved)
  girt = _parse_c_section(secs.get("girt"), "sections.girt", unresolved)

  fy_mpa = _req_pos(loads, "fy_mpa", "loads_and_fire", unresolved)
  e_gpa = _req_pos(loads, "e_gpa", "loads_and_fire", unresolved)
  dead_kpa = _req_pos(loads, "dead_load_kpa", "loads_and_fire", unresolved)
  live_kpa = _req_nonneg(loads, "live_load_kpa", "loads_and_fire", unresolved)
  snow_kpa = _req_nonneg(loads, "snow_load_kpa", "loads_and_fire", unresolved)
  wind_kpa = _req_nonneg(loads, "wind_kpa", "loads_and_fire", unresolved)
  fire_coat_mm = _req_pos(loads, "fire_coating_thickness_mm", "loads_and_fire", unresolved)
  fire_lambda = _req_pos(loads, "fire_coating_lambda_w_mk", "loads_and_fire", unresolved)
  fire_hours = _req_pos(loads, "fire_duration_hours", "loads_and_fire", unresolved)

  if unresolved:
    return {
      "schema_version": 1,
      "status": "indeterminate",
      "project_root": str(root),
      "spec_file": spec_file,
      "input_digest": input_digest,
      "violations": violations,
      "unresolved": unresolved,
    }, spec, [], [], [], {}

  assert span_m is not None and bay_m is not None and bay_count_f is not None and eave_h is not None and slope is not None
  assert col is not None and raf is not None and gable_post is not None and crane_beam is not None and purlin is not None and girt is not None
  assert fy_mpa is not None and e_gpa is not None and dead_kpa is not None and live_kpa is not None and snow_kpa is not None and wind_kpa is not None
  assert fire_coat_mm is not None and fire_lambda is not None and fire_hours is not None

  bay_count = int(round(bay_count_f))
  length_m = bay_m * bay_count
  include_crane = bool(geo.get("include_crane_runway", True))
  crane_rail_h = float(geo.get("crane_rail_height_m", 6.8))
  crane_cap_t = float(geo.get("crane_capacity_t", 10.0))
  mep_point_kn = float(loads.get("mep_hanging_load_kn_per_point", 15.0))
  rafter_defl_ratio = float(loads.get("deflection_limit_ratio", 250.0))

  # Geometric Clearance & Opening Sanity Checks
  if include_crane and crane_rail_h > eave_h - 1.4:
    _viol("HALL-CLEAR-001", "crane_runway", f"Crane rail height {crane_rail_h:.2f} m leaves < 1.4 m headroom below eave {eave_h:.2f} m.")

  openings_cfg = geo.get("openings") or {}
  for d in list(openings_cfg.get("rollup_doors") or []) + list(openings_cfg.get("egress_doors") or []):
    did = str(d.get("id", "door"))
    wl = str(d.get("wall", "")).lower()
    wd = float(d.get("width_m", 0.0))
    hd = float(d.get("height_m", 0.0))
    uc = float(d.get("center_m", 0.0))
    wall_len = length_m if wl in ("south", "north") else span_m
    if hd >= eave_h - 0.5:
      _viol("HALL-CLEAR-001", did, f"Door {did} height {hd:.2f} m violates eave clearance (max {eave_h - 0.5:.2f} m).")
    if wl in ("south", "north") and wd >= bay_m - col.width_m - 0.2:
      _viol("HALL-CLEAR-001", did, f"Side door {did} width {wd:.2f} m exceeds clear bay width {bay_m - col.width_m - 0.2:.2f} m.")
    if uc - wd / 2.0 < 0.3 or uc + wd / 2.0 > wall_len - 0.3:
      _viol("HALL-CLEAR-001", did, f"Door {did} extends outside wall '{wl}' length {wall_len:.2f} m.")

  # Structural Pynite 3D Portal Frame + Fire Analysis
  struct_res = _solve_portal_frame_pynite(
    span_m=span_m,
    bay_spacing_m=bay_m,
    eave_height_m=eave_h,
    roof_slope=slope,
    col=col,
    raf=raf,
    e_gpa=e_gpa,
    fy_mpa=fy_mpa,
    dead_kpa=dead_kpa,
    live_kpa=live_kpa,
    snow_kpa=snow_kpa,
    wind_kpa=wind_kpa,
    mep_point_kn=mep_point_kn,
    mep_points_per_frame=4,
    fire_coat_mm=fire_coat_mm,
    fire_lambda_w_mk=fire_lambda,
    fire_hours=fire_hours,
    rafter_defl_ratio=rafter_defl_ratio,
  )

  if struct_res["column_uls_utilization"] > 1.0:
    _viol("HALL-STEEL-001", "portal_column", f"Column ULS utilization {struct_res['column_uls_utilization']:.3f} > 1.0.")
  if struct_res["rafter_uls_utilization"] > 1.0:
    _viol("HALL-STEEL-001", "portal_rafter", f"Rafter ULS utilization {struct_res['rafter_uls_utilization']:.3f} > 1.0.")
  if struct_res["ridge_sls_deflection_mm"] > struct_res["rafter_defl_limit_mm"]:
    _viol("HALL-STEEL-002", "portal_rafter", f"Ridge deflection {struct_res['ridge_sls_deflection_mm']:.1f} mm > limit {struct_res['rafter_defl_limit_mm']:.1f} mm.")
  if struct_res["eave_sls_drift_mm"] > struct_res["column_drift_limit_mm"]:
    _viol("HALL-STEEL-002", "portal_column", f"Eave lateral drift {struct_res['eave_sls_drift_mm']:.1f} mm > limit {struct_res['column_drift_limit_mm']:.1f} mm.")
  violations.extend(struct_res["equilibrium"]["violations"])
  unresolved.extend(struct_res["equilibrium"]["unresolved"])
  if struct_res["fire_utilization"] > 1.0:
    _viol("HALL-FIRE-001", "fireproofing", f"ISO 834 {fire_hours:.1f}h fire steel temp={struct_res['fire_steel_temp_c']:.1f}°C, utilization={struct_res['fire_utilization']:.3f} > 1.0.")

  # Roof C-Purlin Check (continuous/simply supported conservative envelope)
  purlin_spacing = float(geo.get("purlin_spacing_m", 1.5))
  q_purlin_uls = (1.3 * dead_kpa + 1.5 * max(live_kpa, snow_kpa)) * purlin_spacing  # kN/m
  q_purlin_sls = (dead_kpa + max(live_kpa, snow_kpa)) * purlin_spacing
  m_purlin_knm = q_purlin_uls * (bay_m ** 2) / 8.0
  sigma_purlin_mpa = (m_purlin_knm * 1e-3) / purlin.wx_m3
  purlin_util = sigma_purlin_mpa / (fy_mpa / 1.12)
  defl_purlin_mm = (5.0 * q_purlin_sls * (bay_m ** 4)) / (384.0 * (e_gpa * 1e6) * purlin.ix_m4) * 1000.0
  purlin_defl_lim_mm = (bay_m * 1000.0) / 200.0
  purlin_res = {
    "section": purlin.name,
    "bending_utilization": round(purlin_util, 4),
    "deflection_mm": round(defl_purlin_mm, 2),
    "deflection_limit_mm": round(purlin_defl_lim_mm, 2),
  }
  if purlin_util > 1.0 or defl_purlin_mm > purlin_defl_lim_mm:
    _viol("HALL-PURLIN-001", "roof_purlin", f"Purlin {purlin.name} util={purlin_util:.3f} or defl={defl_purlin_mm:.1f} mm > {purlin_defl_lim_mm:.1f} mm.")

  # Crane Runway Girder Check (if enabled)
  crane_res: dict[str, Any] = {"enabled": include_crane}
  if include_crane:
    # Two-wheel crane bogie max wheel load ~ 0.65 * crane_cap_t * 9.81 kN (with 1.15 dynamic factor)
    p_wheel_kn = 1.15 * 0.65 * crane_cap_t * 9.80665
    m_crane_knm = 1.4 * p_wheel_kn * bay_m / 4.0 + 1.3 * (crane_beam.area_m2 * STEEL_DENSITY_KG_M3 * 9.80665 / 1000.0) * (bay_m ** 2) / 8.0
    sigma_crane_mpa = (m_crane_knm * 1e-3) / crane_beam.wx_m3
    crane_util = sigma_crane_mpa / (fy_mpa / 1.12)
    defl_crane_mm = (p_wheel_kn * (bay_m ** 3)) / (48.0 * (e_gpa * 1e6) * crane_beam.ix_m4) * 1000.0
    crane_defl_lim_mm = (bay_m * 1000.0) / 600.0
    crane_res.update({
      "capacity_t": crane_cap_t,
      "section": crane_beam.name,
      "wheel_load_kn": round(p_wheel_kn, 2),
      "bending_utilization": round(crane_util, 4),
      "deflection_mm": round(defl_crane_mm, 2),
      "deflection_limit_mm": round(crane_defl_lim_mm, 2),
    })
    if crane_util > 1.0 or defl_crane_mm > crane_defl_lim_mm:
      _viol("HALL-CRANE-001", "crane_runway", f"Crane girder {crane_beam.name} util={crane_util:.3f} or defl={defl_crane_mm:.1f} mm > {crane_defl_lim_mm:.1f} mm.")

  # Generate Full 3D Procedural Meshes + BOM Parts + ConnectionPoints
  mesh_entries, parts, cps, mesh_stats = _generate_hall_geometry(spec, col, raf, gable_post, crane_beam, purlin, girt)
  if not mesh_stats["all_watertight"]:
    _viol("HALL-MESH-001", "geometry", f"Non-watertight meshes detected: {mesh_stats['non_watertight_prims'][:5]}")

  bom = _aggregate_bom(parts, input_digest)
  status = "fail" if violations else "indeterminate" if unresolved else "pass"

  report = {
    "schema_version": 1,
    "status": status,
    "hall_id": str(spec.get("hall_id", "steel-hall-shell")),
    "project_root": str(root),
    "spec_file": spec_file,
    "input_digest": input_digest,
    "dimensions_m": {
      "length_m": length_m,
      "span_m": span_m,
      "eave_height_m": eave_h,
      "ridge_height_m": round(eave_h + (span_m / 2.0) * slope, 3),
      "footprint_area_m2": round(length_m * span_m, 2),
    },
    "structural_verification": struct_res,
    "purlin_verification": purlin_res,
    "crane_verification": crane_res,
    "mesh_verification": mesh_stats,
    "connection_points_count": len(cps),
    "bom_summary": bom["summary"],
    "violations": violations,
    "unresolved": unresolved,
  }
  return report, spec, mesh_entries, parts, cps, bom


def evaluate_steel_hall(project_root: Path, *, spec_file: str = "src/steel-hall.spec.json") -> dict[str, Any]:
  """Validate parametric steel-frame hall spec, Pynite 3D portal frame, fire resistance, clearances, and mesh topology."""
  report, _, _, _, _, _ = _evaluate_steel_hall_core(project_root, spec_file=spec_file)
  return report


def build_steel_hall_simready(
  project_root: Path,
  *,
  spec_file: str = "src/steel-hall.spec.json",
  output_dir: str = "build/simready-shell",
) -> dict[str, Any]:
  """Build full SimReady OpenUSD steel-frame hall package, IFC4X3 model, and real piece-count/SKU BOM."""
  root = project_root.expanduser().resolve()
  report, spec, mesh_entries, parts, cps, bom = _evaluate_steel_hall_core(root, spec_file=spec_file)
  if report["status"] in ("error", "indeterminate") or spec is None:
    return report

  hall_id = report["hall_id"]
  out_path = root / output_dir
  out_path.mkdir(parents=True, exist_ok=True)

  usd_files = _write_simready_hall_package(
    out_path, hall_id, spec, mesh_entries, parts, cps, report["structural_verification"], bom,
  )
  basis = hall_stage_basis(spec, cps, bom)
  simready_check = review_hall_stage(Path(usd_files["root_usd"]), report["input_digest"], basis)
  merge_projection(report, "simready_inspection", simready_check)

  ifc_path = out_path / f"{hall_id}.ifc"
  ifc_val = _export_hall_ifc4x3(ifc_path, hall_id, report["input_digest"], parts)
  merge_projection(report, "ifc_validation", ifc_val)

  bom_path = out_path / f"{hall_id}.bom.json"
  rep_path = out_path / f"{hall_id}.report.json"

  report["artifacts"] = {
    "root_usd": Path(usd_files["root_usd"]).relative_to(root).as_posix(),
    "properties_usd": Path(usd_files["properties_usd"]).relative_to(root).as_posix(),
    "connection_points_usd": Path(usd_files["connection_points_usd"]).relative_to(root).as_posix(),
    "materials_usd": Path(usd_files["materials_usd"]).relative_to(root).as_posix(),
    "physics_usd": Path(usd_files["physics_usd"]).relative_to(root).as_posix(),
    "payload_external_usd": Path(usd_files["payload_external_usd"]).relative_to(root).as_posix(),
    "payload_internal_usd": Path(usd_files["payload_internal_usd"]).relative_to(root).as_posix(),
    "ifc": ifc_path.relative_to(root).as_posix(),
    "bom": bom_path.relative_to(root).as_posix(),
    "report": rep_path.relative_to(root).as_posix(),
  }

  write_json(bom_path, bom)
  write_json(rep_path, report)
  return report
