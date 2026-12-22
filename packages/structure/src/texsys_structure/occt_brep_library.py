"""Parametric OpenCASCADE (netgen.occ) B-Rep Component Library for Modular AIDC Containers.

Every structural, envelope, MEP, and IT fit-out component is built with genuine OpenCASCADE
B-rep modeling primitives (WorkPlane extrusion, boolean fuse/cut, fillets, cylinders, spheres,
and 90-degree revolved toroidal elbows) so a single parametric definition simultaneously yields:

1. ISO 10303-21 STEP (.step) manufacturing B-rep assembly via ``Compound(...).WriteStep(...)``
2. Watertight, outward-oriented triangulated meshes (points, face_vertex_counts,
   face_vertex_indices, normals) via ``OCCGeometry(...).GenerateMesh(MESHSURFACE)`` for
   SimReady OpenUSD payloads.

Identical canonical local-space shapes are tessellated once and cached, then translated to each
instance's world origin so full 60+ part container builds complete in a few seconds.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
from typing import Any

import netgen.occ as occ
from netgen.meshing import MeshingStep, SetMessageImportance
import numpy as np


@dataclass(frozen=True)
class TessellatedMesh:
  """Watertight triangulated mesh extracted from an OpenCASCADE B-rep shape."""

  points: tuple[tuple[float, float, float], ...]
  face_vertex_counts: tuple[int, ...]
  face_vertex_indices: tuple[int, ...]
  normals: tuple[tuple[float, float, float], ...]

  @property
  def vertex_count(self) -> int:
    return len(self.points)

  @property
  def triangle_count(self) -> int:
    return len(self.face_vertex_counts)

  def translated(self, dx: float, dy: float, dz: float) -> TessellatedMesh:
    if dx == 0.0 and dy == 0.0 and dz == 0.0:
      return self
    pts = tuple((p[0] + dx, p[1] + dy, p[2] + dz) for p in self.points)
    return TessellatedMesh(
      points=pts,
      face_vertex_counts=self.face_vertex_counts,
      face_vertex_indices=self.face_vertex_indices,
      normals=self.normals,
    )


@dataclass(frozen=True)
class BrepPartGeometry:
  """Single parametric part holding both its positioned OCCT B-rep shape and USD mesh."""

  part_id: str
  role: str
  shape: occ.TopoDS_Shape
  mesh: TessellatedMesh


# Process-local cache of canonical local-space (shape, mesh) keyed by (builder_name, params)
_CANONICAL_CACHE: dict[tuple[Any, ...], tuple[occ.TopoDS_Shape, TessellatedMesh]] = {}


def _shape_key(*vals: Any) -> tuple[Any, ...]:
  """A sub-millimetre change still invalidates the exact shape and its display mesh."""
  return vals


def mesh_fidelity(mesh: TessellatedMesh, solid_m3: float) -> dict[str, Any]:
  """Count unmatched directed edges and compare the signed triangle integral with the source solid."""
  if not math.isfinite(solid_m3) or solid_m3 <= 0.0:
    raise ValueError("Missing positive OCCT volume")
  if not mesh.points or not mesh.face_vertex_counts or any(n != 3 for n in mesh.face_vertex_counts):
    raise ValueError("Expected non-empty triangle mesh")
  points = np.asarray(mesh.points, dtype=np.float64)
  faces = np.asarray(mesh.face_vertex_indices, dtype=np.int64).reshape((mesh.triangle_count, 3))
  if (points.shape != (mesh.vertex_count, 3) or not np.isfinite(points).all()
      or np.min(faces) < 0 or np.max(faces) >= len(points)):
    raise ValueError("Invalid triangle coordinates or indices")
  edges = np.concatenate((faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]))
  # Each undirected edge must be used once in each direction, including component seams.
  keys = np.sort(edges, axis=1)
  codes = keys[:, 0] * len(points) + keys[:, 1]
  _, groups, counts = np.unique(codes, return_inverse=True, return_counts=True)
  balance = np.bincount(groups, weights=np.sign(edges[:, 1] - edges[:, 0]))
  bad_edges = int(np.count_nonzero((counts != 2) | (balance != 0)))
  corners = (points - points.mean(axis=0))[faces]
  a, b, c = corners[:, 0], corners[:, 1], corners[:, 2]
  degenerate = int(np.count_nonzero(np.linalg.norm(np.cross(b - a, c - a), axis=1) <= 2e-11))
  volume = float(np.einsum("ij,ij->", a, np.cross(b, c)) / 6.0)
  error = abs(volume - solid_m3) / solid_m3
  return {"status": "pass" if not (bad_edges or degenerate) and error <= 0.01 else "fail",
          "unpaired_edges": bad_edges, "degenerate_faces": degenerate, "signed_mesh_m3": volume,
          "occt_solid_m3": solid_m3, "relative_volume_error": error, "triangle_count": len(faces),
          "scope": "display-only", "relative_volume_limit": 0.01}


def _fuse_all(shapes: list[occ.TopoDS_Shape]) -> occ.TopoDS_Shape:
  if not shapes:
    raise ValueError("Cannot fuse empty shape list")
  if len(shapes) == 1:
    return shapes[0]
  return occ.Compound(shapes)


def tessellate_shape(
  shape: occ.TopoDS_Shape,
  *,
  maxh: float = 0.65,
  curvaturesafety: float = 1.25,
  grading: float = 0.65,
) -> TessellatedMesh:
  """Tessellate an OCCT TopoDS_Shape into a clean watertight triangle mesh with outward normals."""
  SetMessageImportance(0)
  geo = occ.OCCGeometry(shape)
  mesh = geo.GenerateMesh(
    maxh=maxh,
    curvaturesafety=curvaturesafety,
    grading=grading,
    perfstepsend=MeshingStep.MESHSURFACE,
  )
  coords = np.asarray(mesh.Coordinates(), dtype=np.float64)
  e2d = mesh.Elements2D().NumPy()
  if coords.size == 0 or len(e2d) == 0:
    raise RuntimeError("OCCT surface tessellation produced an empty mesh")

  raw_nodes = np.asarray(e2d["nodes"], dtype=np.int64) - 1  # Netgen uses 1-based point IDs
  tris_list: list[tuple[int, int, int]] = []
  n_pts = coords.shape[0]
  for row in raw_nodes:
    # Netgen 2D elements are 3-node triangles (or padded with -1 if 4 cols)
    valid = [int(idx) for idx in row if 0 <= int(idx) < n_pts]
    if len(valid) == 3:
      tris_list.append((valid[0], valid[1], valid[2]))
    elif len(valid) == 4:
      tris_list.append((valid[0], valid[1], valid[2]))
      tris_list.append((valid[0], valid[2], valid[3]))

  if not np.all(np.isfinite(coords)) or not tris_list:
    raise RuntimeError("Invalid OCCT mesh coordinates or connectivity")

  tris = np.asarray(tris_list, dtype=np.int64)
  v0 = coords[tris[:, 0]]
  v1 = coords[tris[:, 1]]
  v2 = coords[tris[:, 2]]
  cross = np.cross(v1 - v0, v2 - v0)
  areas = 0.5 * np.linalg.norm(cross, axis=1)
  keep = areas > 1e-11
  tris = tris[keep]
  cross = cross[keep]
  v0 = v0[keep]
  v1 = v1[keep]
  v2 = v2[keep]

  if len(tris) == 0:
    raise RuntimeError("OCCT surface tessellation produced only degenerate triangles")

  # Ensure consistent outward winding via signed volume check
  signed_vol = float(np.sum(np.einsum("ij,ij->i", v0, np.cross(v1, v2))) / 6.0)
  if signed_vol < 0.0:
    tris = tris[:, [0, 2, 1]]
    cross = -cross

  # Compact unused vertices
  used = np.unique(tris)
  remap = np.full(n_pts, -1, dtype=np.int64)
  remap[used] = np.arange(len(used), dtype=np.int64)
  compact_coords = coords[used]
  compact_tris = remap[tris]

  # Area-weighted per-vertex outward unit normals
  v_norms = np.zeros_like(compact_coords)
  np.add.at(v_norms, compact_tris[:, 0], cross)
  np.add.at(v_norms, compact_tris[:, 1], cross)
  np.add.at(v_norms, compact_tris[:, 2], cross)
  lens = np.linalg.norm(v_norms, axis=1, keepdims=True)
  safe_lens = np.where(lens > 1e-12, lens, 1.0)
  v_norms = v_norms / safe_lens
  zero_mask = (lens[:, 0] <= 1e-12)
  if np.any(zero_mask):
    v_norms[zero_mask] = np.array([0.0, 0.0, 1.0])

  points_t = tuple((float(p[0]), float(p[1]), float(p[2])) for p in compact_coords)
  normals_t = tuple((float(n[0]), float(n[1]), float(n[2])) for n in v_norms)
  counts_t = (3,) * len(compact_tris)
  indices_t = tuple(int(i) for i in compact_tris.reshape(-1))
  return TessellatedMesh(
    points=points_t,
    face_vertex_counts=counts_t,
    face_vertex_indices=indices_t,
    normals=normals_t,
  )


# ---------------------------------------------------------------------------
# External Container Shell B-Rep Builders (local coordinates [0..dx, 0..dy, 0..dz])
# ---------------------------------------------------------------------------


def make_corrugated_panel(dx: float, dy: float, dz: float, *, orientation: str = "wall_x") -> occ.TopoDS_Shape:
  """Build a trapezoidal corrugated Corten-A side wall, front wall, or roof panel via WorkPlane extrusion."""
  if orientation == "roof":
    # Trapezoidal ribs running along X, profile in XZ plane, extruded along Y by dy
    span = dx
    depth = max(0.014, min(dy, dz))
    pitch = max(0.32, span / max(8, min(22, int(round(span / 0.45)))))
    n_ribs = max(4, int(span / pitch))
    rib_p = span / n_ribs
    sheet_t = min(0.008, depth * 0.25)
    z_lo = 0.0
    z_hi = depth - sheet_t

    # Build closed polygon in XZ plane (WorkPlane normal=-Y, xdir=+X => ydir=+Z)
    wp = occ.WorkPlane(occ.Axes((0.0, 0.0, 0.0), -occ.Y, occ.X))
    top_pts: list[tuple[float, float]] = [(0.0, z_lo)]
    for i in range(n_ribs):
      x0 = i * rib_p
      top_pts.extend(
        [
          (x0 + 0.16 * rib_p, z_lo),
          (x0 + 0.30 * rib_p, z_hi),
          (x0 + 0.70 * rib_p, z_hi),
          (x0 + 0.84 * rib_p, z_lo),
        ]
      )
    top_pts.append((span, z_lo))
    bot_pts = [(x, z + sheet_t) for x, z in reversed(top_pts)]
    poly = top_pts + bot_pts
    wp.MoveTo(*poly[0])
    for pt in poly[1:]:
      wp.LineTo(*pt)
    face = wp.Close().Face()
    return face.Extrude(-dy)  # normal is -Y, so -dy extrudes into +Y [0, dy]

  if orientation == "wall_y":
    # Front bulkhead: span along Y, corrugation depth along X, extruded along Z
    span = dy
    depth = dx
    pitch = max(0.24, span / max(5, min(10, int(round(span / 0.28)))))
    n_ribs = max(4, int(span / pitch))
    rib_p = span / n_ribs
    sheet_t = min(0.008, depth * 0.28)
    x_lo = 0.0
    x_hi = depth - sheet_t

    wp = occ.WorkPlane(occ.Axes((0.0, 0.0, 0.0), occ.Z, occ.X))
    outer: list[tuple[float, float]] = [(x_lo, 0.0)]
    for i in range(n_ribs):
      y0 = i * rib_p
      outer.extend(
        [
          (x_lo, y0 + 0.16 * rib_p),
          (x_hi, y0 + 0.30 * rib_p),
          (x_hi, y0 + 0.70 * rib_p),
          (x_lo, y0 + 0.84 * rib_p),
        ]
      )
    outer.append((x_lo, span))
    inner = [(x + sheet_t, y) for x, y in reversed(outer)]
    # Reverse to ensure counter-clockwise winding in XY plane for +Z extrusion
    poly = list(reversed(outer + inner))
    wp.MoveTo(*poly[0])
    for pt in poly[1:]:
      wp.LineTo(*pt)
    return wp.Close().Face().Extrude(dz)

  # Default: side wall along X, corrugation depth along Y, extruded along Z
  span = dx
  depth = dy
  pitch = max(0.28, span / max(6, min(22, int(round(span / 0.45)))))
  n_ribs = max(4, int(span / pitch))
  rib_p = span / n_ribs
  sheet_t = min(0.008, depth * 0.28)
  y_lo = 0.0
  y_hi = depth - sheet_t

  wp = occ.WorkPlane(occ.Axes((0.0, 0.0, 0.0), occ.Z, occ.X))
  outer_pts: list[tuple[float, float]] = [(0.0, y_lo)]
  for i in range(n_ribs):
    x0 = i * rib_p
    outer_pts.extend(
      [
        (x0 + 0.16 * rib_p, y_lo),
        (x0 + 0.30 * rib_p, y_hi),
        (x0 + 0.70 * rib_p, y_hi),
        (x0 + 0.84 * rib_p, y_lo),
      ]
    )
  outer_pts.append((span, y_lo))
  inner_pts = [(x, y + sheet_t) for x, y in reversed(outer_pts)]
  poly = outer_pts + inner_pts
  wp.MoveTo(*poly[0])
  for pt in poly[1:]:
    wp.LineTo(*pt)
  return wp.Close().Face().Extrude(dz)


def make_iso1161_corner_casting(dx: float = 0.178, dy: float = 0.162, dz: float = 0.118) -> occ.TopoDS_Shape:
  """Build a true ISO 1161 cast-steel corner casting with interior cavity and 3 stadium cutouts."""
  outer = occ.Box((0.0, 0.0, 0.0), (dx, dy, dz))
  wall = 0.022
  cavity = occ.Box((wall, wall, wall), (dx - wall, dy - wall, dz - wall))

  cx, cy, cz = dx * 0.5, dy * 0.5, dz * 0.5

  # Top/Bottom twist-lock stadium slot (along Z, elongated in X)
  rz = min(0.026, dy * 0.18)
  lz = min(0.048, dx * 0.30)
  slot_z = (
    occ.Cylinder((cx - lz * 0.5, cy, -0.01), occ.Z, r=rz, h=dz + 0.02)
    + occ.Cylinder((cx + lz * 0.5, cy, -0.01), occ.Z, r=rz, h=dz + 0.02)
    + occ.Box((cx - lz * 0.5, cy - rz, -0.01), (cx + lz * 0.5, cy + rz, dz + 0.01))
  )

  # Side stadium lifting aperture (along Y, elongated in X)
  ry = min(0.022, dz * 0.21)
  ly = min(0.056, dx * 0.34)
  slot_y = (
    occ.Cylinder((cx - ly * 0.5, -0.01, cz), occ.Y, r=ry, h=dy + 0.02)
    + occ.Cylinder((cx + ly * 0.5, -0.01, cz), occ.Y, r=ry, h=dy + 0.02)
    + occ.Box((cx - ly * 0.5, -0.01, cz - ry), (cx + ly * 0.5, dy + 0.01, cz + ry))
  )

  # End shield/oval aperture (along X, elongated in Z)
  rx = min(0.020, dy * 0.15)
  lx = min(0.030, dz * 0.26)
  slot_x = (
    occ.Cylinder((-0.01, cy, cz - lx * 0.5), occ.X, r=rx, h=dx + 0.02)
    + occ.Cylinder((-0.01, cy, cz + lx * 0.5), occ.X, r=rx, h=dx + 0.02)
    + occ.Box((-0.01, cy - rx, cz - lx * 0.5), (dx + 0.01, cy + rx, cz + lx * 0.5))
  )

  return outer - cavity - slot_z - slot_y - slot_x


def make_cargo_door_leaf(dx: float, dy: float, dz: float, *, hinge_at_low_y: bool = True) -> occ.TopoDS_Shape:
  """Rear cargo door leaf with recessed panels, 2 vertical locking rods, cam keepers, and 3 hinges."""
  slab_t = max(0.024, dx * 0.60)
  slab = occ.Box((0.0, 0.0, 0.0), (slab_t, dy, dz))

  # Carve 3 recessed panel pockets into outer (+X) face
  recess_d = min(0.012, slab_t * 0.40)
  margin_y = min(0.09, dy * 0.12)
  margin_z = 0.14
  n_panels = 3
  pan_h = (dz - 2.0 * margin_z - (n_panels - 1) * 0.08) / n_panels
  for i in range(n_panels):
    z0 = margin_z + i * (pan_h + 0.08)
    pocket = occ.Box((slab_t - recess_d, margin_y, z0), (slab_t + 0.005, dy - margin_y, z0 + pan_h))
    slab = slab - pocket

  parts: list[occ.TopoDS_Shape] = [slab]
  rod_r = 0.013
  rod_x = slab_t + rod_r + 0.004
  # 2 vertical galvanized locking rods + top/bottom cam keepers + handle bracket
  for frac in (0.28, 0.72):
    ry = dy * frac
    parts.append(occ.Cylinder((rod_x, ry, 0.04), occ.Z, r=rod_r, h=dz - 0.08))
    # Top & bottom cam keepers
    parts.append(occ.Box((slab_t - 0.002, ry - 0.032, 0.02), (rod_x + rod_r + 0.006, ry + 0.032, 0.09)))
    parts.append(occ.Box((slab_t - 0.002, ry - 0.032, dz - 0.09), (rod_x + rod_r + 0.006, ry + 0.032, dz - 0.02)))
    # Mid-height lock handle
    parts.append(occ.Box((rod_x, ry - 0.015, dz * 0.36), (rod_x + 0.018, ry + 0.14, dz * 0.36 + 0.032)))

  # 3 heavy-duty exterior hinges along the hinge edge
  hy = 0.025 if hinge_at_low_y else dy - 0.025
  for hz in (dz * 0.16, dz * 0.50, dz * 0.84):
    parts.append(occ.Cylinder((slab_t + 0.010, hy, hz - 0.045), occ.Z, r=0.014, h=0.09))
    strap_y0 = hy if hinge_at_low_y else hy - 0.12
    parts.append(occ.Box((slab_t - 0.002, strap_y0, hz - 0.028), (slab_t + 0.012, strap_y0 + 0.12, hz + 0.028)))

  return _fuse_all(parts)


def make_escape_door(dx: float, dy: float, dz: float) -> occ.TopoDS_Shape:
  """Fire-rated side escape door with frame, recessed leaf, vision lite pocket, and panic push bar."""
  frame = occ.Box((0.0, 0.0, 0.0), (dx, dy, dz))
  leaf_cut = occ.Box((0.055, dy * 0.65, 0.055), (dx - 0.055, dy + 0.01, dz - 0.055))
  body = frame - leaf_cut
  # Recessed door leaf
  leaf = occ.Box((0.06, 0.005, 0.06), (dx - 0.06, dy * 0.72, dz - 0.06))
  # Vision lite window recess
  vis = occ.Box((dx * 0.32, dy * 0.45, dz * 0.62), (dx * 0.68, dy + 0.01, dz * 0.86))
  leaf = leaf - vis
  # Horizontal cylindrical panic crash bar on exterior face
  bar_y = dy + 0.022
  bar_z = dz * 0.46
  bar = occ.Cylinder((dx * 0.14, bar_y, bar_z), occ.X, r=0.016, h=dx * 0.72)
  b1 = occ.Box((dx * 0.14, dy * 0.65, bar_z - 0.025), (dx * 0.20, bar_y + 0.01, bar_z + 0.025))
  b2 = occ.Box((dx * 0.80, dy * 0.65, bar_z - 0.025), (dx * 0.86, bar_y + 0.01, bar_z + 0.025))
  return _fuse_all([body, leaf, bar, b1, b2])


def make_rain_hood_louver(dx: float, dy: float, dz: float) -> occ.TopoDS_Shape:
  """Weatherproof rain-hood louver assembly with sloped visor shroud, perimeter frame, and angled blades."""
  wall_t = 0.016
  # Outer rectangular louver frame (4 perimeter members — avoids coplanar boolean sliver faces)
  bottom_bar = occ.Box((0.0, 0.0, 0.0), (dx, dy, wall_t))
  top_bar = occ.Box((0.0, 0.0, dz - wall_t), (dx, dy, dz))
  left_bar = occ.Box((0.0, 0.0, wall_t), (dx, wall_t, dz - wall_t))
  right_bar = occ.Box((0.0, dy - wall_t, wall_t), (dx, dy, dz - wall_t))

  # Sloped top rain hood visor overhanging front face (clean prism in XZ extruded along +Y)
  visor_drop = min(0.05, dz * 0.08)
  wp = occ.WorkPlane(occ.Axes((0.0, 0.0, 0.0), -occ.Y, occ.X))
  visor_face = (
    wp.MoveTo(0.0, dz + 0.002)
    .LineTo(dx, dz + 0.002 + visor_drop)
    .LineTo(dx, dz + 0.002 + visor_drop + wall_t)
    .LineTo(0.0, dz + 0.002 + wall_t)
    .Close()
    .Face()
  )
  visor = visor_face.Extrude(-dy)

  parts: list[occ.TopoDS_Shape] = [bottom_bar, top_bar, left_bar, right_bar, visor]
  # 6 angled tilted louver blades (38-degree weather deflection)
  n_blades = 6
  z_span = dz - 2.0 * wall_t - 0.04
  step_z = z_span / n_blades
  blade_thick = 0.008
  blade_len = min(dx * 0.72, step_z * 1.1)
  angle = math.radians(38.0)
  bx = blade_len * math.cos(angle)
  bz = blade_len * math.sin(angle)
  inset = wall_t + 0.002
  for i in range(n_blades):
    z_mid = wall_t + 0.02 + (i + 0.5) * step_z
    wp_b = occ.WorkPlane(occ.Axes((0.0, inset, 0.0), -occ.Y, occ.X))
    bf = (
      wp_b.MoveTo(dx * 0.12, z_mid - bz * 0.5)
      .LineTo(dx * 0.12 + bx, z_mid + bz * 0.5)
      .LineTo(dx * 0.12 + bx, z_mid + bz * 0.5 + blade_thick)
      .LineTo(dx * 0.12, z_mid - bz * 0.5 + blade_thick)
      .Close()
      .Face()
    )
    parts.append(bf.Extrude(-(dy - 2.0 * inset)))

  return _fuse_all(parts)


def make_dn150_bolted_flange(dx: float = 0.14, dy: float = 0.285, dz: float = 0.285) -> occ.TopoDS_Shape:
  """DN150 PN16 bolted pipe flange: hollow pipe neck + flange disc + raised face + 8 bolt-circle holes & bolts."""
  cy, cz = dy * 0.5, dz * 0.5
  flange_r = min(dy, dz) * 0.5
  rf_r = flange_r * 0.74
  neck_od_r = flange_r * 0.59
  bore_r = flange_r * 0.50
  flange_t = min(0.026, dx * 0.26)
  rf_t = 0.004

  # Pipe neck + main flange disc + raised face
  neck = occ.Cylinder((flange_t + rf_t, cy, cz), occ.X, r=neck_od_r, h=max(0.04, dx - flange_t - rf_t))
  disc = occ.Cylinder((rf_t, cy, cz), occ.X, r=flange_r, h=flange_t)
  raised = occ.Cylinder((0.0, cy, cz), occ.X, r=rf_r, h=rf_t + 0.002)
  body = neck + disc + raised

  # Hollow bore cut through the entire DN150 assembly
  bore = occ.Cylinder((-0.01, cy, cz), occ.X, r=bore_r, h=dx + 0.02)
  body = body - bore

  # 8 bolt-circle holes boolean-cut through the flange disc + 8 bolt studs
  bcd_r = flange_r * 0.84
  hole_r = 0.011
  bolts: list[occ.TopoDS_Shape] = []
  for i in range(8):
    ang = i * (2.0 * math.pi / 8.0)
    by = cy + bcd_r * math.cos(ang)
    bz = cz + bcd_r * math.sin(ang)
    hole = occ.Cylinder((rf_t - 0.005, by, bz), occ.X, r=hole_r, h=flange_t + 0.012)
    body = body - hole
    # Hex/cylindrical bolt head & nut stud
    bolts.append(occ.Cylinder((rf_t - 0.010, by, bz), occ.X, r=hole_r * 0.78, h=flange_t + 0.022))

  return _fuse_all([body, *bolts])


def make_utility_tap_box(dx: float, dy: float, dz: float) -> occ.TopoDS_Shape:
  """Heavy-duty IP65/NEMA4X stainless tap-off enclosure with sloped rain canopy, recessed door, and 4 cable glands."""
  canopy_h = 0.045
  body_h = dz - canopy_h
  enclosure = occ.Box((0.0, 0.0, 0.0), (dx, dy, body_h))
  # Recessed front (-X) door reveal
  reveal = occ.Box((-0.005, 0.06, 0.08), (0.018, dy - 0.06, body_h - 0.08))
  enclosure = enclosure - reveal
  door_panel = occ.Box((0.008, 0.072, 0.092), (0.026, dy - 0.072, body_h - 0.092))

  # Sloped rain canopy visor on top
  wp = occ.WorkPlane(occ.Axes((0.0, 0.0, 0.0), -occ.Y, occ.X))
  canopy_face = (
    wp.MoveTo(-0.02, body_h)
    .LineTo(dx, body_h)
    .LineTo(dx, dz)
    .LineTo(-0.02, body_h + canopy_h * 0.45)
    .Close()
    .Face()
  )
  canopy = canopy_face.Extrude(-dy)

  parts: list[occ.TopoDS_Shape] = [enclosure, door_panel, canopy]
  # 4 cylindrical heavy-duty cable glands protruding from the bottom face
  for i in range(4):
    gy = dy * (0.20 + i * 0.20)
    gx = dx * 0.48
    # Gland threaded collar + nut + dome
    parts.append(occ.Cylinder((gx, gy, -0.055), occ.Z, r=0.024, h=0.060))
    parts.append(occ.Cylinder((gx, gy, -0.032), occ.Z, r=0.032, h=0.016))

  # Two quarter-turn latches on front door
  for lz in (body_h * 0.30, body_h * 0.70):
    parts.append(occ.Cylinder((-0.008, 0.12, lz), occ.X, r=0.016, h=0.022))

  return _fuse_all(parts)


def make_rhs_hollow_section(dx: float, dy: float, dz: float, *, axis: str = "z", wall_t: float = 0.012) -> occ.TopoDS_Shape:
  """True hollow rectangular structural section (RHS column or top rail) via OCCT boolean subtraction."""
  outer = occ.Box((0.0, 0.0, 0.0), (dx, dy, dz))
  if axis == "z":
    wt = min(wall_t, dx * 0.25, dy * 0.25)
    inner = occ.Box((wt, wt, -0.01), (dx - wt, dy - wt, dz + 0.01))
  elif axis == "x":
    wt = min(wall_t, dy * 0.25, dz * 0.25)
    inner = occ.Box((-0.01, wt, wt), (dx + 0.01, dy - wt, dz - wt))
  else:
    wt = min(wall_t, dx * 0.25, dz * 0.25)
    inner = occ.Box((wt, -0.01, wt), (dx - wt, dy + 0.01, dz - wt))
  return outer - inner


def make_c_channel_beam(dx: float, dy: float, dz: float, *, axis: str = "y") -> occ.TopoDS_Shape:
  """True lipped C-channel steel section extruded along Y (cross-member) or X (side rail / Unistrut)."""
  if axis == "x":
    # Profile in YZ plane (WorkPlane normal=+X, xdir=+Y => ydir=+Z), extruded along +X by dx
    w, h = dy, dz
    t = max(0.004, min(0.009, min(w, h) * 0.14))
    lip = min(h * 0.22, 0.022)
    wp = occ.WorkPlane(occ.Axes((0.0, 0.0, 0.0), occ.X, occ.Y))
    pts = [
      (0.0, 0.0),
      (w, 0.0),
      (w, lip),
      (w - t, lip),
      (w - t, t),
      (t, t),
      (t, h - t),
      (w - t, h - t),
      (w - t, h - lip),
      (w, h - lip),
      (w, h),
      (0.0, h),
    ]
    wp.MoveTo(*pts[0])
    for pt in pts[1:]:
      wp.LineTo(*pt)
    return wp.Close().Face().Extrude(dx)

  # axis == "y": Profile in XZ plane (WorkPlane normal=-Y, xdir=+X => ydir=+Z), extruded along +Y via -dy
  w, h = dx, dz
  t = max(0.004, min(0.008, min(w, h) * 0.15))
  lip = min(h * 0.20, 0.020)
  wp = occ.WorkPlane(occ.Axes((0.0, 0.0, 0.0), -occ.Y, occ.X))
  pts = [
    (0.0, 0.0),
    (w, 0.0),
    (w, lip),
    (w - t, lip),
    (w - t, t),
    (t, t),
    (t, h - t),
    (w - t, h - t),
    (w - t, h - lip),
    (w, h - lip),
    (w, h),
    (0.0, h),
  ]
  wp.MoveTo(*pts[0])
  for pt in pts[1:]:
    wp.LineTo(*pt)
  return wp.Close().Face().Extrude(-dy)


def make_beveled_panel(dx: float, dy: float, dz: float) -> occ.TopoDS_Shape:
  """Chamfered insulated lining / anti-slip subfloor / raised floor deck panel."""
  box = occ.Box((0.0, 0.0, 0.0), (dx, dy, dz))
  chamfer = min(0.006, min(dx, dy, dz) * 0.22)
  try:
    return box.MakeChamfer(box.edges, chamfer)
  except Exception:
    return box


# ---------------------------------------------------------------------------
# Internal Fit-Out Equipment B-Rep Builders
# ---------------------------------------------------------------------------


def make_it_rack(dx: float, dy: float, dz: float, *, u_slots: int = 18) -> occ.TopoDS_Shape:
  """Liquid-cooled / air-cooled / battery IT rack with framed door bezel and internal 18U/42U slot rails."""
  frame_t = 0.045
  outer = occ.Box((0.0, 0.0, 0.0), (dx, dy, dz))
  # Carve front (+Y) and rear (-Y) framed door bezel recesses
  front_recess = occ.Box((frame_t, dy - 0.035, 0.08), (dx - frame_t, dy + 0.01, dz - 0.08))
  rear_recess = occ.Box((frame_t, -0.01, 0.08), (dx - frame_t, 0.035, dz - 0.08))
  body = outer - front_recess - rear_recess

  parts: list[occ.TopoDS_Shape] = [body]
  # 2 vertical internal mounting slot rails visible inside the front bezel
  rail_w = 0.022
  rail_d = 0.018
  parts.append(occ.Box((frame_t + 0.008, dy - 0.032, 0.09), (frame_t + 0.008 + rail_w, dy - 0.032 + rail_d, dz - 0.09)))
  parts.append(occ.Box((dx - frame_t - 0.008 - rail_w, dy - 0.032, 0.09), (dx - frame_t - 0.008, dy - 0.032 + rail_d, dz - 0.09)))

  # Representative U-slot horizontal server bezel ribs inside the framed door
  n_ribs = min(10, max(6, u_slots // 2))
  z_usable = dz - 0.22
  step_z = z_usable / n_ribs
  for i in range(n_ribs):
    rz = 0.11 + i * step_z
    parts.append(
      occ.Box(
        (frame_t + 0.034, dy - 0.028, rz),
        (dx - frame_t - 0.034, dy - 0.010, rz + min(0.018, step_z * 0.22)),
      )
    )
  return _fuse_all(parts)


def make_rack_manifold(dx: float, dy: float, dz: float) -> occ.TopoDS_Shape:
  """Vertical cylindrical stainless-steel 18U rack liquid manifold with QD branch nozzles."""
  r = min(dx, dy) * 0.38
  cx, cy = dx * 0.5, dy * 0.5
  header = occ.Cylinder((cx, cy, 0.02), occ.Z, r=r, h=max(0.1, dz - 0.04))
  cap_b = occ.Cylinder((cx, cy, 0.0), occ.Z, r=r * 1.18, h=0.022)
  cap_t = occ.Cylinder((cx, cy, dz - 0.022), occ.Z, r=r * 1.18, h=0.022)
  parts: list[occ.TopoDS_Shape] = [header, cap_b, cap_t]
  n_qd = 8
  for i in range(n_qd):
    qz = 0.12 + i * ((dz - 0.24) / max(n_qd - 1, 1))
    parts.append(occ.Cylinder((cx, cy - r * 1.4, qz), occ.Y, r=r * 0.36, h=r * 1.4))
  return _fuse_all(parts)


def make_buffer_tank(dx: float, dy: float, dz: float) -> occ.TopoDS_Shape:
  """Cylindrical buffer tank with hemispherical dished heads, 4 tubular support legs, and flanged nozzles."""
  cx, cy = dx * 0.5, dy * 0.5
  r = min(dx, dy) * 0.44
  leg_h = min(0.28, dz * 0.16)
  dome_h = min(r * 0.65, dz * 0.18)
  z_bot_center = leg_h + dome_h
  z_top_center = dz - dome_h - 0.06
  cyl_h = max(0.20, z_top_center - z_bot_center)

  shell = occ.Cylinder((cx, cy, z_bot_center), occ.Z, r=r, h=cyl_h)
  # Hemispherical / spherical cap heads trimmed into the cylinder ends
  top_dome = occ.Sphere((cx, cy, z_top_center), r) * occ.Box((0.0, 0.0, z_top_center), (dx, dy, dz))
  bot_dome = occ.Sphere((cx, cy, z_bot_center), r) * occ.Box((0.0, 0.0, 0.0), (dx, dy, z_bot_center))
  vessel = shell + top_dome + bot_dome

  parts: list[occ.TopoDS_Shape] = [vessel]
  # 4 tubular support legs + base pads
  leg_r = min(0.038, r * 0.11)
  leg_ring = r * 0.72
  for ang_deg in (45.0, 135.0, 225.0, 315.0):
    ang = math.radians(ang_deg)
    lx = cx + leg_ring * math.cos(ang)
    ly = cy + leg_ring * math.sin(ang)
    parts.append(occ.Cylinder((lx, ly, 0.015), occ.Z, r=leg_r, h=leg_h + dome_h * 0.5))
    parts.append(occ.Cylinder((lx, ly, 0.0), occ.Z, r=leg_r * 1.6, h=0.018))

  # Top air-vent nozzle + side inlet/outlet flanged nozzles
  parts.append(occ.Cylinder((cx, cy, z_top_center + r * 0.85), occ.Z, r=0.045, h=max(0.04, dz - (z_top_center + r * 0.85))))
  for nz in (z_bot_center + cyl_h * 0.25, z_bot_center + cyl_h * 0.75):
    parts.append(occ.Cylinder((cx + r * 0.80, cy, nz), occ.X, r=0.055, h=max(0.04, dx * 0.5 - r * 0.80)))
    parts.append(occ.Cylinder((dx - 0.022, cy, nz), occ.X, r=0.088, h=0.020))

  return _fuse_all(parts)


def make_micron_filter(dx: float, dy: float, dz: float) -> occ.TopoDS_Shape:
  """25 um stainless-steel cylindrical filter canister with bolted lid flange, gauge boss, and inlet/outlet nozzles."""
  cx, cy = dx * 0.5, dy * 0.5
  r = min(dx, dy) * 0.36
  can_h = dz * 0.72
  z0 = dz * 0.14
  canister = occ.Cylinder((cx, cy, z0), occ.Z, r=r, h=can_h)
  lid_flange = occ.Cylinder((cx, cy, z0 + can_h - 0.025), occ.Z, r=r * 1.24, h=0.032)
  lid_dome = occ.Sphere((cx, cy, z0 + can_h), r * 0.88) * occ.Box((0.0, 0.0, z0 + can_h), (dx, dy, dz))
  gauge = occ.Cylinder((cx, cy, z0 + can_h + r * 0.72), occ.Z, r=0.022, h=max(0.03, dz - (z0 + can_h + r * 0.72)))
  # Support tripod skirt
  skirt = occ.Cylinder((cx, cy, 0.0), occ.Z, r=r * 0.82, h=z0 + 0.02)
  # Side inlet & outlet nozzles
  inlet = occ.Cylinder((0.0, cy, z0 + can_h * 0.65), occ.X, r=r * 0.34, h=cx)
  outlet = occ.Cylinder((cx, cy, z0 + can_h * 0.28), occ.X, r=r * 0.34, h=cx)
  return _fuse_all([canister, lid_flange, lid_dome, gauge, skirt, inlet, outlet])


def make_fws_pipe_assembly(dx: float, dy: float, dz: float) -> occ.TopoDS_Shape:
  """FWS piping assembly: cylindrical header run, real 90-deg toroidal swept elbow, tees, and bolted flange collars."""
  r = min(dy, dz) * 0.36
  cy, cz = dy * 0.5, dz * 0.5
  bend_r = max(r * 1.5, min(dy, dz) * 0.55)
  straight_len = max(0.25, dx - bend_r - r)

  # Main cylindrical run along X
  main_pipe = occ.Cylinder((bend_r, cy, cz), occ.X, r=r, h=straight_len)

  # Real 90-degree swept toroidal elbow at x = bend_r turning downward (-Z) toward front bulkhead
  wp_el = occ.WorkPlane(occ.Axes((bend_r, cy, cz), occ.X, occ.Z))
  circ = wp_el.Circle(r).Face()
  # Revolve around Y-axis at (bend_r, cy, cz - bend_r) by -90 deg
  elbow = circ.Revolve(occ.Axis((bend_r, cy, cz - bend_r), occ.Y), -90.0)
  # Keep elbow inside bounding box by translating up if needed
  eb_min, _ = elbow.bounding_box
  if eb_min[2] < 0.0:
    elbow = elbow.Move((0.0, 0.0, -eb_min[2]))
  # Ensure straight pipe connects cleanly at the elbow's +X face
  parts: list[occ.TopoDS_Shape] = [main_pipe, elbow]

  # 2 Tee branch fittings downward along the header
  for frac in (0.30, 0.68):
    tx = bend_r + straight_len * frac
    parts.append(occ.Cylinder((tx, cy, 0.0), occ.Z, r=r * 0.62, h=cz))
    parts.append(occ.Cylinder((tx, cy, 0.0), occ.Z, r=r * 0.92, h=0.016))

  # Bolted flange collars at ends and mid-span coupling
  flange_r = min(dy, dz) * 0.49
  for fx in (bend_r + 0.04, bend_r + straight_len * 0.50, bend_r + straight_len - 0.025):
    parts.append(occ.Cylinder((fx, cy, cz), occ.X, r=flange_r, h=0.022))

  return _fuse_all(parts)


def make_cable_tray_ladder(dx: float, dy: float, dz: float) -> occ.TopoDS_Shape:
  """Ladder-type overhead cable tray with two longitudinal C-rails and transverse ladder rungs."""
  rail_w = min(0.030, dy * 0.12)
  rail_l = make_c_channel_beam(dx, rail_w, dz, axis="x")
  rail_r = make_c_channel_beam(dx, rail_w, dz, axis="x").Move((0.0, dy - rail_w, 0.0))
  parts: list[occ.TopoDS_Shape] = [rail_l, rail_r]

  n_rungs = max(6, min(20, int(round(dx / 0.40))))
  step = (dx - 0.16) / max(n_rungs - 1, 1)
  rung_w = 0.024
  rung_h = min(0.022, dz * 0.26)
  for i in range(n_rungs):
    rx = 0.08 + i * step
    parts.append(occ.Box((rx, rail_w * 0.5, 0.008), (rx + rung_w, dy - rail_w * 0.5, 0.008 + rung_h)))
  return _fuse_all(parts)


def make_bent_copper_busbar(dx: float, dy: float, dz: float) -> occ.TopoDS_Shape:
  """3-phase parallel copper busbars with true 90-degree filleted L-bends and insulated support cleats."""
  bar_t = max(0.008, min(0.014, dy * 0.12))
  bar_h = max(0.025, min(0.055, dz * 0.34))
  r_in = max(0.012, min(0.026, (dz - bar_h) * 0.35, (dx - bar_h) * 0.2))
  r_out = r_in + bar_h
  vert_len = max(0.01, dz - r_out)
  horiz_len = max(0.05, dx - r_out)
  parts: list[occ.TopoDS_Shape] = []

  # 3 parallel phase bars (L1, L2, L3) built via turtle-path WorkPlane with true circular arc fillets
  for y_frac in (0.20, 0.50, 0.80):
    by = dy * y_frac - bar_t * 0.5
    wp = occ.WorkPlane(occ.Axes((0.0, by, 0.0), -occ.Y, occ.X))
    face = (
      wp.MoveTo(0.0, 0.0)
      .Line(bar_h)
      .Rotate(90)
      .Line(vert_len)
      .Arc(r_in, -90)
      .Line(horiz_len)
      .Rotate(90)
      .Line(bar_h)
      .Rotate(90)
      .Line(horiz_len)
      .Arc(r_out, 90)
      .Close()
      .Face()
    )
    parts.append(face.Extrude(-bar_t))

  # Insulated phase-spacer cleats along the horizontal run
  n_cleats = max(3, min(7, int(round(dx / 0.90))))
  x_start = max(r_out + 0.08, 0.25)
  x_end = max(x_start + 0.1, dx - 0.15)
  for i in range(n_cleats):
    cx = x_start + i * ((x_end - x_start) / max(n_cleats - 1, 1))
    parts.append(occ.Box((cx, 0.0, dz - bar_h - 0.022), (cx + 0.045, dy, dz - bar_h - 0.002)))

  return _fuse_all(parts)


def make_overhead_busway(dx: float, dy: float, dz: float) -> occ.TopoDS_Shape:
  """Extruded ribbed aluminum overhead busway with periodic tap-off plug-in boxes."""
  # Ribbed cross-section in YZ plane extruded along X
  fin = min(0.014, dy * 0.12)
  wp = occ.WorkPlane(occ.Axes((0.0, 0.0, 0.0), occ.X, occ.Y))
  pts = [
    (fin, 0.0),
    (dy - fin, 0.0),
    (dy - fin, dz * 0.22),
    (dy, dz * 0.22),
    (dy, dz * 0.42),
    (dy - fin, dz * 0.42),
    (dy - fin, dz * 0.58),
    (dy, dz * 0.58),
    (dy, dz * 0.78),
    (dy - fin, dz * 0.78),
    (dy - fin, dz),
    (fin, dz),
    (fin, dz * 0.78),
    (0.0, dz * 0.78),
    (0.0, dz * 0.58),
    (fin, dz * 0.58),
    (fin, dz * 0.42),
    (0.0, dz * 0.42),
    (0.0, dz * 0.22),
    (fin, dz * 0.22),
  ]
  wp.MoveTo(*pts[0])
  for pt in pts[1:]:
    wp.LineTo(*pt)
  trunk = wp.Close().Face().Extrude(dx)
  parts: list[occ.TopoDS_Shape] = [trunk]

  # Periodic tap-off plug-in boxes along the busway
  n_taps = max(3, min(6, int(round(dx / 1.2))))
  for i in range(n_taps):
    tx = 0.35 + i * ((dx - 0.70) / max(n_taps - 1, 1))
    parts.append(occ.Box((tx, -0.01, -0.01), (tx + 0.18, dy + 0.01, dz * 0.45)))

  return _fuse_all(parts)


def make_fire_suppression_skid(dx: float, dy: float, dz: float) -> occ.TopoDS_Shape:
  """Cylindrical gas suppression cylinders with domed shoulders, valve heads, and discharge manifold header."""
  # Handle horizontal overhead suppression header (e.g., BESS overhead manifold) vs vertical bottle skid
  if dx > dz * 2.0:
    return make_fws_pipe_assembly(dx, dy, dz)

  base = occ.Box((0.0, 0.0, 0.0), (dx, dy, 0.06))
  parts: list[occ.TopoDS_Shape] = [base]

  n_cyl = 2 if dx < 1.1 else 3
  r = min(dy * 0.38, (dx / n_cyl) * 0.38)
  cyl_h = dz * 0.64
  shoulder_z = 0.06 + cyl_h
  valve_top_z = min(dz - 0.08, shoulder_z + r + 0.14)
  cy = dy * 0.5

  for i in range(n_cyl):
    cx = dx * ((i + 0.5) / n_cyl)
    bottle = occ.Cylinder((cx, cy, 0.06), occ.Z, r=r, h=cyl_h)
    dome = occ.Sphere((cx, cy, shoulder_z), r) * occ.Box((0.0, 0.0, shoulder_z), (dx, dy, dz))
    valve = occ.Cylinder((cx, cy, shoulder_z + r * 0.85), occ.Z, r=r * 0.28, h=max(0.06, valve_top_z - (shoulder_z + r * 0.85)))
    parts.extend([bottle + dome, valve])

  # Horizontal discharge manifold header pipe linking all cylinder valves
  hdr_r = min(0.032, r * 0.22)
  hdr_z = min(dz - hdr_r - 0.01, valve_top_z + 0.02)
  parts.append(occ.Cylinder((0.04, cy, hdr_z), occ.X, r=hdr_r, h=max(0.10, dx - 0.08)))
  return _fuse_all(parts)


def make_dry_transformer(dx: float, dy: float, dz: float) -> occ.TopoDS_Shape:
  """Cast-resin dry-type transformer with skid base, 3 cylindrical HV/LV coils, core yokes, and bushings."""
  base = occ.Box((0.0, 0.0, 0.0), (dx, dy, 0.12))
  coil_r = min(dy * 0.36, (dx - 0.20) / 6.6)
  coil_h = dz * 0.60
  coil_z0 = 0.24
  lower_yoke = occ.Box((0.12, dy * 0.32, 0.12), (dx - 0.12, dy * 0.68, coil_z0 + 0.02))
  upper_yoke = occ.Box((0.12, dy * 0.32, coil_z0 + coil_h - 0.02), (dx - 0.12, dy * 0.68, coil_z0 + coil_h + 0.14))
  parts: list[occ.TopoDS_Shape] = [base, lower_yoke, upper_yoke]

  for i in range(3):
    cx = dx * (0.22 + i * 0.28)
    cy = dy * 0.5
    parts.append(occ.Cylinder((cx, cy, coil_z0), occ.Z, r=coil_r, h=coil_h))
    # HV porcelain insulator bushing on top
    parts.append(occ.Cylinder((cx, cy, coil_z0 + coil_h + 0.12), occ.Z, r=coil_r * 0.22, h=max(0.08, dz - (coil_z0 + coil_h + 0.14))))
  return _fuse_all(parts)


def make_industrial_cabinet(dx: float, dy: float, dz: float, *, with_pipes: bool = False) -> occ.TopoDS_Shape:
  """CDU / CRAH / Switchgear / PCS industrial cabinet with base plinth, recessed doors, louvers, and top stubs."""
  plinth_h = 0.08
  plinth = occ.Box((0.02, 0.02, 0.0), (dx - 0.02, dy - 0.02, plinth_h))
  body = occ.Box((0.0, 0.0, plinth_h), (dx, dy, dz - 0.06))
  # Recessed front (+Y) double-door reveal
  cut_l = occ.Box((0.06, dy - 0.03, plinth_h + 0.08), (dx * 0.48, dy + 0.01, dz - 0.14))
  cut_r = occ.Box((dx * 0.52, dy - 0.03, plinth_h + 0.08), (dx - 0.06, dy + 0.01, dz - 0.14))
  body = body - cut_l - cut_r

  parts: list[occ.TopoDS_Shape] = [plinth, body]
  # Front louver slats on lower half + HMI bezel on upper right
  for i in range(4):
    lz = plinth_h + 0.18 + i * 0.10
    parts.append(occ.Box((0.10, dy - 0.026, lz), (dx * 0.44, dy - 0.008, lz + 0.025)))
  parts.append(occ.Box((dx * 0.58, dy - 0.024, dz * 0.62), (dx * 0.86, dy - 0.004, dz * 0.78)))

  # Top pipe/bus interface stubs
  if with_pipes:
    for frac in (0.30, 0.70):
      parts.append(occ.Cylinder((dx * frac, dy * 0.5, dz - 0.07), occ.Z, r=min(0.065, dx * 0.08), h=0.07))
  else:
    parts.append(occ.Box((0.04, 0.04, dz - 0.06), (dx - 0.04, dy - 0.04, dz)))

  return _fuse_all(parts)


# ---------------------------------------------------------------------------
# Parametric Dispatcher & STEP Assembly Exporter
# ---------------------------------------------------------------------------


def _build_canonical_for_part(part: dict[str, Any]) -> tuple[occ.TopoDS_Shape, TessellatedMesh]:
  """Build or retrieve cached canonical local-space (TopoDS_Shape, TessellatedMesh) for a part."""
  role = str(part["role"])
  pid = str(part["id"])
  dx, dy, dz = (float(v) for v in part["size_m"])

  # Determine builder kind & meshing coarseness (fast, crisp, deterministic)
  maxh = max(0.35, min(1.2, max(dx, dy, dz) * 0.45))
  curv = 1.25

  if role == "corrugated-wall":
    key = _shape_key("corrugated-wall", dx, dy, dz)
    def builder():
      return make_corrugated_panel(dx, dy, dz, orientation="wall_x")
    maxh = max(0.8, dz * 0.6)
  elif role == "front-wall":
    key = _shape_key("front-wall", dx, dy, dz)
    def builder():
      return make_corrugated_panel(dx, dy, dz, orientation="wall_y")
    maxh = max(0.8, dz * 0.6)
  elif role == "corrugated-roof":
    key = _shape_key("corrugated-roof", dx, dy, dz)
    def builder():
      return make_corrugated_panel(dx, dy, dz, orientation="roof")
    maxh = max(1.0, dy * 0.6)
  elif role == "corner-casting":
    key = _shape_key("corner-casting", dx, dy, dz)
    def builder():
      return make_iso1161_corner_casting(dx, dy, dz)
    maxh = 0.12
    curv = 1.1
  elif role == "cargo-door":
    hinge_low = pid.endswith("_L")
    key = _shape_key("cargo-door", dx, dy, dz, hinge_low)
    def builder():
      return make_cargo_door_leaf(dx, dy, dz, hinge_at_low_y=hinge_low)
    maxh = 0.65
  elif role == "escape-door":
    key = _shape_key("escape-door", dx, dy, dz)
    def builder():
      return make_escape_door(dx, dy, dz)
    maxh = 0.55
  elif role == "rain-hood-louver":
    key = _shape_key("rain-hood-louver", dx, dy, dz)
    def builder():
      return make_rain_hood_louver(dx, dy, dz)
    maxh = 0.35
  elif role == "dn150-flange":
    key = _shape_key("dn150-flange", dx, dy, dz)
    def builder():
      return make_dn150_bolted_flange(dx, dy, dz)
    maxh = 0.12
    curv = 1.15
  elif role == "utility-interface-box":
    key = _shape_key("utility-interface-box", dx, dy, dz)
    def builder():
      return make_utility_tap_box(dx, dy, dz)
    maxh = 0.45
  elif role == "corner-post":
    key = _shape_key("corner-post", dx, dy, dz)
    def builder():
      return make_rhs_hollow_section(dx, dy, dz, axis="z", wall_t=0.012)
    maxh = 0.8
  elif role == "bottom-side-rail":
    key = _shape_key("bottom-side-rail", dx, dy, dz)
    def builder():
      return make_c_channel_beam(dx, dy, dz, axis="x")
    maxh = 1.2
  elif role == "top-side-rail":
    key = _shape_key("top-side-rail", dx, dy, dz)
    def builder():
      return make_rhs_hollow_section(dx, dy, dz, axis="x", wall_t=0.008)
    maxh = 1.2
  elif role == "floor-cross-member":
    key = _shape_key("floor-cross-member", dx, dy, dz)
    def builder():
      return make_c_channel_beam(dx, dy, dz, axis="y")
    maxh = 0.85
  elif role == "overhead-mep-rail":
    key = _shape_key("overhead-mep-rail", dx, dy, dz)
    def builder():
      return make_c_channel_beam(dx, dy, dz, axis="x")
    maxh = 1.2
  elif role in ("subfloor-deck", "thermal-fire-lining", "ceiling-fire-lining", "raised-access-floor"):
    key = _shape_key("beveled-panel", dx, dy, dz)
    def builder():
      return make_beveled_panel(dx, dy, dz)
    maxh = max(1.2, max(dx, dy, dz) * 0.5)
  elif role in ("liquid-cooled-rack", "air-cooled-rack", "battery-rack"):
    u_slots = 18 if role == "liquid-cooled-rack" else 42
    key = _shape_key("it-rack", dx, dy, dz, u_slots)
    def builder():
      return make_it_rack(dx, dy, dz, u_slots=u_slots)
    maxh = 0.65
  elif role == "rack-manifold":
    key = _shape_key("rack-manifold", dx, dy, dz)
    def builder():
      return make_rack_manifold(dx, dy, dz)
    maxh = 0.30
    curv = 1.05
  elif role == "buffer-tank":
    key = _shape_key("buffer-tank", dx, dy, dz)
    def builder():
      return make_buffer_tank(dx, dy, dz)
    maxh = 0.35
    curv = 1.2
  elif role == "micron-filter":
    key = _shape_key("micron-filter", dx, dy, dz)
    def builder():
      return make_micron_filter(dx, dy, dz)
    maxh = 0.04
    curv = 4.5
  elif role == "fws-pipe":
    key = _shape_key("fws-pipe", dx, dy, dz)
    def builder():
      return make_fws_pipe_assembly(dx, dy, dz)
    maxh = 0.55
    curv = 1.15
  elif role == "cable-tray":
    key = _shape_key("cable-tray", dx, dy, dz)
    def builder():
      return make_cable_tray_ladder(dx, dy, dz)
    maxh = 0.80
  elif role in ("shaped-busbar", "dc-busbar"):
    key = _shape_key("bent-busbar", dx, dy, dz)
    def builder():
      return make_bent_copper_busbar(dx, dy, dz)
    maxh = 0.55
  elif role == "busway":
    key = _shape_key("busway", dx, dy, dz)
    def builder():
      return make_overhead_busway(dx, dy, dz)
    maxh = 0.85
  elif role == "fire-suppression":
    key = _shape_key("fire-suppression", dx, dy, dz)
    def builder():
      return make_fire_suppression_skid(dx, dy, dz)
    maxh = 0.30
    curv = 1.15
  elif role in ("dry-transformer", "phase-shift-transformer"):
    key = _shape_key("dry-transformer", dx, dy, dz)
    def builder():
      return make_dry_transformer(dx, dy, dz)
    maxh = 0.45
    curv = 1.15
  else:
    with_pipes = role in ("cdu", "crah", "bess-chiller")
    key = _shape_key("industrial-cabinet", dx, dy, dz, with_pipes)
    def builder():
      return make_industrial_cabinet(dx, dy, dz, with_pipes=with_pipes)
    maxh = 0.65

  cached = _CANONICAL_CACHE.get(key)
  if cached is not None:
    return cached

  shape = builder()
  for safety in dict.fromkeys((curv, max(curv, 4.5), max(curv, 6.5))):
    mesh = tessellate_shape(shape, maxh=maxh, curvaturesafety=safety)
    diagnostics = mesh_fidelity(mesh, float(shape.mass))
    if diagnostics["status"] == "pass":
      break
  else:
    raise RuntimeError(f"{pid}: incomplete OCCT display tessellation: {diagnostics}")
  _CANONICAL_CACHE[key] = (shape, mesh)
  return shape, mesh


def build_part_brep(part: dict[str, Any]) -> BrepPartGeometry:
  """Build a positioned OCCT B-rep shape and watertight triangulated USD mesh for a container part."""
  local_shape, local_mesh = _build_canonical_for_part(part)
  ox, oy, oz = (float(v) for v in part["origin_m"])
  world_shape = local_shape.Move((ox, oy, oz))
  world_shape.name = str(part["id"])
  world_mesh = local_mesh.translated(ox, oy, oz)
  return BrepPartGeometry(
    part_id=str(part["id"]),
    role=str(part["role"]),
    shape=world_shape,
    mesh=world_mesh,
  )


def export_assembly_step(brep_parts: list[BrepPartGeometry], step_path: Path) -> dict[str, Any]:
  """Export a full multi-part OCCT B-rep assembly to ISO 10303-21 STEP (.step) and report entity metrics."""
  step_path.parent.mkdir(parents=True, exist_ok=True)
  compound = occ.Compound([bp.shape for bp in brep_parts])
  compound.WriteStep(str(step_path))
  raw = step_path.read_text(encoding="utf-8", errors="ignore")
  solid_count = sum(max(1, len(bp.shape.solids)) for bp in brep_parts)
  return {
    "step_path": str(step_path),
    "step_size_bytes": step_path.stat().st_size,
    "part_count": len(brep_parts),
    "brep_solid_count": solid_count,
    "has_iso10303_header": "ISO-10303-21;" in raw and "END-ISO-10303-21;" in raw,
    "advanced_face_count": raw.count("ADVANCED_FACE("),
    "cylindrical_surface_count": raw.count("CYLINDRICAL_SURFACE("),
    "toroidal_surface_count": raw.count("TOROIDAL_SURFACE("),
    "spherical_surface_count": raw.count("SPHERICAL_SURFACE("),
  }
