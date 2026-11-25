"""Preview named USD documents, editor buffers and immutable build snapshots."""

import json
import math
from collections import OrderedDict
from pathlib import Path
from threading import Lock
from time import monotonic

from pxr import Gf, Sdf, Tf, Usd, UsdGeom, UsdShade

from texsys.evidence import canonical_digest, file_digest
from texsys.project import ProjectError

from .preview import ProjectPreview, _directory_stamp, _inside, file_stamp
from .resources import MAX_PREVIEW_BYTES, file_version, version as content_version, resource_path


USD_SUFFIXES = {".usd", ".usda", ".usdc"}
_MAX_LAYER_BYTES = 32 * 1024 * 1024
_MAX_LAYERS = 64
_MAX_ELEMENTS = 300_000
_MAX_CACHED_SCENES = 6
_SCENE_CACHE_BYTES = 96 * 1024 * 1024
_DRAFT_CACHE_SECONDS = 10
_BOX_FACES = ((0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1),
              (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3))


def _scene_layers(path: Path, root: Path, validate, watch) -> dict[Path, Sdf.Layer]:
  layers = {}
  pending = [path]
  while pending:
    candidate = pending.pop()
    if any(part.is_symlink() for part in (candidate, *candidate.parents)):
      raise ProjectError("USD preview does not load symbolic links.")
    watch(candidate)
    file = candidate.resolve()
    if file in layers:
      continue
    if not file.is_relative_to(root) or file.suffix.lower() not in USD_SUFFIXES:
      raise ProjectError("USD preview only loads recorded layers inside its build snapshot.")
    validate(file)
    if not file.is_file():
      raise ProjectError(f"Missing USD layer: {file.relative_to(root)}")
    if len(layers) >= _MAX_LAYERS or file.stat().st_size > _MAX_LAYER_BYTES:
      raise ProjectError("USD layer limit exceeded for scene preview.")
    layer = Sdf.Layer.FindOrOpen(str(file))
    if layer is None:
      raise ProjectError(f"Cannot open USD layer: {file.relative_to(root)}")
    layer.Reload()
    layers[file] = layer
    pending.extend(file.parent / name for name in layer.GetCompositionAssetDependencies())
  return layers


def _box(low, high):
  points = [(x, y, z) for x in (low[0], high[0]) for y in (low[1], high[1]) for z in (low[2], high[2])]
  return points, _BOX_FACES


def _cylinder(radius: float, height: float, axis: str, segments: int = 12):
  half = height / 2.0
  points = []
  for end in (-half, half):
    for i in range(segments):
      angle = (2.0 * math.pi * i) / segments
      c, s = radius * math.cos(angle), radius * math.sin(angle)
      if axis == "X":
        points.append((end, c, s))
      elif axis == "Y":
        points.append((c, end, s))
      else:
        points.append((c, s, end))
  faces = []
  for i in range(segments):
    nxt = (i + 1) % segments
    faces.append([i, nxt, segments + nxt, segments + i])
  faces.append(list(range(segments - 1, -1, -1)))
  faces.append(list(range(segments, 2 * segments)))
  return points, faces


def _is_axis_aligned_box(pts: list[tuple[float, float, float]], faces: list, lo: tuple[float, float, float], hi: tuple[float, float, float]) -> bool:
  if len(pts) != 8 or len(faces) != 6:
    return False
  tol = 1e-4
  for x, y, z in pts:
    if (min(abs(x - lo[0]), abs(x - hi[0])) > tol
        or min(abs(y - lo[1]), abs(y - hi[1])) > tol
        or min(abs(z - lo[2]), abs(z - hi[2])) > tol):
      return False
  return True


def _triangulate(pts: list[tuple[float, float, float]], faces: list):
  tris = []
  for face in faces:
    if len(face) < 3:
      continue
    v0 = pts[face[0]]
    for k in range(1, len(face) - 1):
      v1, v2 = pts[face[k]], pts[face[k + 1]]
      e1x, e1y, e1z = v1[0] - v0[0], v1[1] - v0[1], v1[2] - v0[2]
      e2x, e2y, e2z = v2[0] - v0[0], v2[1] - v0[1], v2[2] - v0[2]
      nx = e1y * e2z - e1z * e2y
      ny = e1z * e2x - e1x * e2z
      nz = e1x * e2y - e1y * e2x
      nlen = math.sqrt(nx * nx + ny * ny + nz * nz)
      if nlen <= 1e-12:
        continue
      nx /= nlen
      ny /= nlen
      nz /= nlen
      d = nx * v0[0] + ny * v0[1] + nz * v0[2]
      tlo = (min(v0[0], v1[0], v2[0]), min(v0[1], v1[1], v2[1]), min(v0[2], v1[2], v2[2]))
      thi = (max(v0[0], v1[0], v2[0]), max(v0[1], v1[1], v2[1]), max(v0[2], v1[2], v2[2]))
      tris.append((v0, v1, v2, (nx, ny, nz), d, tlo, thi))
  return tris


def _seg_pierces_tri(p, q, v0, v1, v2, n, d, margin: float) -> bool:
  dp = n[0] * p[0] + n[1] * p[1] + n[2] * p[2] - d
  dq = n[0] * q[0] + n[1] * q[1] + n[2] * q[2] - d
  if not ((dp > margin and dq < -margin) or (dp < -margin and dq > margin)):
    return False
  t = dp / (dp - dq)
  ix = p[0] + t * (q[0] - p[0])
  iy = p[1] + t * (q[1] - p[1])
  iz = p[2] + t * (q[2] - p[2])
  # Point-in-triangle check via edge cross products along normal n (strict interior with margin)
  for a, b in ((v0, v1), (v1, v2), (v2, v0)):
    ex, ey, ez = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    px, py, pz = ix - a[0], iy - a[1], iz - a[2]
    cx = ey * pz - ez * py
    cy = ez * px - ex * pz
    cz = ex * py - ey * px
    elen = math.sqrt(ex * ex + ey * ey + ez * ez)
    if elen <= 1e-12:
      return False
    if (cx * n[0] + cy * n[1] + cz * n[2]) <= margin * elen:
      return False
  return True


def _point_strictly_in_box(pt, lo, hi, margin: float) -> bool:
  return (lo[0] + margin < pt[0] < hi[0] - margin
          and lo[1] + margin < pt[1] < hi[1] - margin
          and lo[2] + margin < pt[2] < hi[2] - margin)


def _point_strictly_in_mesh(pt, tris, lo, hi, margin: float) -> bool:
  if not _point_strictly_in_box(pt, lo, hi, margin):
    return False
  # Cast ray along +X with tiny irrational-like tilt in Y/Z to avoid hitting shared edges/vertices
  dx, dy, dz = 1.0, 1.37e-5, 2.71e-5
  hits = 0
  ox, oy, oz = pt
  for v0, v1, v2, n, d, tlo, thi in tris:
    if thi[0] < ox or tlo[1] > oy + 1e-2 or thi[1] < oy - 1e-2 or tlo[2] > oz + 1e-2 or thi[2] < oz - 1e-2:
      continue
    e1x, e1y, e1z = v1[0] - v0[0], v1[1] - v0[1], v1[2] - v0[2]
    e2x, e2y, e2z = v2[0] - v0[0], v2[1] - v0[1], v2[2] - v0[2]
    hx, hy, hz = dy * e2z - dz * e2y, dz * e2x - dx * e2z, dx * e2y - dy * e2x
    a = e1x * hx + e1y * hy + e1z * hz
    if abs(a) < 1e-12:
      continue
    f = 1.0 / a
    sx, sy, sz = ox - v0[0], oy - v0[1], oz - v0[2]
    u = f * (sx * hx + sy * hy + sz * hz)
    if u < 0.0 or u > 1.0:
      continue
    qx, qy, qz = sy * e1z - sz * e1y, sz * e1x - sx * e1z, sx * e1y - sy * e1x
    v = f * (dx * qx + dy * qy + dz * qz)
    if v < 0.0 or u + v > 1.0:
      continue
    t = f * (e2x * qx + e2y * qy + e2z * qz)
    if t > margin:
      hits += 1
  return (hits % 2) == 1


def _meshes_strictly_intersect(obj1, obj2, lo1, hi1, lo2, hi2, is_box1: bool, is_box2: bool,
                               tri_cache: dict, margin: float) -> bool:
  id1, id2 = obj1["prim_path"], obj2["prim_path"]
  if is_box1 and any(_point_strictly_in_box(pt, lo1, hi1, margin) for pt in obj2["points"]):
    return True
  if is_box2 and any(_point_strictly_in_box(pt, lo2, hi2, margin) for pt in obj1["points"]):
    return True
  t1 = tri_cache.get(id1)
  if t1 is None:
    t1 = _triangulate(obj1["points"], obj1["faces"])
    tri_cache[id1] = t1
  t2 = tri_cache.get(id2)
  if t2 is None:
    t2 = _triangulate(obj2["points"], obj2["faces"])
    tri_cache[id2] = t2
  # Filter triangles to the AABB intersection region
  ilo = (max(lo1[0], lo2[0]) - margin, max(lo1[1], lo2[1]) - margin, max(lo1[2], lo2[2]) - margin)
  ihi = (min(hi1[0], hi2[0]) + margin, min(hi1[1], hi2[1]) + margin, min(hi1[2], hi2[2]) + margin)
  sub1 = [t for t in t1 if t[6][0] >= ilo[0] and t[5][0] <= ihi[0] and t[6][1] >= ilo[1] and t[5][1] <= ihi[1] and t[6][2] >= ilo[2] and t[5][2] <= ihi[2]]
  sub2 = [t for t in t2 if t[6][0] >= ilo[0] and t[5][0] <= ihi[0] and t[6][1] >= ilo[1] and t[5][1] <= ihi[1] and t[6][2] >= ilo[2] and t[5][2] <= ihi[2]]
  if not sub1 or not sub2:
    # Still check full containment when one solid is strictly inside the other
    if not is_box2 and t2 and _point_strictly_in_mesh(obj1["points"][0], t2, lo2, hi2, margin):
      return True
    if not is_box1 and t1 and _point_strictly_in_mesh(obj2["points"][0], t1, lo1, hi1, margin):
      return True
    return False
  for a0, a1, a2, na, da, alo, ahi in sub1:
    for b0, b1, b2, nb, db, blo, bhi in sub2:
      if (ahi[0] < blo[0] or alo[0] > bhi[0]
          or ahi[1] < blo[1] or alo[1] > bhi[1]
          or ahi[2] < blo[2] or alo[2] > bhi[2]):
        continue
      for p, q in ((a0, a1), (a1, a2), (a2, a0)):
        if _seg_pierces_tri(p, q, b0, b1, b2, nb, db, margin):
          return True
      for p, q in ((b0, b1), (b1, b2), (b2, b0)):
        if _seg_pierces_tri(p, q, a0, a1, a2, na, da, margin):
          return True
  # Check full containment (one solid completely inside another without crossing faces)
  if not is_box2 and t2:
    for pt in obj1["points"][:4]:
      if _point_strictly_in_mesh(pt, t2, lo2, hi2, margin):
        return True
  if not is_box1 and t1:
    for pt in obj2["points"][:4]:
      if _point_strictly_in_mesh(pt, t1, lo1, hi1, margin):
        return True
  return False


def _validate_scene_geometry(objects: list[dict]) -> None:
  """Reject scenes with 3D solid clashes or near-coplanar Z-fighting faces instead of rendering broken geometry."""
  solids = []
  for obj in objects:
    if obj.get("envelope") or obj.get("type") not in {"Cube", "Mesh"}:
      continue
    pts = obj.get("points")
    if not pts:
      continue
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    zs = [p[2] for p in pts]
    lo = (min(xs), min(ys), min(zs))
    hi = (max(xs), max(ys), max(zs))
    is_box = _is_axis_aligned_box(pts, obj.get("faces") or (), lo, hi)
    solids.append((lo[0], hi[0], lo, hi, obj["prim_path"], is_box, obj))
  if len(solids) < 2 or len(solids) > 5000:
    return
  solids.sort(key=lambda item: item[0])

  clash_tol = 1e-3      # > 1 mm 3D volume intersection
  zfight_gap = 4e-3     # <= 4 mm gap between parallel faces on a thin overlay or same-side face
  min_face_span = 5e-3  # >= 5 mm overlap on the other 2 axes
  thin_limit = 6e-3     # ultra-thin overlays/decals (< 6 mm) are prone to depth-buffer Z-fighting;
                        # solid opposite-facing flush butt joints (>= 6 mm, zero overlap) are permitted.

  tri_cache: dict = {}
  defects: list[str] = []
  n = len(solids)
  for i in range(n):
    x1_lo, x1_hi, lo1, hi1, p1, is_box1, obj1 = solids[i]
    for j in range(i + 1, n):
      x2_lo, x2_hi, lo2, hi2, p2, is_box2, obj2 = solids[j]
      if x2_lo > x1_hi + zfight_gap:
        break
      ox = min(hi1[0], hi2[0]) - max(lo1[0], lo2[0])
      oy = min(hi1[1], hi2[1]) - max(lo1[1], lo2[1])
      oz = min(hi1[2], hi2[2]) - max(lo1[2], lo2[2])
      # 1. Hard 3D solid volume intersection (穿模)
      if ox > clash_tol and oy > clash_tol and oz > clash_tol:
        if is_box1 and is_box2:
          clashes = True
        else:
          clashes = _meshes_strictly_intersect(obj1, obj2, lo1, hi1, lo2, hi2, is_box1, is_box2, tri_cache, clash_tol)
        if clashes:
          defects.append(f"[穿模/Clash] {p1} <-> {p2} (重叠 {ox*1000:.1f}×{oy*1000:.1f}×{oz*1000:.1f} mm)")
          if len(defects) >= 8:
            break
          continue
      # 2. Same-side coplanar or ultra-thin overlay Z-fighting faces (共面闪烁, axis-aligned boxes)
      if not (is_box1 and is_box2):
        continue
      overlaps = (ox, oy, oz)
      for axis in range(3):
        a, b = (axis + 1) % 3, (axis + 2) % 3
        if overlaps[a] <= min_face_span or overlaps[b] <= min_face_span:
          continue
        # Same-side faces within 4mm (e.g. two overlapping floor strips at same Z)
        if abs(lo1[axis] - lo2[axis]) <= zfight_gap or abs(hi1[axis] - hi2[axis]) <= zfight_gap:
          if overlaps[axis] > -zfight_gap:
            defects.append(f"[共面闪烁/Z-Fighting] {p1} <-> {p2} (轴{axis}同向面距 <= 4 mm)")
            break
        # Ultra-thin overlay (< 6 mm) resting within 4mm of a parallel face (e.g. 2mm floor strip or 3mm veneer)
        t1 = hi1[axis] - lo1[axis]
        t2 = hi2[axis] - lo2[axis]
        if (t1 < thin_limit - 1e-6 or t2 < thin_limit - 1e-6) and -zfight_gap <= overlaps[axis] <= clash_tol:
          defects.append(f"[薄层贴面闪烁/Thin-Face Z-Fighting] {p1} <-> {p2} (轴{axis}净缝 {-overlaps[axis]*1000:.1f} mm)")
          break
      if len(defects) >= 8:
        break
    if len(defects) >= 8:
      break

  if defects:
    detail = "; ".join(defects[:5])
    raise ProjectError(
      f"USD 场景几何质量门禁拦截（检出 {len(defects)}+ 处穿模或共面 Z-fighting 闪烁，已禁止渲染）：{detail}"
    )


_FACETS = ("discipline", "level", "zone", "material", "role")


def _inspectable(value):
  if type(value) in (str, bool, int):
    return value[:512] if isinstance(value, str) else value
  if type(value) is float and math.isfinite(value):
    return value
  return None


def _authored_metadata(node):
  facets, properties = {}, {}
  for facet in _FACETS:
    attr = node.GetAttribute(f"texsys:{facet}")
    value = attr.Get() if attr else node.GetCustomDataByKey(f"texsys:{facet}")
    if isinstance(value, str) and value.strip():
      facets[facet] = value.strip()[:128]
  path = str(node.GetPath())
  for attr in node.GetAuthoredAttributes():
    if len(properties) >= 32:
      break
    if not attr.IsCustom() or attr.GetTypeName().isArray:
      continue
    value = _inspectable(attr.Get())
    if value is not None:
      item = {"value": value, "prim": path}
      unit = attr.GetCustomDataByKey("unit")
      if isinstance(unit, str) and unit:
        item["unit"] = unit[:32]
      properties[attr.GetName()] = item
  return facets, properties, path if node.HasAttribute("texsys:assembly") else None


def _scene_metadata(prim, collections, authored):
  facets, properties = {}, {}
  assembly = None
  node = prim
  while node and not node.IsPseudoRoot():
    path = node.GetPath()
    if path not in authored:
      authored[path] = _authored_metadata(node)
    local_facets, local_properties, local_assembly = authored[path]
    assembly = assembly or local_assembly
    for name, value in local_facets.items():
      facets.setdefault(name, value)
    for name, value in local_properties.items():
      if len(properties) >= 32:
        break
      properties.setdefault(name, value)
    node = node.GetParent()
  if "material" not in facets:
    material, _ = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()
    if material:
      facets["material"] = str(material.GetPath())
  memberships = [name for name, query in collections if query.IsPathIncluded(prim.GetPath())]
  color_var = UsdGeom.PrimvarsAPI(prim).FindPrimvarWithInheritance("displayColor")
  colors = color_var.Get() if color_var else None
  color = tuple(colors[0]) if colors and len(colors) == 1 and all(map(math.isfinite, colors[0])) else None
  return {"facets": facets, "properties": properties, "collections": memberships, "color": color,
          **({"owner_path": assembly} if assembly else {})}


def _geometry(stage, source_map):
  transforms = UsdGeom.XformCache()
  prims = list(stage.Traverse(Usd.TraverseInstanceProxies()))
  collections = [(str(collection.GetCollectionPath()), collection.ComputeMembershipQuery())
                 for prim in prims for collection in Usd.CollectionAPI.GetAllCollections(prim)]
  # Earlier texsys exports use Z-up meters without authoring stage metadata.
  legacy_layout = any(prim.HasAttribute("texsys:identity") for prim in prims)
  y_up = ((stage.HasAuthoredMetadata("upAxis") or not legacy_layout)
          and UsdGeom.GetStageUpAxis(stage) == UsdGeom.Tokens.y)
  meters = 1 if legacy_layout and not stage.HasAuthoredMetadata("metersPerUnit") else UsdGeom.GetStageMetersPerUnit(stage)
  objects = []
  authored = {}
  elements = 0
  for prim in prims:
    kind = prim.GetTypeName()
    if kind not in {"Mesh", "Cube", "Cylinder", "BrepArray"} or UsdGeom.Imageable(prim).ComputeVisibility() == UsdGeom.Tokens.invisible:
      continue
    if kind == "Mesh":
      mesh = UsdGeom.Mesh(prim)
      points = mesh.GetPointsAttr().Get() or ()
      indices = mesh.GetFaceVertexIndicesAttr().Get() or ()
      sizes = mesh.GetFaceVertexCountsAttr().Get() or ()
      if sum(sizes) != len(indices) or any(size < 3 for size in sizes) or any(i < 0 or i >= len(points) for i in indices):
        raise ProjectError(f"Invalid USD mesh topology: {prim.GetPath()}")
      faces, offset = [], 0
      for size in sizes:
        faces.append(list(indices[offset:offset + size]))
        offset += size
    elif kind == "Cube":
      half = UsdGeom.Cube(prim).GetSizeAttr().Get() / 2
      points, faces = _box((-half,) * 3, (half,) * 3)
    elif kind == "Cylinder":
      cyl = UsdGeom.Cylinder(prim)
      radius = float(cyl.GetRadiusAttr().Get() or 0.05)
      height = float(cyl.GetHeightAttr().Get() or 1.0)
      axis = str(cyl.GetAxisAttr().Get() or "Z")
      points, faces = _cylinder(radius, height, axis)
    else:
      extent = prim.GetAttribute("brep:extent").Get()
      if not extent or len(extent) != 2:
        continue
      points, faces = _box(*extent)
    if not points or not faces:
      continue
    elements += len(points) + sum(map(len, faces))
    if elements > _MAX_ELEMENTS:
      raise ProjectError("USD geometry limit exceeded for scene preview.")
    transform = transforms.GetLocalToWorldTransform(prim)
    vertices = []
    for point in points:
      x, y, z = transform.Transform(Gf.Vec3d(*point)) * meters
      if not all(map(math.isfinite, (x, y, z))):
        raise ProjectError(f"Non-finite USD geometry: {prim.GetPath()}")
      vertices.append((x, -z, y) if y_up else (x, y, z))
    owner = prim
    identity = None
    while owner:
      identity = (owner.GetAttribute("texsys:identity").Get() if owner.HasAttribute("texsys:identity")
                  else owner.GetCustomDataByKey("identity"))
      if identity:
        break
      owner = owner.GetParent()
    prim_path = str(prim.GetPath())
    source = source_map.get(prim_path) or source_map.get(identity)
    metadata = _scene_metadata(prim, collections, authored)
    objects.append({"id": prim_path, "prim_path": prim_path, "name": identity or prim.GetName(),
                    "semantic_ref": identity, "source": source, "type": kind,
                    "owner_path": str(owner.GetPath()) if identity else prim_path,
                    "points": vertices, "faces": faces,
                    "envelope": kind == "BrepArray" or bool(prim.GetCustomDataByKey("envelope")), **metadata})
  _validate_scene_geometry(objects)
  return objects


class ScenePreview:
  def __init__(self, root: Path, build: str, *, previews: ProjectPreview | None = None, denied=None):
    self.root = root.resolve()
    self.build = self.root / build
    self.denied = denied
    self.previews = previews if previews is not None else ProjectPreview(self.root, build)
    # OpenUSD's layer registry is shared. A miss can reload layers, so keep
    # composition serialized while allowing verified hits during extraction.
    self.lock = Lock()
    self._cache_lock = Lock()
    self._scenes = OrderedDict()
    self._draft = None
    self._cache_bytes = 0

  @staticmethod
  def _watch(stamps, file):
    for parent in file.parents:
      if parent not in stamps:
        stamps[parent] = (_directory_stamp, _directory_stamp(parent))
    if file not in stamps:
      stamps[file] = (file_stamp, file_stamp(file))

  @staticmethod
  def _unchanged(stamps):
    try:
      return all(read(path) == stamp for path, (read, stamp) in stamps.items())
    except (OSError, ProjectError):
      return False

  def _cached(self, key, matches, *, draft=False):
    with self._cache_lock:
      if self._draft and self._draft[3] <= monotonic():
        self._draft = None
      if draft:
        entry = self._draft[:3] if self._draft and self._draft[0] == key else None
        if entry:
          _, scene, stamps = entry
      else:
        entry = self._scenes.get(key)
        if entry:
          scene, stamps, _ = entry
    if entry and matches(scene) and self._unchanged(stamps):
      if not draft:
        with self._cache_lock:
          if self._scenes.get(key) is entry:
            self._scenes.move_to_end(key)
      return scene
    return None

  def _remember(self, key, scene, stamps, *, draft=False):
    # Estimate Python object storage, including the geometry's boxed numbers.
    weight = 1024 * len(scene["objects"]) + sum(
      176 * len(obj["points"]) + 144 * len(obj["faces"])
      + sum(256 + 4 * len(str(prop["value"])) for prop in obj["properties"].values())
      for obj in scene["objects"])
    with self._cache_lock:
      if draft:
        if weight <= _SCENE_CACHE_BYTES // 8:
          self._draft = (key, scene, stamps, monotonic() + _DRAFT_CACHE_SECONDS)
        return
      previous = self._scenes.pop(key, None)
      if previous:
        self._cache_bytes -= previous[2]
      if weight > _SCENE_CACHE_BYTES:
        return
      self._scenes[key] = (scene, stamps, weight)
      self._cache_bytes += weight
      while len(self._scenes) > _MAX_CACHED_SCENES or self._cache_bytes > _SCENE_CACHE_BYTES:
        _, (_, _, removed) = self._scenes.popitem(last=False)
        self._cache_bytes -= removed

  def _load_cae_overlay(self) -> dict | None:
    overlay_path = self.build / "overlay" / "latest.overlay.json"
    if not overlay_path.is_file():
      return None
    try:
      data = json.loads(overlay_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
      return None
    if not isinstance(data, dict) or not isinstance(data.get("fields"), dict) or not isinstance(data.get("bindings"), dict):
      return None
    # Attach prim_path-anchored Tier 3 diagnostics for 3D highlight & source navigation
    diag_by_prim: dict[str, list[dict]] = {}
    diag_path = self.build / "diagnostics.json"
    if diag_path.is_file():
      try:
        diag_doc = json.loads(diag_path.read_text(encoding="utf-8"))
        for item in diag_doc.get("diagnostics", []) if isinstance(diag_doc, dict) else []:
          if not isinstance(item, dict):
            continue
          prim = (item.get("anchor") or {}).get("prim_path")
          if isinstance(prim, str) and prim:
            diag_by_prim.setdefault(prim, []).append({
              "rule_id": item.get("rule_id"),
              "severity": item.get("severity"),
              "message": item.get("message"),
              "file": item.get("file"),
              "span": item.get("span"),
            })
      except (OSError, ValueError):
        pass
    return {
      "schema_version": data.get("schema_version", 1),
      "run_id": data.get("run_id", ""),
      "mode": data.get("mode", "post-layout"),
      "digest": data.get("digest", ""),
      "timestamps_s": data.get("timestamps_s", []),
      "fields": data.get("fields", {}),
      "bindings": data.get("bindings", {}),
      "diagnostics_by_prim": diag_by_prim,
    }

  def read_file(self, relative: str, known_revision: str = "", *, version: str = "",
                content: str | None = None, geometry_only=False) -> dict:
    """Preview the current document or an unsaved USDA buffer without writing it."""
    from .runtime import Conflict

    build = self.build.relative_to(self.root).as_posix()
    path = resource_path(self.root, relative, build, denied=self.denied)
    if not path.is_file() or path.suffix.lower() not in USD_SUFFIXES:
      raise ProjectError("Scene preview requires a USD document.")
    if content is not None and (not isinstance(content, str) or "\0" in content or len(content.encode("utf-8")) > MAX_PREVIEW_BYTES):
      raise ProjectError("场景预览文本必须是最多 1 MiB 的 UTF-8 字符串。")
    draft = content is not None
    draft_digest = content_version(content.encode("utf-8")) if draft else None
    key = ("file", relative, draft_digest)

    def mapping():
      declarations = self.previews.file_entries(relative, include_artifact=False) if path.is_relative_to(self.build) else []
      source = declarations[0].get("preview", {}).get("source_map", {}) if declarations else {}
      return source if isinstance(source, dict) else {}

    def response(scene):
      if version and version != scene["version"]:
        raise Conflict("文件已被外部修改，请刷新后预览。")
      overlay = self._load_cae_overlay()
      effective_revision = (
        canonical_digest({"scene": scene["revision"], "overlay": overlay.get("digest", "")})
        if overlay
        else scene["revision"]
      )
      if known_revision == effective_revision:
        return {"status": "unchanged", "path": relative, "version": scene["version"]}
      extra = {"revision": effective_revision, **({"cae_overlay": overlay} if overlay else {})}
      if geometry_only and not draft:
        return {**scene, **extra, "properties_deferred": True,
                "objects": [{key: value for key, value in obj.items() if key != "properties"} for obj in scene["objects"]]}
      return {**scene, **extra}

    source_map = mapping()
    cached = self._cached(key, lambda scene: scene["source_map"] == source_map, draft=draft)
    if cached:
      return response(cached)
    with self.lock:
      # A request waiting for composition must use the publication visible
      # now, which may be newer than the one observed before it entered.
      source_map = mapping()
      cached = self._cached(key, lambda scene: scene["source_map"] == source_map, draft=draft)
      if cached:
        return response(cached)
      stamps = {}
      self._watch(stamps, path)
      baseline = file_version(path)
      if version and version != baseline:
        raise Conflict("文件已被外部修改，请刷新后预览。")
      digests = {}

      def validate(file):
        try:
          local = file.resolve().relative_to(self.root).as_posix()
        except ValueError as error:
          raise ProjectError("USD dependencies must stay inside the project workspace.") from error
        checked = resource_path(self.root, local, build, denied=self.denied)
        if not checked.is_file():
          raise ProjectError("Missing USD document dependency.")
        actual = file_digest(checked)
        if checked in digests and digests[checked] != actual:
          raise ProjectError("USD dependency changed while reading; retry the preview.")
        digests[checked] = actual

      try:
        if content is None:
          layers = _scene_layers(path, self.root, validate, lambda file: self._watch(stamps, file))
          layer = layers[path]
          document_digest = digests[path]
        else:
          layer = Sdf.Layer.CreateAnonymous(path.name + ".usda")
          if not layer.ImportFromString(content):
            raise ProjectError("无法解析当前 USD 文本。")
          dependencies = layer.GetCompositionAssetDependencies()
          if len(dependencies) >= _MAX_LAYERS:
            raise ProjectError("USD layer limit exceeded for scene preview.")
          layers = {}
          for name in dependencies:
            dependency = path.parent / name
            layers.update(_scene_layers(dependency, self.root, validate, lambda file: self._watch(stamps, file)))
            if len(layers) >= _MAX_LAYERS:
              raise ProjectError("USD layer limit exceeded for scene preview.")
            # The anonymous layer has no file anchor. Bind only dependencies
            # already validated against the original document's directory.
            layer.UpdateCompositionAssetDependency(name, str(dependency.resolve()))
          document_digest = draft_digest
        revision = canonical_digest({"path": relative, "content": document_digest,
                                     "layers": {str(file): value for file, value in digests.items()}, "source_map": source_map})
        stage = Usd.Stage.Open(layer, load=Usd.Stage.LoadAll)
        if stage is None:
          raise ProjectError("Cannot open the current USD document.")
        objects = _geometry(stage, source_map)
        for file in digests:
          validate(file)
        if not self._unchanged(stamps) or file_version(path) != baseline or mapping() != source_map:
          raise Conflict("文件或来源映射在预览期间发生变化，请重试。")
        scene = {"status": "ready", "path": relative, "revision": revision, "version": baseline,
                 "content_digest": document_digest, "objects": objects, "source_map": source_map}
      except Tf.ErrorException as error:
        raise ProjectError(f"Cannot preview current USD document: {error}") from error
      self._remember(key, scene, stamps, draft=draft)
      return response(scene)

  def read_properties(self, relative, version, revision, ids):
    """Read properties of objects in the exact disk scene shown by the caller."""
    from .runtime import Conflict

    if not isinstance(version, str) or not version or not isinstance(revision, str) or not revision:
      raise ProjectError("Scene properties require a file version and scene revision.")
    if not isinstance(ids, list) or not 1 <= len(ids) <= 64 or not all(isinstance(id_, str) and id_ for id_ in ids):
      raise ProjectError("Request between 1 and 64 USD object identities.")
    scene = self.read_file(relative, version=version)
    if revision != scene["revision"]:
      raise Conflict("USD 场景组合或来源映射已变化，请刷新后查看属性。")
    wanted = set(ids)
    rows = {obj["id"]: obj["properties"] for obj in scene["objects"] if obj["id"] in wanted}
    if rows.keys() != wanted:
      raise ProjectError("Requested object does not exist in this USD scene.")
    return {"path": scene["path"], "version": scene["version"], "revision": revision, "properties": rows}

  def read(self, known_revision: str = "", *, run: str = "", target: str = "", artifact: str = "") -> dict:
    with self.lock:
      if not artifact:
        # Compatibility for an existing scene tab: select a declared scene from
        # the manifest, never discover arbitrary files by modification time.
        available = self.previews.read()["artifacts"]
        scenes = [item for item in available if item["kind"] == "scene" and item["available"]]
        if len(scenes) > 1:
          raise ProjectError("Multiple scene artifacts are available; select an explicit artifact and build run.")
        selected = scenes[0] if scenes else None
        if selected is None:
          return {"status": "empty", "directory": self.build.relative_to(self.root).as_posix()}
        run, target, artifact = selected["run_id"], selected["target"], selected["id"]
      report, record, path, selected = self.previews.resolve(run, target, artifact)
      if selected["kind"] != "scene" or path.suffix.lower() not in USD_SUFFIXES:
        raise ProjectError("Selected artifact is not a USD scene.")
      snapshot = self.build / "runs" / report["run_id"] / "files"
      recorded = {item["path"]: item["digest"] for item in (*report.get("inputs", []), *report["artifacts"])}

      def validate(file):
        relative = file.relative_to(snapshot).as_posix()
        checked = _inside(self.root, file.relative_to(self.root).as_posix(), snapshot)
        if relative not in recorded or file_digest(checked) != recorded[relative]:
          raise ProjectError("USD composition layer is missing from or differs from the build manifest.")

      source_map = record["preview"].get("source_map", {})
      if not isinstance(source_map, dict):
        raise ProjectError("Scene source map must be an object.")
      key = ("snapshot", run, target, artifact)
      cached = self._cached(key, lambda scene: scene["artifact"] == selected)
      if cached:
        return {"status": "unchanged"} if known_revision == cached["revision"] else cached
      stamps = {}
      try:
        layers = _scene_layers(path, snapshot, validate, lambda file: self._watch(stamps, file))
        revision = canonical_digest({"artifact": selected, "layers": {str(file): file_digest(file) for file in layers}})
        stage = Usd.Stage.Open(layers[path.resolve()], load=Usd.Stage.LoadAll)
        if stage is None:
          raise ProjectError(f"Cannot open USD stage: {record['path']}")
        objects = _geometry(stage, source_map)
        for file in layers:
          validate(file)
        if not self._unchanged(stamps):
          raise ProjectError("USD snapshot changed while reading; retry the preview.")
        scene = {"status": "ready", "path": record["path"], "revision": revision,
                 "objects": objects, "artifact": selected, "source_map": source_map,
                 "current": selected["current"], "freshness": selected["freshness"]}
      except Tf.ErrorException as error:
        raise ProjectError(f"Cannot preview {record['path']}: {error}") from error
      self._remember(key, scene, stamps)
      overlay = self._load_cae_overlay()
      effective_revision = (
        canonical_digest({"scene": revision, "overlay": overlay.get("digest", "")})
        if overlay
        else revision
      )
      if known_revision == effective_revision:
        return {"status": "unchanged"}
      return {**scene, "revision": effective_revision, **({"cae_overlay": overlay} if overlay else {})}
