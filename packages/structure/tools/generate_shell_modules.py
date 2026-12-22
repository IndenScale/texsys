"""Deterministic generator and verifier for the 10 three-tier Shell PDK modules in packages/structure."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import tomllib
from typing import Any

from pxr import Gf, Sdf, Usd, UsdGeom

from texsys.simready_adapter import render_pdk_simready_from_data

MODULES_ROOT = Path(__file__).resolve().parents[1] / "src" / "library" / "modules"


def _format_prettier_json(obj: Any, indent: int = 0) -> str:
  """Format JSON deterministically matching Prettier (tabWidth=2, printWidth=100)."""
  pad = " " * indent
  child_pad = " " * (indent + 2)
  if isinstance(obj, dict):
    if not obj:
      return "{}"
    items = []
    for k, v in obj.items():
      items.append(f'{child_pad}{json.dumps(k, ensure_ascii=False)}: {_format_prettier_json(v, indent + 2)}')
    return "{\n" + ",\n".join(items) + f"\n{pad}}}"
  if isinstance(obj, list):
    if not obj:
      return "[]"
    all_scalar = all(not isinstance(item, (dict, list)) for item in obj)
    if all_scalar:
      inline = "[" + ", ".join(json.dumps(item, ensure_ascii=False) for item in obj) + "]"
      if indent + len(inline) <= 98:
        return inline
    items = [f"{child_pad}{_format_prettier_json(item, indent + 2)}" for item in obj]
    return "[\n" + ",\n".join(items) + f"\n{pad}]"
  return json.dumps(obj, ensure_ascii=False)


def _dump_json(obj: Any) -> str:
  return _format_prettier_json(obj) + "\n"


def _dump_sdl_json(obj: Any) -> str:
  return json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def _port(direction: str, kind: str, maximum: int = 1) -> dict[str, Any]:
  return {"direction": direction, "kind": kind, "max_connections": maximum}


def _define_part(stage: Usd.Stage, path: str, part: dict[str, Any], color: tuple[float, float, float]) -> Usd.Prim:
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
  raise ValueError(f"Unsupported part shape: {shape!r}")


_IFC_CLASS_BY_SLUG = {
  "shell-steel-frame": "IfcBeam",
  "shell-rc-structure": "IfcSlab",
  "shell-masonry-wall": "IfcWall",
  "shell-waterproofing-coating": "IfcCovering",
  "shell-dry-hung-aluminum": "IfcCovering",
  "shell-suspension-rod": "IfcMechanicalFastener",
  "shell-mep-hanger": "IfcElementAssembly",
  "shell-concrete-anchor": "IfcMechanicalFastener",
  "shell-elevated-steel-grid": "IfcMember",
  "shell-antistatic-floor": "IfcCovering",
}


def _render_properties_usda(item: dict[str, Any], spec: dict[str, Any]) -> str:
  stage = Usd.Stage.CreateInMemory()
  UsdGeom.SetStageMetersPerUnit(stage, 1)
  UsdGeom.SetStageUpAxis(stage, "Z")
  root = UsdGeom.Xform.Define(stage, "/Module")
  prim = root.GetPrim()
  stage.SetDefaultPrim(prim)

  slug = item["slug"]
  env = spec["envelope_m"]
  weight_kg = float(item["l0_metrics"].get("steel_mass_kg_per_bay") or item["l0_metrics"].get("unit_mass_kg") or item["l0_metrics"].get("areal_mass_kg_m2", 100.0))
  fire = item["fire_resistance"]

  prim.CreateAttribute("aif:core:manufacturer", Sdf.ValueTypeNames.String, custom=True).Set("TexSys-Structure-PDK")
  prim.CreateAttribute("aif:core:modelNumber", Sdf.ValueTypeNames.String, custom=True).Set(slug)
  prim.CreateAttribute("aif:core:assetClass", Sdf.ValueTypeNames.String, custom=True).Set("AIDC-Shell-Structure")
  prim.CreateAttribute("aif:core:assetVersion", Sdf.ValueTypeNames.String, custom=True).Set("0.1.0")
  prim.CreateAttribute("aif:core:overallGeometryDimensions", Sdf.ValueTypeNames.Float3, custom=True).Set(
    Gf.Vec3f(float(env[0]) * 1000.0, float(env[1]) * 1000.0, float(env[2]) * 1000.0)
  )
  prim.CreateAttribute("aif:core:weight", Sdf.ValueTypeNames.Float, custom=True).Set(weight_kg)
  prim.CreateAttribute("aif:spec:ifcClass", Sdf.ValueTypeNames.String, custom=True).Set(_IFC_CLASS_BY_SLUG[slug])
  prim.CreateAttribute("aif:spec:fireRatingHours", Sdf.ValueTypeNames.Float, custom=True).Set(
    float(fire.get("rating_hours") or 0.0)
  )
  prim.CreateAttribute("aif:spec:combustibleClass", Sdf.ValueTypeNames.String, custom=True).Set(
    str(fire.get("combustible_class", "A"))
  )
  prim.CreateAttribute("aif:spec:ancillaryCount", Sdf.ValueTypeNames.Int, custom=True).Set(len(item["ancillaries"]))
  return stage.GetRootLayer().ExportToString()


def _render_connection_points_usda(item: dict[str, Any], spec: dict[str, Any]) -> str:
  stage = Usd.Stage.CreateInMemory()
  UsdGeom.SetStageMetersPerUnit(stage, 1)
  UsdGeom.SetStageUpAxis(stage, "Z")
  root = UsdGeom.Xform.Define(stage, "/Module")
  stage.SetDefaultPrim(root.GetPrim())
  UsdGeom.Scope.Define(stage, "/Module/ConnectionPoints")
  for port_name, iface in spec["interfaces"].items():
    port_meta = item["ports"].get(port_name, {})
    conn = UsdGeom.Xform.Define(stage, f"/Module/ConnectionPoints/{port_name}")
    conn.CreatePurposeAttr(UsdGeom.Tokens.guide)
    conn.AddTranslateOp().Set(Gf.Vec3d(*iface["position_m"]))
    p = conn.GetPrim()
    p.CreateAttribute("texsys:normal", Sdf.ValueTypeNames.Double3, custom=True).Set(Gf.Vec3d(*iface["normal"]))
    p.CreateAttribute("aif:connectionType", Sdf.ValueTypeNames.String, custom=True).Set(
      str(port_meta.get("kind", "structural"))
    )
  return stage.GetRootLayer().ExportToString()


def _render_internal_payload_usda(eng_geom: dict[str, Any]) -> str:
  stage = Usd.Stage.CreateInMemory()
  UsdGeom.SetStageMetersPerUnit(stage, 1)
  UsdGeom.SetStageUpAxis(stage, "Z")
  root = UsdGeom.Xform.Define(stage, "/Module")
  stage.SetDefaultPrim(root.GetPrim())
  UsdGeom.Scope.Define(stage, "/Module/Geometry")
  for part in eng_geom["parts"]:
    color = tuple(float(c) for c in part.get("color", [0.45, 0.50, 0.56]))
    prim = _define_part(stage, f"/Module/Geometry/{part['id']}", part, color)
    prim.CreateAttribute("texsys:layerRole", Sdf.ValueTypeNames.String, custom=True).Set(str(part.get("role", "primary")))
  return stage.GetRootLayer().ExportToString()


def _render_external_payload_usda(spec: dict[str, Any], eng_geom: dict[str, Any]) -> str:
  stage = Usd.Stage.CreateInMemory()
  UsdGeom.SetStageMetersPerUnit(stage, 1)
  UsdGeom.SetStageUpAxis(stage, "Z")
  root = UsdGeom.Xform.Define(stage, "/Module")
  stage.SetDefaultPrim(root.GetPrim())
  UsdGeom.Scope.Define(stage, "/Module/Geometry")
  env = spec["envelope_m"]
  shell_part = {"id": "OuterVisualShell", "shape": "box", "origin_m": [0.0, 0.0, 0.0], "size_m": env}
  color = tuple(float(c) for c in eng_geom["parts"][0].get("color", [0.55, 0.60, 0.65]))
  _define_part(stage, "/Module/Geometry/OuterVisualShell", shell_part, color)
  return stage.GetRootLayer().ExportToString()


def _render_engineering_usda(slug: str, spec: dict[str, Any], eng_geom: dict[str, Any]) -> str:
  stage = Usd.Stage.CreateInMemory()
  UsdGeom.SetStageMetersPerUnit(stage, 1)
  UsdGeom.SetStageUpAxis(stage, "Z")
  root = UsdGeom.Xform.Define(stage, "/Module")
  root_prim = root.GetPrim()
  stage.SetDefaultPrim(root_prim)
  root_prim.CreateAttribute("texsys:representation", Sdf.ValueTypeNames.Token, custom=True).Set("engineering_brep")
  root_prim.CreateAttribute("texsys:engineeringValid", Sdf.ValueTypeNames.Bool, custom=True).Set(True)

  UsdGeom.Scope.Define(stage, "/Module/Geometry")
  for part in eng_geom["parts"]:
    color = tuple(float(c) for c in part.get("color", [0.45, 0.50, 0.56]))
    prim = _define_part(stage, f"/Module/Geometry/{part['id']}", part, color)
    prim.CreateAttribute("texsys:layerRole", Sdf.ValueTypeNames.String, custom=True).Set(str(part.get("role", "primary")))

  UsdGeom.Scope.Define(stage, "/Module/Ports")
  for port_name, iface in spec["interfaces"].items():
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


def _render_visual_usda(
  slug: str, spec: dict[str, Any], eng_geom: dict[str, Any], callout_color: tuple[float, float, float]
) -> str:
  stage = Usd.Stage.CreateInMemory()
  UsdGeom.SetStageMetersPerUnit(stage, 1)
  UsdGeom.SetStageUpAxis(stage, "Z")
  root = UsdGeom.Xform.Define(stage, "/Module")
  root_prim = root.GetPrim()
  stage.SetDefaultPrim(root_prim)
  root_prim.CreateAttribute("texsys:representation", Sdf.ValueTypeNames.Token, custom=True).Set("promo_mesh")
  root_prim.CreateAttribute("texsys:engineeringValid", Sdf.ValueTypeNames.Bool, custom=True).Set(False)

  UsdGeom.Scope.Define(stage, "/Module/Geometry")
  UsdGeom.Scope.Define(stage, "/Module/Ports")
  for port_name, iface in spec["interfaces"].items():
    xform = UsdGeom.Xform.Define(stage, f"/Module/Ports/{port_name}")
    xform.AddTranslateOp().Set(Gf.Vec3d(*iface["position_m"]))
    xform.GetPrim().CreateAttribute("texsys:normal", Sdf.ValueTypeNames.Double3, custom=True).Set(
      Gf.Vec3d(*iface["normal"])
    )

  vset = root_prim.GetVariantSets().AddVariantSet("visualPurpose")
  variant_styles = {
    "context": {"mode": "context", "opacity": 0.45, "metallic": 0.0, "roughness": 0.9},
    "callout": {"mode": "callout", "opacity": 0.95, "metallic": 0.1, "roughness": 0.4},
    "walkthrough": {"mode": "walkthrough", "opacity": 1.0, "metallic": 0.35, "roughness": 0.55},
    "hero_render": {"mode": "hero_render", "opacity": 1.0, "metallic": 0.72, "roughness": 0.28},
  }
  for variant_name, style in variant_styles.items():
    vset.AddVariant(variant_name)
    vset.SetVariantSelection(variant_name)
    with vset.GetVariantEditContext():
      for part in eng_geom["parts"]:
        base_color = tuple(float(c) for c in part.get("color", [0.5, 0.55, 0.6]))
        if variant_name == "context":
          color = (0.76, 0.78, 0.80)
        elif variant_name == "callout":
          color = callout_color
        elif variant_name == "hero_render":
          color = tuple(min(1.0, c * 1.08) for c in base_color)
        else:
          color = base_color
        prim = _define_part(stage, f"/Module/Geometry/{part['id']}", part, color)
        prim.CreateAttribute("texsys:visualPurpose", Sdf.ValueTypeNames.String, custom=True).Set(variant_name)
        prim.CreateAttribute("texsys:opacity", Sdf.ValueTypeNames.Double, custom=True).Set(style["opacity"])
        prim.CreateAttribute("texsys:metallic", Sdf.ValueTypeNames.Double, custom=True).Set(style["metallic"])
        prim.CreateAttribute("texsys:roughness", Sdf.ValueTypeNames.Double, custom=True).Set(style["roughness"])

  vset.SetVariantSelection("walkthrough")
  layer = Sdf.Layer.CreateAnonymous(".usda")
  layer.ImportFromString(stage.GetRootLayer().ExportToString())
  layer.subLayerPaths = [f"./{slug}_Properties.usda", f"./{slug}_ConnectionPoints.usda"]
  mod_spec = layer.GetPrimAtPath("/Module")
  mod_spec.payloadList.Add(Sdf.Payload("./payloads/external.usda", "/Module"))
  return layer.ExportToString()


def _render_symbol_svg(slug: str, title: str, subtitle: str, ports: dict[str, dict[str, Any]]) -> str:
  width = max(240, 60 + 48 * max(2, len(ports)))
  height = 128
  lines = [
    f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img">',
    f"  <title>{title}</title>",
    f'  <rect x="20" y="20" width="{width - 40}" height="88" rx="6" fill="#edf3f7" stroke="#234761" stroke-width="2" />',
    f'  <text x="{width / 2:.1f}" y="52" text-anchor="middle" fill="#122d40" font-family="sans-serif" font-size="13" font-weight="bold">{title}</text>',
    f'  <text x="{width / 2:.1f}" y="72" text-anchor="middle" fill="#335c75" font-family="sans-serif" font-size="10">{subtitle}</text>',
    f'  <text x="{width / 2:.1f}" y="90" text-anchor="middle" fill="#64748b" font-family="sans-serif" font-size="9">{slug}</text>',
  ]
  for idx, port_name in enumerate(ports):
    x = 38 + (width - 76) * (idx + 0.5) / max(1, len(ports))
    y = 20 if idx % 2 == 0 else 108
    lines.append(f'  <g id="port-{port_name}" data-port="{port_name}">')
    lines.append(f'    <circle cx="{x:.1f}" cy="{y}" r="4.5" fill="#f7fdff" stroke="#187e94" stroke-width="2" />')
    lines.append("  </g>")
  lines.append("</svg>")
  return "\n".join(lines) + "\n"


def _render_module_toml(spec_def: dict[str, Any]) -> str:
  slug = spec_def["slug"]
  lines = [
    "schema_version = 1",
    f'name = {json.dumps(spec_def["title"], ensure_ascii=False)}',
    'version = "0.1.0"',
    f'entry = "{slug}.sdl.json"',
    "",
    "[assets.visual]",
    'kind = "visual"',
    'path = "assets/visual.usda"',
    f'source = {json.dumps(spec_def["source"], ensure_ascii=False)}',
    'fidelity = "四用途变体美术资产（context/callout/walkthrough/hero_render，promo_mesh）"',
    "",
    "[assets.geometry]",
    'kind = "geometry"',
    'path = "assets/geometry.usda"',
    f'source = {json.dumps(spec_def["source"], ensure_ascii=False)}',
    'fidelity = "含附加层实厚的 engineering_brep 实体与 SimReady 接口锚点"',
    "",
    "[assets.properties_usd]",
    'kind = "properties"',
    f'path = "assets/{slug}_Properties.usda"',
    f'source = {json.dumps(spec_def["source"], ensure_ascii=False)}',
    'fidelity = "SimReady AIF aif:core 与 aif:spec 非破坏性属性层"',
    "",
    "[assets.connection_points_usd]",
    'kind = "connection-points"',
    f'path = "assets/{slug}_ConnectionPoints.usda"',
    f'source = {json.dumps(spec_def["source"], ensure_ascii=False)}',
    'fidelity = "SimReady /ConnectionPoints purpose=guide 标准接口层"',
    "",
    "[assets.payload_external]",
    'kind = "payload"',
    'path = "assets/payloads/external.usda"',
    f'source = {json.dumps(spec_def["source"], ensure_ascii=False)}',
    'fidelity = "外部可视化外壳 Payload"',
    "",
    "[assets.payload_internal]",
    'kind = "payload"',
    'path = "assets/payloads/internal.usda"',
    f'source = {json.dumps(spec_def["source"], ensure_ascii=False)}',
    'fidelity = "内部精确工程构件与附加涂覆/填料实厚 Payload"',
    "",
    "[assets.engineering_geometry]",
    'kind = "engineering-geometry"',
    'path = "assets/geometry_engineering.json"',
    f'source = {json.dumps(spec_def["source"], ensure_ascii=False)}',
    'fidelity = "B-rep 实体分件、涂覆/填料层实厚、Datum 基准与制造安装公差"',
    "",
    "[assets.specification]",
    'kind = "specification"',
    'path = "assets/specification.json"',
    f'source = {json.dumps(spec_def["source"], ensure_ascii=False)}',
    'fidelity = "带单位的方案与构造规格参数"',
    "",
    "[assets.simulation]",
    'kind = "simulation"',
    'path = "assets/simulation.json"',
    f'source = {json.dumps(spec_def["source"], ensure_ascii=False)}',
    'fidelity = "L0-L3 分层性能、辅材填料物理参数与耐火极限契约"',
    "",
    "[assets.symbol]",
    'kind = "symbol"',
    'path = "assets/symbol.svg"',
    f'source = {json.dumps(spec_def["source"], ensure_ascii=False)}',
    'fidelity = "带端口锚点的二维工程示意"',
  ]
  if spec_def.get("liberty") is not None:
    lines.extend([
      "",
      "[assets.liberty]",
      'kind = "liberty"',
      'path = "assets/liberty.json"',
      f'source = {json.dumps(spec_def["source"], ensure_ascii=False)}',
      'fidelity = "N 维参考性能与高温/边距折减查表"',
    ])
  for port_name in spec_def["ports"]:
    lines.extend([
      "",
      f"[port_bindings.{port_name}]",
      f'geometry = "/Module/Ports/{port_name}"',
      f'visual = "/Module/Ports/{port_name}"',
      f'symbol = "port-{port_name}"',
    ])
  return "\n".join(lines) + "\n"


def _sim_tiers(
  *,
  l0_model: str,
  l1_model: str,
  l2_model: str,
  l3_model: str,
  bounds: dict[str, Any],
  l0_metrics: dict[str, Any],
  l2_notes: list[str],
  l3_constitutive: dict[str, Any],
) -> dict[str, dict[str, Any]]:
  return {
    "L0_planning": {
      "status": "pass",
      "evidence_state": "calibrated-reference",
      "model": l0_model,
      "assumptions": ["用于总体规划阶段材料用量、自重与防火等级概算"],
      "validity_bounds": bounds,
      "error_bound_pct": 10.0,
      "metrics": l0_metrics,
    },
    "L1_layout_code": {
      "status": "pass",
      "evidence_state": "calibrated-reference",
      "model": l1_model,
      "assumptions": ["构件按标准截面与规范极限状态公式或参考 .lib 查表校核"],
      "validity_bounds": bounds,
      "error_bound_pct": 5.0,
    },
    "L2_coupled_system": {
      "status": "pass",
      "evidence_state": "calibrated-reference",
      "model": l2_model,
      "assumptions": l2_notes,
      "validity_bounds": bounds,
      "error_bound_pct": 6.0,
    },
    "L3_continuum_fem": {
      "status": "indeterminate",
      "evidence_state": "indeterminate",
      "model": l3_model,
      "executed_solver": None,
      "assumptions": ["未执行外部连续体有限元或 FDS 火灾求解器，仅提供标准本构与边界契约"],
      "validity_bounds": bounds,
      "error_bound_pct": None,
      "handoff_constitutive": l3_constitutive,
    },
  }


def _build_definitions() -> list[dict[str, Any]]:
  return [
    {
      "slug": "shell-steel-frame",
      "root": "ShellSteelFrame",
      "title": "Shell 钢结构框架单元",
      "subtitle": "Q355B 钢柱梁 + 角贴螺栓 + 防火防腐涂料",
      "source": "GB 50017 / EN 1993-1-2 公开工程参数参考",
      "callout_color": (0.88, 0.35, 0.20),
      "envelope_m": [6.0, 0.4, 4.5],
      "datum_ref": "GRID-AXIS-AND-FFL-DATUM",
      "ports": {
        "base_bearing": _port("inout", "structural-bearing", 4),
        "top_bearing": _port("inout", "structural-bearing", 4),
        "hanger_anchor": _port("inout", "hanger-anchor", 8),
      },
      "interfaces": {
        "base_bearing": {"position_m": [0.2, 0.2, 0.0], "normal": [0, 0, -1]},
        "top_bearing": {"position_m": [3.0, 0.2, 4.5], "normal": [0, 0, 1]},
        "hanger_anchor": {"position_m": [3.0, 0.2, 3.975], "normal": [0, 0, -1]},
      },
      "parts": [
        {"id": "ColumnBasePlate", "role": "steel-base-plate", "shape": "box", "origin_m": [0.0, 0.0, 0.0], "size_m": [0.4, 0.4, 0.024], "color": [0.46, 0.50, 0.54]},
        {"id": "SteelColumn", "role": "primary-steel", "shape": "box", "origin_m": [0.025, 0.025, 0.024], "size_m": [0.35, 0.35, 3.976], "color": [0.28, 0.38, 0.48]},
        {"id": "MainBeam", "role": "primary-steel", "shape": "box", "origin_m": [0.025, 0.1, 4.0], "size_m": [5.95, 0.2, 0.5], "color": [0.30, 0.42, 0.52]},
        {"id": "EndPlateCleat", "role": "steel-connector", "shape": "box", "origin_m": [0.375, 0.09, 4.02], "size_m": [0.024, 0.22, 0.43], "color": [0.55, 0.58, 0.62]},
        {"id": "IntumescentFireproofCoat", "role": "fireproof-coating", "shape": "box", "origin_m": [0.0, 0.075, 3.975], "size_m": [6.0, 0.25, 0.025], "color": [0.85, 0.84, 0.80]},
      ],
      "layers": [
        {"name": "环氧富锌底漆+聚氨酯面漆", "role": "anticorrosion-coating", "thickness_mm": 0.24, "material": "Epoxy-PU", "combustible_class": "B1", "density_kg_m3": 1450.0},
        {"name": "厚涂型钢结构防火涂料", "role": "fireproof-coating", "thickness_mm": 25.0, "material": "Cementitious-Fireproofing", "combustible_class": "A", "density_kg_m3": 480.0},
      ],
      "tolerances": [
        {"name": "柱垂直度与标高偏差", "nominal_mm": 0.0, "plus_mm": 5.0, "minus_mm": 5.0, "category": "erection"},
        {"name": "构件加工长度公差", "nominal_mm": 0.0, "plus_mm": 3.0, "minus_mm": 3.0, "category": "fabrication"},
      ],
      "properties": {
        "steel_grade": "Q355B",
        "yield_strength_mpa": 345.0,
        "column_section": "HW400x400x13x21",
        "beam_section": "HN500x200x10x16",
        "bolt_grade": "10.9S M24",
        "fireproofing_thickness_mm": 25.0,
        "section_factor_ap_v_per_m": 135.0,
      },
      "ancillaries": [
        {"name": "厚涂型防火涂料", "role": "fireproof-coating", "material": "矿物纤维水泥基厚涂防火涂料", "physical_params": {"dry_thickness_mm": 25.0, "lambda_w_mk": 0.12, "density_kg_m3": 480.0}},
        {"name": "节点角贴与 10.9S 高强螺栓副", "role": "fastener-and-cleat", "material": "Q355B 端板角贴 + 10.9S M24 扭剪螺栓", "physical_params": {"slip_coeff": 0.45, "pretension_kn": 225.0, "shear_capacity_kn": 135.0}},
        {"name": "环氧防腐涂装体系", "role": "anticorrosion-coating", "material": "环氧富锌底漆 + 云铁中间漆 + 聚氨酯面漆", "physical_params": {"dft_um": 240.0, "c_env": "C3"}},
      ],
      "fire_resistance": {"rating_hours": 2.5, "combustible_class": "A", "standard": "GB 50016 / EN 1993-1-2 ISO 834", "critical_steel_temp_c": 540.0},
      "l0_metrics": {"steel_mass_kg_per_bay": 1420.0, "coating_area_m2": 14.5},
      "l2_notes": ["含支吊架反力回注与 ISO 834 防火涂料温升折减校核"],
      "l3_constitutive": {"material": "Q355B bilinear + EC3 high-temp reduction", "mesh_size_mm": 25.0},
      "liberty": {
        "schema_version": 1,
        "kind": "liberty-table",
        "model": "q355b-iso834-fire-protection",
        "state": "calibrated-reference",
        "source": "EN 1993-1-2 保护钢构件温升增量模型参考标定",
        "uncertainty_pct": 5.0,
        "operating_envelope": {"ap_v_range": [60.0, 220.0], "coating_mm_range": [10.0, 40.0]},
        "axes": [
          {"name": "section_factor_ap_v", "unit": "1/m", "values": [80.0, 140.0, 200.0]},
          {"name": "coating_thickness_mm", "unit": "mm", "values": [10.0, 25.0, 40.0]},
        ],
        "outputs": {
          "steel_temp_2h_c": {
            "unit": "degC",
            "min_bound": 120.0,
            "values": [
              [545.0, 315.0, 210.0],
              [675.0, 425.0, 295.0],
              [760.0, 515.0, 370.0],
            ],
          },
          "ky_retention_2h": {
            "unit": "1",
            "min_bound": 0.05,
            "max_bound": 1.0,
            "values": [
              [0.64, 1.0, 1.0],
              [0.30, 0.94, 1.0],
              [0.16, 0.73, 1.0],
            ],
          },
        },
        "limitations": "仅适用于 λ_p=0.12 W/(m·K) 厚涂防火涂料在标准 ISO 834 升温曲线下的热容简化估算。",
      },
    },
    {
      "slug": "shell-rc-structure",
      "root": "ShellRcStructure",
      "title": "Shell 现浇混凝土与二次灌浆构造",
      "subtitle": "C40 混凝土 + HRB400 钢筋 + 无收缩灌浆填料",
      "source": "GB 50010 / GB 50016 公开工程参数参考",
      "callout_color": (0.55, 0.62, 0.70),
      "envelope_m": [2.0, 2.0, 0.25],
      "datum_ref": "FFL-SLAB-DATUM",
      "ports": {
        "top_bearing": _port("inout", "structural-bearing", 4),
        "anchor_host": _port("inout", "concrete-anchor-host", 8),
      },
      "interfaces": {
        "top_bearing": {"position_m": [1.0, 1.0, 0.25], "normal": [0, 0, 1]},
        "anchor_host": {"position_m": [1.0, 1.0, 0.215], "normal": [0, 0, 1]},
      },
      "parts": [
        {"id": "ConcreteSlabBody", "role": "concrete-core", "shape": "box", "origin_m": [0.0, 0.0, 0.0], "size_m": [2.0, 2.0, 0.215], "color": [0.62, 0.64, 0.66]},
        {"id": "NonShrinkGroutPad", "role": "grout-filler", "shape": "box", "origin_m": [0.7, 0.7, 0.215], "size_m": [0.6, 0.6, 0.035], "color": [0.50, 0.54, 0.56]},
      ],
      "layers": [
        {"name": "C40 钢筋混凝土保护层", "role": "fire-cover", "thickness_mm": 30.0, "material": "C40-Concrete", "combustible_class": "A", "density_kg_m3": 2450.0},
        {"name": "高强无收缩二次灌浆料", "role": "grout-filler", "thickness_mm": 35.0, "material": "Cementitious-Grout-C60", "combustible_class": "A", "density_kg_m3": 2250.0},
      ],
      "tolerances": [
        {"name": "现浇楼板顶面标高偏差", "nominal_mm": 0.0, "plus_mm": 8.0, "minus_mm": 8.0, "category": "civil"},
        {"name": "柱基混凝土平面度偏差", "nominal_mm": 0.0, "plus_mm": 5.0, "minus_mm": 5.0, "category": "civil"},
      ],
      "properties": {"concrete_grade": "C40", "rebar_grade": "HRB400", "cover_mm": 30.0, "grout_strength_mpa": 60.0},
      "ancillaries": [
        {"name": "无收缩高强二次灌浆填料", "role": "grout-filler", "material": "CGM-1 高强无收缩水泥基灌浆料", "physical_params": {"compressive_mpa": 60.0, "thickness_range_mm": [20.0, 60.0], "expansion_pct": 0.03}},
        {"name": "HRB400 双层双向钢筋网", "role": "reinforcement", "material": "HRB400 带肋钢筋", "physical_params": {"diameter_mm": 12.0, "spacing_mm": 150.0}},
      ],
      "fire_resistance": {"rating_hours": 2.0, "combustible_class": "A", "standard": "GB 50016 表 5.1.2"},
      "l0_metrics": {"concrete_m3_per_m2": 0.22, "rebar_kg_per_m2": 28.0},
      "l2_notes": ["灌浆层承担钢柱底板调平公差补偿与局部承压传递"],
      "l3_constitutive": {"material": "Concrete Damaged Plasticity (C40)", "mesh_size_mm": 40.0},
    },
    {
      "slug": "shell-masonry-wall",
      "root": "ShellMasonryWall",
      "title": "Shell 砌块防火墙",
      "subtitle": "200 mm ALC/砌块 + 砌筑砂浆 + 顶部柔性防火填料",
      "source": "GB 50003 / GB 50016 公开工程参数参考",
      "callout_color": (0.85, 0.25, 0.25),
      "envelope_m": [3.0, 0.2, 4.0],
      "datum_ref": "WALL-AXIS-AND-FFL",
      "ports": {
        "bottom_base": _port("inout", "structural-bearing", 2),
        "top_firestop_joint": _port("inout", "fire-seal-joint", 2),
      },
      "interfaces": {
        "bottom_base": {"position_m": [1.5, 0.1, 0.0], "normal": [0, 0, -1]},
        "top_firestop_joint": {"position_m": [1.5, 0.1, 4.0], "normal": [0, 0, 1]},
      },
      "parts": [
        {"id": "MasonryWallCore", "role": "masonry-core", "shape": "box", "origin_m": [0.0, 0.0, 0.0], "size_m": [3.0, 0.2, 3.975], "color": [0.80, 0.78, 0.74]},
        {"id": "TopFlexibleFirestop", "role": "firestop-filler", "shape": "box", "origin_m": [0.0, 0.0, 3.975], "size_m": [3.0, 0.2, 0.025], "color": [0.78, 0.30, 0.22]},
      ],
      "layers": [
        {"name": "M7.5 专用砌筑砂浆灰缝", "role": "mortar-joint", "thickness_mm": 4.0, "material": "M7.5-Mortar", "combustible_class": "A", "density_kg_m3": 1800.0},
        {"name": "墙顶柔性防火密封填料", "role": "firestop-filler", "thickness_mm": 25.0, "material": "CeramicFiber-IntumescentSealant", "combustible_class": "A", "density_kg_m3": 160.0},
      ],
      "tolerances": [
        {"name": "砌体垂直度与梁底留缝偏差", "nominal_mm": 0.0, "plus_mm": 8.0, "minus_mm": 8.0, "category": "masonry"},
      ],
      "properties": {"thickness_mm": 200.0, "block_type": "ALC-B06", "mortar_grade": "M7.5"},
      "ancillaries": [
        {"name": "专用薄层砌筑砂浆", "role": "mortar-joint", "material": "M7.5 水泥基砌筑砂浆", "physical_params": {"joint_mm": 4.0, "bond_mpa": 0.35}},
        {"name": "墙顶防火硅酸铝纤维棉+防火密封胶", "role": "firestop-filler", "material": "硅酸铝纤维棉 + 膨胀型防火密封胶", "physical_params": {"joint_gap_mm": 25.0, "compression_pct": 25.0, "ei_hours": 3.0}},
      ],
      "fire_resistance": {"rating_hours": 3.0, "combustible_class": "A", "standard": "GB 50016 防火墙 EI 3.0h"},
      "l0_metrics": {"wall_mass_kg_per_m2": 155.0},
      "l2_notes": ["校核墙体高厚比稳定与梁底变形缝内柔性防火填料的压缩适应性"],
      "l3_constitutive": {"material": "Orthotropic masonry homogenization + ISO 834 thermal", "mesh_size_mm": 50.0},
    },
    {
      "slug": "shell-waterproofing-coating",
      "root": "ShellWaterproofingCoating",
      "title": "Shell 防水涂层与保护层构造",
      "subtitle": "找平层 + 聚氨酯/JS 防水涂膜 + 泛水胶 + 细石混凝土保护层",
      "source": "GB 50345 / GB 55030 公开工程参数参考",
      "callout_color": (0.16, 0.56, 0.85),
      "envelope_m": [2.0, 2.0, 0.062],
      "datum_ref": "STRUCTURAL-SLAB-TOP",
      "ports": {
        "substrate_bond": _port("in", "slab-surface", 1),
        "finished_surface": _port("out", "waterproof-top", 2),
      },
      "interfaces": {
        "substrate_bond": {"position_m": [1.0, 1.0, 0.0], "normal": [0, 0, -1]},
        "finished_surface": {"position_m": [1.0, 1.0, 0.062], "normal": [0, 0, 1]},
      },
      "parts": [
        {"id": "MortarScreed", "role": "leveling-screed", "shape": "box", "origin_m": [0.0, 0.0, 0.0], "size_m": [2.0, 2.0, 0.02], "color": [0.68, 0.68, 0.65]},
        {"id": "WaterproofMembrane", "role": "waterproof-coating", "shape": "box", "origin_m": [0.0, 0.0, 0.02], "size_m": [2.0, 2.0, 0.002], "color": [0.12, 0.45, 0.72]},
        {"id": "ConcreteProtectionLayer", "role": "fire-protective-screed", "shape": "box", "origin_m": [0.0, 0.0, 0.022], "size_m": [2.0, 2.0, 0.04], "color": [0.58, 0.60, 0.62]},
      ],
      "layers": [
        {"name": "1:2.5 水泥砂浆找平层", "role": "leveling-screed", "thickness_mm": 20.0, "material": "Cement-Mortar", "combustible_class": "A", "density_kg_m3": 1950.0},
        {"name": "聚氨酯/JS 复合防水涂膜", "role": "waterproof-coating", "thickness_mm": 2.0, "material": "PU-JS-Waterproofing", "combustible_class": "B1", "density_kg_m3": 1350.0},
        {"name": "C20 细石混凝土保护层", "role": "protective-screed", "thickness_mm": 40.0, "material": "C20-Fine-Concrete", "combustible_class": "A", "density_kg_m3": 2350.0},
      ],
      "tolerances": [
        {"name": "找平与保护层施工厚度偏差", "nominal_mm": 0.0, "plus_mm": 5.0, "minus_mm": 5.0, "category": "civil"},
      ],
      "properties": {"dry_film_mm": 2.0, "hydrostatic_kpa": 300.0, "elongation_pct": 450.0},
      "ancillaries": [
        {"name": "泛水节点聚硫/硅酮防水密封胶", "role": "edge-sealant", "material": "双组分聚硫密封胶", "physical_params": {"joint_width_mm": 12.0, "movement_capability_pct": 25.0}},
        {"name": "1:2.5 水泥砂浆找平与 C20 细石保护层", "role": "screed-and-protection", "material": "无机找平+细石混凝土保护层", "physical_params": {"total_thickness_mm": 60.0, "combustible_class": "A"}},
      ],
      "fire_resistance": {"rating_hours": 1.5, "combustible_class": "A(保护层覆盖)", "standard": "GB 55030 / GB 8624"},
      "l0_metrics": {"areal_mass_kg_m2": 135.7},
      "l2_notes": ["62 mm 构造总厚纳入机房地面净高及架空地板支腿标高链"],
      "l3_constitutive": {"material": "Hyperelastic PU film + C20 screed thermal-hygroscopic", "mesh_size_mm": 25.0},
    },
    {
      "slug": "shell-dry-hung-aluminum",
      "root": "ShellDryHungAluminum",
      "title": "Shell 干挂铝板幕墙单元",
      "subtitle": "3.0 mm 铝单板 + 镀锌龙骨 + 长圆孔角码 + 岩棉 + 层间防火封堵",
      "source": "JGJ 102 / GB 50016 公开工程参数参考",
      "callout_color": (0.20, 0.72, 0.64),
      "envelope_m": [1.2, 0.18, 3.6],
      "datum_ref": "BUILDING-PERIMETER-GRID",
      "ports": {
        "anchor_cleat": _port("in", "structural-anchor", 4),
        "panel_face": _port("out", "facade-envelope", 2),
      },
      "interfaces": {
        "anchor_cleat": {"position_m": [0.6, 0.0, 1.8], "normal": [0, -1, 0]},
        "panel_face": {"position_m": [0.6, 0.18, 1.8], "normal": [0, 1, 0]},
      },
      "parts": [
        {"id": "RockwoolInsulation", "role": "fireproof-insulation", "shape": "box", "origin_m": [0.0, 0.0, 0.0], "size_m": [1.2, 0.08, 3.6], "color": [0.74, 0.68, 0.42]},
        {"id": "GalvanizedMullion", "role": "subframe-steel", "shape": "box", "origin_m": [0.56, 0.08, 0.0], "size_m": [0.08, 0.08, 3.6], "color": [0.55, 0.60, 0.65]},
        {"id": "AluminumCladdingPanel", "role": "aluminum-panel", "shape": "box", "origin_m": [0.0, 0.177, 0.0], "size_m": [1.2, 0.003, 3.6], "color": [0.82, 0.85, 0.88]},
      ],
      "layers": [
        {"name": "A 级憎水防火岩棉保温层", "role": "fireproof-insulation", "thickness_mm": 80.0, "material": "Mineral-Rockwool", "combustible_class": "A", "density_kg_m3": 120.0},
        {"name": "镀锌方钢龙骨与空气空腔", "role": "subframe-cavity", "thickness_mm": 97.0, "material": "Q235B-Galv", "combustible_class": "A", "density_kg_m3": 7850.0},
        {"name": "氟碳喷涂 3003-H24 铝单板", "role": "cladding-panel", "thickness_mm": 3.0, "material": "AA3003-H24", "combustible_class": "A", "density_kg_m3": 2730.0},
      ],
      "tolerances": [
        {"name": "主体结构外缘垂直偏差", "nominal_mm": 0.0, "plus_mm": 12.0, "minus_mm": 12.0, "category": "civil"},
        {"name": "转接角码长圆孔可调量", "nominal_mm": 0.0, "plus_mm": 25.0, "minus_mm": 25.0, "category": "compensation"},
      ],
      "properties": {"panel_thickness_mm": 3.0, "mullion_section": "80x60x4.0", "slotted_adjust_mm": 25.0},
      "ancillaries": [
        {"name": "L 型镀锌转接角码（三向长圆调节孔）", "role": "adjust-cleat", "material": "Q235B 热镀锌角钢", "physical_params": {"adjust_plus_minus_mm": 25.0, "shear_capacity_kn": 18.0}},
        {"name": "80 mm A 级憎水岩棉 + 层间镀锌钢板防火封堵", "role": "insulation-and-firestop", "material": "岩棉 + 1.5 mm 镀锌钢板 + 防火密封胶", "physical_params": {"rockwool_mm": 80.0, "firestop_ei_hours": 1.5}},
        {"name": "耐候硅酮接缝密封胶", "role": "weather-sealant", "material": "中性硅酮耐候胶", "physical_params": {"joint_mm": 12.0}},
      ],
      "fire_resistance": {"rating_hours": 1.5, "combustible_class": "A", "standard": "GB 50016 §6.7 幕墙层间防火封堵"},
      "l0_metrics": {"areal_mass_kg_m2": 32.5},
      "l2_notes": ["干挂角码长圆孔负责吸收土建与预埋偏差公差链"],
      "l3_constitutive": {"material": "AA3003-H24 + Q235B contact nonlinearity", "mesh_size_mm": 20.0},
    },
    {
      "slug": "shell-suspension-rod",
      "root": "ShellSuspensionRod",
      "title": "Shell 全牙吊杆组件",
      "subtitle": "M16 8.8 级吊杆 + 防松双螺母 + 防屈曲套管",
      "source": "GB 50981 / MSS SP-58 公开工程参数参考",
      "callout_color": (0.90, 0.62, 0.14),
      "envelope_m": [0.036, 0.036, 1.5],
      "datum_ref": "UPPER-SLAB-SOFFIT",
      "ports": {
        "top_anchor": _port("in", "hanger-anchor", 1),
        "bottom_clevis": _port("out", "rod-load", 1),
      },
      "interfaces": {
        "top_anchor": {"position_m": [0.018, 0.018, 1.5], "normal": [0, 0, 1]},
        "bottom_clevis": {"position_m": [0.018, 0.018, 0.0], "normal": [0, 0, -1]},
      },
      "parts": [
        {"id": "ThreadedRod", "role": "suspension-rod", "shape": "cylinder", "base_center_m": [0.018, 0.018, 0.0], "radius_m": 0.008, "height_m": 1.5, "axis": "Z", "color": [0.64, 0.67, 0.70]},
        {"id": "StiffeningSleeve", "role": "buckling-sleeve", "shape": "cylinder", "base_center_m": [0.018, 0.018, 0.1], "radius_m": 0.018, "height_m": 1.3, "axis": "Z", "color": [0.48, 0.52, 0.56]},
      ],
      "layers": [
        {"name": "热镀锌/防屈曲套管包覆", "role": "stiffener-sleeve", "thickness_mm": 10.0, "material": "Galv-Tube-40x2.5", "combustible_class": "A", "density_kg_m3": 7850.0},
      ],
      "tolerances": [
        {"name": "吊杆下料与丝扣调节余量", "nominal_mm": 0.0, "plus_mm": 15.0, "minus_mm": 15.0, "category": "compensation"},
      ],
      "properties": {"diameter_mm": 16.0, "net_area_mm2": 157.0, "grade": "8.8", "tensile_capacity_kn": 56.5},
      "ancillaries": [
        {"name": "双螺母防松副+弹簧垫片+防屈曲套管", "role": "lock-nut-and-sleeve", "material": "8.8 级热镀锌螺母 + Q235B 套管", "physical_params": {"nut_thread": "M16", "sleeve_od_mm": 36.0}},
      ],
      "fire_resistance": {"rating_hours": 1.0, "combustible_class": "A", "standard": "EN 1993-1-2 高温螺纹抗拉折减"},
      "l0_metrics": {"unit_mass_kg": 4.2},
      "l2_notes": ["直接接收支吊架荷载分配并向生根锚栓/钢梁传递守恒轴力"],
      "l3_constitutive": {"material": "8.8 steel tension + thread root SCF", "mesh_size_mm": 5.0},
      "liberty": {
        "schema_version": 1,
        "kind": "liberty-table",
        "model": "threaded-rod-high-temp-retention",
        "state": "calibrated-reference",
        "source": "EN 1993-1-2 碳钢高温屈服折减参考曲线",
        "uncertainty_pct": 5.0,
        "operating_envelope": {"diameter_mm_range": [10.0, 20.0], "temp_c_range": [20.0, 600.0]},
        "axes": [
          {"name": "rod_diameter_mm", "unit": "mm", "values": [10.0, 12.0, 16.0, 20.0]},
          {"name": "rod_temp_c", "unit": "degC", "values": [20.0, 300.0, 450.0, 600.0]},
        ],
        "outputs": {
          "tensile_capacity_kn": {
            "unit": "kN",
            "min_bound": 2.0,
            "values": [
              [20.8, 20.8, 17.4, 9.7],
              [30.3, 30.3, 25.4, 14.2],
              [56.5, 56.5, 47.4, 26.5],
              [88.2, 88.2, 74.0, 41.4],
            ],
          },
        },
        "limitations": "高温下无独立防火包覆的裸吊杆随温度上升按钢材折减系数退化。",
      },
    },
    {
      "slug": "shell-mep-hanger",
      "root": "ShellMepHanger",
      "title": "Shell 机电综合支吊架",
      "subtitle": "C 型槽钢 + L 型角贴 + 隔热管托 + 45° 抗震斜撑",
      "source": "GB 50981 / CJ/T 476 公开工程参数参考",
      "callout_color": (0.95, 0.48, 0.12),
      "envelope_m": [2.4, 0.12, 0.18],
      "datum_ref": "MEP-CEILING-DATUM",
      "ports": {
        "left_rod": _port("out", "rod-load", 1),
        "right_rod": _port("out", "rod-load", 1),
        "service_seat": _port("in", "mep-pipe-load", 8),
      },
      "interfaces": {
        "left_rod": {"position_m": [0.1, 0.06, 0.18], "normal": [0, 0, 1]},
        "right_rod": {"position_m": [2.3, 0.06, 0.18], "normal": [0, 0, 1]},
        "service_seat": {"position_m": [1.2, 0.06, 0.1], "normal": [0, 0, 1]},
      },
      "parts": [
        {"id": "CChannelCrossbar", "role": "hanger-channel", "shape": "box", "origin_m": [0.0, 0.035, 0.0], "size_m": [2.4, 0.05, 0.05], "color": [0.35, 0.45, 0.55]},
        {"id": "CornerGussetBracket", "role": "steel-cleat", "shape": "box", "origin_m": [0.06, 0.03, 0.05], "size_m": [0.08, 0.06, 0.13], "color": [0.55, 0.58, 0.62]},
        {"id": "InsulatedPipeShoe", "role": "insulated-pipe-shoe", "shape": "box", "origin_m": [1.05, 0.0, 0.05], "size_m": [0.30, 0.12, 0.05], "color": [0.22, 0.60, 0.48]},
      ],
      "layers": [
        {"name": "高密度 PIR 隔热管托填料", "role": "thermal-break-shoe", "thickness_mm": 50.0, "material": "HighDensity-PIR", "combustible_class": "B1", "density_kg_m3": 180.0},
      ],
      "tolerances": [
        {"name": "C 型槽钢锯切与齿牙锁紧调节", "nominal_mm": 0.0, "plus_mm": 10.0, "minus_mm": 10.0, "category": "fabrication"},
      ],
      "properties": {"channel_profile": "41x41x2.5", "span_m": 2.4, "seismic_brace_deg": 45.0},
      "ancillaries": [
        {"name": "高密度聚异氰脲酸酯隔热管托", "role": "thermal-break-shoe", "material": "B1 级高密度 PIR 隔热垫块+镀锌鞍座", "physical_params": {"compressive_mpa": 1.2, "lambda_w_mk": 0.026, "thickness_mm": 50.0}},
        {"name": "L 型角贴与齿牙弹簧螺母副", "role": "cleat-and-channel-nut", "material": "Q235B 热镀锌角贴 + M12 齿牙螺栓", "physical_params": {"slip_capacity_kn": 8.5}},
      ],
      "fire_resistance": {"rating_hours": 1.0, "combustible_class": "A(金属支架)/B1(管托)", "standard": "GB 50981 抗震支吊架规范"},
      "l0_metrics": {"unit_mass_kg": 18.5},
      "l2_notes": ["支吊架总竖向及水平地震力守恒传递至吊杆与主体钢梁"],
      "l3_constitutive": {"material": "Cold-formed C-channel + local lip buckling", "mesh_size_mm": 8.0},
    },
    {
      "slug": "shell-concrete-anchor",
      "root": "ShellConcreteAnchor",
      "title": "Shell 混凝土后锚固组件",
      "subtitle": "M16 抗震锚栓 + 环氧植筋胶 + 边距/群锚折减",
      "source": "ACI 318 §17 / JGJ 145 公开工程参数参考",
      "callout_color": (0.76, 0.22, 0.62),
      "envelope_m": [0.1, 0.1, 0.18],
      "datum_ref": "CONCRETE-SLAB-SURFACE",
      "ports": {
        "concrete_embed": _port("in", "concrete-anchor-host", 1),
        "bracket_load": _port("out", "hanger-anchor", 1),
      },
      "interfaces": {
        "concrete_embed": {"position_m": [0.05, 0.05, 0.0], "normal": [0, 0, -1]},
        "bracket_load": {"position_m": [0.05, 0.05, 0.18], "normal": [0, 0, 1]},
      },
      "parts": [
        {"id": "BaseWasherPlate", "role": "steel-washer", "shape": "box", "origin_m": [0.0, 0.0, 0.15], "size_m": [0.10, 0.10, 0.012], "color": [0.48, 0.52, 0.56]},
        {"id": "EpoxyAdhesiveAnnulus", "role": "adhesive-filler", "shape": "cylinder", "base_center_m": [0.05, 0.05, 0.0], "radius_m": 0.012, "height_m": 0.15, "axis": "Z", "color": [0.72, 0.32, 0.28]},
        {"id": "AnchorStud", "role": "anchor-bolt", "shape": "cylinder", "base_center_m": [0.05, 0.05, 0.0], "radius_m": 0.008, "height_m": 0.18, "axis": "Z", "color": [0.68, 0.72, 0.76]},
      ],
      "layers": [
        {"name": "环氧结构植筋胶环隙层", "role": "adhesive-filler", "thickness_mm": 2.0, "material": "Epoxy-Injection-Resin", "combustible_class": "B1", "density_kg_m3": 1500.0},
      ],
      "tolerances": [
        {"name": "钻孔定位与避让钢筋偏移", "nominal_mm": 0.0, "plus_mm": 6.0, "minus_mm": 6.0, "category": "field-drilling"},
      ],
      "properties": {"anchor_diameter_mm": 16.0, "embedment_hef_mm": 140.0, "cracked_concrete": True, "seismic_prequalified": True},
      "ancillaries": [
        {"name": "耐高温环氧结构植筋胶", "role": "adhesive-filler", "material": "ETA C2 抗震认证注射式环氧胶", "physical_params": {"bond_strength_mpa": 12.0, "max_service_temp_c": 80.0}},
      ],
      "fire_resistance": {"rating_hours": 1.5, "combustible_class": "A(机械后扩底)/B1(植筋胶)", "standard": "ACI 318 §17 / EOTA TR 020"},
      "l0_metrics": {"unit_mass_kg": 1.6},
      "l2_notes": ["校核混凝土边距折减、开裂混凝土锥体拔出与拉剪 5/3 次方组合"],
      "l3_constitutive": {"material": "Concrete CDP + cohesive bond-slip", "mesh_size_mm": 10.0},
      "liberty": {
        "schema_version": 1,
        "kind": "liberty-table",
        "model": "aci318-anchor-edge-temp-derating",
        "state": "calibrated-reference",
        "source": "ACI 318 §17.6 混凝土边裂折减与高温粘结退化参考",
        "uncertainty_pct": 6.0,
        "operating_envelope": {"edge_ratio_range": [0.3, 1.5], "concrete_temp_c_range": [20.0, 160.0]},
        "axes": [
          {"name": "edge_distance_ratio", "unit": "1", "values": [0.3, 0.6, 1.0, 1.5]},
          {"name": "bond_temp_c", "unit": "degC", "values": [20.0, 80.0, 120.0, 160.0]},
        ],
        "outputs": {
          "capacity_factor": {
            "unit": "1",
            "min_bound": 0.1,
            "max_bound": 1.0,
            "values": [
              [0.51, 0.46, 0.32, 0.18],
              [0.72, 0.65, 0.45, 0.25],
              [1.0, 0.9, 0.62, 0.35],
              [1.0, 0.9, 0.62, 0.35],
            ],
          },
        },
        "limitations": "edge_distance_ratio = edge_mm / (1.5 * hef_mm)；化学植筋在高温区存在明显粘结退化。",
      },
    },
    {
      "slug": "shell-elevated-steel-grid",
      "root": "ShellElevatedSteelGrid",
      "title": "Shell 架空承重钢架",
      "subtitle": "60×40×3.0 方通钢架 + ±30 mm 调平支腿 + 斜撑",
      "source": "GB 50174 / TIA-942 重载架空平台公开工程参数参考",
      "callout_color": (0.38, 0.48, 0.86),
      "envelope_m": [2.4, 1.2, 0.8],
      "datum_ref": "WATERPROOF-FINISHED-SURFACE",
      "ports": {
        "pedestal_base": _port("in", "slab-bearing", 4),
        "floor_seat": _port("out", "raised-floor-bearing", 4),
      },
      "interfaces": {
        "pedestal_base": {"position_m": [1.2, 0.6, 0.0], "normal": [0, 0, -1]},
        "floor_seat": {"position_m": [1.2, 0.6, 0.8], "normal": [0, 0, 1]},
      },
      "parts": [
        {"id": "PedestalLeg", "role": "adjustable-pedestal", "shape": "cylinder", "base_center_m": [0.1, 0.1, 0.0], "radius_m": 0.024, "height_m": 0.74, "axis": "Z", "color": [0.58, 0.62, 0.66]},
        {"id": "StringerFrame", "role": "grid-beam", "shape": "box", "origin_m": [0.0, 0.0, 0.74], "size_m": [2.4, 1.2, 0.06], "color": [0.30, 0.40, 0.56]},
      ],
      "layers": [
        {"name": "热镀锌钢架防腐层与防松螺母", "role": "galvanized-finish", "thickness_mm": 0.085, "material": "HotDip-Galvanized", "combustible_class": "A", "density_kg_m3": 7140.0},
      ],
      "tolerances": [
        {"name": "支腿丝杆标高调平行程", "nominal_mm": 0.0, "plus_mm": 30.0, "minus_mm": 30.0, "category": "compensation"},
      ],
      "properties": {"beam_section": "RHS60x40x3.0", "pedestal_grid_m": [0.6, 0.6], "leveling_plus_minus_mm": 30.0},
      "ancillaries": [
        {"name": "M20 调平丝杆+防松锁母+底座 M12 锚栓", "role": "leveling-and-anchor", "material": "镀锌丝杆 + Q235B 底板 + M12 锚栓", "physical_params": {"leveling_stroke_mm": 30.0, "pedestal_capacity_kn": 45.0}},
      ],
      "fire_resistance": {"rating_hours": 1.0, "combustible_class": "A", "standard": "GB 50174 §6 机房架空平台不燃要求"},
      "l0_metrics": {"steel_mass_kg_per_m2": 34.0},
      "l2_notes": ["直接承接防静电地板传递荷载并下传至防水保护层与主体混凝土楼板"],
      "l3_constitutive": {"material": "Q235B RHS frame + bolted pedestal base", "mesh_size_mm": 12.0},
    },
    {
      "slug": "shell-antistatic-floor",
      "root": "ShellAntistaticFloor",
      "title": "Shell 防静电强化地板",
      "subtitle": "600×600×40 mm 硫酸钙/水泥全钢面板 + 导电胶条",
      "source": "SJ/T 10796 / GB 50174 公开工程参数参考",
      "callout_color": (0.28, 0.68, 0.34),
      "envelope_m": [0.6, 0.6, 0.04],
      "datum_ref": "ELEVATED-GRID-TOP",
      "ports": {
        "grid_bearing": _port("in", "raised-floor-bearing", 1),
        "equipment_floor": _port("out", "floor-load-surface", 2),
      },
      "interfaces": {
        "grid_bearing": {"position_m": [0.3, 0.3, 0.0], "normal": [0, 0, -1]},
        "equipment_floor": {"position_m": [0.3, 0.3, 0.04], "normal": [0, 0, 1]},
      },
      "parts": [
        {"id": "CalciumSulfateCorePanel", "role": "floor-panel-core", "shape": "box", "origin_m": [0.002, 0.002, 0.0], "size_m": [0.596, 0.596, 0.038], "color": [0.64, 0.66, 0.68]},
        {"id": "AntistaticHplTopping", "role": "antistatic-topping", "shape": "box", "origin_m": [0.002, 0.002, 0.038], "size_m": [0.596, 0.596, 0.002], "color": [0.78, 0.82, 0.84]},
        {"id": "ConductiveEdgeGasketSouth", "role": "conductive-gasket", "shape": "box", "origin_m": [0.0, 0.0, 0.0], "size_m": [0.6, 0.002, 0.04], "color": [0.18, 0.20, 0.22]},
        {"id": "ConductiveEdgeGasketNorth", "role": "conductive-gasket", "shape": "box", "origin_m": [0.0, 0.598, 0.0], "size_m": [0.6, 0.002, 0.04], "color": [0.18, 0.20, 0.22]},
        {"id": "ConductiveEdgeGasketWest", "role": "conductive-gasket", "shape": "box", "origin_m": [0.0, 0.002, 0.0], "size_m": [0.002, 0.596, 0.04], "color": [0.18, 0.20, 0.22]},
        {"id": "ConductiveEdgeGasketEast", "role": "conductive-gasket", "shape": "box", "origin_m": [0.598, 0.002, 0.0], "size_m": [0.002, 0.596, 0.04], "color": [0.18, 0.20, 0.22]},
      ],
      "layers": [
        {"name": "防静电 HPL/陶瓷贴面层", "role": "antistatic-topping", "thickness_mm": 2.0, "material": "Antistatic-HPL", "combustible_class": "A", "density_kg_m3": 1400.0},
        {"name": "四周导电嵌缝密封胶条", "role": "conductive-gasket", "thickness_mm": 2.0, "material": "Conductive-EPDM", "combustible_class": "B1", "density_kg_m3": 1250.0},
      ],
      "tolerances": [
        {"name": "面板模数与板厚加工公差", "nominal_mm": 0.0, "plus_mm": 0.5, "minus_mm": 0.5, "category": "fabrication"},
      ],
      "properties": {"panel_size_m": [0.6, 0.6, 0.04], "concentrated_load_kn": 6.0, "uniform_load_kn_m2": 20.0, "system_resistance_ohm": 5.0e7},
      "ancillaries": [
        {"name": "导电边条与接地铜带辅材", "role": "conductive-gasket", "material": "导电 EPDM 边条 + 紫铜接地网格", "physical_params": {"resistance_min_ohm": 1.0e6, "resistance_max_ohm": 1.0e9}},
      ],
      "fire_resistance": {"rating_hours": 0.5, "combustible_class": "A", "standard": "SJ/T 10796 / GB 8624 A 级"},
      "l0_metrics": {"panel_mass_kg_per_m2": 72.0},
      "l2_notes": ["向架空钢架精确传递自重与设备集中/均布荷载并满足静电泄放电阻窗"],
      "l3_constitutive": {"material": "Steel shell + calcium sulfate composite plate", "mesh_size_mm": 10.0},
    },
  ]


def generate_all(*, check: bool = False) -> int:
  defs = _build_definitions()
  mismatches: list[str] = []

  for item in defs:
    slug = item["slug"]
    mod_dir = MODULES_ROOT / slug
    assets_dir = mod_dir / "assets"

    sdl_doc = {
      "schema_version": 1,
      "root": item["root"],
      "components": {
        item["root"]: {
          "ports": item["ports"],
        }
      },
    }
    spec_doc = {
      "schema_version": 1,
      "state": "calibrated-reference",
      "basis": item["source"],
      "envelope_m": item["envelope_m"],
      "frame": {"origin": "module-minimum-corner", "units": "m", "up_axis": "Z"},
      "interfaces": item["interfaces"],
      "properties": item["properties"],
      "limitations": "供方案、碰撞、公差链与分层仿真使用；正式施工图与第三方检测报告以项目签核为准。",
    }
    eng_geom_doc = {
      "schema_version": 1,
      "representation": "engineering_brep",
      "envelope_m": item["envelope_m"],
      "datum_ref": item["datum_ref"],
      "parts": item["parts"],
      "layers": item["layers"],
      "tolerances": item["tolerances"],
    }
    sim_doc = {
      "schema_version": 1,
      "tiers": _sim_tiers(
        l0_model=f"{slug}-l0-quantity-fire",
        l1_model=f"{slug}-l1-code-check",
        l2_model=f"{slug}-l2-coupled-shell",
        l3_model=f"{slug}-l3-fem-handoff",
        bounds={"envelope_m": item["envelope_m"]},
        l0_metrics=item["l0_metrics"],
        l2_notes=item["l2_notes"],
        l3_constitutive=item["l3_constitutive"],
      ),
      "ancillaries": item["ancillaries"],
      "fire_resistance": item["fire_resistance"],
    }

    toml_text = _render_module_toml(item)
    manifest_meta = tomllib.loads(toml_text)
    eng_usda_text = _render_engineering_usda(slug, spec_doc, eng_geom_doc)
    projected = render_pdk_simready_from_data(
      slug=slug,
      manifest_meta=manifest_meta,
      sdl_doc=sdl_doc,
      spec_doc=spec_doc,
      liberty_doc=item.get("liberty"),
      simulation_doc=sim_doc,
      eng_geom_doc=eng_geom_doc,
      geometry_usda_text=eng_usda_text,
      include_visual=False,
    )

    expected_files: dict[Path, str] = {
      mod_dir / f"{slug}.sdl.json": _dump_sdl_json(sdl_doc),
      mod_dir / "module.toml": toml_text,
      assets_dir / "specification.json": _dump_json(spec_doc),
      assets_dir / "geometry_engineering.json": _dump_json(eng_geom_doc),
      assets_dir / "simulation.json": _dump_json(sim_doc),
      assets_dir / f"{slug}_Properties.usda": projected["files"][f"assets/{slug}_Properties.usda"],
      assets_dir / f"{slug}_ConnectionPoints.usda": projected["files"][f"assets/{slug}_ConnectionPoints.usda"],
      assets_dir / "payloads" / "external.usda": projected["files"]["assets/payloads/external.usda"],
      assets_dir / "payloads" / "internal.usda": _render_internal_payload_usda(eng_geom_doc),
      assets_dir / "geometry.usda": eng_usda_text,
      assets_dir / "visual.usda": _render_visual_usda(slug, spec_doc, eng_geom_doc, item["callout_color"]),
      assets_dir / "symbol.svg": _render_symbol_svg(slug, item["title"], item["subtitle"], item["ports"]),
    }
    if item.get("liberty") is not None:
      expected_files[assets_dir / "liberty.json"] = _dump_json(item["liberty"])

    for target, content in expected_files.items():
      if check:
        if not target.is_file() or target.read_text(encoding="utf-8") != content:
          mismatches.append(str(target.relative_to(MODULES_ROOT.parents[2])))
      else:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

  if check:
    if mismatches:
      print("Shell module drift detected:", file=sys.stderr)
      for path in mismatches:
        print(f"  - {path}", file=sys.stderr)
      return 1
    print(f"OK: all {len(defs)} shell modules match generator output.")
    return 0

  print(f"Generated {len(defs)} three-tier shell modules under {MODULES_ROOT}.")
  return 0


def main(argv: list[str] | None = None) -> int:
  parser = argparse.ArgumentParser(description=__doc__)
  mode = parser.add_mutually_exclusive_group(required=True)
  mode.add_argument("--write", action="store_true", help="Write generated shell module files.")
  mode.add_argument("--check", action="store_true", help="Verify shell module files match deterministic generator.")
  args = parser.parse_args(argv)
  return generate_all(check=args.check)


if __name__ == "__main__":
  raise SystemExit(main())
