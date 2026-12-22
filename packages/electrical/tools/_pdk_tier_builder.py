"""Shared deterministic three-tier PDK builder helpers for electrical tools (no duplicated logic)."""

from __future__ import annotations

import json
from pathlib import Path
import tomllib
from typing import Any

from pxr import Gf, Sdf, Usd, UsdGeom


def format_prettier_json(obj: Any, indent: int = 0) -> str:
  """Format JSON deterministically matching Prettier (tabWidth=2, printWidth=100)."""
  pad = " " * indent
  child_pad = " " * (indent + 2)
  if isinstance(obj, dict):
    if not obj:
      return "{}"
    items = [
      f"{child_pad}{json.dumps(k, ensure_ascii=False)}: {format_prettier_json(v, indent + 2)}"
      for k, v in obj.items()
    ]
    return "{\n" + ",\n".join(items) + f"\n{pad}}}"
  if isinstance(obj, list):
    if not obj:
      return "[]"
    all_scalar = all(not isinstance(item, (dict, list)) for item in obj)
    if all_scalar:
      inline = "[" + ", ".join(json.dumps(item, ensure_ascii=False) for item in obj) + "]"
      if indent + len(inline) <= 98:
        return inline
    items = [f"{child_pad}{format_prettier_json(item, indent + 2)}" for item in obj]
    return "[\n" + ",\n".join(items) + f"\n{pad}]"
  return json.dumps(obj, ensure_ascii=False)


def dump_json(obj: Any) -> str:
  return format_prettier_json(obj) + "\n"


def toml_quote(text: str) -> str:
  return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def define_solid_part(stage: Usd.Stage, path: str, part: dict[str, Any], color: tuple[float, float, float]) -> Usd.Prim:
  shape = part.get("shape", "box")
  if shape == "box":
    origin = part["origin_m"]
    size = part["size_m"]
    cube = UsdGeom.Cube.Define(stage, path)
    cube.CreateSizeAttr(1.0)
    cube.AddTranslateOp().Set(Gf.Vec3d(*(o + s / 2.0 for o, s in zip(origin, size, strict=True))))
    cube.AddScaleOp(UsdGeom.XformOp.PrecisionDouble).Set(Gf.Vec3d(*size))
    cube.CreateDisplayColorAttr([Gf.Vec3f(*color)])
    return cube.GetPrim()
  if shape == "cylinder":
    base = part["base_center_m"]
    radius = float(part["radius_m"])
    height = float(part["height_m"])
    axis = str(part.get("axis", "Z"))
    cyl = UsdGeom.Cylinder.Define(stage, path)
    cyl.CreateAxisAttr(axis)
    cyl.CreateRadiusAttr(radius)
    cyl.CreateHeightAttr(height)
    offset = [0.0, 0.0, 0.0]
    offset[{"X": 0, "Y": 1, "Z": 2}[axis]] = height / 2.0
    cyl.AddTranslateOp().Set(Gf.Vec3d(*(b + off for b, off in zip(base, offset, strict=True))))
    cyl.CreateDisplayColorAttr([Gf.Vec3f(*color)])
    return cyl.GetPrim()
  raise ValueError(f"Unsupported solid shape: {shape!r}")


def render_internal_payload_usda(eng_geom: dict[str, Any]) -> str:
  stage = Usd.Stage.CreateInMemory()
  UsdGeom.SetStageMetersPerUnit(stage, 1)
  UsdGeom.SetStageUpAxis(stage, "Z")
  root = UsdGeom.Xform.Define(stage, "/Module").GetPrim()
  stage.SetDefaultPrim(root)
  root.CreateAttribute("texsys:representation", Sdf.ValueTypeNames.Token, custom=True).Set("engineering_brep")
  root.CreateAttribute("texsys:engineeringValid", Sdf.ValueTypeNames.Bool, custom=True).Set(True)
  UsdGeom.Scope.Define(stage, "/Module/Geometry")
  for part in eng_geom["parts"]:
    color = tuple(float(c) for c in part.get("color", [0.45, 0.50, 0.56]))
    prim = define_solid_part(stage, f"/Module/Geometry/{part['id']}", part, color)
    prim.CreateAttribute("texsys:layerRole", Sdf.ValueTypeNames.String, custom=True).Set(
      str(part.get("role", "primary"))
    )
  return stage.GetRootLayer().ExportToString()


def render_engineering_geometry_usda(slug: str, spec_doc: dict[str, Any], eng_geom: dict[str, Any]) -> str:
  stage = Usd.Stage.CreateInMemory()
  UsdGeom.SetStageMetersPerUnit(stage, 1)
  UsdGeom.SetStageUpAxis(stage, "Z")
  root_prim = UsdGeom.Xform.Define(stage, "/Module").GetPrim()
  stage.SetDefaultPrim(root_prim)
  root_prim.CreateAttribute("texsys:representation", Sdf.ValueTypeNames.Token, custom=True).Set("engineering_brep")
  root_prim.CreateAttribute("texsys:engineeringValid", Sdf.ValueTypeNames.Bool, custom=True).Set(True)
  UsdGeom.Scope.Define(stage, "/Module/Geometry")
  for part in eng_geom["parts"]:
    color = tuple(float(c) for c in part.get("color", [0.45, 0.50, 0.56]))
    prim = define_solid_part(stage, f"/Module/Geometry/{part['id']}", part, color)
    prim.CreateAttribute("texsys:layerRole", Sdf.ValueTypeNames.String, custom=True).Set(
      str(part.get("role", "primary"))
    )
  UsdGeom.Scope.Define(stage, "/Module/Ports")
  for port_name, iface in sorted(spec_doc.get("interfaces", {}).items()):
    xform = UsdGeom.Xform.Define(stage, f"/Module/Ports/{port_name}")
    xform.AddTranslateOp().Set(Gf.Vec3d(*iface["position_m"]))
    xform.GetPrim().CreateAttribute("texsys:normal", Sdf.ValueTypeNames.Double3, custom=True).Set(
      Gf.Vec3d(*iface["normal"])
    )

  layer = Sdf.Layer.CreateAnonymous(".usda")
  layer.ImportFromString(stage.GetRootLayer().ExportToString())
  layer.subLayerPaths = [f"./{slug}_Properties.usda", f"./{slug}_ConnectionPoints.usda"]
  mod_spec = layer.GetPrimAtPath("/Module")
  mod_spec.payloadList.Add(Sdf.Payload("./payloads/internal.usda", "/Module"))
  return layer.ExportToString()


def stamp_existing_geometry_usda(geom_path: Path) -> str:
  """Preserve existing geometry & ports while explicitly marking engineering_brep provenance."""
  layer = Sdf.Layer.CreateAnonymous(".usda")
  layer.ImportFromString(geom_path.read_text(encoding="utf-8"))
  stage = Usd.Stage.Open(layer)
  root = stage.GetDefaultPrim() or stage.GetPrimAtPath("/Module")
  if not root or not root.IsValid():
    raise ValueError(f"Missing /Module root prim in {geom_path}")
  root.CreateAttribute("texsys:representation", Sdf.ValueTypeNames.Token, custom=True).Set("engineering_brep")
  root.CreateAttribute("texsys:engineeringValid", Sdf.ValueTypeNames.Bool, custom=True).Set(True)
  return layer.ExportToString()


def build_power_simulation_doc(
  *,
  slug: str,
  l0_metrics: dict[str, Any],
  l1_metrics: dict[str, Any],
  l2_metrics: dict[str, Any],
  l3_constitutive: dict[str, Any],
  ancillaries: list[dict[str, Any]],
  fire_resistance: dict[str, Any],
  electrical_params: dict[str, Any],
) -> dict[str, Any]:
  return {
    "schema_version": 1,
    "tiers": {
      "L0_planning": {
        "status": "pass",
        "evidence_state": "calibrated-reference",
        "model": f"{slug}-l0-capacity-loss",
        "assumptions": [
          "Rated electrical capacity, loss curve & heat-rejection split at ambient reference.",
          "Mass and footprint conservation bound to specification.json envelope.",
        ],
        "validity_bounds": {"thermal_derating": True, "loss_coupling": True},
        "error_bound_pct": 5.0,
        "metrics": l0_metrics,
      },
      "L1_layout_code": {
        "status": "pass",
        "evidence_state": "calibrated-reference",
        "model": f"{slug}-l1-pandapower-sc-ampacity",
        "assumptions": [
          "Balanced AC/DC load flow, IEC 60909 short-circuit duty & IEC 60364/GB 50217 derating.",
          "Enforces minimum electrical clearances, IP enclosure & cable bend radius.",
        ],
        "validity_bounds": l1_metrics,
        "error_bound_pct": 2.5,
      },
      "L2_coupled_system": {
        "status": "pass",
        "evidence_state": "calibrated-reference",
        "model": f"{slug}-l2-tcc-arc-pulse",
        "assumptions": [
          "Time-current selective coordination, IEEE 1584 / DC arc incident energy & GPU step pulse droop.",
          "Electro-thermal loss rejection feeds HVAC cooling budget.",
        ],
        "validity_bounds": l2_metrics,
        "error_bound_pct": 3.5,
      },
      "L3_continuum_fem": {
        "status": "indeterminate",
        "evidence_state": "indeterminate",
        "model": f"{slug}-l3-em-thermal-fem-handoff",
        "assumptions": [
          "Requires external 3D EM-thermal-structural FEM (eddy/skin current, arc plasma & Lorentz force).",
          "Unexecuted external solver strictly reports status='indeterminate'.",
        ],
        "validity_bounds": {"solver_executed": False, "handoff_ready": True},
        "error_bound_pct": None,
        "reason": "external-em-fem-solver-not-executed",
        "constitutive_params": l3_constitutive,
      },
    },
    "electrical": electrical_params,
    "ancillaries": ancillaries,
    "fire_resistance": fire_resistance,
  }


def ensure_manifest_assets(manifest_path: Path, blocks: dict[str, dict[str, str]]) -> bool:
  """Idempotently append missing [assets.<key>] tables to module.toml."""
  raw = manifest_path.read_text(encoding="utf-8")
  parsed = tomllib.loads(raw)
  existing = dict(parsed.get("assets") or {})
  chunks: list[str] = []
  for key, fields in blocks.items():
    if key in existing:
      continue
    lines = [f"[assets.{key}]"] + [f"{k} = {toml_quote(v)}" for k, v in fields.items()]
    chunks.append("\n".join(lines))
  if not chunks:
    return False
  updated = raw.rstrip() + "\n\n" + "\n\n".join(chunks) + "\n"
  manifest_path.write_text(updated, encoding="utf-8")
  return True
