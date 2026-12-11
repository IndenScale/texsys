"""OpenUSD scene export, SDL<->USD identity mapping, and exact B-rep Spike backend."""

from collections import defaultdict
from dataclasses import dataclass
import importlib.metadata
import importlib.util
import math
import os
from pathlib import Path
import re
import shutil
import tempfile
from typing import Any, Literal

from pxr import Gf, Sdf, Usd, UsdGeom

from texsys.geometry import (
  BREP_ERR_BACKEND_UNAVAILABLE,
  BREP_ERR_IDENTITY_DRIFT,
  BREP_ERR_INPUT_INVALID,
  BREP_ERR_TOPOLOGY_INVALID,
  BREP_ERR_USD_ROUNDTRIP,
  REPRESENTATION_ENGINEERING_BREP,
  Box,
  BrepOperationResult,
  BrepRuntimeStatus,
  BrepSolid,
  TopologyReport,
  validate_brep_solid_topology,
  validate_engineering_provenance,
)

Vec3 = tuple[float, float, float]
_EPS = 1e-6
_WELD_TOL = 1e-7
_AREA_EPS = 1e-11
_SDL_TOKEN_PREFIX = "sdl_"
_SDL_ESCAPE_RE = re.compile(r"_x([0-9a-fA-F]+)_")
_VARIANT_SET_NAME = "layoutCandidate"


def _prim_name(identity: str) -> str:
  """Encode arbitrary SDL identities as stable, valid USD prim names."""
  encoded = "".join(
    character if character.isascii() and character.isalnum() else f"_{ord(character):02x}_"
    for character in identity
  )
  return encoded if re.match(r"[A-Za-z]", encoded) else f"box_{encoded}"


def write_box_scene(solids: tuple[Box, ...], target: Path, asset: Path) -> None:
  """Write boxes as transformed references; geometry operations stay elsewhere."""
  target = target.resolve()
  target.parent.mkdir(parents=True, exist_ok=True)
  bundled_asset = target.parent / "assets" / "unit_brep_cube.usda"
  bundled_asset.parent.mkdir(parents=True, exist_ok=True)
  shutil.copyfile(asset, bundled_asset)

  descriptor, temporary_name = tempfile.mkstemp(suffix=".usda", dir=target.parent)
  os.close(descriptor)
  temporary = Path(temporary_name)
  temporary.unlink()
  try:
    stage = Usd.Stage.CreateNew(str(temporary))
    world = UsdGeom.Xform.Define(stage, "/World")
    stage.SetDefaultPrim(world.GetPrim())
    for solid in sorted(solids, key=lambda item: item.identity):
      prim = stage.DefinePrim(f"/World/{_prim_name(solid.identity)}", "Xform")
      prim.GetReferences().AddReference("./assets/unit_brep_cube.usda", "/World")
      prim.CreateAttribute("texsys:identity", Sdf.ValueTypeNames.String, custom=True).Set(
        solid.identity
      )
      transform = UsdGeom.Xformable(prim)
      translate = transform.AddTranslateOp()
      scale = transform.AddScaleOp()
      translate.Set(solid.origin)
      scale.Set(solid.size)
    stage.Save()
    stage = None
    os.replace(temporary, target)
  finally:
    temporary.unlink(missing_ok=True)


def _package_version(dist_name: str) -> str | None:
  try:
    return importlib.metadata.version(dist_name)
  except importlib.metadata.PackageNotFoundError:
    return None


def probe_brep_runtime() -> BrepRuntimeStatus:
  """Truthfully probe OpenUSD (pxr) and NVIDIA usd-brep/SMLib availability."""
  pxr_version = _package_version("usd-core")
  if pxr_version is None:
    try:
      pxr_version = ".".join(str(part) for part in Usd.GetVersion())
    except Exception:
      pxr_version = None
  pxr_available = pxr_version is not None

  usd_brep_spec = importlib.util.find_spec("usd_brep") or importlib.util.find_spec("pxr.UsdBrep")
  smlib_spec = importlib.util.find_spec("smlib")
  omni_spec = importlib.util.find_spec("pxr.OmniSolid")

  usd_brep_available = bool(usd_brep_spec or omni_spec)
  usd_brep_version: str | None = None
  if usd_brep_available:
    usd_brep_version = _package_version("usd-brep") or _package_version("usd_brep") or "present"

  smlib_available = bool(smlib_spec)
  schema_type = Usd.SchemaRegistry().GetTypeFromName("BrepArray")
  brep_schema_registered = not schema_type.isUnknown

  if usd_brep_available and brep_schema_registered:
    detail = "NVIDIA usd-brep and omniSolid BrepArray schema are available."
  else:
    missing: list[str] = []
    if not usd_brep_available:
      missing.append("usd_brep/pxr.UsdBrep")
    if not smlib_available:
      missing.append("smlib")
    if not brep_schema_registered:
      missing.append("omniSolid BrepArray schema")
    detail = (
      f"pxr ({pxr_version or 'unknown'}) is available, but native B-rep runtime is missing: "
      + ", ".join(missing)
      + "."
    )

  return BrepRuntimeStatus(
    pxr_available=pxr_available,
    pxr_version=pxr_version,
    usd_brep_available=usd_brep_available,
    usd_brep_version=usd_brep_version,
    smlib_available=smlib_available,
    brep_schema_registered=brep_schema_registered,
    detail=detail,
  )


# ---------------------------------------------------------------------------
# OQ-5: Deterministic SDL identity <-> USD Prim Path / Layer / VariantSet map
# ---------------------------------------------------------------------------


def encode_sdl_token(identity: str) -> str:
  """Losslessly encode any non-empty SDL identity as a valid USD prim name."""
  if not isinstance(identity, str) or not identity:
    raise ValueError("SDL identity must be a non-empty string.")
  parts = [_SDL_TOKEN_PREFIX]
  for ch in identity:
    if ch.isascii() and ch.isalnum():
      parts.append(ch)
    else:
      parts.append(f"_x{ord(ch):04x}_")
  return "".join(parts)


def decode_sdl_token(token: str) -> str:
  """Invert encode_sdl_token back to the exact original SDL identity."""
  if not isinstance(token, str) or not token.startswith(_SDL_TOKEN_PREFIX):
    raise ValueError(f"Not a valid SDL USD prim token: {token!r}")
  body = token[len(_SDL_TOKEN_PREFIX) :]
  out: list[str] = []
  idx = 0
  while idx < len(body):
    ch = body[idx]
    if ch == "_":
      match = _SDL_ESCAPE_RE.match(body, idx)
      if match is None:
        raise ValueError(f"Malformed escape sequence in SDL USD token: {token!r}")
      out.append(chr(int(match.group(1), 16)))
      idx = match.end()
    elif ch.isascii() and ch.isalnum():
      out.append(ch)
      idx += 1
    else:
      raise ValueError(f"Invalid character {ch!r} in SDL USD token: {token!r}")
  result = "".join(out)
  if not result:
    raise ValueError(f"Decoded empty SDL identity from token: {token!r}")
  return result


@dataclass(frozen=True)
class IdentityMappingEntry:
  sdl_identity: str
  prim_path: str
  prim_name: str
  representation: str
  variant_name: str | None = None
  layer_path: str | None = None

  def as_dict(self) -> dict[str, Any]:
    return {
      "sdl_identity": self.sdl_identity,
      "prim_path": self.prim_path,
      "prim_name": self.prim_name,
      "representation": self.representation,
      "variant_name": self.variant_name,
      "layer_path": self.layer_path,
    }


@dataclass(frozen=True)
class SdlUsdIdentityMap:
  """Stable bidirectional mapping between SDL identities and OpenUSD prim paths."""

  root_prim: str = "/World"
  variant_set_name: str = _VARIANT_SET_NAME
  entries: tuple[IdentityMappingEntry, ...] = ()

  def encode_prim_path(self, identity: str, parent: str | None = None) -> str:
    base = (parent or self.root_prim).rstrip("/") or "/World"
    return f"{base}/{encode_sdl_token(identity)}"

  def decode_prim_name(self, prim_name: str) -> str:
    return decode_sdl_token(prim_name)

  def prim_path_for(self, identity: str) -> str | None:
    for entry in self.entries:
      if entry.sdl_identity == identity:
        return entry.prim_path
    return None

  def identity_for(self, prim_path: str) -> str | None:
    for entry in self.entries:
      if entry.prim_path == prim_path:
        return entry.sdl_identity
    return None

  def to_dict(self) -> dict[str, Any]:
    return {
      "root_prim": self.root_prim,
      "variant_set_name": self.variant_set_name,
      "entries": [entry.as_dict() for entry in self.entries],
    }

  @classmethod
  def from_solids(
    cls,
    solids: tuple[BrepSolid, ...],
    *,
    root_prim: str = "/World",
    variant_name: str | None = None,
    layer_path: str | None = None,
  ) -> "SdlUsdIdentityMap":
    base = root_prim.rstrip("/") or "/World"
    entries: list[IdentityMappingEntry] = []
    seen: set[str] = set()
    for solid in sorted(solids, key=lambda item: item.identity):
      if solid.identity in seen:
        raise ValueError(f"Duplicate SDL identity in solids: {solid.identity!r}")
      seen.add(solid.identity)
      prim_name = encode_sdl_token(solid.identity)
      entries.append(
        IdentityMappingEntry(
          sdl_identity=solid.identity,
          prim_path=f"{base}/{prim_name}",
          prim_name=prim_name,
          representation=solid.representation,
          variant_name=variant_name,
          layer_path=layer_path,
        )
      )
    return cls(root_prim=base, entries=tuple(entries))

  @classmethod
  def from_stage(
    cls,
    stage: Usd.Stage,
    *,
    root_prim: str = "/World",
  ) -> tuple["SdlUsdIdentityMap | None", tuple[str, ...]]:
    """Resolve SDL identities from composed USD prims via texsys:identity without path drift."""
    base = root_prim.rstrip("/") or "/World"
    root = stage.GetPrimAtPath(base)
    active_variant: str | None = None
    if root.IsValid() and root.GetVariantSets().HasVariantSet(_VARIANT_SET_NAME):
      active_variant = root.GetVariantSets().GetVariantSet(_VARIANT_SET_NAME).GetVariantSelection() or None

    entries: list[IdentityMappingEntry] = []
    by_identity: dict[str, str] = {}
    errors: list[str] = []

    for prim in stage.Traverse():
      prim_type = prim.GetTypeName()
      has_identity_attr = prim.HasAttribute("texsys:identity")
      if prim_type not in {"BrepArray", "Mesh", "Cube", "Cylinder"} and not has_identity_attr:
        continue
      if prim_type == "Xform" and not has_identity_attr:
        continue
      # If this is a child geometry prim under an Xform that already owns texsys:identity, skip duplicate entry
      if prim_type in {"BrepArray", "Mesh", "Cube", "Cylinder"} and not has_identity_attr:
        parent = prim.GetParent()
        if parent.IsValid() and parent.HasAttribute("texsys:identity"):
          continue
      prim_path = str(prim.GetPath())
      sdl_id = prim.GetAttribute("texsys:identity").Get() if has_identity_attr else None
      if not sdl_id:
        name = prim.GetName()
        if name.startswith(_SDL_TOKEN_PREFIX):
          try:
            sdl_id = decode_sdl_token(name)
          except ValueError:
            sdl_id = None
      if not sdl_id:
        errors.append(f"Missing texsys:identity on USD prim {prim_path}.")
        continue
      if sdl_id in by_identity and by_identity[sdl_id] != prim_path:
        errors.append(
          f"{BREP_ERR_IDENTITY_DRIFT}: duplicate texsys:identity {sdl_id!r} at {by_identity[sdl_id]} and {prim_path}."
        )
        continue
      by_identity[sdl_id] = prim_path
      rep = prim.GetAttribute("texsys:representation").Get() if prim.HasAttribute("texsys:representation") else ""
      stack = prim.GetPrimStack()
      layer_path = stack[0].layer.identifier if stack else None
      entries.append(
        IdentityMappingEntry(
          sdl_identity=str(sdl_id),
          prim_path=prim_path,
          prim_name=prim.GetName(),
          representation=str(rep or ""),
          variant_name=active_variant,
          layer_path=layer_path,
        )
      )

    if errors:
      return None, tuple(errors)
    entries.sort(key=lambda item: item.sdl_identity)
    return cls(root_prim=base, entries=tuple(entries)), ()


# ---------------------------------------------------------------------------
# Exact 3D Polyhedral B-rep Engine (BSP CSG + T-junction healing + Distance)
# ---------------------------------------------------------------------------


def _v_add(a: Vec3, b: Vec3) -> Vec3:
  return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _v_sub(a: Vec3, b: Vec3) -> Vec3:
  return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _v_mul(a: Vec3, s: float) -> Vec3:
  return (a[0] * s, a[1] * s, a[2] * s)


def _v_dot(a: Vec3, b: Vec3) -> float:
  return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _v_cross(a: Vec3, b: Vec3) -> Vec3:
  return (
    a[1] * b[2] - a[2] * b[1],
    a[2] * b[0] - a[0] * b[2],
    a[0] * b[1] - a[1] * b[0],
  )


def _v_lerp(a: Vec3, b: Vec3, t: float) -> Vec3:
  return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)


def _v_norm2(a: Vec3) -> float:
  return a[0] * a[0] + a[1] * a[1] + a[2] * a[2]


def _v_norm(a: Vec3) -> float:
  return math.sqrt(_v_norm2(a))


def _poly_area2(verts: tuple[Vec3, ...]) -> float:
  if len(verts) < 3:
    return 0.0
  total = (0.0, 0.0, 0.0)
  v0 = verts[0]
  for idx in range(1, len(verts) - 1):
    total = _v_add(total, _v_cross(_v_sub(verts[idx], v0), _v_sub(verts[idx + 1], v0)))
  return _v_norm(total)


@dataclass(frozen=True)
class _Plane:
  normal: Vec3
  w: float

  @classmethod
  def from_points(cls, a: Vec3, b: Vec3, c: Vec3) -> "_Plane | None":
    n = _v_cross(_v_sub(b, a), _v_sub(c, a))
    length = _v_norm(n)
    if length <= 1e-12:
      return None
    unit = (n[0] / length, n[1] / length, n[2] / length)
    return cls(unit, _v_dot(unit, a))

  def flipped(self) -> "_Plane":
    return _Plane((-self.normal[0], -self.normal[1], -self.normal[2]), -self.w)


@dataclass(frozen=True)
class _Poly:
  vertices: tuple[Vec3, ...]
  plane: _Plane

  def flipped(self) -> "_Poly":
    return _Poly(tuple(reversed(self.vertices)), self.plane.flipped())


def _dedup_poly_verts(verts: list[Vec3], tol: float = 1e-9) -> tuple[Vec3, ...]:
  if not verts:
    return ()
  tol2 = tol * tol
  cleaned: list[Vec3] = []
  for pt in verts:
    if not cleaned or _v_norm2(_v_sub(pt, cleaned[-1])) > tol2:
      cleaned.append(pt)
  if len(cleaned) >= 2 and _v_norm2(_v_sub(cleaned[0], cleaned[-1])) <= tol2:
    cleaned.pop()
  return tuple(cleaned)


def _split_polygon(
  plane: _Plane,
  poly: _Poly,
  coplanar_front: list[_Poly],
  coplanar_back: list[_Poly],
  front: list[_Poly],
  back: list[_Poly],
) -> None:
  COPLANAR, FRONT, BACK, SPANNING = 0, 1, 2, 3
  poly_type = 0
  types: list[int] = []
  for v in poly.vertices:
    t = _v_dot(plane.normal, v) - plane.w
    vtype = BACK if t < -_EPS else (FRONT if t > _EPS else COPLANAR)
    poly_type |= vtype
    types.append(vtype)

  if poly_type == COPLANAR:
    if _v_dot(plane.normal, poly.plane.normal) > 0:
      coplanar_front.append(poly)
    else:
      coplanar_back.append(poly)
  elif poly_type == FRONT:
    front.append(poly)
  elif poly_type == BACK:
    back.append(poly)
  else:
    f_verts: list[Vec3] = []
    b_verts: list[Vec3] = []
    n = len(poly.vertices)
    for i in range(n):
      j = (i + 1) % n
      ti = types[i]
      tj = types[j]
      vi = poly.vertices[i]
      vj = poly.vertices[j]
      if ti != BACK:
        f_verts.append(vi)
      if ti != FRONT:
        b_verts.append(vi)
      if (ti | tj) == SPANNING:
        denom = _v_dot(plane.normal, _v_sub(vj, vi))
        if abs(denom) > 1e-14:
          t = (plane.w - _v_dot(plane.normal, vi)) / denom
          t = max(0.0, min(1.0, t))
          mid = _v_lerp(vi, vj, t)
          f_verts.append(mid)
          b_verts.append(mid)
    f_clean = _dedup_poly_verts(f_verts)
    b_clean = _dedup_poly_verts(b_verts)
    if len(f_clean) >= 3 and _poly_area2(f_clean) > _AREA_EPS:
      front.append(_Poly(f_clean, poly.plane))
    if len(b_clean) >= 3 and _poly_area2(b_clean) > _AREA_EPS:
      back.append(_Poly(b_clean, poly.plane))


class _BSPNode:
  def __init__(self, polygons: list[_Poly] | None = None) -> None:
    self.plane: _Plane | None = None
    self.front: _BSPNode | None = None
    self.back: _BSPNode | None = None
    self.polygons: list[_Poly] = []
    if polygons:
      self.build(polygons)

  def build(self, polygons: list[_Poly]) -> None:
    stack: list[tuple[_BSPNode, list[_Poly]]] = [(self, polygons)]
    while stack:
      node, polys = stack.pop()
      if not polys:
        continue
      if node.plane is None:
        node.plane = polys[len(polys) // 2].plane
      front: list[_Poly] = []
      back: list[_Poly] = []
      for poly in polys:
        _split_polygon(node.plane, poly, node.polygons, node.polygons, front, back)
      if front:
        if node.front is None:
          node.front = _BSPNode()
        stack.append((node.front, front))
      if back:
        if node.back is None:
          node.back = _BSPNode()
        stack.append((node.back, back))

  def invert(self) -> None:
    stack: list[_BSPNode] = [self]
    while stack:
      node = stack.pop()
      node.polygons = [poly.flipped() for poly in node.polygons]
      if node.plane is not None:
        node.plane = node.plane.flipped()
      node.front, node.back = node.back, node.front
      if node.front is not None:
        stack.append(node.front)
      if node.back is not None:
        stack.append(node.back)

  def clip_polygons(self, polygons: list[_Poly]) -> list[_Poly]:
    if self.plane is None:
      return list(polygons)
    result: list[_Poly] = []
    stack: list[tuple[_BSPNode, list[_Poly]]] = [(self, list(polygons))]
    while stack:
      node, polys = stack.pop()
      if node.plane is None or not polys:
        result.extend(polys)
        continue
      front: list[_Poly] = []
      back: list[_Poly] = []
      for poly in polys:
        _split_polygon(node.plane, poly, front, back, front, back)
      if front:
        if node.front is not None:
          stack.append((node.front, front))
        else:
          result.extend(front)
      if back and node.back is not None:
        stack.append((node.back, back))
    return result

  def clip_to(self, bsp: "_BSPNode") -> None:
    stack: list[_BSPNode] = [self]
    while stack:
      node = stack.pop()
      node.polygons = bsp.clip_polygons(node.polygons)
      if node.front is not None:
        stack.append(node.front)
      if node.back is not None:
        stack.append(node.back)

  def all_polygons(self) -> list[_Poly]:
    result: list[_Poly] = []
    stack: list[_BSPNode] = [self]
    while stack:
      node = stack.pop()
      result.extend(node.polygons)
      if node.front is not None:
        stack.append(node.front)
      if node.back is not None:
        stack.append(node.back)
    return result


def _solid_to_polys(solid: BrepSolid) -> list[_Poly]:
  polys: list[_Poly] = []
  for a, b, c in solid.faces:
    va, vb, vc = solid.vertices[a], solid.vertices[b], solid.vertices[c]
    plane = _Plane.from_points(va, vb, vc)
    if plane is not None:
      polys.append(_Poly((va, vb, vc), plane))
  return polys


def _weld_and_heal_polys(polys: list[_Poly]) -> tuple[tuple[Vec3, ...], tuple[tuple[int, int, int], ...]]:
  """Weld nearby vertices, heal T-junctions on boundary edges, and fan-triangulate."""
  if not polys:
    return (), ()

  # 1. Weld vertices within _WELD_TOL via spatial cell map
  cells: dict[tuple[int, int, int], list[int]] = defaultdict(list)
  vertices: list[Vec3] = []

  def _intern(pt: Vec3) -> int:
    cx = math.floor(pt[0] / _WELD_TOL)
    cy = math.floor(pt[1] / _WELD_TOL)
    cz = math.floor(pt[2] / _WELD_TOL)
    tol2 = _WELD_TOL * _WELD_TOL
    for dx in (-1, 0, 1):
      for dy in (-1, 0, 1):
        for dz in (-1, 0, 1):
          for idx in cells.get((cx + dx, cy + dy, cz + dz), ()):
            if _v_norm2(_v_sub(pt, vertices[idx])) <= tol2:
              return idx
    new_idx = len(vertices)
    vertices.append(pt)
    cells[(cx, cy, cz)].append(new_idx)
    return new_idx

  indexed_polys: list[list[int]] = []
  for poly in polys:
    idxs: list[int] = []
    for pt in poly.vertices:
      vid = _intern(pt)
      if not idxs or idxs[-1] != vid:
        idxs.append(vid)
    if len(idxs) >= 2 and idxs[0] == idxs[-1]:
      idxs.pop()
    if len(idxs) >= 3:
      indexed_polys.append(idxs)

  if not indexed_polys:
    return (), ()

  # 2. T-junction healing: insert any mesh vertex strictly lying on an open edge (u, v)
  edge_tol2 = (2.0 * _WELD_TOL) ** 2
  v_grid: dict[tuple[int, int, int], list[int]] = defaultdict(list)
  bucket = 0.05
  for vid, pt in enumerate(vertices):
    v_grid[(math.floor(pt[0] / bucket), math.floor(pt[1] / bucket), math.floor(pt[2] / bucket))].append(vid)

  healed_polys: list[list[int]] = []
  for idxs in indexed_polys:
    new_idxs: list[int] = []
    n = len(idxs)
    for i in range(n):
      u = idxs[i]
      v = idxs[(i + 1) % n]
      new_idxs.append(u)
      pu = vertices[u]
      pv = vertices[v]
      ab = _v_sub(pv, pu)
      ab2 = _v_norm2(ab)
      if ab2 <= 1e-18:
        continue
      min_bx = math.floor((min(pu[0], pv[0]) - _EPS) / bucket)
      max_bx = math.floor((max(pu[0], pv[0]) + _EPS) / bucket)
      min_by = math.floor((min(pu[1], pv[1]) - _EPS) / bucket)
      max_by = math.floor((max(pu[1], pv[1]) + _EPS) / bucket)
      min_bz = math.floor((min(pu[2], pv[2]) - _EPS) / bucket)
      max_bz = math.floor((max(pu[2], pv[2]) + _EPS) / bucket)
      splits: list[tuple[float, int]] = []
      for bx in range(min_bx, max_bx + 1):
        for by in range(min_by, max_by + 1):
          for bz in range(min_bz, max_bz + 1):
            for cand in v_grid.get((bx, by, bz), ()):
              if cand == u or cand == v:
                continue
              pc = vertices[cand]
              t = _v_dot(_v_sub(pc, pu), ab) / ab2
              if 1e-6 < t < 1.0 - 1e-6:
                proj = _v_lerp(pu, pv, t)
                if _v_norm2(_v_sub(pc, proj)) <= edge_tol2:
                  splits.append((t, cand))
      if splits:
        splits.sort(key=lambda item: item[0])
        for _, cand in splits:
          if new_idxs[-1] != cand and cand != v:
            new_idxs.append(cand)
    healed_polys.append(new_idxs)

  # 3. Triangulate preserving every T-junction vertex on boundary edges
  triangles: list[tuple[int, int, int]] = []
  for idxs in healed_polys:
    k = len(idxs)
    if k < 3:
      continue
    # Check if simple fan from idxs[0] has any near-collinear triangle (caused by T-junctions)
    fan_ok = True
    p0 = vertices[idxs[0]]
    for i in range(1, k - 1):
      area2 = _v_norm2(_v_cross(_v_sub(vertices[idxs[i]], p0), _v_sub(vertices[idxs[i + 1]], p0)))
      if area2 <= 1e-18:
        fan_ok = False
        break
    if fan_ok:
      for i in range(1, k - 1):
        triangles.append((idxs[0], idxs[i], idxs[i + 1]))
    else:
      # Insert polygon centroid so every boundary edge (idxs[i], idxs[i+1]) is preserved intact
      cx = sum(vertices[idx][0] for idx in idxs) / k
      cy = sum(vertices[idx][1] for idx in idxs) / k
      cz = sum(vertices[idx][2] for idx in idxs) / k
      c_idx = len(vertices)
      vertices.append((cx, cy, cz))
      for i in range(k):
        u = idxs[i]
        v = idxs[(i + 1) % k]
        area2 = _v_norm2(_v_cross(_v_sub(vertices[u], (cx, cy, cz)), _v_sub(vertices[v], (cx, cy, cz))))
        if area2 > 1e-20:
          triangles.append((c_idx, u, v))

  # 4. Compact unused vertices
  used = sorted({vid for tri in triangles for vid in tri})
  remap = {old: new for new, old in enumerate(used)}
  compact_verts = tuple(vertices[old] for old in used)
  compact_tris = tuple((remap[a], remap[b], remap[c]) for a, b, c in triangles)
  return compact_verts, compact_tris


def _bsp_boolean(
  op: Literal["union", "difference", "intersection"],
  first: BrepSolid,
  second: BrepSolid,
) -> tuple[tuple[Vec3, ...], tuple[tuple[int, int, int], ...]]:
  a = _BSPNode(_solid_to_polys(first))
  b = _BSPNode(_solid_to_polys(second))
  if op == "union":
    a.clip_to(b)
    b.clip_to(a)
    b.invert()
    b.clip_to(a)
    b.invert()
    a.build(b.all_polygons())
  elif op == "difference":
    a.invert()
    a.clip_to(b)
    b.clip_to(a)
    b.invert()
    b.clip_to(a)
    b.invert()
    a.build(b.all_polygons())
    a.invert()
  elif op == "intersection":
    a.invert()
    b.clip_to(a)
    b.invert()
    a.clip_to(b)
    b.clip_to(a)
    a.build(b.all_polygons())
    a.invert()
  else:
    raise ValueError(f"Unsupported boolean operation: {op!r}")
  return _weld_and_heal_polys(a.all_polygons())


# ---------------------------------------------------------------------------
# Exact 3D Euclidean Distance Between Two Closed B-rep Polyhedra
# ---------------------------------------------------------------------------


def _point_triangle_dist2(p: Vec3, a: Vec3, b: Vec3, c: Vec3) -> float:
  """Exact squared Euclidean distance from point p to triangle (a, b, c) in R^3."""
  ab = _v_sub(b, a)
  ac = _v_sub(c, a)
  ap = _v_sub(p, a)
  d1 = _v_dot(ab, ap)
  d2 = _v_dot(ac, ap)
  if d1 <= 0.0 and d2 <= 0.0:
    return _v_norm2(ap)

  bp = _v_sub(p, b)
  d3 = _v_dot(ab, bp)
  d4 = _v_dot(ac, bp)
  if d3 >= 0.0 and d4 <= d3:
    return _v_norm2(bp)

  vc = d1 * d4 - d3 * d2
  if vc <= 0.0 and d1 >= 0.0 and d3 <= 0.0:
    v = d1 / (d1 - d3)
    return _v_norm2(_v_sub(p, _v_add(a, _v_mul(ab, v))))

  cp = _v_sub(p, c)
  d5 = _v_dot(ab, cp)
  d6 = _v_dot(ac, cp)
  if d6 >= 0.0 and d5 <= d6:
    return _v_norm2(cp)

  vb = d5 * d2 - d1 * d6
  if vb <= 0.0 and d2 >= 0.0 and d6 <= 0.0:
    w = d2 / (d2 - d6)
    return _v_norm2(_v_sub(p, _v_add(a, _v_mul(ac, w))))

  va = d3 * d6 - d5 * d4
  if va <= 0.0 and (d4 - d3) >= 0.0 and (d5 - d6) >= 0.0:
    w = (d4 - d3) / ((d4 - d3) + (d5 - d6))
    return _v_norm2(_v_sub(p, _v_add(b, _v_mul(_v_sub(c, b), w))))

  denom = 1.0 / (va + vb + vc)
  v = vb * denom
  w = vc * denom
  closest = _v_add(a, _v_add(_v_mul(ab, v), _v_mul(ac, w)))
  return _v_norm2(_v_sub(p, closest))


def _segment_segment_dist2(p1: Vec3, q1: Vec3, p2: Vec3, q2: Vec3) -> float:
  """Exact squared distance between 3D line segments [p1,q1] and [p2,q2]."""
  d1 = _v_sub(q1, p1)
  d2 = _v_sub(q2, p2)
  r = _v_sub(p1, p2)
  a = _v_dot(d1, d1)
  e = _v_dot(d2, d2)
  f = _v_dot(d2, r)
  if a <= 1e-18 and e <= 1e-18:
    return _v_norm2(r)
  if a <= 1e-18:
    s = 0.0
    t = max(0.0, min(1.0, f / e))
  else:
    c = _v_dot(d1, r)
    if e <= 1e-18:
      t = 0.0
      s = max(0.0, min(1.0, -c / a))
    else:
      b = _v_dot(d1, d2)
      denom = a * e - b * b
      s = max(0.0, min(1.0, (b * f - c * e) / denom)) if denom != 0.0 else 0.0
      t = (b * s + f) / e
      if t < 0.0:
        t = 0.0
        s = max(0.0, min(1.0, -c / a))
      elif t > 1.0:
        t = 1.0
        s = max(0.0, min(1.0, (b - c) / a))
  c1 = _v_add(p1, _v_mul(d1, s))
  c2 = _v_add(p2, _v_mul(d2, t))
  return _v_norm2(_v_sub(c1, c2))


def _segment_intersects_triangle(p: Vec3, q: Vec3, a: Vec3, b: Vec3, c: Vec3) -> bool:
  """Möller-Trumbore segment-triangle intersection test."""
  d = _v_sub(q, p)
  e1 = _v_sub(b, a)
  e2 = _v_sub(c, a)
  h = _v_cross(d, e2)
  det = _v_dot(e1, h)
  if abs(det) <= 1e-14:
    return False
  inv_det = 1.0 / det
  s = _v_sub(p, a)
  u = inv_det * _v_dot(s, h)
  if u < -1e-9 or u > 1.0 + 1e-9:
    return False
  q_vec = _v_cross(s, e1)
  v = inv_det * _v_dot(d, q_vec)
  if v < -1e-9 or u + v > 1.0 + 1e-9:
    return False
  t = inv_det * _v_dot(e2, q_vec)
  return -1e-9 <= t <= 1.0 + 1e-9


def _triangle_triangle_intersects(t1: tuple[Vec3, Vec3, Vec3], t2: tuple[Vec3, Vec3, Vec3]) -> bool:
  a1, b1, c1 = t1
  a2, b2, c2 = t2
  for p, q in ((a1, b1), (b1, c1), (c1, a1)):
    if _segment_intersects_triangle(p, q, a2, b2, c2):
      return True
  for p, q in ((a2, b2), (b2, c2), (c2, a2)):
    if _segment_intersects_triangle(p, q, a1, b1, c1):
      return True
  return False


def _point_in_solid(pt: Vec3, solid: BrepSolid) -> bool:
  """Exact winding-number (solid angle) test for closed oriented polyhedron."""
  ext = solid.extent
  if ext is None:
    return False
  lo, hi = ext
  if (
    pt[0] < lo[0] - 1e-9
    or pt[0] > hi[0] + 1e-9
    or pt[1] < lo[1] - 1e-9
    or pt[1] > hi[1] + 1e-9
    or pt[2] < lo[2] - 1e-9
    or pt[2] > hi[2] + 1e-9
  ):
    return False
  total_omega = 0.0
  for i0, i1, i2 in solid.faces:
    a = _v_sub(solid.vertices[i0], pt)
    b = _v_sub(solid.vertices[i1], pt)
    c = _v_sub(solid.vertices[i2], pt)
    la, lb, lc = _v_norm(a), _v_norm(b), _v_norm(c)
    if la <= 1e-10 or lb <= 1e-10 or lc <= 1e-10:
      return True
    num = _v_dot(a, _v_cross(b, c))
    denom = la * lb * lc + _v_dot(a, b) * lc + _v_dot(b, c) * la + _v_dot(c, a) * lb
    total_omega += 2.0 * math.atan2(num, denom)
  return abs(total_omega / (4.0 * math.pi)) > 0.5


def _aabb_dist2(a_min: Vec3, a_max: Vec3, b_min: Vec3, b_max: Vec3) -> float:
  d2 = 0.0
  for k in range(3):
    if a_max[k] < b_min[k]:
      gap = b_min[k] - a_max[k]
      d2 += gap * gap
    elif b_max[k] < a_min[k]:
      gap = a_min[k] - b_max[k]
      d2 += gap * gap
  return d2


def _triangle_triangle_dist2(t1: tuple[Vec3, Vec3, Vec3], t2: tuple[Vec3, Vec3, Vec3]) -> float:
  a1, b1, c1 = t1
  a2, b2, c2 = t2
  best = min(
    _point_triangle_dist2(a1, a2, b2, c2),
    _point_triangle_dist2(b1, a2, b2, c2),
    _point_triangle_dist2(c1, a2, b2, c2),
    _point_triangle_dist2(a2, a1, b1, c1),
    _point_triangle_dist2(b2, a1, b1, c1),
    _point_triangle_dist2(c2, a1, b1, c1),
  )
  edges1 = ((a1, b1), (b1, c1), (c1, a1))
  edges2 = ((a2, b2), (b2, c2), (c2, a2))
  for p1, q1 in edges1:
    for p2, q2 in edges2:
      d2 = _segment_segment_dist2(p1, q1, p2, q2)
      if d2 < best:
        best = d2
  return best


def _exact_min_distance(first: BrepSolid, second: BrepSolid) -> tuple[float, bool]:
  """Compute exact minimum Euclidean distance and intersection flag between two solids."""
  tris1 = [(first.vertices[a], first.vertices[b], first.vertices[c]) for a, b, c in first.faces]
  tris2 = [(second.vertices[a], second.vertices[b], second.vertices[c]) for a, b, c in second.faces]
  boxes1 = [
    (
      (min(t[0][0], t[1][0], t[2][0]), min(t[0][1], t[1][1], t[2][1]), min(t[0][2], t[1][2], t[2][2])),
      (max(t[0][0], t[1][0], t[2][0]), max(t[0][1], t[1][1], t[2][1]), max(t[0][2], t[1][2], t[2][2])),
    )
    for t in tris1
  ]
  boxes2 = [
    (
      (min(t[0][0], t[1][0], t[2][0]), min(t[0][1], t[1][1], t[2][1]), min(t[0][2], t[1][2], t[2][2])),
      (max(t[0][0], t[1][0], t[2][0]), max(t[0][1], t[1][1], t[2][1]), max(t[0][2], t[1][2], t[2][2])),
    )
    for t in tris2
  ]

  best2 = math.inf
  for i, t1 in enumerate(tris1):
    b1_lo, b1_hi = boxes1[i]
    for j, t2 in enumerate(tris2):
      b2_lo, b2_hi = boxes2[j]
      if _aabb_dist2(b1_lo, b1_hi, b2_lo, b2_hi) >= best2:
        continue
      if _triangle_triangle_intersects(t1, t2):
        return 0.0, True
      d2 = _triangle_triangle_dist2(t1, t2)
      if d2 < best2:
        best2 = d2
        if best2 <= 1e-18:
          return 0.0, True

  if any(_point_in_solid(v, second) for v in first.vertices):
    return 0.0, True
  if any(_point_in_solid(v, first) for v in second.vertices):
    return 0.0, True
  return math.sqrt(best2), False


# ---------------------------------------------------------------------------
# Primitive Builders
# ---------------------------------------------------------------------------


def _build_box_solid(
  identity: str,
  origin: Vec3,
  size: Vec3,
  *,
  representation: str = REPRESENTATION_ENGINEERING_BREP,
) -> BrepSolid:
  ox, oy, oz = origin
  dx, dy, dz = size
  verts = (
    (ox, oy, oz),
    (ox + dx, oy, oz),
    (ox + dx, oy + dy, oz),
    (ox, oy + dy, oz),
    (ox, oy, oz + dz),
    (ox + dx, oy, oz + dz),
    (ox + dx, oy + dy, oz + dz),
    (ox, oy + dy, oz + dz),
  )
  faces = (
    # -Z (bottom)
    (0, 2, 1),
    (0, 3, 2),
    # +Z (top)
    (4, 5, 6),
    (4, 6, 7),
    # -Y (front)
    (0, 1, 5),
    (0, 5, 4),
    # +Y (back)
    (3, 7, 6),
    (3, 6, 2),
    # -X (left)
    (0, 4, 7),
    (0, 7, 3),
    # +X (right)
    (1, 2, 6),
    (1, 6, 5),
  )
  return BrepSolid(identity=identity, vertices=verts, faces=faces, representation=representation)


def _build_cylinder_solid(
  identity: str,
  base_center: Vec3,
  radius: float,
  height: float,
  *,
  axis: str = "Z",
  segments: int = 32,
  representation: str = REPRESENTATION_ENGINEERING_BREP,
) -> BrepSolid:
  cx, cy, cz = base_center

  def _to_world(u: float, v: float, w: float) -> Vec3:
    if axis == "Z":
      return (cx + u, cy + v, cz + w)
    if axis == "Y":
      return (cx + v, cy + w, cz + u)
    return (cx + w, cy + u, cz + v)

  verts: list[Vec3] = [_to_world(0.0, 0.0, 0.0), _to_world(0.0, 0.0, height)]
  for k in range(segments):
    angle = 2.0 * math.pi * k / segments
    verts.append(_to_world(radius * math.cos(angle), radius * math.sin(angle), 0.0))
  for k in range(segments):
    angle = 2.0 * math.pi * k / segments
    verts.append(_to_world(radius * math.cos(angle), radius * math.sin(angle), height))

  faces: list[tuple[int, int, int]] = []
  bot_offset = 2
  top_offset = 2 + segments
  for k in range(segments):
    nxt = (k + 1) % segments
    b0, b1 = bot_offset + k, bot_offset + nxt
    t0, t1 = top_offset + k, top_offset + nxt
    # Bottom cap (outward -axis)
    faces.append((0, b1, b0))
    # Top cap (outward +axis)
    faces.append((1, t0, t1))
    # Side quad
    faces.append((b0, b1, t1))
    faces.append((b0, t1, t0))

  return BrepSolid(identity=identity, vertices=tuple(verts), faces=tuple(faces), representation=representation)


def _all_finite(values: tuple[float, ...]) -> bool:
  return all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in values)


def _invalid_input_result(operation: str, backend: str, message: str) -> BrepOperationResult:
  return BrepOperationResult(
    operation=operation,
    status="indeterminate",
    api_ok=False,
    topology_valid=False,
    error_code=BREP_ERR_INPUT_INVALID,
    backend=backend,
    diagnostics=(message,),
  )


# ---------------------------------------------------------------------------
# Backends: NativeUsdBrepBackend (strict non-fallback) & ReferenceBrepBackend
# ---------------------------------------------------------------------------


class NativeUsdBrepBackend:
  """Thin boundary for NVIDIA-Omniverse/usd-brep (SMLib); never silently fakes B-rep."""

  name = "usd-brep-native"

  def runtime_status(self) -> BrepRuntimeStatus:
    return probe_brep_runtime()

  def _unavailable(
    self,
    operation: str,
    representation: str = REPRESENTATION_ENGINEERING_BREP,
  ) -> BrepOperationResult:
    prov_err = validate_engineering_provenance(representation, operation, self.name)
    if prov_err is not None:
      return prov_err
    status = self.runtime_status()
    return BrepOperationResult(
      operation=operation,
      status="indeterminate",
      api_ok=False,
      topology_valid=False,
      error_code=BREP_ERR_BACKEND_UNAVAILABLE,
      backend=self.name,
      diagnostics=(
        f"{BREP_ERR_BACKEND_UNAVAILABLE}: {status.detail}",
        "Refusing silent fallback to scaled unit_brep_cube.usda boxes.",
      ),
    )

  def create_box(
    self,
    identity: str,
    origin: Vec3,
    size: Vec3,
    *,
    representation: str = REPRESENTATION_ENGINEERING_BREP,
  ) -> BrepOperationResult:
    if not identity:
      return _invalid_input_result("create_box", self.name, "Identity must be non-empty.")
    return self._unavailable("create_box", representation)

  def create_cylinder(
    self,
    identity: str,
    base_center: Vec3,
    radius: float,
    height: float,
    *,
    axis: str = "Z",
    segments: int = 48,
    representation: str = REPRESENTATION_ENGINEERING_BREP,
  ) -> BrepOperationResult:
    if not identity:
      return _invalid_input_result("create_cylinder", self.name, "Identity must be non-empty.")
    return self._unavailable("create_cylinder", representation)

  def create_box_with_hole(
    self,
    identity: str,
    origin: Vec3,
    size: Vec3,
    hole_center_xy: tuple[float, float],
    hole_radius: float,
    *,
    segments: int = 32,
    representation: str = REPRESENTATION_ENGINEERING_BREP,
  ) -> BrepOperationResult:
    if not identity:
      return _invalid_input_result("create_box_with_hole", self.name, "Identity must be non-empty.")
    return self._unavailable("create_box_with_hole", representation)

  def boolean_op(
    self,
    op: Literal["union", "difference", "intersection"],
    first: BrepSolid,
    second: BrepSolid,
    *,
    identity: str | None = None,
  ) -> BrepOperationResult:
    for solid in (first, second):
      prov_err = validate_engineering_provenance(solid.representation, f"boolean_{op}", self.name)
      if prov_err is not None:
        return prov_err
    return self._unavailable(f"boolean_{op}")

  def measure_volume(self, solid: BrepSolid) -> BrepOperationResult:
    return self._unavailable("measure_volume", solid.representation)

  def measure_min_distance(self, first: BrepSolid, second: BrepSolid) -> BrepOperationResult:
    for solid in (first, second):
      prov_err = validate_engineering_provenance(solid.representation, "measure_min_distance", self.name)
      if prov_err is not None:
        return prov_err
    return self._unavailable("measure_min_distance")

  def validate_topology(self, solid: BrepSolid) -> BrepOperationResult:
    return self._unavailable("validate_topology", solid.representation)

  def triangulate(self, solid: BrepSolid) -> BrepOperationResult:
    return self._unavailable("triangulate", solid.representation)

  def export_usda(
    self,
    solids: tuple[BrepSolid, ...],
    target: Path,
    *,
    identity_map: SdlUsdIdentityMap | None = None,
    candidate_variants: dict[str, tuple[BrepSolid, ...]] | None = None,
    active_candidate: str | None = None,
    override_layer: Path | None = None,
  ) -> BrepOperationResult:
    for solid in solids:
      prov_err = validate_engineering_provenance(solid.representation, "export_usda", self.name)
      if prov_err is not None:
        return prov_err
    return self._unavailable("export_usda")

  def import_usda(
    self,
    source: Path,
    *,
    variant_selection: str | None = None,
  ) -> BrepOperationResult:
    return self._unavailable("import_usda")


class ReferenceBrepBackend:
  """Exact polyhedral B-rep + real pxr OpenUSD Spike backend for verification."""

  name = "reference-polyhedral-brep"

  def runtime_status(self) -> BrepRuntimeStatus:
    return probe_brep_runtime()

  def create_box(
    self,
    identity: str,
    origin: Vec3,
    size: Vec3,
    *,
    representation: str = REPRESENTATION_ENGINEERING_BREP,
  ) -> BrepOperationResult:
    prov_err = validate_engineering_provenance(representation, "create_box", self.name)
    if prov_err is not None:
      return prov_err
    if not isinstance(identity, str) or not identity:
      return _invalid_input_result("create_box", self.name, "Box identity must be non-empty.")
    if len(origin) != 3 or len(size) != 3 or not _all_finite(origin + size):
      return _invalid_input_result("create_box", self.name, f"Box coordinates/size must be finite: {origin}, {size}")
    if any(dim <= 0.0 for dim in size):
      return _invalid_input_result("create_box", self.name, f"Box dimensions must be strictly positive: {size}")
    solid = _build_box_solid(identity, origin, size, representation=representation)
    report = validate_brep_solid_topology(solid)
    if not report.valid:
      return BrepOperationResult(
        operation="create_box",
        status="fail",
        api_ok=True,
        topology_valid=False,
        error_code=BREP_ERR_TOPOLOGY_INVALID,
        value=solid,
        backend=self.name,
        diagnostics=report.issues,
      )
    return BrepOperationResult(
      operation="create_box",
      status="pass",
      api_ok=True,
      topology_valid=True,
      value=solid,
      backend=self.name,
    )

  def create_cylinder(
    self,
    identity: str,
    base_center: Vec3,
    radius: float,
    height: float,
    *,
    axis: str = "Z",
    segments: int = 48,
    representation: str = REPRESENTATION_ENGINEERING_BREP,
  ) -> BrepOperationResult:
    prov_err = validate_engineering_provenance(representation, "create_cylinder", self.name)
    if prov_err is not None:
      return prov_err
    if not isinstance(identity, str) or not identity:
      return _invalid_input_result("create_cylinder", self.name, "Cylinder identity must be non-empty.")
    if len(base_center) != 3 or not _all_finite((*base_center, radius, height)):
      return _invalid_input_result("create_cylinder", self.name, "Cylinder parameters must be finite.")
    if radius <= 0.0 or height <= 0.0 or segments < 8 or axis not in {"X", "Y", "Z"}:
      return _invalid_input_result(
        "create_cylinder",
        self.name,
        f"Invalid cylinder parameters: radius={radius}, height={height}, axis={axis}, segments={segments}.",
      )
    solid = _build_cylinder_solid(
      identity, base_center, radius, height, axis=axis, segments=segments, representation=representation
    )
    report = validate_brep_solid_topology(solid)
    return BrepOperationResult(
      operation="create_cylinder",
      status="pass" if report.valid else "fail",
      api_ok=True,
      topology_valid=report.valid,
      error_code=None if report.valid else BREP_ERR_TOPOLOGY_INVALID,
      value=solid,
      backend=self.name,
      diagnostics=report.issues,
    )

  def create_box_with_hole(
    self,
    identity: str,
    origin: Vec3,
    size: Vec3,
    hole_center_xy: tuple[float, float],
    hole_radius: float,
    *,
    segments: int = 32,
    representation: str = REPRESENTATION_ENGINEERING_BREP,
  ) -> BrepOperationResult:
    prov_err = validate_engineering_provenance(representation, "create_box_with_hole", self.name)
    if prov_err is not None:
      return prov_err
    if not isinstance(identity, str) or not identity:
      return _invalid_input_result("create_box_with_hole", self.name, "Identity must be non-empty.")
    if len(origin) != 3 or len(size) != 3 or len(hole_center_xy) != 2:
      return _invalid_input_result("create_box_with_hole", self.name, "Invalid vector lengths.")
    if not _all_finite(origin + size + hole_center_xy + (hole_radius,)):
      return _invalid_input_result("create_box_with_hole", self.name, "Box/hole dimensions must be finite.")
    if any(dim <= 0.0 for dim in size) or hole_radius <= 0.0 or segments < 8:
      return _invalid_input_result("create_box_with_hole", self.name, "Dimensions and hole radius must be positive.")

    ox, oy, oz = origin
    dx, dy, dz = size
    hx, hy = hole_center_xy
    if (
      hx - hole_radius <= ox + 1e-6
      or hx + hole_radius >= ox + dx - 1e-6
      or hy - hole_radius <= oy + 1e-6
      or hy + hole_radius >= oy + dy - 1e-6
    ):
      return _invalid_input_result(
        "create_box_with_hole",
        self.name,
        "Hole exceeds box footprint bounds; cannot form closed pierced wall.",
      )

    outer = _build_box_solid(identity, origin, size, representation=representation)
    # Extend bore cylinder beyond Z faces to form clean through-hole
    bore = _build_cylinder_solid(
      f"{identity}__bore",
      (hx, hy, oz - 0.1 * dz),
      hole_radius,
      dz * 1.2,
      axis="Z",
      segments=segments,
      representation=representation,
    )
    res = self.boolean_op("difference", outer, bore, identity=identity)
    return BrepOperationResult(
      operation="create_box_with_hole",
      status=res.status,
      api_ok=res.api_ok,
      topology_valid=res.topology_valid,
      error_code=res.error_code,
      value=res.value,
      backend=self.name,
      diagnostics=res.diagnostics,
    )

  def boolean_op(
    self,
    op: Literal["union", "difference", "intersection"],
    first: BrepSolid,
    second: BrepSolid,
    *,
    identity: str | None = None,
  ) -> BrepOperationResult:
    op_name = f"boolean_{op}"
    for solid in (first, second):
      prov_err = validate_engineering_provenance(solid.representation, op_name, self.name)
      if prov_err is not None:
        return prov_err
      pre = validate_brep_solid_topology(solid)
      if not pre.valid:
        return BrepOperationResult(
          operation=op_name,
          status="fail",
          api_ok=True,
          topology_valid=False,
          error_code=BREP_ERR_TOPOLOGY_INVALID,
          backend=self.name,
          diagnostics=(f"Input solid {solid.identity!r} failed topology validation.",) + pre.issues,
        )
    if op not in {"union", "difference", "intersection"}:
      return _invalid_input_result(op_name, self.name, f"Unsupported boolean op: {op!r}")

    verts, faces = _bsp_boolean(op, first, second)
    result_id = identity or f"{first.identity}__{op}__{second.identity}"
    result_solid = BrepSolid(
      identity=result_id,
      vertices=verts,
      faces=faces,
      representation=REPRESENTATION_ENGINEERING_BREP,
      provenance=self.name,
    )
    report = validate_brep_solid_topology(result_solid)
    if not report.valid:
      return BrepOperationResult(
        operation=op_name,
        status="fail",
        api_ok=True,
        topology_valid=False,
        error_code=BREP_ERR_TOPOLOGY_INVALID,
        value=result_solid,
        backend=self.name,
        diagnostics=report.issues,
      )
    return BrepOperationResult(
      operation=op_name,
      status="pass",
      api_ok=True,
      topology_valid=True,
      value=result_solid,
      backend=self.name,
    )

  def validate_topology(self, solid: BrepSolid) -> BrepOperationResult:
    prov_err = validate_engineering_provenance(solid.representation, "validate_topology", self.name)
    if prov_err is not None:
      return prov_err
    report = validate_brep_solid_topology(solid)
    return BrepOperationResult(
      operation="validate_topology",
      status="pass" if report.valid else "fail",
      api_ok=True,
      topology_valid=report.valid,
      error_code=None if report.valid else BREP_ERR_TOPOLOGY_INVALID,
      value=report,
      backend=self.name,
      diagnostics=report.issues,
    )

  def measure_volume(self, solid: BrepSolid) -> BrepOperationResult:
    prov_err = validate_engineering_provenance(solid.representation, "measure_volume", self.name)
    if prov_err is not None:
      return prov_err
    report = validate_brep_solid_topology(solid)
    if not report.valid:
      return BrepOperationResult(
        operation="measure_volume",
        status="fail",
        api_ok=True,
        topology_valid=False,
        error_code=BREP_ERR_TOPOLOGY_INVALID,
        value=None,
        backend=self.name,
        diagnostics=report.issues,
      )
    return BrepOperationResult(
      operation="measure_volume",
      status="pass",
      api_ok=True,
      topology_valid=True,
      value=report.signed_volume,
      backend=self.name,
    )

  def measure_min_distance(self, first: BrepSolid, second: BrepSolid) -> BrepOperationResult:
    for solid in (first, second):
      prov_err = validate_engineering_provenance(solid.representation, "measure_min_distance", self.name)
      if prov_err is not None:
        return prov_err
      report = validate_brep_solid_topology(solid)
      if not report.valid:
        return BrepOperationResult(
          operation="measure_min_distance",
          status="fail",
          api_ok=True,
          topology_valid=False,
          error_code=BREP_ERR_TOPOLOGY_INVALID,
          backend=self.name,
          diagnostics=(f"Input solid {solid.identity!r} failed topology validation.",) + report.issues,
        )
    distance, intersects = _exact_min_distance(first, second)
    return BrepOperationResult(
      operation="measure_min_distance",
      status="pass",
      api_ok=True,
      topology_valid=True,
      value={"distance": distance, "intersects": intersects},
      backend=self.name,
    )

  def triangulate(self, solid: BrepSolid) -> BrepOperationResult:
    prov_err = validate_engineering_provenance(solid.representation, "triangulate", self.name)
    if prov_err is not None:
      return prov_err
    report = validate_brep_solid_topology(solid)
    if not report.valid:
      return BrepOperationResult(
        operation="triangulate",
        status="fail",
        api_ok=True,
        topology_valid=False,
        error_code=BREP_ERR_TOPOLOGY_INVALID,
        value=report,
        backend=self.name,
        diagnostics=report.issues,
      )
    return BrepOperationResult(
      operation="triangulate",
      status="pass",
      api_ok=True,
      topology_valid=True,
      value={
        "vertices": solid.vertices,
        "faces": solid.faces,
        "indices": tuple(idx for tri in solid.faces for idx in tri),
        "topology": report,
      },
      backend=self.name,
    )

  def _author_solid_prim(self, stage: Usd.Stage, prim_path: str, solid: BrepSolid, report: TopologyReport) -> None:
    xform = UsdGeom.Xform.Define(stage, prim_path)
    owner = xform.GetPrim()
    owner.CreateAttribute("texsys:identity", Sdf.ValueTypeNames.String, custom=True).Set(solid.identity)
    owner.CreateAttribute("texsys:identityScheme", Sdf.ValueTypeNames.String, custom=True).Set("sdl-usd-v1")
    owner.CreateAttribute("texsys:representation", Sdf.ValueTypeNames.String, custom=True).Set(solid.representation)
    owner.CreateAttribute("texsys:provenance", Sdf.ValueTypeNames.String, custom=True).Set(solid.provenance)
    for key, val in solid.metadata:
      owner.CreateAttribute(f"texsys:meta:{key}", Sdf.ValueTypeNames.String, custom=True).Set(val)

    prim = stage.DefinePrim(f"{prim_path}/brep", "BrepArray")
    prim.CreateAttribute("texsys:representation", Sdf.ValueTypeNames.String, custom=True).Set(solid.representation)
    prim.CreateAttribute("texsys:provenance", Sdf.ValueTypeNames.String, custom=True).Set(solid.provenance)
    ext = solid.extent
    if ext is not None:
      prim.CreateAttribute("brep:extent", Sdf.ValueTypeNames.Double3Array).Set(
        [Gf.Vec3d(*ext[0]), Gf.Vec3d(*ext[1])]
      )
    prim.CreateAttribute("brep:vertexPoint:point:position", Sdf.ValueTypeNames.Point3dArray).Set(
      [Gf.Vec3d(*pt) for pt in solid.vertices]
    )
    prim.CreateAttribute("texsys:brep:faceVertexIndices", Sdf.ValueTypeNames.IntArray, custom=True).Set(
      [idx for tri in solid.faces for idx in tri]
    )
    prim.CreateAttribute("texsys:brep:faceVertexCounts", Sdf.ValueTypeNames.IntArray, custom=True).Set(
      [3] * len(solid.faces)
    )
    prim.CreateAttribute("texsys:brep:signedVolume", Sdf.ValueTypeNames.Double, custom=True).Set(
      float(report.signed_volume)
    )
    prim.CreateAttribute("texsys:brep:eulerCharacteristic", Sdf.ValueTypeNames.Int, custom=True).Set(
      int(report.euler_characteristic)
    )

  def export_usda(
    self,
    solids: tuple[BrepSolid, ...],
    target: Path,
    *,
    identity_map: SdlUsdIdentityMap | None = None,
    candidate_variants: dict[str, tuple[BrepSolid, ...]] | None = None,
    active_candidate: str | None = None,
    override_layer: Path | None = None,
  ) -> BrepOperationResult:
    groups: dict[str, tuple[BrepSolid, ...]]
    if candidate_variants is not None:
      if not candidate_variants:
        return _invalid_input_result("export_usda", self.name, "candidate_variants cannot be empty.")
      groups = candidate_variants
    else:
      if not solids:
        return _invalid_input_result("export_usda", self.name, "No solids provided for export_usda.")
      groups = {"__default__": solids}

    validated_groups: dict[str, list[tuple[BrepSolid, TopologyReport]]] = {}
    for variant_name, group in groups.items():
      if not group:
        return _invalid_input_result("export_usda", self.name, f"Candidate {variant_name!r} has no solids.")
      seen_ids: set[str] = set()
      validated_items: list[tuple[BrepSolid, TopologyReport]] = []
      for solid in sorted(group, key=lambda item: item.identity):
        prov_err = validate_engineering_provenance(solid.representation, "export_usda", self.name)
        if prov_err is not None:
          return prov_err
        if not solid.identity:
          return _invalid_input_result("export_usda", self.name, "Solid identity must be non-empty.")
        if solid.identity in seen_ids:
          return BrepOperationResult(
            operation="export_usda",
            status="error",
            api_ok=False,
            topology_valid=False,
            error_code=BREP_ERR_IDENTITY_DRIFT,
            backend=self.name,
            diagnostics=(f"Duplicate SDL identity {solid.identity!r} in variant {variant_name!r}.",),
          )
        seen_ids.add(solid.identity)
        report = validate_brep_solid_topology(solid)
        if not report.valid:
          return BrepOperationResult(
            operation="export_usda",
            status="fail",
            api_ok=True,
            topology_valid=False,
            error_code=BREP_ERR_TOPOLOGY_INVALID,
            backend=self.name,
            diagnostics=report.issues,
          )
        validated_items.append((solid, report))
      validated_groups[variant_name] = validated_items

    target = target.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    id_map = identity_map or SdlUsdIdentityMap()
    descriptor, temporary_name = tempfile.mkstemp(suffix=".usda", dir=target.parent)
    os.close(descriptor)
    temporary = Path(temporary_name)
    temporary.unlink()
    try:
      stage = Usd.Stage.CreateNew(str(temporary))
      UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
      UsdGeom.SetStageMetersPerUnit(stage, 1.0)
      world = UsdGeom.Xform.Define(stage, id_map.root_prim)
      stage.SetDefaultPrim(world.GetPrim())

      if candidate_variants is not None:
        vset = world.GetPrim().GetVariantSets().AddVariantSet(id_map.variant_set_name)
        sorted_names = sorted(validated_groups)
        for cand_name in sorted_names:
          vset.AddVariant(cand_name)
          vset.SetVariantSelection(cand_name)
          with vset.GetVariantEditContext():
            for solid, report in validated_groups[cand_name]:
              prim_path = id_map.prim_path_for(solid.identity) or id_map.encode_prim_path(solid.identity)
              self._author_solid_prim(stage, prim_path, solid, report)
        selected = active_candidate if active_candidate in validated_groups else sorted_names[0]
        vset.SetVariantSelection(selected)
      else:
        for solid, report in validated_groups["__default__"]:
          prim_path = id_map.prim_path_for(solid.identity) or id_map.encode_prim_path(solid.identity)
          self._author_solid_prim(stage, prim_path, solid, report)

      if override_layer is not None:
        rel_override = os.path.relpath(override_layer.resolve(), target.parent)
        stage.GetRootLayer().subLayerPaths.insert(0, Path(rel_override).as_posix())

      stage.Save()
      stage = None
      os.replace(temporary, target)
    except Exception as exc:
      return BrepOperationResult(
        operation="export_usda",
        status="error",
        api_ok=False,
        topology_valid=False,
        error_code=BREP_ERR_USD_ROUNDTRIP,
        backend=self.name,
        diagnostics=(f"USD export failed: {exc}",),
      )
    finally:
      temporary.unlink(missing_ok=True)

    opened = Usd.Stage.Open(str(target))
    resolved_map, map_errors = SdlUsdIdentityMap.from_stage(opened, root_prim=id_map.root_prim)
    if map_errors or resolved_map is None:
      return BrepOperationResult(
        operation="export_usda",
        status="error",
        api_ok=True,
        topology_valid=False,
        error_code=BREP_ERR_IDENTITY_DRIFT,
        backend=self.name,
        diagnostics=map_errors,
      )
    return BrepOperationResult(
      operation="export_usda",
      status="pass",
      api_ok=True,
      topology_valid=True,
      value={"path": str(target), "identity_map": resolved_map},
      backend=self.name,
    )

  def import_usda(
    self,
    source: Path,
    *,
    variant_selection: str | None = None,
  ) -> BrepOperationResult:
    source = Path(source)
    if not source.exists():
      return _invalid_input_result("import_usda", self.name, f"USD file does not exist: {source}")
    try:
      stage = Usd.Stage.Open(str(source))
    except Exception as exc:
      return BrepOperationResult(
        operation="import_usda",
        status="error",
        api_ok=False,
        topology_valid=False,
        error_code=BREP_ERR_USD_ROUNDTRIP,
        backend=self.name,
        diagnostics=(f"Failed to open USD stage {source}: {exc}",),
      )

    default_prim = stage.GetDefaultPrim()
    root_path = str(default_prim.GetPath()) if default_prim.IsValid() else "/World"
    variant_names: tuple[str, ...] = ()
    active_variant: str | None = None
    if default_prim.IsValid() and default_prim.GetVariantSets().HasVariantSet(_VARIANT_SET_NAME):
      vset = default_prim.GetVariantSets().GetVariantSet(_VARIANT_SET_NAME)
      variant_names = tuple(vset.GetVariantNames())
      if variant_selection is not None:
        if variant_selection not in variant_names:
          return _invalid_input_result(
            "import_usda",
            self.name,
            f"Requested variant {variant_selection!r} not in {variant_names}.",
          )
        vset.SetVariantSelection(variant_selection)
      active_variant = vset.GetVariantSelection() or None

    resolved_map, map_errors = SdlUsdIdentityMap.from_stage(stage, root_prim=root_path)
    if map_errors or resolved_map is None:
      return BrepOperationResult(
        operation="import_usda",
        status="error",
        api_ok=True,
        topology_valid=False,
        error_code=BREP_ERR_IDENTITY_DRIFT,
        backend=self.name,
        diagnostics=map_errors,
      )

    xform_cache = UsdGeom.XformCache()
    solids: list[BrepSolid] = []
    for prim in stage.Traverse():
      prim_type = prim.GetTypeName()
      if prim_type not in {"BrepArray", "Mesh", "Cube", "Cylinder"}:
        continue
      rep = prim.GetAttribute("texsys:representation").Get() if prim.HasAttribute("texsys:representation") else None
      prov_err = validate_engineering_provenance(rep, "import_usda", self.name)
      if prov_err is not None:
        return prov_err

      owner = prim
      sdl_id = resolved_map.identity_for(str(prim.GetPath()))
      if not sdl_id:
        parent = prim.GetParent()
        if parent.IsValid():
          sdl_id = resolved_map.identity_for(str(parent.GetPath()))
          if sdl_id:
            owner = parent
      if not sdl_id:
        return BrepOperationResult(
          operation="import_usda",
          status="error",
          api_ok=True,
          topology_valid=False,
          error_code=BREP_ERR_IDENTITY_DRIFT,
          backend=self.name,
          diagnostics=(f"Missing SDL identity mapping for prim {prim.GetPath()}.",),
        )

      raw_pts = prim.GetAttribute("brep:vertexPoint:point:position").Get()
      raw_indices = prim.GetAttribute("texsys:brep:faceVertexIndices").Get()
      raw_counts = prim.GetAttribute("texsys:brep:faceVertexCounts").Get()
      if not raw_pts or not raw_indices or not raw_counts or any(c != 3 for c in raw_counts):
        return BrepOperationResult(
          operation="import_usda",
          status="fail",
          api_ok=True,
          topology_valid=False,
          error_code=BREP_ERR_TOPOLOGY_INVALID,
          backend=self.name,
          diagnostics=(f"Prim {prim.GetPath()} lacks valid triangulated B-rep arrays.",),
        )

      mat = xform_cache.GetLocalToWorldTransform(prim)
      transformed_verts = tuple(
        tuple(float(coord) for coord in mat.Transform(Gf.Vec3d(pt[0], pt[1], pt[2])))
        for pt in raw_pts
      )
      # Check determinant sign: negative scale flips orientation
      det = mat.GetDeterminant3()
      faces: list[tuple[int, int, int]] = []
      idx_list = [int(i) for i in raw_indices]
      for offset in range(0, len(idx_list), 3):
        a, b, c = idx_list[offset], idx_list[offset + 1], idx_list[offset + 2]
        faces.append((a, c, b) if det < 0 else (a, b, c))

      meta_map: dict[str, str] = {}
      for scope_prim in (owner, prim):
        for attr in scope_prim.GetAttributes():
          attr_name = attr.GetName()
          if attr_name.startswith("texsys:meta:"):
            meta_map[attr_name[len("texsys:meta:") :]] = str(attr.Get())
          elif attr_name.startswith("physics:"):
            meta_map[attr_name] = str(attr.Get())

      provenance = (
        str(prim.GetAttribute("texsys:provenance").Get())
        if prim.HasAttribute("texsys:provenance")
        else (
          str(owner.GetAttribute("texsys:provenance").Get())
          if owner.HasAttribute("texsys:provenance")
          else self.name
        )
      )
      solid = BrepSolid(
        identity=sdl_id,
        vertices=transformed_verts,
        faces=tuple(faces),
        representation=str(rep),
        provenance=provenance,
        metadata=tuple(sorted(meta_map.items())),
      )
      report = validate_brep_solid_topology(solid)
      if not report.valid:
        return BrepOperationResult(
          operation="import_usda",
          status="fail",
          api_ok=True,
          topology_valid=False,
          error_code=BREP_ERR_TOPOLOGY_INVALID,
          value=solid,
          backend=self.name,
          diagnostics=report.issues,
        )
      solids.append(solid)

    if not solids:
      return _invalid_input_result("import_usda", self.name, f"No B-rep solids found in {source}.")

    solids.sort(key=lambda item: item.identity)
    return BrepOperationResult(
      operation="import_usda",
      status="pass",
      api_ok=True,
      topology_valid=True,
      value={
        "solids": tuple(solids),
        "identity_map": resolved_map,
        "active_variant": active_variant,
        "variant_names": variant_names,
      },
      backend=self.name,
    )


def author_override_sublayer(
  base_layer: Path,
  override_layer: Path,
  composed_stage: Path,
  *,
  translations: dict[str, Vec3] | None = None,
  custom_attributes: dict[str, dict[str, Any]] | None = None,
  root_prim: str = "/World",
) -> BrepOperationResult:
  """Author non-destructive USD SubLayer overrides (placement/physics) over a base stage."""
  base_layer = Path(base_layer).resolve()
  if not base_layer.exists():
    return _invalid_input_result("author_override_sublayer", "reference-polyhedral-brep", f"Missing base layer: {base_layer}")

  base_stage = Usd.Stage.Open(str(base_layer))
  id_map, map_errors = SdlUsdIdentityMap.from_stage(base_stage, root_prim=root_prim)
  if map_errors or id_map is None:
    return BrepOperationResult(
      operation="author_override_sublayer",
      status="error",
      api_ok=False,
      topology_valid=False,
      error_code=BREP_ERR_IDENTITY_DRIFT,
      backend="reference-polyhedral-brep",
      diagnostics=map_errors,
    )

  override_layer = Path(override_layer).resolve()
  override_layer.parent.mkdir(parents=True, exist_ok=True)
  composed_stage = Path(composed_stage).resolve()
  composed_stage.parent.mkdir(parents=True, exist_ok=True)

  over = Usd.Stage.CreateNew(str(override_layer))
  over.OverridePrim(root_prim)
  all_ids = set(translations or {}) | set(custom_attributes or {})
  for sdl_id in sorted(all_ids):
    prim_path = id_map.prim_path_for(sdl_id)
    if prim_path is None:
      return _invalid_input_result(
        "author_override_sublayer",
        "reference-polyhedral-brep",
        f"SDL identity {sdl_id!r} not found in base stage {base_layer}.",
      )
    prim = over.OverridePrim(prim_path)
    if translations and sdl_id in translations:
      UsdGeom.Xformable(prim).AddTranslateOp().Set(Gf.Vec3d(*translations[sdl_id]))
    if custom_attributes and sdl_id in custom_attributes:
      for attr_name, val in sorted(custom_attributes[sdl_id].items()):
        if isinstance(val, bool):
          prim.CreateAttribute(attr_name, Sdf.ValueTypeNames.Bool, custom=True).Set(val)
        elif isinstance(val, int):
          prim.CreateAttribute(attr_name, Sdf.ValueTypeNames.Int, custom=True).Set(val)
        elif isinstance(val, float):
          prim.CreateAttribute(attr_name, Sdf.ValueTypeNames.Double, custom=True).Set(val)
        else:
          prim.CreateAttribute(attr_name, Sdf.ValueTypeNames.String, custom=True).Set(str(val))
  over.Save()

  comp = Usd.Stage.CreateNew(str(composed_stage))
  comp_root = comp.GetRootLayer()
  rel_override = Path(os.path.relpath(override_layer, composed_stage.parent)).as_posix()
  rel_base = Path(os.path.relpath(base_layer, composed_stage.parent)).as_posix()
  comp_root.subLayerPaths = [rel_override, rel_base]
  comp.SetDefaultPrim(comp.GetPrimAtPath(root_prim))
  comp.Save()

  return BrepOperationResult(
    operation="author_override_sublayer",
    status="pass",
    api_ok=True,
    topology_valid=True,
    value={
      "override_layer": str(override_layer),
      "composed_stage": str(composed_stage),
      "identity_map": id_map,
    },
    backend="reference-polyhedral-brep",
  )


def select_brep_backend(*, prefer_native: bool = True, allow_reference: bool = False) -> NativeUsdBrepBackend | ReferenceBrepBackend:
  """Select exact B-rep backend without silent fallback unless allow_reference=True."""
  status = probe_brep_runtime()
  if prefer_native and status.usd_brep_available and status.brep_schema_registered:
    return NativeUsdBrepBackend()
  if allow_reference:
    return ReferenceBrepBackend()
  return NativeUsdBrepBackend()
