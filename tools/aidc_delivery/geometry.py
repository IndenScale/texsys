"""Tessellate visible static USD geometry for the self-contained Chrome viewer."""

from base64 import b64encode
from math import isfinite
from struct import Struct

from pxr import Gf, UsdGeom

from .phasing import _stage


# One little-endian vertex per authored local point: world xyz, native colour, layer, day, picking id.
_VERTEX = Struct("<3f4B2H")
_INDEX = Struct("<III")
_EDGE = Struct("<II")
_CUBE = ((0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3))
LAYERS = ["rack", "plant", "power", "supply", "return", "fiber", "steel", "base", "shell", "roof", "site", "services"]


def _geometry(prim):
  if prim.IsA(UsdGeom.Cube):
    half = UsdGeom.Cube(prim).GetSizeAttr().Get()/2
    return [Gf.Vec3d(*(half if n & k else -half for k in (1, 2, 4))) for n in range(8)], _CUBE
  if not prim.IsA(UsdGeom.Mesh):
    raise ValueError(f"未支持的图元 {prim.GetPath()}")
  mesh = UsdGeom.Mesh(prim)
  points = mesh.GetPointsAttr().Get()
  ids = list(mesh.GetFaceVertexIndicesAttr().Get())
  counts = mesh.GetFaceVertexCountsAttr().Get()
  if (not points or not ids or min(ids) < 0 or max(ids) >= len(points) or not counts or min(counts) < 3
      or sum(counts) != len(ids) or mesh.GetHoleIndicesAttr().Get()):
    raise ValueError(f"综合模型面索引或孔洞超出显示范围 {prim.GetPath()}")
  start, faces = 0, []
  for count in counts:
    faces.append(ids[start:start+count])
    start += count
  return points, faces


def _layer(prim, system, asset):
  _, _, _, part, *rest = str(prim.GetPath()).split("/")
  if system == "Objects" and prim.GetName() == "Envelope" and len(prim.GetParent().GetChildren()) > 1:
    return "shell"
  if system == "ITPods" and rest[0] == "Shell":
    return "roof" if prim.GetName() == "ROOF" else "shell"
  if asset:
    return asset["layer"]
  if system == "Site":
    return "site"
  if system == "Structure":
    return "base" if prim.GetAttribute("texsys:workPackage").Get() == "footing" else "steel"
  if system == "Architecture":
    return "base" if part == "L01_SLAB" else "shell"
  if system in ("StructureBracing", "RoofTransfer"):
    return "steel"
  if system in ("Storm", "EquipmentFoundations", "ExitAccess"):
    return "base"
  if system == "Roof":
    return "roof"
  if system in ("FWSBuffers", "CoolingWater", "WetUtilities"):
    return "plant"
  if system in ("PowerRoutes", "FacilityPower", "Lightning", "ProtectiveEarthing", "LightingDistribution"):
    return "power"
  if system == "Telecom":
    return "fiber"
  return "services"


def geometry(out, plan):
  scene = _stage(out/plan["installation"]["scene"])
  xforms = UsdGeom.XformCache()
  assets = {s["guid"]: s for s in plan["shapes"] if s["guid"]}
  vertices, triangles, edges = bytearray(), bytearray(), bytearray()
  items = []
  for p in scene.Traverse():
    if not p.IsA(UsdGeom.Gprim) or UsdGeom.Imageable(p).ComputeVisibility(plan["duration_days"]) == "invisible":
      continue
    points, faces = _geometry(p)
    matrix = xforms.GetLocalToWorldTransform(p)
    guid = p.GetAttribute("texsys:ifcGuid").Get()
    name = str(p.GetPath())
    system = name.split("/")[2]
    asset = assets.get(guid)
    layer = _layer(p, system, asset)
    day = p.GetAttribute("texsys:installationDay").Get()
    label = asset["id"] if asset else name.removeprefix("/AIDC/")
    color = UsdGeom.Gprim(p).GetDisplayColorAttr().Get()
    rgb = [min(255, max(0, round(x*255))) for x in (color[0] if color else (.53, .62, .67))]
    items.append([label, guid, p.GetAttribute("texsys:workPackage").Get(), layer, day])
    first = len(vertices)//_VERTEX.size
    if len(items) > 65535 or not 0 < day <= 65535:
      raise ValueError("图元数或工期超出浏览器视图编码范围")
    for q in points:
      pos = matrix.Transform(Gf.Vec3d(q))
      if not all(isfinite(x) for x in pos):
        raise ValueError(f"坐标非有限数值 {name}")
      vertices.extend(_VERTEX.pack(*pos, *rgb, LAYERS.index(layer), day, len(items)))
    for face in faces:
      # Native plan components use flat panels, cylinder sections and box faces.
      for k in range(1, len(face)-1):
        triangles.extend(_INDEX.pack(first+face[0], first+face[k], first+face[k+1]))
    if p.IsA(UsdGeom.Cube):
      for k in range(8):
        for delta in (1, 2, 4):
          if not k & delta:
            edges.extend(_EDGE.pack(first+k, first+k+delta))
  if not items or len(items) != plan["installation"]["visible_at_end"]:
    raise ValueError("可见模型与施工阶段清单不一致")
  return {"objects": items, "layers": LAYERS, "vertex": b64encode(vertices).decode("ascii"),
          "triangles": b64encode(triangles).decode("ascii"), "edges": b64encode(edges).decode("ascii")}
