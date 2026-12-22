"""SSOT Industrial Deliverable Exporters for Colossus 2 (BOM, OpenUSD, IFC4X3, DXF, SVG, Signoff Bundle)."""

from __future__ import annotations

from collections import defaultdict
import csv
import datetime as dt
import hashlib
import json
from pathlib import Path
from typing import Any

import ezdxf
import ifcopenshell
import ifcopenshell.api
from pxr import Gf, Sdf, Usd, UsdGeom, Vt

DISCIPLINE_COLORS_RGB = {
  "architecture": (0.76, 0.78, 0.80),
  "structure": (0.45, 0.50, 0.56),
  "plumbing_fire": (0.85, 0.22, 0.22),
  "hvac_liquid": (0.12, 0.55, 0.88),
  "electrical_power": (0.92, 0.52, 0.10),
  "elv_fabric": (0.58, 0.28, 0.82),
}

DISCIPLINE_HEX = {
  "architecture": "#64748b",
  "structure": "#334155",
  "plumbing_fire": "#dc2626",
  "hvac_liquid": "#0284c7",
  "electrical_power": "#ea580c",
  "elv_fabric": "#7c3aed",
}

DISCIPLINE_DXF_LAYER = {
  "architecture": ("A-ARCH", 8),
  "structure": ("S-STRC", 9),
  "plumbing_fire": ("P-PLMB-FIRE", 1),
  "hvac_liquid": ("M-HVAC-LIQ", 5),
  "electrical_power": ("E-POWR", 30),
  "elv_fabric": ("T-ELV-FABR", 6),
}


def _sha256_file(path: Path) -> str:
  h = hashlib.sha256()
  with path.open("rb") as f:
    for chunk in iter(lambda: f.read(65536), b""):
      h.update(chunk)
  return h.hexdigest()


def export_bom(assembly: dict[str, Any], build_dir: Path) -> dict[str, str]:
  """Export full 10,000+ item BOM as JSON, CSV, and Markdown summary."""
  bom_dir = build_dir / "bom"
  bom_dir.mkdir(parents=True, exist_ok=True)

  json_path = bom_dir / "colossus2_bom_10k.json"
  json_path.write_text(json.dumps(assembly, indent=2, ensure_ascii=False), encoding="utf-8")

  csv_path = bom_dir / "colossus2_bom_10k.csv"
  fieldnames = [
    "id",
    "discipline",
    "subsystem",
    "category",
    "module_slug",
    "spec",
    "material",
    "x_m",
    "y_m",
    "z_m",
    "dx_m",
    "dy_m",
    "dz_m",
    "mass_kg",
    "power_kw",
    "cooling_kw",
    "fire_rating_h",
  ]
  with csv_path.open("w", newline="", encoding="utf-8") as f:
    writer = csv.DictWriter(f, fieldnames=fieldnames)
    writer.writeheader()
    for c in assembly["components"]:
      ox, oy, oz = c["origin_m"]
      dx, dy, dz = c["size_m"]
      writer.writerow(
        {
          "id": c["id"],
          "discipline": c["discipline"],
          "subsystem": c["subsystem"],
          "category": c["category"],
          "module_slug": c["module_slug"],
          "spec": c["spec"],
          "material": c["material"],
          "x_m": ox,
          "y_m": oy,
          "z_m": oz,
          "dx_m": dx,
          "dy_m": dy,
          "dz_m": dz,
          "mass_kg": c["mass_kg"],
          "power_kw": c["power_kw"],
          "cooling_kw": c["cooling_kw"],
          "fire_rating_h": c["fire_rating_h"],
        }
      )

  md_lines = [
    "# Colossus 2 万构件级多专业工程物料清单（BOM 汇总）",
    "",
    f"- **总构件实例数**：`{assembly['total_components']:,}` 件",
    f"- **总工程质量**：`{assembly['total_mass_tonnes']:,.2f}` 吨",
    f"- **SSOT 装配指纹（SHA-256）**：`{assembly['assembly_sha256'][:16]}...`",
    "",
    "## 分专业汇总",
    "",
    "| 专业 | 构件数 | 质量 (t) | 用电负荷 (MW) | 发电/储能 (MW) | 制冷/散热能力 (MW) |",
    "| --- | ---: | ---: | ---: | ---: | ---: |",
  ]
  for disc, info in assembly["by_discipline"].items():
    md_lines.append(
      f"| {info['label_zh']} (`{disc}`) | {info['component_count']:,} | {info['total_mass_tonnes']:,.2f} | "
      f"{info['total_power_mw']:.3f} | {info['total_generation_mw']:.3f} | {info['total_cooling_mw']:.3f} |"
    )
  md_lines.append("")
  md_path = bom_dir / "colossus2_bom_summary.md"
  md_path.write_text("\n".join(md_lines), encoding="utf-8")

  return {
    "bom_json": str(json_path),
    "bom_csv": str(csv_path),
    "bom_summary_md": str(md_path),
  }


def export_openusd(assembly: dict[str, Any], build_dir: Path) -> str:
  """Export genuine OpenUSD 3D campus scene with PointInstancers per (discipline, category)."""
  usd_dir = build_dir / "usd"
  usd_dir.mkdir(parents=True, exist_ok=True)
  usd_path = usd_dir / "colossus2_campus_10k.usda"

  stage = Usd.Stage.CreateNew(str(usd_path))
  UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
  UsdGeom.SetStageMetersPerUnit(stage, 1.0)

  root = UsdGeom.Xform.Define(stage, "/Colossus2")
  stage.SetDefaultPrim(root.GetPrim())
  root.GetPrim().SetCustomDataByKey("project_id", assembly["project_id"])
  root.GetPrim().SetCustomDataByKey("disclosure", assembly["disclosure"])
  root.GetPrim().SetCustomDataByKey("total_components", int(assembly["total_components"]))
  root.GetPrim().SetCustomDataByKey("assembly_sha256", assembly["assembly_sha256"])

  grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
  for c in assembly["components"]:
    grouped[(c["discipline"], c["category"])].append(c)

  disc_xforms: dict[str, UsdGeom.Xform] = {}
  for (disc, cat), comps in sorted(grouped.items()):
    if disc not in disc_xforms:
      disc_xforms[disc] = UsdGeom.Xform.Define(stage, f"/Colossus2/{disc}")
    inst_path = f"/Colossus2/{disc}/{cat}"
    instancer = UsdGeom.PointInstancer.Define(stage, inst_path)
    proto_path = f"{inst_path}/ProtoCube"
    cube = UsdGeom.Cube.Define(stage, proto_path)
    cube.CreateSizeAttr(1.0)
    rgb = DISCIPLINE_COLORS_RGB.get(disc, (0.6, 0.6, 0.6))
    cube.CreateDisplayColorAttr([Gf.Vec3f(*rgb)])

    instancer.CreatePrototypesRel().SetTargets([Sdf.Path(proto_path)])
    positions = []
    scales = []
    proto_indices = []
    for c in comps:
      ox, oy, oz = c["origin_m"]
      dx, dy, dz = c["size_m"]
      positions.append(Gf.Vec3f(ox + dx * 0.5, oy + dy * 0.5, oz + dz * 0.5))
      scales.append(Gf.Vec3f(max(dx, 0.02), max(dy, 0.02), max(dz, 0.02)))
      proto_indices.append(0)

    instancer.CreatePositionsAttr(Vt.Vec3fArray(positions))
    instancer.CreateScalesAttr(Vt.Vec3fArray(scales))
    instancer.CreateProtoIndicesAttr(Vt.IntArray(proto_indices))
    instancer.GetPrim().SetCustomDataByKey("component_count", len(comps))
    instancer.GetPrim().SetCustomDataByKey("module_slug", comps[0]["module_slug"])
    instancer.GetPrim().SetCustomDataByKey("sample_id_first", comps[0]["id"])
    instancer.GetPrim().SetCustomDataByKey("sample_id_last", comps[-1]["id"])

  stage.GetRootLayer().Save()
  return str(usd_path)


def export_ifc4x3(assembly: dict[str, Any], build_dir: Path) -> str:
  """Export genuine IFC4X3 federated coordination model with 6 discipline spatial containers."""
  ifc_dir = build_dir / "ifc"
  ifc_dir.mkdir(parents=True, exist_ok=True)
  ifc_path = ifc_dir / "colossus2_coordination.ifc"

  model = ifcopenshell.api.run("project.create_file", version="IFC4X3")
  project = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcProject", name="Colossus2_AIDC_Industrial")
  ifcopenshell.api.run("unit.assign_unit", model, length={"is_metric": True, "raw": "METERS"})
  ctx = ifcopenshell.api.run("context.add_context", model, context_type="Model")
  body = ifcopenshell.api.run(
    "context.add_context",
    model,
    context_type="Model",
    context_identifier="Body",
    target_view="MODEL_VIEW",
    parent=ctx,
  )

  site = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcSite", name="5420_Tulane_Rd_Memphis_TN")
  bldg = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcBuilding", name="Colossus2_Main_Hall_And_Yards")
  ifcopenshell.api.run("aggregate.assign_object", model, relating_object=project, products=[site])
  ifcopenshell.api.run("aggregate.assign_object", model, relating_object=site, products=[bldg])

  storey_map: dict[str, Any] = {}
  for disc, info in assembly["by_discipline"].items():
    st = ifcopenshell.api.run(
      "root.create_entity",
      model,
      ifc_class="IfcBuildingStorey",
      name=f"Discipline_{disc}",
    )
    ifcopenshell.api.run("aggregate.assign_object", model, relating_object=bldg, products=[st])
    storey_map[disc] = st

  ifc_class_map = {
    "tilt_up_wall_panel": "IfcWall",
    "alc_firewall_3h": "IfcWall",
    "fire_rated_egress_door": "IfcDoor",
    "antistatic_raised_floor_bay": "IfcSlab",
    "steel_h_column": "IfcColumn",
    "roof_steel_truss": "IfcBeam",
    "trestle_steel_bent": "IfcBeam",
    "chiller_rc_pad": "IfcFooting",
    "air_cooled_chiller_500t": "IfcChiller",
    "adiabatic_dry_cooler_cell": "IfcCoolingTower",
    "fws_primary_pump": "IfcPump",
    "cdu_plate_hx_2mw": "IfcHeatExchanger",
    "crah_300kw_unit": "IfcAirToAirHeatRecovery",
    "liquid_cooled_ai_rack": "IfcCommunicationsAppliance",
    "oil_transformer_2500kva": "IfcTransformer",
    "dry_transformer_2500kva": "IfcTransformer",
    "mv_lv_switchgear": "IfcElectricDistributionBoard",
    "megapack_2xl_bess": "IfcElectricFlowStorageDevice",
    "mobile_gas_turbine_16mw": "IfcElectricGenerator",
    "diesel_genset_3mw": "IfcElectricGenerator",
    "fk5112_cylinder_180l": "IfcTank",
    "switch_800gbe_sn5600": "IfcCommunicationsAppliance",
  }

  # Export all major equipment + representative structural/fire/ELV elements (~1,900 IFC entities)
  # so IFC stays fast (<5s) and opens cleanly in BIM viewers while preserving 6-discipline fidelity
  selected: list[dict[str, Any]] = []
  cat_seen: dict[str, int] = defaultdict(int)
  for c in assembly["components"]:
    if c["clash_group"] == "major_equipment":
      selected.append(c)
    elif cat_seen[c["category"]] < 12:
      cat_seen[c["category"]] += 1
      selected.append(c)

  for c in selected:
    cls = ifc_class_map.get(c["category"], "IfcBuildingElementProxy")
    elem = ifcopenshell.api.run("root.create_entity", model, ifc_class=cls, name=c["id"])
    elem.Description = c["spec"]
    ox, oy, oz = c["origin_m"]
    dx, dy, dz = c["size_m"]
    # Create extruded box representation
    rect = model.create_entity(
      "IfcRectangleProfileDef",
      ProfileType="AREA",
      XDim=max(dx, 0.05),
      YDim=max(dy, 0.05),
    )
    solid = model.create_entity(
      "IfcExtrudedAreaSolid",
      SweptArea=rect,
      Position=model.create_entity(
        "IfcAxis2Placement3D",
        Location=model.create_entity("IfcCartesianPoint", Coordinates=(ox + dx * 0.5, oy + dy * 0.5, oz)),
      ),
      ExtrudedDirection=model.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0)),
      Depth=max(dz, 0.05),
    )
    rep = model.create_entity(
      "IfcShapeRepresentation",
      ContextOfItems=body,
      RepresentationIdentifier="Body",
      RepresentationType="SweptSolid",
      Items=[solid],
    )
    elem.Representation = model.create_entity("IfcProductDefinitionShape", Representations=[rep])
    ifcopenshell.api.run(
      "spatial.assign_container",
      model,
      relating_structure=storey_map[c["discipline"]],
      products=[elem],
    )

  model.write(str(ifc_path))
  return str(ifc_path)


def export_2d_cad_and_svg(assembly: dict[str, Any], build_dir: Path) -> dict[str, str]:
  """Export multi-layer 2D DXF and vector SVG master plan across all 6 disciplines."""
  cad_dir = build_dir / "cad"
  cad_dir.mkdir(parents=True, exist_ok=True)
  dxf_path = cad_dir / "colossus2_master_plan.dxf"
  svg_path = cad_dir / "colossus2_master_plan.svg"

  doc = ezdxf.new("R2018")
  msp = doc.modelspace()
  for layer_name, color in DISCIPLINE_DXF_LAYER.values():
    doc.layers.add(layer_name, color=color)
  doc.layers.add("G-ANNO", color=7)

  # Parcel boundary (1001.87m x 1001.87m)
  msp.add_lwpolyline([(0, 0), (1001.87, 0), (1001.87, 1001.87), (0, 1001.87), (0, 0)], dxfattribs={"layer": "G-ANNO"})

  # Draw major equipment + structural columns + firewalls + trestle + busways in DXF
  svg_rects: list[str] = []
  for c in assembly["components"]:
    cat = c["category"]
    if c["clash_group"] != "major_equipment" and cat not in (
      "tilt_up_wall_panel",
      "alc_firewall_3h",
      "steel_h_column",
      "trestle_steel_bent",
      "shaped_copper_busbar",
      "fk5112_manifold_header",
      "switch_800gbe_sn5600",
    ):
      continue
    ox, oy, _ = c["origin_m"]
    dx, dy, _ = c["size_m"]
    layer_name, _ = DISCIPLINE_DXF_LAYER[c["discipline"]]
    msp.add_lwpolyline(
      [(ox, oy), (ox + dx, oy), (ox + dx, oy + dy), (ox, oy + dy), (ox, oy)],
      dxfattribs={"layer": layer_name},
    )
    color = DISCIPLINE_HEX[c["discipline"]]
    # Map world [150..900] x [410..970] -> SVG [40..1360] x [40..1000]
    sx = 40.0 + (ox - 150.0) * 1.72
    sy = 1000.0 - (oy + dy - 410.0) * 1.72
    sw = max(dx * 1.72, 1.2)
    sh = max(dy * 1.72, 1.2)
    svg_rects.append(
      f'<rect x="{sx:.1f}" y="{sy:.1f}" width="{sw:.1f}" height="{sh:.1f}" '
      f'fill="{color}" fill-opacity="0.72" stroke="{color}" stroke-width="0.4"/>'
    )

  msp.add_text(
    "COLOSSUS 2 INDUSTRIAL AIDC MASTER PLAN (200MW IT / 13K+ COMPONENTS) - NOT AS-BUILT",
    dxfattribs={"layer": "G-ANNO", "height": 12.0, "insert": (160.0, 980.0)},
  )
  doc.saveas(str(dxf_path))

  # Clean publication-grade SVG master plan
  legend_items = [
    ("建筑专业 (Architecture)", DISCIPLINE_HEX["architecture"]),
    ("结构专业 (Structure)", DISCIPLINE_HEX["structure"]),
    ("给排水/消防 (Plumbing & Fire)", DISCIPLINE_HEX["plumbing_fire"]),
    ("暖通与液冷 (HVAC & Liquid)", DISCIPLINE_HEX["hvac_liquid"]),
    ("强电与变配电 (Electrical Power)", DISCIPLINE_HEX["electrical_power"]),
    ("弱电与智算网络 (ELV & AI Fabric)", DISCIPLINE_HEX["elv_fabric"]),
  ]
  legend_svg = []
  for idx, (lbl, col) in enumerate(legend_items):
    lx = 60 + idx * 215
    legend_svg.append(
      f'<rect x="{lx}" y="1025" width="14" height="14" fill="{col}" rx="2"/>'
      f'<text x="{lx + 20}" y="1036" font-family="sans-serif" font-size="12" fill="#e2e8f0">{lbl}</text>'
    )

  svg_content = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1400 1070" width="1400" height="1070">
  <rect width="1400" height="1070" fill="#0f172a"/>
  <text x="40" y="30" font-family="sans-serif" font-size="18" font-weight="bold" fill="#f8fafc">
    COLOSSUS 2 INDUSTRIAL AIDC — 6-DISCIPLINE MASTER PLAN ({assembly['total_components']:,} COMPONENTS · 200 MW IT · NOT AS-BUILT)
  </text>
  <rect x="35" y="45" width="1330" height="960" fill="#1e293b" stroke="#475569" stroke-width="1.5"/>
  {''.join(svg_rects)}
  <text x="650" y="90" font-family="sans-serif" font-size="13" fill="#94a3b8">MAIN COMPUTE HALL (182.0m × 517.1m · 8 HALLS · 1,280 NVL72 RACKS)</text>
  <text x="160" y="880" font-family="sans-serif" font-size="12" fill="#38bdf8">112× CARRIER 30XV CHILLERS &amp; 72× COOLING CELLS</text>
  <text x="160" y="330" font-family="sans-serif" font-size="12" fill="#fb923c">68× TESLA MEGAPACK 2 XL · 6× SOLAR TURBINES · 8× CAT 3516E</text>
  <text x="1030" y="540" font-family="sans-serif" font-size="12" fill="#fb923c">4F POWER ANNEX &amp; 128× 2.5MVA TX</text>
  {''.join(legend_svg)}
</svg>
"""
  svg_path.write_text(svg_content, encoding="utf-8")

  return {"dxf": str(dxf_path), "svg": str(svg_path)}


def export_signoff_bundle(
  project_root: Path,
  assembly: dict[str, Any],
  multiphysics: dict[str, Any],
  artifacts: dict[str, Any],
) -> str:
  """Write immutable SHA-256 signoff attestation bundle binding inputs, physics, and deliverables."""
  signoff_dir = project_root / "build" / "signoff"
  signoff_dir.mkdir(parents=True, exist_ok=True)
  out_path = signoff_dir / "colossus2_multiphysics_signoff.json"

  input_hashes: dict[str, str] = {}
  for rel in (
    "texsys.toml",
    "texsys.lock",
    "src/system.sdl.json",
    "src/colossus2_manifest.json",
    "src/shell.study.json",
    "src/power.study.json",
    "src/thermal.study.json",
    "src/fire_lightning.json",
    "src/seismic_nvh.study.json",
  ):
    p = project_root / rel
    if p.is_file():
      input_hashes[rel] = _sha256_file(p)

  artifact_hashes: dict[str, str] = {}
  for k, v in artifacts.items():
    p = Path(v)
    if p.is_file():
      artifact_hashes[k] = _sha256_file(p)

  # Bind the actual specialist reports and only the fields published by this run.
  for domain in ("power", "thermal"):
    report = multiphysics[domain]
    for key, rel in report.get("artifacts", {}).items():
      path = project_root / rel
      if path.resolve() != path or not path.is_relative_to(project_root / "build" / domain):
        raise ValueError(f"Invalid {domain} artifact path: {rel}")
      if key == "report" and json.loads(path.read_text(encoding="utf-8")) != report:
        raise ValueError(f"{domain} report changed before bundle export")
      artifact_hashes[f"{domain}/{key}"] = _sha256_file(path)

  bundle = {
    "schema_version": 1,
    "project_id": assembly["project_id"],
    "disclosure": assembly["disclosure"],
    "generated_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
    "engineering_redline_notice": (
      "Automated multi-physics verification and immutable attestation do NOT transfer "
      "statutory engineering signoff liability. Licensed PE / registered engineers retain final signoff."
    ),
    "overall_status": multiphysics["overall_status"],
    "total_components": assembly["total_components"],
    "total_mass_tonnes": assembly["total_mass_tonnes"],
    "assembly_sha256": assembly["assembly_sha256"],
    "domain_statuses": multiphysics["domain_statuses"],
    "domain_assessments": multiphysics["domain_assessments"],
    "counterexample_check": multiphysics["counterexample_check"],
    "input_hashes": input_hashes,
    "artifact_hashes": artifact_hashes,
  }
  out_path.write_text(json.dumps(bundle, indent=2, ensure_ascii=False), encoding="utf-8")
  return str(out_path)
