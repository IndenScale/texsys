"""锁定行模型的单向 OpenUSD 观察投影。图示接口半径、颜色和法向箭头没有工程量纲承诺。"""

from __future__ import annotations

from pathlib import Path

from pxr import Gf, Sdf, Tf, Usd, UsdGeom, UsdShade

from texsys.evidence import file_digest
from texsys.locked_assets import locked_module
from texsys.pdk import load_pdk_module


def _tag(prim: Usd.Prim) -> None:
  prim.CreateAttribute("texsys:representation", Sdf.ValueTypeNames.Token).Set("promo_mesh")
  prim.CreateAttribute("texsys:engineeringValid", Sdf.ValueTypeNames.Bool).Set(False)


def _parts(source: dict, roots: dict[str, Path]) -> list[dict]:
  model = load_pdk_module(locked_module(roots, source["ref"]))
  if model.digests != source["digests"]:
    raise ValueError("Stale assembly: changed PDK assets")
  (asset,) = [a for a in model.manifest["assets"].values() if a["kind"] == "geometry"]
  # Only read the self-contained PDK layer. No project-relative or host asset resolution.
  layer = Sdf.Layer.CreateAnonymous("parts.usda")
  if (
    not layer.ImportFromString((model.module_dir / asset["path"]).read_text(encoding="utf-8"))
    or layer.GetExternalReferences()
  ):
    raise ValueError("Row visual requires a self-contained PDK geometry layer")
  stage = Usd.Stage.Open(layer)
  parts = []
  for prim in stage.GetPrimAtPath("/Module/Geometry").GetChildren():
    if not prim.IsA(UsdGeom.Cube) or prim.GetAttribute("xformOpOrder").Get() != ["xformOp:translate", "xformOp:scale"]:
      raise ValueError(f"Unsupported geometry transform: {prim.GetName()}")
    parts.append(
      {
        "name": prim.GetName(),
        "center": prim.GetAttribute("xformOp:translate").Get(),
        "size": prim.GetAttribute("xformOp:scale").Get() * prim.GetAttribute("size").Get(),
        "color": prim.GetAttribute("primvars:displayColor").Get()[0],
      }
    )
  if not parts:
    raise ValueError("No geometry parts available")
  return parts


def _paint(shape, color: tuple, material: UsdShade.Material | None = None) -> None:
  shape.CreateDisplayColorAttr([Gf.Vec3f(*color)])
  _tag(shape.GetPrim())
  if material:
    UsdShade.MaterialBindingAPI.Apply(shape.GetPrim()).Bind(material)


def _box(stage, path: str, center, size, color, material=None):
  cube = UsdGeom.Cube.Define(stage, path)
  cube.CreateSizeAttr(1.0)
  cube.AddTranslateOp().Set(Gf.Vec3d(*center))
  cube.AddScaleOp().Set(Gf.Vec3f(*size))
  _paint(cube, color, material)
  return cube


def _port(stage, path: str, key: str, port: dict, origin: Gf.Vec3d) -> None:
  marker = UsdGeom.Xform.Define(stage, path + "/" + Tf.MakeValidIdentifier(key))
  prim = marker.GetPrim()
  _tag(prim)
  marker.AddTranslateOp().Set(Gf.Vec3d(*port["position_m"]) - origin)
  normal = Gf.Vec3d(*port["normal"]).GetNormalized()
  marker.AddOrientOp(UsdGeom.XformOp.PrecisionDouble).Set(Gf.Rotation(Gf.Vec3d(0, 0, 1), normal).GetQuat())
  prim.CreateAttribute("texsys:normal", Sdf.ValueTypeNames.Double3).Set(normal)
  prim.CreateAttribute("texsys:interface", Sdf.ValueTypeNames.String).Set(port.get("spec") or key)
  prim.CreateAttribute("texsys:glyph", Sdf.ValueTypeNames.String).Set(
    "interface normal only; not a fitting or removal vector"
  )
  color = (0.04, 0.58, 0.92) if "supply" in key else (0.92, 0.25, 0.08) if "return" in key else (0.99, 0.68, 0.17)
  for kind, suffix, radius, height, offset in (
    (UsdGeom.Cylinder, "SocketMarker", 0.026, 0.028, 0.014),
    (UsdGeom.Cylinder, "Axis", 0.004, 0.065, 0.06),
    (UsdGeom.Cone, "Tip", 0.014, 0.025, 0.105),
  ):
    glyph = kind.Define(stage, prim.GetPath().AppendChild(suffix))
    glyph.CreateHeightAttr(height)
    glyph.CreateRadiusAttr(radius)
    glyph.AddTranslateOp().Set((0, 0, offset))
    _paint(glyph, color)


def _service(stage, path: str, entry: dict) -> None:
  width, depth, height = entry["envelope_m"]
  for name, distance in entry["service_requirements_m"].items():
    if name.startswith("front_"):
      size, center = (width, distance, height), (width / 2, -distance / 2, height / 2)
    elif name.startswith("rear_"):
      size, center = (width, distance, height), (width / 2, depth + distance / 2, height / 2)
    elif name.startswith("top_"):
      size, center = (width, depth, distance), (width / 2, depth / 2, height + distance / 2)
    else:
      continue
    zone = _box(stage, path + "/" + Tf.MakeValidIdentifier(name), center, size, (0.10, 0.78, 0.64))
    zone.CreateDisplayOpacityAttr([0.12])
    zone.CreatePurposeAttr(UsdGeom.Tokens.guide)


def write_row_visual(assembly_report: dict, output: Path, roots: dict[str, Path]) -> dict:
  """从当前设备位置和锁中对应的几何生成自包含 USD。视觉状态不反馈至判定。"""
  entries = {k: v for k, v in assembly_report["geometry"].items() if v.get("role") in {"rack", "cdu"}}
  if not entries or len({Tf.MakeValidIdentifier(k) for k in entries}) != len(entries):
    raise ValueError("No unambiguous placed devices for the visual projection")
  parts = {role: _parts(assembly_report["sources"][role], roots) for role in {v["role"] for v in entries.values()}}
  stage = Usd.Stage.CreateInMemory()
  UsdGeom.SetStageMetersPerUnit(stage, 1.0)
  UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
  root = UsdGeom.Xform.Define(stage, "/Row").GetPrim()
  stage.SetDefaultPrim(root)
  _tag(root)
  root.CreateAttribute("texsys:sourceDigest", Sdf.ValueTypeNames.String).Set(assembly_report["input_digest"])
  root.CreateAttribute("texsys:surface", Sdf.ValueTypeNames.String).Set(
    "illustrative only; finish and removal paths unverified"
  )
  materials = {}
  for role in sorted(parts):
    for item in parts[role]:
      path = f"/Row/Looks/{role}_{item['name']}"
      mat = UsdShade.Material.Define(stage, path)
      shader = UsdShade.Shader.Define(stage, path + "/Surface")
      shader.CreateIdAttr("UsdPreviewSurface")
      shader.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(item["color"])
      shader.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(0.5)
      mat.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), "surface")
      materials[role, item["name"]] = mat
  variants = root.GetVariantSets().AddVariantSet("visualPurpose")
  counts = {}
  for name in ("context", "walkthrough", "hero_render", "callout"):
    variants.AddVariant(name)
    variants.SetVariantSelection(name)
    with variants.GetVariantEditContext():
      for key, entry in sorted(entries.items()):
        role = entry["role"]
        path = "/Row/" + Tf.MakeValidIdentifier(key)
        device = UsdGeom.Xform.Define(stage, path)
        origin = Gf.Vec3d(*entry["origin_m"])
        device.AddTranslateOp().Set(origin)
        _tag(device.GetPrim())
        device.GetPrim().CreateAttribute("texsys:identity", Sdf.ValueTypeNames.String).Set(key)
        if name == "context":
          size = Gf.Vec3d(*entry["envelope_m"])
          _box(stage, path + "/Envelope", size / 2, size, (0.27, 0.32, 0.37))
          continue
        for item in parts[role]:
          _box(
            stage, path + "/" + item["name"], item["center"], item["size"], item["color"], materials[role, item["name"]]
          )
        if name in ("hero_render", "callout"):
          for port, attrs in entry["ports"].items():
            _port(stage, path + "/Ports", port, attrs, origin)
        if name == "callout":
          _service(stage, path + "/Access", entry)
    counts[name] = sum(p.IsA(UsdGeom.Gprim) for p in stage.Traverse())
  variants.SetVariantSelection("hero_render")
  output.parent.mkdir(exist_ok=True, parents=True)
  with output.open("x", encoding="utf-8") as stream:
    stream.write(stage.GetRootLayer().ExportToString())
  return {
    "source_digest": assembly_report["input_digest"],
    "digest": file_digest(output),
    "variant_shapes": counts,
    "devices": sorted(entries),
    "engineering_valid": False,
    "limitations": ["port-symbols-not-dimensions", "unverified-surface-finishes", "missing-removal-sweeps"],
  }
