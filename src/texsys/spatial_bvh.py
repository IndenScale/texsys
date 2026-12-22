"""Domain-neutral 3D solid primitives (OBB, CylinderSegment, SweptPolygon), BVH spatial index, and OpenUSD extractor."""

from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
from typing import Any

import numpy as np
from shapely.geometry import Polygon


@dataclass(frozen=True)
class BBox3D:
  min_xyz: tuple[float, float, float]
  max_xyz: tuple[float, float, float]

  def expand(self, margin: float) -> BBox3D:
    return BBox3D(
      (self.min_xyz[0] - margin, self.min_xyz[1] - margin, self.min_xyz[2] - margin),
      (self.max_xyz[0] + margin, self.max_xyz[1] + margin, self.max_xyz[2] + margin),
    )

  def intersects(self, other: BBox3D, tol: float = 0.0) -> bool:
    return (
      self.max_xyz[0] + tol > other.min_xyz[0]
      and other.max_xyz[0] + tol > self.min_xyz[0]
      and self.max_xyz[1] + tol > other.min_xyz[1]
      and other.max_xyz[1] + tol > self.min_xyz[1]
      and self.max_xyz[2] + tol > other.min_xyz[2]
      and other.max_xyz[2] + tol > self.min_xyz[2]
    )

  def surface_area(self) -> float:
    dx = max(0.0, self.max_xyz[0] - self.min_xyz[0])
    dy = max(0.0, self.max_xyz[1] - self.min_xyz[1])
    dz = max(0.0, self.max_xyz[2] - self.min_xyz[2])
    return 2.0 * (dx * dy + dy * dz + dz * dx)

  def center(self) -> tuple[float, float, float]:
    return (
      0.5 * (self.min_xyz[0] + self.max_xyz[0]),
      0.5 * (self.min_xyz[1] + self.max_xyz[1]),
      0.5 * (self.min_xyz[2] + self.max_xyz[2]),
    )


def _merge_bbox(boxes: list[BBox3D]) -> BBox3D:
  return BBox3D(
    (
      min(b.min_xyz[0] for b in boxes),
      min(b.min_xyz[1] for b in boxes),
      min(b.min_xyz[2] for b in boxes),
    ),
    (
      max(b.max_xyz[0] for b in boxes),
      max(b.max_xyz[1] for b in boxes),
      max(b.max_xyz[2] for b in boxes),
    ),
  )


@dataclass(frozen=True)
class ObbPrimitive:
  """Oriented Bounding Box primitive supporting arbitrary 3D rotation."""

  prim_id: str
  category: str
  center: tuple[float, float, float]
  half_extents: tuple[float, float, float]
  axes_3x3: tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]] = (
    (1.0, 0.0, 0.0),
    (0.0, 1.0, 0.0),
    (0.0, 0.0, 1.0),
  )

  def aabb(self) -> BBox3D:
    R = np.asarray(self.axes_3x3, dtype=float)
    e = np.asarray(self.half_extents, dtype=float)
    ext = np.abs(R) @ e
    c = np.asarray(self.center, dtype=float)
    return BBox3D(tuple((c - ext).tolist()), tuple((c + ext).tolist()))


@dataclass(frozen=True)
class CylinderSegmentPrimitive:
  """3D finite cylinder segment (pipes, conduits, busbars, curved approximations)."""

  prim_id: str
  category: str
  p0: tuple[float, float, float]
  p1: tuple[float, float, float]
  radius_m: float

  def aabb(self) -> BBox3D:
    dx = self.p1[0] - self.p0[0]
    dy = self.p1[1] - self.p0[1]
    dz = self.p1[2] - self.p0[2]
    length = math.sqrt(dx * dx + dy * dy + dz * dz)
    if length <= 1e-12:
      r = self.radius_m
      return BBox3D(
        (self.p0[0] - r, self.p0[1] - r, self.p0[2] - r),
        (self.p0[0] + r, self.p0[1] + r, self.p0[2] + r),
      )
    ux, uy, uz = dx / length, dy / length, dz / length
    rx = self.radius_m * math.sqrt(max(0.0, 1.0 - ux * ux))
    ry = self.radius_m * math.sqrt(max(0.0, 1.0 - uy * uy))
    rz = self.radius_m * math.sqrt(max(0.0, 1.0 - uz * uz))
    return BBox3D(
      (min(self.p0[0], self.p1[0]) - rx, min(self.p0[1], self.p1[1]) - ry, min(self.p0[2], self.p1[2]) - rz),
      (max(self.p0[0], self.p1[0]) + rx, max(self.p0[1], self.p1[1]) + ry, max(self.p0[2], self.p1[2]) + rz),
    )


@dataclass(frozen=True)
class SweptPolygonPrimitive:
  """Extruded 2D polygon primitive (swing arcs, irregular halls, pull envelopes)."""

  prim_id: str
  category: str
  polygon_2d_pts: tuple[tuple[float, float], ...]
  z_min: float
  z_max: float

  def shapely_polygon(self) -> Polygon:
    return Polygon(self.polygon_2d_pts)

  def aabb(self) -> BBox3D:
    xs = [p[0] for p in self.polygon_2d_pts]
    ys = [p[1] for p in self.polygon_2d_pts]
    return BBox3D((min(xs), min(ys), self.z_min), (max(xs), max(ys), self.z_max))


SpatialPrimitive = ObbPrimitive | CylinderSegmentPrimitive | SweptPolygonPrimitive


def _closest_points_segments(
  p1: np.ndarray,
  q1: np.ndarray,
  p2: np.ndarray,
  q2: np.ndarray,
) -> tuple[float, np.ndarray, np.ndarray]:
  """Exact minimum distance and closest points between 3D segments [p1,q1] and [p2,q2]."""
  d1 = q1 - p1
  d2 = q2 - p2
  r = p1 - p2
  a = float(np.dot(d1, d1))
  e = float(np.dot(d2, d2))
  f = float(np.dot(d2, r))
  eps = 1e-12

  if a <= eps and e <= eps:
    return float(np.linalg.norm(p1 - p2)), p1, p2
  if a <= eps:
    s = 0.0
    t = max(0.0, min(1.0, f / e))
  else:
    c = float(np.dot(d1, r))
    if e <= eps:
      t = 0.0
      s = max(0.0, min(1.0, -c / a))
    else:
      b = float(np.dot(d1, d2))
      denom = a * e - b * b
      s = max(0.0, min(1.0, (b * f - c * e) / denom)) if abs(denom) > eps else 0.0
      t = (b * s + f) / e
      if t < 0.0:
        t = 0.0
        s = max(0.0, min(1.0, -c / a))
      elif t > 1.0:
        t = 1.0
        s = max(0.0, min(1.0, (b - c) / a))
  c1 = p1 + d1 * s
  c2 = p2 + d2 * t
  return float(np.linalg.norm(c1 - c2)), c1, c2


def _point_to_obb_distance(pt: np.ndarray, obb: ObbPrimitive) -> tuple[float, np.ndarray]:
  """Signed distance (0 inside) and closest point on OBB surface/interior."""
  R = np.asarray(obb.axes_3x3, dtype=float)
  c = np.asarray(obb.center, dtype=float)
  e = np.asarray(obb.half_extents, dtype=float)
  rel = pt - c
  local = R.T @ rel
  clamped = np.clip(local, -e, e)
  closest_world = c + R @ clamped
  dist = float(np.linalg.norm(local - clamped))
  if dist > 1e-12:
    return dist, closest_world
  # Inside OBB: negative distance to nearest face
  pen_axes = e - np.abs(local)
  return -float(np.min(pen_axes)), closest_world


def _obb_obb_signed_distance(a: ObbPrimitive, b: ObbPrimitive) -> tuple[float, tuple[float, float, float]]:
  """Exact SAT test between two OBBs returning signed clearance (negative = penetration) and contact point."""
  Ra = np.asarray(a.axes_3x3, dtype=float)
  Rb = np.asarray(b.axes_3x3, dtype=float)
  ca = np.asarray(a.center, dtype=float)
  cb = np.asarray(b.center, dtype=float)
  ea = np.asarray(a.half_extents, dtype=float)
  eb = np.asarray(b.half_extents, dtype=float)
  T = cb - ca

  axes: list[np.ndarray] = [Ra[:, i] for i in range(3)] + [Rb[:, i] for i in range(3)]
  for i in range(3):
    for j in range(3):
      cr = np.cross(Ra[:, i], Rb[:, j])
      n = float(np.linalg.norm(cr))
      if n > 1e-9:
        axes.append(cr / n)

  max_sep = -float("inf")
  separated = False
  min_axis_gap = float("inf")
  for axis in axes:
    proj_a = sum(float(ea[i] * abs(np.dot(Ra[:, i], axis))) for i in range(3))
    proj_b = sum(float(eb[j] * abs(np.dot(Rb[:, j], axis))) for j in range(3))
    dist_c = abs(float(np.dot(T, axis)))
    gap = dist_c - (proj_a + proj_b)
    if gap > 0.0:
      separated = True
      max_sep = max(max_sep, gap)
    else:
      min_axis_gap = min(min_axis_gap, -gap)

  contact = tuple((0.5 * (ca + cb)).tolist())
  if separated:
    return max_sep, contact
  return -min_axis_gap, contact


def _segment_to_obb_distance(
  p0: np.ndarray,
  p1: np.ndarray,
  obb: ObbPrimitive,
) -> tuple[float, np.ndarray]:
  """Convex distance from segment [p0, p1] to OBB via exact golden-section minimization."""
  # f(t) = dist(p0 + t*(p1-p0), obb) is convex on [0, 1]
  lo, hi = 0.0, 1.0
  gr = (math.sqrt(5.0) - 1.0) * 0.5
  d_vec = p1 - p0
  c_pt = hi - gr * (hi - lo)
  d_pt = lo + gr * (hi - lo)
  fc, _ = _point_to_obb_distance(p0 + c_pt * d_vec, obb)
  fd, _ = _point_to_obb_distance(p0 + d_pt * d_vec, obb)
  for _ in range(36):
    if fc < fd:
      hi = d_pt
      d_pt = c_pt
      fd = fc
      c_pt = hi - gr * (hi - lo)
      fc, _ = _point_to_obb_distance(p0 + c_pt * d_vec, obb)
    else:
      lo = c_pt
      c_pt = d_pt
      fc = fd
      d_pt = lo + gr * (hi - lo)
      fd, _ = _point_to_obb_distance(p0 + d_pt * d_vec, obb)
    if hi - lo < 1e-7:
      break
  t_best = 0.5 * (lo + hi)
  # Check endpoints explicitly as well
  candidates = [(0.0, p0), (1.0, p1), (t_best, p0 + t_best * d_vec)]
  best_dist = float("inf")
  best_pt = p0
  for _, pt in candidates:
    dist, closest = _point_to_obb_distance(pt, obb)
    if dist < best_dist:
      best_dist = dist
      best_pt = 0.5 * (pt + closest)
  return best_dist, best_pt


def _prim_to_2d_polygon(prim: SpatialPrimitive) -> tuple[Polygon, float, float]:
  if isinstance(prim, SweptPolygonPrimitive):
    return prim.shapely_polygon(), prim.z_min, prim.z_max
  if isinstance(prim, CylinderSegmentPrimitive):
    from shapely.geometry import LineString
    line = LineString([(prim.p0[0], prim.p0[1]), (prim.p1[0], prim.p1[1])])
    poly = line.buffer(prim.radius_m)
    z0 = min(prim.p0[2], prim.p1[2]) - prim.radius_m
    z1 = max(prim.p0[2], prim.p1[2]) + prim.radius_m
    return poly, z0, z1
  R = np.asarray(prim.axes_3x3, dtype=float)
  c = np.asarray(prim.center, dtype=float)
  e = np.asarray(prim.half_extents, dtype=float)
  corners_2d: list[tuple[float, float]] = []
  for sx in (-1.0, 1.0):
    for sy in (-1.0, 1.0):
      for sz in (-1.0, 1.0):
        pt = c + R @ np.array([sx * e[0], sy * e[1], sz * e[2]])
        corners_2d.append((float(pt[0]), float(pt[1])))
  from shapely.geometry import MultiPoint
  hull = MultiPoint(corners_2d).convex_hull
  box = prim.aabb()
  return hull, box.min_xyz[2], box.max_xyz[2]


_IDENTITY_AXES = (
  (1.0, 0.0, 0.0),
  (0.0, 1.0, 0.0),
  (0.0, 0.0, 1.0),
)


def _aabb_signed_distance(a: BBox3D, b: BBox3D) -> tuple[float, tuple[float, float, float]]:
  gaps = (
    max(a.min_xyz[0], b.min_xyz[0]) - min(a.max_xyz[0], b.max_xyz[0]),
    max(a.min_xyz[1], b.min_xyz[1]) - min(a.max_xyz[1], b.max_xyz[1]),
    max(a.min_xyz[2], b.min_xyz[2]) - min(a.max_xyz[2], b.max_xyz[2]),
  )
  ca = a.center()
  cb = b.center()
  contact = (0.5 * (ca[0] + cb[0]), 0.5 * (ca[1] + cb[1]), 0.5 * (ca[2] + cb[2]))
  pos = [g for g in gaps if g > 0.0]
  if pos:
    return math.sqrt(sum(g * g for g in pos)), contact
  return max(gaps), contact


def primitive_signed_distance(
  a: SpatialPrimitive,
  b: SpatialPrimitive,
) -> tuple[float, tuple[float, float, float]]:
  """Compute signed clearance (negative = penetration depth in meters) and contact point."""
  if isinstance(a, ObbPrimitive) and isinstance(b, ObbPrimitive):
    if a.axes_3x3 == _IDENTITY_AXES and b.axes_3x3 == _IDENTITY_AXES:
      return _aabb_signed_distance(a.aabb(), b.aabb())
    return _obb_obb_signed_distance(a, b)

  if isinstance(a, CylinderSegmentPrimitive) and isinstance(b, CylinderSegmentPrimitive):
    dist_seg, c1, c2 = _closest_points_segments(
      np.asarray(a.p0, dtype=float),
      np.asarray(a.p1, dtype=float),
      np.asarray(b.p0, dtype=float),
      np.asarray(b.p1, dtype=float),
    )
    signed = dist_seg - (a.radius_m + b.radius_m)
    contact = tuple((0.5 * (c1 + c2)).tolist())
    return signed, contact

  if isinstance(a, CylinderSegmentPrimitive) and isinstance(b, ObbPrimitive):
    dist_seg, pt = _segment_to_obb_distance(
      np.asarray(a.p0, dtype=float), np.asarray(a.p1, dtype=float), b
    )
    return dist_seg - a.radius_m, tuple(pt.tolist())

  if isinstance(a, ObbPrimitive) and isinstance(b, CylinderSegmentPrimitive):
    dist_seg, pt = _segment_to_obb_distance(
      np.asarray(b.p0, dtype=float), np.asarray(b.p1, dtype=float), a
    )
    return dist_seg - b.radius_m, tuple(pt.tolist())

  # SweptPolygonPrimitive vs any primitive: exact Z overlap + Shapely 2D distance/intersection
  poly_a, za0, za1 = _prim_to_2d_polygon(a)
  poly_b, zb0, zb1 = _prim_to_2d_polygon(b)
  z_gap = max(za0, zb0) - min(za1, zb1)
  xy_dist = poly_a.distance(poly_b)
  if z_gap > 0.0 and xy_dist > 0.0:
    dist = math.sqrt(z_gap * z_gap + xy_dist * xy_dist)
  elif z_gap > 0.0:
    dist = z_gap
  elif xy_dist > 0.0:
    dist = xy_dist
  else:
    # Overlapping in both XY and Z
    inter = poly_a.intersection(poly_b)
    pen_xy = math.sqrt(max(0.0, inter.area)) if not inter.is_empty else 0.0
    dist = -min(-z_gap, pen_xy if pen_xy > 0.0 else -z_gap)
  ca = a.aabb().center()
  cb = b.aabb().center()
  return dist, (0.5 * (ca[0] + cb[0]), 0.5 * (ca[1] + cb[1]), 0.5 * (ca[2] + cb[2]))


@dataclass
class _BvhNode:
  bbox: BBox3D
  left: _BvhNode | None = None
  right: _BvhNode | None = None
  indices: tuple[int, ...] = ()


class BvhIndex:
  """Bounding Volume Hierarchy (BVH) index for O(N log N) 3D collision & clearance queries."""

  def __init__(self, primitives: list[SpatialPrimitive] | tuple[SpatialPrimitive, ...]) -> None:
    self.primitives = tuple(primitives)
    self._bboxes = tuple(p.aabb() for p in self.primitives)
    self._id_to_idx = {p.prim_id: idx for idx, p in enumerate(self.primitives)}
    self._root = self._build(list(range(len(self.primitives)))) if self.primitives else None

  def _build(self, idxs: list[int], leaf_size: int = 4) -> _BvhNode:
    box = _merge_bbox([self._bboxes[i] for i in idxs])
    if len(idxs) <= leaf_size:
      return _BvhNode(bbox=box, indices=tuple(idxs))
    dx = box.max_xyz[0] - box.min_xyz[0]
    dy = box.max_xyz[1] - box.min_xyz[1]
    dz = box.max_xyz[2] - box.min_xyz[2]
    axis = 0 if dx >= dy and dx >= dz else (1 if dy >= dz else 2)
    idxs_sorted = sorted(idxs, key=lambda i: self._bboxes[i].center()[axis])
    mid = len(idxs_sorted) // 2
    return _BvhNode(
      bbox=box,
      left=self._build(idxs_sorted[:mid], leaf_size),
      right=self._build(idxs_sorted[mid:], leaf_size),
    )

  def _query_box(self, node: _BvhNode | None, query_box: BBox3D, out: list[int]) -> None:
    if node is None or not node.bbox.intersects(query_box, tol=0.0):
      return
    if node.indices:
      out.extend(node.indices)
      return
    self._query_box(node.left, query_box, out)
    self._query_box(node.right, query_box, out)

  def query_collisions(
    self,
    *,
    min_clearance_m: float = 0.0,
    ignore_pairs: set[frozenset[str]] | None = None,
    ignore_same_category: set[str] | None = None,
    clash_tol_m: float = 1e-4,
    max_results: int | None = None,
  ) -> list[dict[str, Any]]:
    """Query all pairs whose signed clearance is below min_clearance_m."""
    if self._root is None:
      return []
    ignore_pairs = ignore_pairs or set()
    ignore_same_category = ignore_same_category or set()
    results: list[dict[str, Any]] = []
    seen: set[tuple[int, int]] = set()

    for i, prim_a in enumerate(self.primitives):
      q_box = self._bboxes[i].expand(max(0.0, min_clearance_m) + clash_tol_m)
      candidates: list[int] = []
      self._query_box(self._root, q_box, candidates)
      for j in candidates:
        if j <= i:
          continue
        if not q_box.intersects(self._bboxes[j], tol=0.0):
          continue
        pair_key = (i, j)
        if pair_key in seen:
          continue
        seen.add(pair_key)
        prim_b = self.primitives[j]
        if prim_a.category == prim_b.category and prim_a.category in ignore_same_category:
          continue
        if frozenset((prim_a.prim_id, prim_b.prim_id)) in ignore_pairs:
          continue
        signed_dist, contact = primitive_signed_distance(prim_a, prim_b)
        if signed_dist < min_clearance_m - clash_tol_m:
          kind = "CLASH" if signed_dist < -clash_tol_m else "CLEARANCE_VIOLATION"
          results.append({
            "prim_a": prim_a.prim_id,
            "prim_b": prim_b.prim_id,
            "category_a": prim_a.category,
            "category_b": prim_b.category,
            "kind": kind,
            "penetration_mm": round(max(0.0, -signed_dist) * 1000.0, 2),
            "clearance_mm": round(signed_dist * 1000.0, 2),
            "contact_point_3d": [round(contact[0], 4), round(contact[1], 4), round(contact[2], 4)],
          })
          if max_results is not None and len(results) >= max_results:
            return results
    return results

  def nearest_clearance(self, prim_id: str, *, search_radius_m: float = 5.0) -> dict[str, Any] | None:
    idx = self._id_to_idx.get(prim_id)
    if idx is None or self._root is None:
      return None
    prim_a = self.primitives[idx]
    q_box = self._bboxes[idx].expand(search_radius_m)
    candidates: list[int] = []
    self._query_box(self._root, q_box, candidates)
    best: dict[str, Any] | None = None
    best_dist = float("inf")
    for j in candidates:
      if j == idx:
        continue
      prim_b = self.primitives[j]
      dist, contact = primitive_signed_distance(prim_a, prim_b)
      if dist < best_dist:
        best_dist = dist
        best = {
          "prim_a": prim_a.prim_id,
          "prim_b": prim_b.prim_id,
          "clearance_mm": round(dist * 1000.0, 2),
          "contact_point_3d": [round(contact[0], 4), round(contact[1], 4), round(contact[2], 4)],
        }
    return best


def _has_promo_provenance(prim: Any) -> bool:
  rep_attr = prim.GetAttribute("texsys:representation")
  eng_attr = prim.GetAttribute("texsys:engineeringValid")
  rep_val = rep_attr.Get() if rep_attr and rep_attr.IsValid() else None
  eng_val = eng_attr.Get() if eng_attr and eng_attr.IsValid() else None
  return rep_val == "promo_mesh" or eng_val is False


def _is_guide_prim_or_ancestor(prim: Any) -> bool:
  cur = prim
  while cur and cur.IsValid() and not cur.IsPseudoRoot():
    p_attr = cur.GetAttribute("purpose")
    if p_attr and p_attr.IsValid() and p_attr.Get() == "guide":
      return True
    cur = cur.GetParent()
  return False


class MissingGeometryProvenance(ValueError):
  """The scene does not identify trustworthy engineering geometry."""


def _assert_engineering_provenance(prim: Any, require_engineering: bool) -> None:
  cur = prim
  identified = False
  while cur and cur.IsValid() and not cur.IsPseudoRoot():
    if _has_promo_provenance(cur):
      raise ValueError(
        "BREP-PROVENANCE-MISMATCH: promo_mesh / engineeringValid=false USD assets cannot enter engineering BVH collision extraction."
      )
    rep = cur.GetAttribute("texsys:representation")
    if rep and rep.HasValue():
      if rep.Get() != "engineering_brep":
        raise MissingGeometryProvenance(f"{cur.GetPath()}: unknown engineering representation.")
      identified = True
    cur = cur.GetParent()
  if require_engineering and not identified:
    raise MissingGeometryProvenance(f"{prim.GetPath()}: missing engineering representation.")


def extract_usd_primitives(
  usd_path: Path | str, *, allow_promo_mesh: bool = False, require_engineering: bool = False,
) -> tuple[SpatialPrimitive, ...]:
  """Extract ObbPrimitive, CylinderSegmentPrimitive, and Mesh bounds from an OpenUSD stage."""
  from pxr import Gf, Usd, UsdGeom

  path = Path(usd_path)
  if not path.is_file():
    raise FileNotFoundError(f"USD scene not found: {path}")
  if allow_promo_mesh and require_engineering:
    raise ValueError("Engineering extraction cannot opt into visual geometry.")
  stage = Usd.Stage.Open(str(path))
  if not allow_promo_mesh:
    default_prim = stage.GetDefaultPrim()
    if default_prim and default_prim.IsValid() and _has_promo_provenance(default_prim):
      raise ValueError(
        "BREP-PROVENANCE-MISMATCH: promo_mesh / engineeringValid=false USD assets cannot enter engineering BVH collision extraction."
      )
  xform_cache = UsdGeom.XformCache(Usd.TimeCode.Default())
  bbox_cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default"])
  primitives: list[SpatialPrimitive] = []

  for prim in stage.Traverse():
    if not prim.IsActive():
      continue
    if _is_guide_prim_or_ancestor(prim):
      continue
    if not allow_promo_mesh and _has_promo_provenance(prim):
      raise ValueError(
        "BREP-PROVENANCE-MISMATCH: promo_mesh / engineeringValid=false USD assets cannot enter engineering BVH collision extraction."
      )
    if not (
      prim.IsA(UsdGeom.Cube)
      or prim.IsA(UsdGeom.Cylinder)
      or prim.IsA(UsdGeom.Capsule)
      or prim.IsA(UsdGeom.Mesh)
    ):
      continue
    if not allow_promo_mesh:
      _assert_engineering_provenance(prim, require_engineering or prim.IsA(UsdGeom.Mesh))
      if require_engineering and (UsdGeom.GetStageMetersPerUnit(stage) != 1 or UsdGeom.GetStageUpAxis(stage) != "Z"):
        raise MissingGeometryProvenance("Engineering USD must declare metres and a Z-up frame.")
    ident_attr = prim.GetAttribute("texsys:identity")
    cat_attr = prim.GetAttribute("texsys:category")
    prim_id = str(ident_attr.Get()) if ident_attr and ident_attr.HasValue() else str(prim.GetPath())
    category = str(cat_attr.Get()) if cat_attr and cat_attr.HasValue() else str(prim.GetTypeName())

    if prim.IsA(UsdGeom.Cube):
      cube = UsdGeom.Cube(prim)
      size_val = float(cube.GetSizeAttr().Get() or 2.0)
      half_base = 0.5 * size_val
      M = xform_cache.GetLocalToWorldTransform(prim)
      origin = M.Transform(Gf.Vec3d(0.0, 0.0, 0.0))
      # Row vectors in Gf.Matrix4d represent transformed local X/Y/Z axes
      axes = []
      half_extents = []
      for r_idx in range(3):
        v = np.array([float(M[r_idx][0]), float(M[r_idx][1]), float(M[r_idx][2])], dtype=float)
        scale_r = float(np.linalg.norm(v))
        if scale_r <= 1e-12:
          unit_v = np.array([1.0 if k == r_idx else 0.0 for k in range(3)], dtype=float)
        else:
          unit_v = v / scale_r
        axes.append(unit_v)
        half_extents.append(max(1e-6, half_base * scale_r))
      # Convert column-wise axes_3x3
      axes_mat = (
        (float(axes[0][0]), float(axes[1][0]), float(axes[2][0])),
        (float(axes[0][1]), float(axes[1][1]), float(axes[2][1])),
        (float(axes[0][2]), float(axes[1][2]), float(axes[2][2])),
      )
      primitives.append(
        ObbPrimitive(
          prim_id=prim_id,
          category=category,
          center=(float(origin[0]), float(origin[1]), float(origin[2])),
          half_extents=(half_extents[0], half_extents[1], half_extents[2]),
          axes_3x3=axes_mat,
        )
      )
      continue

    if prim.IsA(UsdGeom.Cylinder) or prim.IsA(UsdGeom.Capsule):
      geom = UsdGeom.Cylinder(prim) if prim.IsA(UsdGeom.Cylinder) else UsdGeom.Capsule(prim)
      radius = float(geom.GetRadiusAttr().Get() or 0.1)
      height = float(geom.GetHeightAttr().Get() or 1.0)
      axis_tok = str(geom.GetAxisAttr().Get() or "Z")
      axis_idx = {"X": 0, "Y": 1, "Z": 2}.get(axis_tok, 2)
      local_p0 = [0.0, 0.0, 0.0]
      local_p1 = [0.0, 0.0, 0.0]
      local_p0[axis_idx] = -0.5 * height
      local_p1[axis_idx] = 0.5 * height
      M = xform_cache.GetLocalToWorldTransform(prim)
      wp0 = M.Transform(Gf.Vec3d(*local_p0))
      wp1 = M.Transform(Gf.Vec3d(*local_p1))
      # Estimate radial scale perpendicular to axis
      perp_scales = []
      for r_idx in range(3):
        if r_idx != axis_idx:
          v = np.array([float(M[r_idx][0]), float(M[r_idx][1]), float(M[r_idx][2])], dtype=float)
          perp_scales.append(float(np.linalg.norm(v)))
      rad_scale = max(perp_scales) if perp_scales else 1.0
      primitives.append(
        CylinderSegmentPrimitive(
          prim_id=prim_id,
          category=category,
          p0=(float(wp0[0]), float(wp0[1]), float(wp0[2])),
          p1=(float(wp1[0]), float(wp1[1]), float(wp1[2])),
          radius_m=max(1e-6, radius * rad_scale),
        )
      )
      continue

    if prim.IsA(UsdGeom.Mesh):
      rng = bbox_cache.ComputeWorldBound(prim).ComputeAlignedRange()
      lo, hi = rng.GetMin(), rng.GetMax()
      hx = max(1e-6, 0.5 * (float(hi[0]) - float(lo[0])))
      hy = max(1e-6, 0.5 * (float(hi[1]) - float(lo[1])))
      hz = max(1e-6, 0.5 * (float(hi[2]) - float(lo[2])))
      cx = 0.5 * (float(lo[0]) + float(hi[0]))
      cy = 0.5 * (float(lo[1]) + float(hi[1]))
      cz = 0.5 * (float(lo[2]) + float(hi[2]))
      primitives.append(
        ObbPrimitive(
          prim_id=prim_id,
          category=category,
          center=(cx, cy, cz),
          half_extents=(hx, hy, hz),
        )
      )

  return tuple(primitives)
