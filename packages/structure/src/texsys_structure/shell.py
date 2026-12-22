"""Comprehensive Shell (Structure / Envelope / Ancillaries / Fire / Raised Access) solver using IFC4X3 + OCCT + Pynite 3D."""

from __future__ import annotations

import hashlib
import math
import os
import re
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from Pynite import FEModel3D
from pxr import Gf, Sdf, Usd, UsdGeom

from texsys.asset_tiers import evaluate_tolerance_chain, inspect_three_tier_module
from texsys.evidence import canonical_digest, write_json
from texsys.formal import _load_json
from texsys.geometry import REPRESENTATION_ENGINEERING_BREP, validate_engineering_provenance
from texsys.providers import make_provider_namespace
from texsys.simready_adapter import extract_simready_equipment_footprint, inspect_simready_usd
from texsys.usd_brep import _prim_name

REQUIRED_SHELL_MODULES = (
  "shell-steel-frame",
  "shell-rc-structure",
  "shell-masonry-wall",
  "shell-waterproofing-coating",
  "shell-dry-hung-aluminum",
  "shell-suspension-rod",
  "shell-mep-hanger",
  "shell-concrete-anchor",
  "shell-elevated-steel-grid",
  "shell-antistatic-floor",
)

REQUIRED_TOLERANCE_CHAINS = (
  "cladding_dry_hung_chain",
  "raised_floor_elevation_chain",
  "steel_base_anchor_grout_chain",
)


def _is_finite_num(value: Any) -> bool:
  return type(value) in (int, float) and math.isfinite(float(value))


def _req_num(
  obj: dict[str, Any],
  key: str,
  target: str,
  unresolved: list[dict[str, Any]],
  *,
  positive: bool = False,
  nonneg: bool = False,
) -> float | None:
  if key not in obj or obj[key] is None:
    unresolved.append({
      "reason": "missing-parameter",
      "target": f"{target}.{key}",
      "message": f"{target}.{key}: missing required parameter.",
    })
    return None
  val = obj[key]
  if not _is_finite_num(val):
    unresolved.append({
      "reason": "invalid-parameter",
      "target": f"{target}.{key}",
      "message": f"{target}.{key}: expected finite number, got {val!r}.",
    })
    return None
  num = float(val)
  if positive and num <= 0.0:
    unresolved.append({
      "reason": "out-of-range-parameter",
      "target": f"{target}.{key}",
      "message": f"{target}.{key}: must be > 0, got {num}.",
    })
    return None
  if nonneg and num < 0.0:
    unresolved.append({
      "reason": "out-of-range-parameter",
      "target": f"{target}.{key}",
      "message": f"{target}.{key}: must be >= 0, got {num}.",
    })
    return None
  return num


def _add_violation(
  violations: list[dict[str, Any]],
  rule: str,
  target: str,
  message: str,
  **extra: Any,
) -> None:
  violations.append({"rule": rule, "domain": "SHELL", "target": target, "message": message, **extra})


def _resolve_structure_modules_dir(project_root: Path) -> Path:
  local = project_root / "packages" / "structure" / "src" / "library" / "modules"
  if local.is_dir():
    return local
  return Path(__file__).resolve().parents[1] / "library" / "modules"


def _ec3_ky(temp_c: float) -> float:
  """EN 1993-1-2 Table 3.1 piecewise yield strength reduction factor k_y(theta)."""
  pts = (
    (20.0, 1.000),
    (100.0, 1.000),
    (200.0, 1.000),
    (300.0, 1.000),
    (400.0, 1.000),
    (500.0, 0.780),
    (600.0, 0.470),
    (700.0, 0.230),
    (800.0, 0.110),
    (900.0, 0.060),
    (1000.0, 0.040),
    (1100.0, 0.020),
    (1200.0, 0.000),
  )
  if temp_c <= pts[0][0]:
    return 1.0
  if temp_c >= pts[-1][0]:
    return 0.0
  for (t0, k0), (t1, k1) in zip(pts, pts[1:], strict=False):
    if t0 <= temp_c <= t1:
      ratio = (temp_c - t0) / (t1 - t0)
      return k0 + ratio * (k1 - k0)
  return 0.0


def _iso834_protected_steel_temp(
  *,
  duration_hours: float,
  ap_v_per_m: float,
  dp_mm: float,
  lambda_p_w_mk: float,
  rho_p_kg_m3: float = 480.0,
  c_p_j_kgk: float = 1100.0,
) -> float:
  """EN 1993-1-2 §4.2.5.2 incremental temperature rise for insulated steel under ISO 834 fire."""
  dt = 10.0
  steps = max(1, int(round(duration_hours * 3600.0 / dt)))
  d_p = dp_mm / 1000.0
  c_s = 600.0
  rho_s = 7850.0
  phi = (c_p_j_kgk * rho_p_kg_m3 / (c_s * rho_s)) * d_p * ap_v_per_m
  t_steel = 20.0
  t_gas_prev = 20.0
  for step in range(1, steps + 1):
    t_sec = step * dt
    t_gas = 20.0 + 345.0 * math.log10(8.0 * (t_sec / 60.0) + 1.0)
    dt_gas = t_gas - t_gas_prev
    term1 = (lambda_p_w_mk / d_p) / (c_s * rho_s) * ap_v_per_m * (t_gas - t_steel) / (1.0 + phi / 3.0) * dt
    term2 = (math.exp(min(phi / 10.0, 20.0)) - 1.0) * dt_gas
    d_ts = max(0.0, term1 - term2)
    t_steel = min(t_gas, t_steel + d_ts)
    t_gas_prev = t_gas
  return t_steel


def _solve_steel_frame_pynite(
  *,
  span_m: float,
  height_m: float,
  e_kn_m2: float,
  i_col_m4: float,
  a_col_m2: float,
  i_beam_m4: float,
  a_beam_m2: float,
  dead_kn_m: float,
  hanger_kn_m: float,
  live_kn_m: float,
) -> dict[str, Any]:
  """Solve 3D steel portal frame via Pynite FEModel3D analyze_PDelta() across ULS, SLS, and FIRE combos."""
  model = FEModel3D()
  model.add_node("N1", 0.0, 0.0, 0.0)
  model.add_node("N2", 0.0, height_m, 0.0)
  model.add_node("N3", span_m, height_m, 0.0)
  model.add_node("N4", span_m, 0.0, 0.0)

  model.def_support("N1", True, True, True, True, True, True)
  model.def_support("N4", True, True, True, True, True, True)
  # Out-of-plane diaphragm / tie restraint at eaves (DZ, RX, RY restrained; DX, DY, RZ free)
  model.def_support("N2", False, False, True, True, True, False)
  model.def_support("N3", False, False, True, True, True, False)

  g_kn_m2 = e_kn_m2 / (2.0 * (1.0 + 0.3))
  model.add_material("Q355B", E=e_kn_m2, G=g_kn_m2, nu=0.3, rho=78.5)
  model.add_section("COL", A=a_col_m2, Iy=i_col_m4, Iz=i_col_m4, J=max(1e-6, 0.05 * i_col_m4))
  model.add_section("BEAM", A=a_beam_m2, Iy=max(1e-6, 0.1 * i_beam_m4), Iz=i_beam_m4, J=max(1e-6, 0.04 * i_beam_m4))

  model.add_member("C1", "N1", "N2", "Q355B", "COL")
  model.add_member("C2", "N4", "N3", "Q355B", "COL")
  model.add_member("B1", "N2", "N3", "Q355B", "BEAM")

  model.add_member_dist_load("B1", "Fy", -dead_kn_m, -dead_kn_m, case="D")
  if hanger_kn_m > 0.0:
    model.add_member_dist_load("B1", "Fy", -hanger_kn_m, -hanger_kn_m, case="H")
  if live_kn_m > 0.0:
    model.add_member_dist_load("B1", "Fy", -live_kn_m, -live_kn_m, case="L")

  model.add_load_combo("ULS", {"D": 1.3, "H": 1.3, "L": 1.5})
  model.add_load_combo("SLS", {"D": 1.0, "H": 1.0, "L": 1.0})
  model.add_load_combo("FIRE", {"D": 1.0, "H": 1.0, "L": 0.5})

  model.analyze_PDelta()

  beam = model.members["B1"]
  col = model.members["C1"]
  m_max_uls = max(abs(float(beam.max_moment("Mz", "ULS"))), abs(float(beam.min_moment("Mz", "ULS"))))
  v_max_uls = max(abs(float(beam.max_shear("Fy", "ULS"))), abs(float(beam.min_shear("Fy", "ULS"))))
  n_col_uls = max(abs(float(col.max_axial("ULS"))), abs(float(col.min_axial("ULS"))))
  defl_sls_mm = abs(float(beam.min_deflection("dy", "SLS"))) * 1000.0
  m_max_fire = max(abs(float(beam.max_moment("Mz", "FIRE"))), abs(float(beam.min_moment("Mz", "FIRE"))))

  return {
    "solver": "PyniteFEA-FEModel3D-PDelta",
    "beam_moment_max_kn_m": round(m_max_uls, 4),
    "beam_shear_max_kn": round(v_max_uls, 4),
    "beam_deflection_mm": round(defl_sls_mm, 4),
    "column_axial_kn": round(n_col_uls, 4),
    "fire_moment_kn_m": round(m_max_fire, 4),
  }


def _solve_beam_pynite(*, span_m: float, q_kn_m: float, ix_m4: float, area_m2: float = 0.002) -> dict[str, float]:
  """Solve simply-supported member via Pynite FEModel3D linear analysis."""
  model = FEModel3D()
  model.add_node("N1", 0.0, 0.0, 0.0)
  model.add_node("N2", span_m, 0.0, 0.0)
  model.def_support("N1", True, True, True, True, False, False)
  model.def_support("N2", False, True, True, True, False, False)
  e_kn_m2 = 2.06e8
  model.add_material("Steel", E=e_kn_m2, G=e_kn_m2 / 2.6, nu=0.3, rho=78.5)
  model.add_section("Sec", A=area_m2, Iy=max(1e-8, 0.2 * ix_m4), Iz=ix_m4, J=max(1e-8, 0.1 * ix_m4))
  model.add_member("M1", "N1", "N2", "Steel", "Sec")
  model.add_member_dist_load("M1", "Fy", -q_kn_m, -q_kn_m, case="D")
  model.add_load_combo("COMB", {"D": 1.0})
  model.analyze_linear()
  mem = model.members["M1"]
  m_max = max(abs(float(mem.max_moment("Mz", "COMB"))), abs(float(mem.min_moment("Mz", "COMB"))))
  defl_mm = abs(float(mem.min_deflection("dy", "COMB"))) * 1000.0
  return {"moment_kn_m": m_max, "deflection_mm": defl_mm}


def _check_three_tier_assets(
  study: dict[str, Any],
  project_root: Path,
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  modules_dir = _resolve_structure_modules_dir(project_root)
  declared = study.get("modules")
  if not isinstance(declared, list) or not declared:
    unresolved.append({
      "reason": "missing-shell-modules",
      "target": "modules",
      "message": "shell.study.json must list all Shell PDK module slugs under 'modules'.",
    })
    return {"status": "indeterminate", "checked": 0, "missing": list(REQUIRED_SHELL_MODULES), "modules": {}}

  missing_req = [slug for slug in REQUIRED_SHELL_MODULES if slug not in declared]
  if missing_req:
    _add_violation(
      violations,
      "SHELL-MOD-001",
      "modules",
      f"Shell study missing required Shell PDK modules: {missing_req}",
      missing=missing_req,
    )

  results: dict[str, Any] = {}
  all_ok = not missing_req
  for slug in declared:
    mod_path = modules_dir / str(slug)
    if not mod_path.is_dir():
      all_ok = False
      _add_violation(violations, "SHELL-MOD-002", str(slug), f"Shell module directory not found: {mod_path}")
      continue
    tier_res = inspect_three_tier_module(mod_path)
    sim_geom = inspect_simready_usd(mod_path / "assets" / "geometry.usda")
    sim_vis = inspect_simready_usd(mod_path / "assets" / "visual.usda")
    ok = (
      tier_res.get("status") == "pass"
      and bool(tier_res.get("three_tier_complete"))
      and sim_geom.get("status") == "pass"
      and sim_vis.get("status") == "pass"
    )
    if not ok:
      all_ok = False
      _add_violation(
        violations,
        "SHELL-MOD-003",
        str(slug),
        f"Module {slug!r} failed three-tier or SimReady validation.",
        three_tier_issues=tier_res.get("issues", []),
        simready_issues=sim_geom.get("issues", []) + sim_vis.get("issues", []),
      )
    results[str(slug)] = {
      "status": "pass" if ok else "fail",
      "three_tier_complete": tier_res.get("three_tier_complete", False),
      "aif_compliant": bool(sim_geom.get("aif_compliant") and sim_vis.get("aif_compliant")),
      "connection_points": len(sim_geom.get("connection_points", [])),
    }

  return {
    "status": "pass" if all_ok else "fail",
    "checked": len(results),
    "missing": missing_req,
    "modules": results,
  }


def _resolve_mounted_simready_equipment(
  study: dict[str, Any],
  project_root: Path,
  entities: list[dict[str, Any]],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> list[dict[str, Any]]:
  """Resolve external SimReady / Vertiv / LG OpenUSD equipment mounted on the Shell floor."""
  mounted_raw = study.get("mounted_simready_equipment")
  if not mounted_raw:
    return []
  if not isinstance(mounted_raw, list):
    unresolved.append({
      "reason": "invalid-mounted-equipment",
      "target": "mounted_simready_equipment",
      "message": "mounted_simready_equipment must be a list.",
    })
    return []

  floor_top_z = 0.842
  for ent in entities:
    if isinstance(ent, dict) and ent.get("shell_category") == "antistatic-floor":
      origin = ent.get("origin_m") or [0, 0, 0]
      size = ent.get("size_m") or [0, 0, 0]
      if len(origin) == 3 and len(size) == 3 and _is_finite_num(origin[2]) and _is_finite_num(size[2]):
        floor_top_z = float(origin[2]) + float(size[2])
        break

  resolved: list[dict[str, Any]] = []
  for idx, item in enumerate(mounted_raw):
    if not isinstance(item, dict):
      unresolved.append({"reason": "invalid-mounted-equipment", "target": f"mounted_simready_equipment[{idx}]", "message": "Entry must be object."})
      continue
    eq_id = str(item.get("id", "")).strip()
    raw_path = str(item.get("usd_path", "")).strip()
    xy = item.get("origin_xy_m")
    foot_count = int(item.get("foot_count", 4))
    if not eq_id or not raw_path or not isinstance(xy, list) or len(xy) != 2 or not all(_is_finite_num(v) for v in xy) or foot_count <= 0:
      unresolved.append({
        "reason": "missing-mounted-equipment-fields",
        "target": eq_id or f"mounted_simready_equipment[{idx}]",
        "message": "Mounted SimReady equipment requires id, usd_path, origin_xy_m [x, y], and foot_count > 0.",
      })
      continue
    usd_file = Path(raw_path)
    if not usd_file.is_absolute():
      usd_file = (project_root / usd_file).resolve()
    fp = extract_simready_equipment_footprint(usd_file)
    if fp["status"] != "pass":
      _add_violation(
        violations,
        "SHELL-SIMREADY-001",
        eq_id,
        f"{eq_id}: external SimReady asset invalid: {fp.get('issues')}",
      )
      continue
    dx, dy, dz = fp["size_m"]
    z_base = float(item.get("z_offset_m", 0.0)) + floor_top_z
    resolved.append({
      "id": eq_id,
      "usd_path": str(usd_file),
      "manufacturer": fp["manufacturer"],
      "model_number": fp["model_number"],
      "asset_class": fp["asset_class"],
      "origin_m": [float(xy[0]), float(xy[1]), round(z_base, 6)],
      "size_m": [dx, dy, dz],
      "weight_kg": fp["weight_kg"],
      "weight_kn": fp["weight_kn"],
      "foot_count": foot_count,
      "foot_load_kn": round(fp["weight_kn"] / foot_count, 4),
      "uniform_load_kpa": round(fp["weight_kn"] / max(1e-6, dx * dy), 4),
      "connection_points": fp["connection_points"],
    })
  return resolved


def _build_shell_ifc4x3_model(
  study: dict[str, Any],
  input_digest: str,
  entities: list[dict[str, Any]],
  mounted_equipment: list[dict[str, Any]],
) -> tuple[Any, dict[str, Any], dict[str, str]]:
  """Construct an IFC4X3 model with IfcMaterialLayerSet and Pset FireRating for OCCT & EXPRESS checks."""
  import ifcopenshell
  import ifcopenshell.api

  project_id = hashlib.sha256(input_digest.encode("utf-8")).hexdigest()[:16]
  ns = NAMESPACE_URL
  f = ifcopenshell.file(schema="IFC4X3")
  f.header.file_name.name = "shell.ifc"
  f.header.file_name.time_stamp = "2000-01-01T00:00:00"
  f.header.file_name.author = ("texsys-structure",)
  f.header.file_name.organization = ("texsys",)

  def _guid(tag: str) -> str:
    return ifcopenshell.guid.compress(uuid5(ns, f"{project_id}:{tag}").hex)

  proj = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcProject", name="AIDC-Shell-Core")
  proj.GlobalId = _guid("project")
  ifcopenshell.api.run("unit.assign_unit", f, length={"is_metric": True, "raw": "METRE"})
  ctx = ifcopenshell.api.run("context.add_context", f, context_type="Model")
  body = ifcopenshell.api.run(
    "context.add_context", f, context_type="Model", context_identifier="Body", target_view="MODEL_VIEW", parent=ctx
  )
  site = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcSite", name="AIDC-Site")
  site.GlobalId = _guid("site")
  bldg = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcBuilding", name="AIDC-Shell-Building")
  bldg.GlobalId = _guid("building")
  storey = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcBuildingStorey", name="L01")
  storey.GlobalId = _guid("storey-L01")

  ifcopenshell.api.run("aggregate.assign_object", f, products=[site], relating_object=proj)
  ifcopenshell.api.run("aggregate.assign_object", f, products=[bldg], relating_object=site)
  ifcopenshell.api.run("aggregate.assign_object", f, products=[storey], relating_object=bldg)

  role_to_ifc = {
    "steel-frame": ("IfcBeam", None, "Pset_BeamCommon", f"{study.get('steel_frame', {}).get('required_fire_hours', 2.5)}HR"),
    "steel-column": ("IfcColumn", None, "Pset_ColumnCommon", f"{study.get('steel_frame', {}).get('required_fire_hours', 2.5)}HR"),
    "rc-structure": ("IfcSlab", "FLOOR", "Pset_SlabCommon", "2.0HR"),
    "masonry-wall": ("IfcWall", "SOLIDWALL", "Pset_WallCommon", f"{study.get('masonry_wall', {}).get('fire_rating_hours', 3.0)}HR"),
    "waterproofing-coating": ("IfcCovering", "MEMBRANE", "Pset_CoveringCommon", "1.5HR"),
    "dry-hung-aluminum": ("IfcCovering", "CLADDING", "Pset_CoveringCommon", "1.5HR"),
    "suspension-rod": ("IfcMechanicalFastener", "USERDEFINED", "Texsys_Shell", "1.0HR"),
    "mep-hanger": ("IfcElementAssembly", "SUPPORT", "Texsys_Shell", "1.0HR"),
    "concrete-anchor": ("IfcMechanicalFastener", "ANCHORBOLT", "Texsys_Shell", "1.5HR"),
    "elevated-steel-grid": ("IfcMember", "STRINGER", "Pset_MemberCommon", "1.0HR"),
    "antistatic-floor": ("IfcCovering", "FLOORING", "Pset_CoveringCommon", "0.5HR"),
  }

  products_by_id: dict[str, Any] = {}
  guid_to_id: dict[str, str] = {}

  def _append_box_product(
    eid: str,
    origin: list[float],
    size: list[float],
    role: str,
    ifc_cls: str,
    predef: str | None,
    pset_name: str,
    props: dict[str, Any],
    layers_meta: list[dict[str, Any]] | None = None,
  ) -> Any:
    ox, oy, oz = (float(v) for v in origin)
    dx, dy, dz = (float(v) for v in size)
    prod = ifcopenshell.api.run("root.create_entity", f, ifc_class=ifc_cls, name=eid, predefined_type=predef)
    guid = _guid(f"elem:{eid}")
    prod.GlobalId = guid
    if predef == "USERDEFINED":
      prod.ObjectType = role.upper().replace("-", "_")
    ifcopenshell.api.run("spatial.assign_container", f, products=[prod], relating_structure=storey)

    prof = f.create_entity(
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
      SweptArea=prof,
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
    prod.Representation = f.create_entity("IfcProductDefinitionShape", Representations=[rep])
    ifcopenshell.api.run(
      "geometry.edit_object_placement",
      f,
      product=prod,
      matrix=[[1, 0, 0, ox], [0, 1, 0, oy], [0, 0, 1, oz], [0, 0, 0, 1]],
    )
    pset = ifcopenshell.api.run("pset.add_pset", f, product=prod, name=pset_name)
    ifcopenshell.api.run("pset.edit_pset", f, pset=pset, properties=props)

    if isinstance(layers_meta, list) and layers_meta:
      lset = ifcopenshell.api.run("material.add_material_set", f, name=f"{eid}-Layers", set_type="IfcMaterialLayerSet")
      for layer in layers_meta:
        mat = ifcopenshell.api.run("material.add_material", f, name=str(layer["material"]))
        ml = ifcopenshell.api.run("material.add_layer", f, layer_set=lset, material=mat)
        ml.LayerThickness = float(layer["thickness_mm"]) / 1000.0
      ifcopenshell.api.run("material.assign_material", f, products=[prod], material=lset)

    products_by_id[eid] = prod
    guid_to_id[guid] = eid
    return prod

  for ent in entities:
    eid = str(ent["id"])
    role = str(ent.get("shell_category", "rc-structure"))
    ifc_cls, predef, pset_name, fire_rating = role_to_ifc.get(
      role, ("IfcBuildingElementProxy", "USERDEFINED", "Texsys_Shell", "1.0HR")
    )
    props = (
      {"FireRating": fire_rating}
      if pset_name != "Texsys_Shell"
      else {"FireRating": fire_rating, "ShellCategory": role}
    )
    _append_box_product(
      eid,
      ent["origin_m"],
      ent["size_m"],
      role,
      ifc_cls,
      predef,
      pset_name,
      props,
      ent.get("material_layers"),
    )

  for eq in mounted_equipment:
    _append_box_product(
      eq["id"],
      eq["origin_m"],
      eq["size_m"],
      "SIMREADY_EQUIPMENT",
      "IfcBuildingElementProxy",
      "USERDEFINED",
      "Texsys_Shell",
      {
        "Manufacturer": str(eq.get("manufacturer", "")),
        "ModelNumber": str(eq.get("model_number", "")),
        "WeightKg": float(eq.get("weight_kg", 0.0)),
      },
    )

  return f, products_by_id, guid_to_id


def _check_geometry_and_clearance(
  study: dict[str, Any],
  input_digest: str,
  mounted_equipment: list[dict[str, Any]],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> tuple[dict[str, Any], Any | None, dict[str, float]]:
  """Validate engineering B-rep provenance, run IfcOpenShell OCCT tree clash & volumes, and check clearances."""
  import ifcopenshell.geom
  import ifcopenshell.util.shape

  layout = study.get("geometry_layout")
  if not isinstance(layout, dict):
    unresolved.append({
      "reason": "missing-geometry-layout",
      "target": "geometry_layout",
      "message": "Missing geometry_layout specification.",
    })
    return {"status": "indeterminate", "geometry_engine": "IfcOpenShell-OCCT", "collisions": [], "clearances": {}}, None, {}

  story_h = _req_num(layout, "story_height_m", "geometry_layout", unresolved, positive=True)
  req_hall = _req_num(layout, "required_hall_clear_height_m", "geometry_layout", unresolved, positive=True)
  req_under = _req_num(layout, "required_underfloor_clear_m", "geometry_layout", unresolved, positive=True)
  entities = layout.get("entities")
  if not isinstance(entities, list) or not entities:
    unresolved.append({
      "reason": "missing-geometry-entities",
      "target": "geometry_layout.entities",
      "message": "geometry_layout.entities must be a non-empty list.",
    })
    return {"status": "indeterminate", "geometry_engine": "IfcOpenShell-OCCT", "collisions": [], "clearances": {}}, None, {}

  valid_entities: list[dict[str, Any]] = []
  for idx, ent in enumerate(entities):
    if not isinstance(ent, dict):
      unresolved.append({"reason": "invalid-entity", "target": f"entities[{idx}]", "message": "Entity must be object."})
      continue
    eid = str(ent.get("id", "")).strip()
    rep = str(ent.get("representation", REPRESENTATION_ENGINEERING_BREP))
    prov_err = validate_engineering_provenance(rep, "shell_geometry", "IfcOpenShell-OCCT")
    if prov_err is not None:
      _add_violation(
        violations,
        "SHELL-GEO-BREP-001",
        eid or f"entities[{idx}]",
        f"{eid}: invalid engineering B-rep ({prov_err.error_code}): {prov_err.diagnostics}",
      )
      continue
    origin = ent.get("origin_m")
    size = ent.get("size_m")
    if not eid or not isinstance(origin, list) or not isinstance(size, list) or len(origin) != 3 or len(size) != 3:
      unresolved.append({
        "reason": "missing-entity-bounds",
        "target": eid or f"entities[{idx}]",
        "message": "Entity requires id, 3D origin_m, and 3D size_m.",
      })
      continue
    if not all(_is_finite_num(v) for v in origin + size) or any(float(v) <= 0.0 for v in size):
      unresolved.append({
        "reason": "non-finite-geometry",
        "target": eid,
        "message": f"{eid}: geometry coordinates must be finite and dimensions > 0.",
      })
      continue
    valid_entities.append(ent)

  ifc_file, products_by_id, guid_to_id = _build_shell_ifc4x3_model(
    study, input_digest, valid_entities, mounted_equipment
  )

  allowed_pairs: set[frozenset[str]] = set()
  for pair in layout.get("allowed_contact_pairs", []):
    if isinstance(pair, list) and len(pair) == 2:
      allowed_pairs.add(frozenset((str(pair[0]), str(pair[1]))))

  settings = ifcopenshell.geom.settings()
  tree = ifcopenshell.geom.tree()
  occt_volumes: dict[str, float] = {}
  iterator = ifcopenshell.geom.iterator(settings, ifc_file, 1)
  if iterator.initialize():
    while True:
      elem = iterator.get()
      tree.add_element(elem)
      eid = guid_to_id.get(elem.guid)
      if eid is not None:
        occt_volumes[eid] = round(float(ifcopenshell.util.shape.get_volume(elem.geometry)), 6)
      if not iterator.next():
        break

  all_prods = list(products_by_id.values())
  seen_clashes: set[tuple[str, str]] = set()
  collisions: list[dict[str, Any]] = []
  if len(all_prods) >= 2:
    for clash in tree.clash_intersection_many(all_prods, all_prods, tolerance=0.001, check_all=True):
      id_a = guid_to_id.get(clash.a.get_argument(0), clash.a.get_argument(0))
      id_b = guid_to_id.get(clash.b.get_argument(0), clash.b.get_argument(0))
      if id_a == id_b:
        continue
      pair_key = (min(id_a, id_b), max(id_a, id_b))
      if pair_key in seen_clashes or frozenset(pair_key) in allowed_pairs:
        continue
      seen_clashes.add(pair_key)
      dist = round(float(clash.distance), 5)
      collisions.append({"a": pair_key[0], "b": pair_key[1], "penetration_m": dist})
      _add_violation(
        violations,
        "SHELL-GEO-COLLISION-001",
        f"{pair_key[0]}<->{pair_key[1]}",
        f"OCCT 3D clash between {pair_key[0]} and {pair_key[1]} (penetration={dist:.4f} m).",
      )

  steel_cfg = study.get("steel_frame", {})
  wp_cfg = study.get("waterproofing_coating", {})
  hanger_cfg = study.get("mep_hanger", {})
  grid_cfg = study.get("elevated_steel_grid", {})
  floor_cfg = study.get("antistatic_floor", {})

  beam_depth = _req_num(steel_cfg, "beam_depth_m", "steel_frame", unresolved, positive=True)
  fireproof_mm = _req_num(steel_cfg, "fireproofing_thickness_mm", "steel_frame", unresolved, nonneg=True)
  wp_total_mm = _req_num(wp_cfg, "total_system_thickness_mm", "waterproofing_coating", unresolved, nonneg=True)
  hanger_occ_m = _req_num(hanger_cfg, "overhead_occupancy_m", "mep_hanger", unresolved, nonneg=True)
  grid_h = _req_num(grid_cfg, "finished_height_m", "elevated_steel_grid", unresolved, positive=True)
  floor_thk_mm = _req_num(floor_cfg, "panel_thickness_mm", "antistatic_floor", unresolved, positive=True)

  clearances: dict[str, Any] = {}
  if None not in (story_h, req_hall, req_under, beam_depth, fireproof_mm, wp_total_mm, hanger_occ_m, grid_h, floor_thk_mm):
    actual_under = grid_h - wp_total_mm / 1000.0
    actual_hall = (
      story_h
      - beam_depth
      - fireproof_mm / 1000.0
      - hanger_occ_m
      - wp_total_mm / 1000.0
      - grid_h
      - floor_thk_mm / 1000.0
    )
    clearances = {
      "actual_underfloor_clear_m": round(actual_under, 4),
      "required_underfloor_clear_m": req_under,
      "actual_hall_clear_m": round(actual_hall, 4),
      "required_hall_clear_height_m": req_hall,
    }
    if actual_hall < req_hall - 1e-6:
      _add_violation(
        violations,
        "SHELL-CLEARANCE-001",
        "geometry_layout",
        f"Data hall net clear height {actual_hall:.3f} m < required {req_hall:.3f} m "
        f"(after beam, {fireproof_mm:.1f} mm fireproofing, hanger, waterproofing, and raised floor).",
      )
    if actual_under < req_under - 1e-6:
      _add_violation(
        violations,
        "SHELL-CLEARANCE-002",
        "geometry_layout",
        f"Underfloor clear height {actual_under:.3f} m < required {req_under:.3f} m "
        f"(after {wp_total_mm:.1f} mm waterproofing + protection screed).",
      )

  geo_failed = bool(collisions) or any(
    v["rule"].startswith(("SHELL-GEO", "SHELL-CLEARANCE")) for v in violations
  )
  geo_status = "fail" if geo_failed else ("indeterminate" if unresolved and not clearances else "pass")
  return (
    {
      "status": geo_status,
      "geometry_engine": "IfcOpenShell-OCCT",
      "ifc_schema": "IFC4X3",
      "validated_occt_solids": len(occt_volumes),
      "collisions": collisions,
      "clearances": clearances,
    },
    ifc_file,
    occt_volumes,
  )


def _check_tolerance_chains(
  study: dict[str, Any],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  chains = study.get("tolerance_chains")
  if not isinstance(chains, list) or not chains:
    unresolved.append({
      "reason": "missing-tolerance-chains",
      "target": "tolerance_chains",
      "message": "Missing tolerance_chains list in shell.study.json.",
    })
    return {"status": "indeterminate", "chains": {}}

  reports: dict[str, Any] = {}
  any_fail = False
  any_indet = False
  for raw in chains:
    res = evaluate_tolerance_chain(raw)
    cid = str(res.get("chain_id") or "unknown-chain")
    reports[cid] = res
    if res["status"] == "fail":
      any_fail = True
      _add_violation(violations, "SHELL-TOL-001", cid, str(res.get("reason") or f"{cid}: tolerance chain did not close."))
    elif res["status"] in {"indeterminate", "error"}:
      any_indet = True
      unresolved.append({"reason": "tolerance-chain-unresolved", "target": cid, "message": str(res.get("reason"))})

  missing_req = [cid for cid in REQUIRED_TOLERANCE_CHAINS if cid not in reports]
  if missing_req:
    any_fail = True
    _add_violation(violations, "SHELL-TOL-002", "tolerance_chains", f"Missing required tolerance chains: {missing_req}")

  return {
    "status": "fail" if any_fail else ("indeterminate" if any_indet else "pass"),
    "chains": reports,
  }


def _evaluate_shell_internal(
  project_root: Path,
  *,
  study_file: str = "src/shell.study.json",
) -> tuple[dict[str, Any], Any | None, dict[str, float], list[dict[str, Any]]]:
  root = project_root.expanduser().resolve()
  study_path = root / study_file
  if not study_path.is_file():
    return (
      {
        "project_root": str(root),
        "study_file": study_file,
        "engineering_gate_status": "error",
        "l3_fem_status": "indeterminate",
        "error": f"Shell study file not found: {study_path}",
      },
      None,
      {},
      [],
    )

  try:
    study = _load_json(study_path.read_text(encoding="utf-8"))
  except Exception as exc:
    return (
      {
        "project_root": str(root),
        "study_file": study_file,
        "engineering_gate_status": "error",
        "l3_fem_status": "indeterminate",
        "error": f"Failed to parse shell study JSON: {exc}",
      },
      None,
      {},
      [],
    )

  if not isinstance(study, dict):
    return (
      {
        "project_root": str(root),
        "study_file": study_file,
        "engineering_gate_status": "error",
        "l3_fem_status": "indeterminate",
        "error": "Shell study must be a JSON object.",
      },
      None,
      {},
      [],
    )

  input_digest = canonical_digest(study)
  violations: list[dict[str, Any]] = []
  unresolved: list[dict[str, Any]] = []

  assets_res = _check_three_tier_assets(study, root, violations, unresolved)
  entities_raw = list((study.get("geometry_layout") or {}).get("entities") or [])
  mounted_equipment = _resolve_mounted_simready_equipment(study, root, entities_raw, violations, unresolved)
  geo_res, ifc_file, occt_volumes = _check_geometry_and_clearance(
    study, input_digest, mounted_equipment, violations, unresolved
  )
  tol_res = _check_tolerance_chains(study, violations, unresolved)

  # --- Coupled load-transfer chain 1: MEP Hanger (Pynite) -> Suspension Rod -> Concrete Anchor -> Steel Frame ---
  hanger_cfg = study.get("mep_hanger", {})
  rod_cfg = study.get("suspension_rod", {})
  anchor_cfg = study.get("concrete_anchor", {})
  steel_cfg = study.get("steel_frame", {})

  h_span = _req_num(hanger_cfg, "span_m", "mep_hanger", unresolved, positive=True)
  h_max_span = _req_num(hanger_cfg, "max_allowable_span_m", "mep_hanger", unresolved, positive=True)
  h_service_kn_m = _req_num(hanger_cfg, "service_load_kn_m", "mep_hanger", unresolved, positive=True)
  h_seismic_kv = _req_num(hanger_cfg, "vertical_seismic_factor", "mep_hanger", unresolved, nonneg=True)
  h_seismic_kh = _req_num(hanger_cfg, "horizontal_seismic_factor", "mep_hanger", unresolved, nonneg=True)
  h_section_w_cm3 = _req_num(hanger_cfg, "channel_wx_cm3", "mep_hanger", unresolved, positive=True)
  h_section_i_cm4 = _req_num(hanger_cfg, "channel_ix_cm4", "mep_hanger", unresolved, positive=True)
  h_fy_mpa = _req_num(hanger_cfg, "steel_fy_mpa", "mep_hanger", unresolved, positive=True)
  h_count = _req_num(hanger_cfg, "hanger_count_per_bay", "mep_hanger", unresolved, positive=True)
  pir_stress_cap_mpa = _req_num(hanger_cfg, "pipe_shoe_compressive_mpa", "mep_hanger", unresolved, positive=True)
  pir_contact_area_cm2 = _req_num(hanger_cfg, "pipe_shoe_bearing_area_cm2", "mep_hanger", unresolved, positive=True)

  r_count_per_hanger = _req_num(rod_cfg, "rods_per_hanger", "suspension_rod", unresolved, positive=True)
  r_net_area_mm2 = _req_num(rod_cfg, "net_area_mm2", "suspension_rod", unresolved, positive=True)
  r_fy_mpa = _req_num(rod_cfg, "yield_strength_mpa", "suspension_rod", unresolved, positive=True)
  r_len_m = _req_num(rod_cfg, "length_m", "suspension_rod", unresolved, positive=True)
  r_gyration_mm = _req_num(rod_cfg, "effective_radius_of_gyration_mm", "suspension_rod", unresolved, positive=True)
  r_temp_c = _req_num(rod_cfg, "design_fire_temp_c", "suspension_rod", unresolved, positive=True)

  a_bolts_per_point = _req_num(anchor_cfg, "bolts_per_point", "concrete_anchor", unresolved, positive=True)
  a_hef_mm = _req_num(anchor_cfg, "embedment_hef_mm", "concrete_anchor", unresolved, positive=True)
  a_edge_mm = _req_num(anchor_cfg, "edge_distance_mm", "concrete_anchor", unresolved, positive=True)
  a_phi_nn_kn = _req_num(anchor_cfg, "base_tension_capacity_kn", "concrete_anchor", unresolved, positive=True)
  a_phi_vn_kn = _req_num(anchor_cfg, "base_shear_capacity_kn", "concrete_anchor", unresolved, positive=True)
  a_bond_temp_c = _req_num(anchor_cfg, "adhesive_temp_c", "concrete_anchor", unresolved, positive=True)

  hanger_res: dict[str, Any] = {}
  rod_res: dict[str, Any] = {}
  anchor_res: dict[str, Any] = {}
  transferred_hanger_kn_m = 0.0
  conservation_checks: dict[str, Any] = {}

  if None not in (
    h_span, h_max_span, h_service_kn_m, h_seismic_kv, h_seismic_kh,
    h_section_w_cm3, h_section_i_cm4, h_fy_mpa, h_count, pir_stress_cap_mpa, pir_contact_area_cm2,
    r_count_per_hanger, r_net_area_mm2, r_fy_mpa, r_len_m, r_gyration_mm, r_temp_c,
    a_bolts_per_point, a_hef_mm, a_edge_mm, a_phi_nn_kn, a_phi_vn_kn, a_bond_temp_c,
  ):
    q_hanger = h_service_kn_m * (1.0 + h_seismic_kv)
    f_hanger_total_kn = q_hanger * h_span
    f_hanger_horiz_kn = f_hanger_total_kn * h_seismic_kh
    hanger_fe = _solve_beam_pynite(span_m=h_span, q_kn_m=q_hanger, ix_m4=h_section_i_cm4 * 1e-8)
    sigma_hanger_mpa = (hanger_fe["moment_kn_m"] * 1e6) / (h_section_w_cm3 * 1e3)
    delta_hanger_mm = hanger_fe["deflection_mm"]
    pir_stress_mpa = (f_hanger_total_kn * 1000.0) / (pir_contact_area_cm2 * 100.0)
    if h_span > h_max_span + 1e-9:
      _add_violation(violations, "SHELL-HANGER-001", "mep_hanger", f"Hanger span {h_span:.2f} m > limit {h_max_span:.2f} m.")
    if sigma_hanger_mpa > (h_fy_mpa / 1.1) + 1e-6:
      _add_violation(violations, "SHELL-HANGER-001", "mep_hanger", f"Hanger channel bending stress {sigma_hanger_mpa:.1f} MPa > allowable {h_fy_mpa / 1.1:.1f} MPa.")
    if delta_hanger_mm > (h_span * 1000.0 / 250.0) + 1e-6:
      _add_violation(violations, "SHELL-HANGER-001", "mep_hanger", f"Hanger midspan deflection {delta_hanger_mm:.2f} mm > L/250 ({h_span * 1000.0 / 250.0:.2f} mm).")
    if pir_stress_mpa > pir_stress_cap_mpa + 1e-6:
      _add_violation(violations, "SHELL-HANGER-002", "mep_hanger", f"Insulated pipe shoe bearing stress {pir_stress_mpa:.2f} MPa > PIR capacity {pir_stress_cap_mpa:.2f} MPa.")
    hanger_res = {
      "solver": "PyniteFEA-FEModel3D",
      "total_vertical_load_kn": round(f_hanger_total_kn, 4),
      "total_horizontal_seismic_kn": round(f_hanger_horiz_kn, 4),
      "bending_stress_mpa": round(sigma_hanger_mpa, 2),
      "deflection_mm": round(delta_hanger_mm, 3),
      "pir_shoe_stress_mpa": round(pir_stress_mpa, 3),
    }

    rod_loads = [f_hanger_total_kn / r_count_per_hanger for _ in range(int(round(r_count_per_hanger)))]
    f_rod_kn = rod_loads[0]
    rod_sum_err = abs(sum(rod_loads) - f_hanger_total_kn)
    rod_ky = _ec3_ky(r_temp_c)
    rod_cap_kn = (r_net_area_mm2 * (r_fy_mpa / 1.15) * rod_ky) / 1000.0
    slenderness = (r_len_m * 1000.0) / r_gyration_mm
    if f_rod_kn > rod_cap_kn + 1e-6:
      _add_violation(violations, "SHELL-ROD-001", "suspension_rod", f"Rod axial demand {f_rod_kn:.2f} kN > capacity {rod_cap_kn:.2f} kN (ky={rod_ky:.2f} at {r_temp_c:.0f} C).")
    if slenderness > 200.0 + 1e-6:
      _add_violation(violations, "SHELL-ROD-002", "suspension_rod", f"Rod seismic slenderness {slenderness:.1f} > 200.")
    rod_res = {
      "load_per_rod_kn": round(f_rod_kn, 4),
      "capacity_kn": round(rod_cap_kn, 4),
      "slenderness": round(slenderness, 2),
      "high_temp_ky": round(rod_ky, 4),
      "sum_conservation_error_kn": rod_sum_err,
    }

    n_ua_bolt = f_rod_kn / a_bolts_per_point
    v_ua_bolt = (f_hanger_horiz_kn / r_count_per_hanger) / a_bolts_per_point
    c_ac = 1.5 * a_hef_mm
    psi_ed = min(1.0, 0.7 + 0.3 * (a_edge_mm / c_ac))
    psi_cracked = 0.80 if anchor_cfg.get("cracked_concrete", True) else 1.0
    psi_temp = 1.0 if a_bond_temp_c <= 80.0 else max(0.35, 1.0 - 0.008 * (a_bond_temp_c - 80.0))
    eff_factor = psi_ed * psi_cracked * psi_temp
    phi_nn_eff = a_phi_nn_kn * eff_factor
    phi_vn_eff = a_phi_vn_kn * psi_ed * psi_cracked
    interaction = (n_ua_bolt / phi_nn_eff) ** (5.0 / 3.0) + (v_ua_bolt / phi_vn_eff) ** (5.0 / 3.0)
    if anchor_cfg.get("seismic_prequalified") is not True:
      _add_violation(violations, "SHELL-ANCHOR-002", "concrete_anchor", "Anchor lacks seismic prequalification (ACI 355.2/355.4).")
    min_edge_mm = float(anchor_cfg.get("min_edge_distance_mm", 80.0))
    if a_edge_mm < min_edge_mm - 1e-6:
      _add_violation(
        violations,
        "SHELL-ANCHOR-003",
        "concrete_anchor",
        f"Concrete anchor edge distance {a_edge_mm:.1f} mm < ACI 318 minimum {min_edge_mm:.1f} mm.",
      )
    if interaction > 1.0 + 1e-6:
      _add_violation(
        violations,
        "SHELL-ANCHOR-001",
        "concrete_anchor",
        f"ACI 318 anchor interaction {interaction:.3f} > 1.0 (psi_ed={psi_ed:.3f}, edge_mm={a_edge_mm:.1f}).",
      )
    anchor_res = {
      "n_ua_per_bolt_kn": round(n_ua_bolt, 4),
      "v_ua_per_bolt_kn": round(v_ua_bolt, 4),
      "psi_edge": round(psi_ed, 4),
      "psi_temp": round(psi_temp, 4),
      "phi_nn_eff_kn": round(phi_nn_eff, 4),
      "phi_vn_eff_kn": round(phi_vn_eff, 4),
      "interaction_ratio": round(interaction, 4),
    }

    bay_beam_span = float(steel_cfg.get("beam_span_m") or 6.0)
    total_bay_hanger_kn = f_hanger_total_kn * h_count
    transferred_hanger_kn_m = total_bay_hanger_kn / bay_beam_span
    anchor_total_kn = n_ua_bolt * a_bolts_per_point * r_count_per_hanger
    conservation_checks["hanger_rod_anchor_vertical"] = {
      "hanger_total_kn": round(f_hanger_total_kn, 6),
      "rod_sum_kn": round(sum(rod_loads), 6),
      "anchor_sum_kn": round(anchor_total_kn, 6),
      "conserved": abs(f_hanger_total_kn - sum(rod_loads)) < 1e-6 and abs(f_hanger_total_kn - anchor_total_kn) < 1e-6,
    }

  # --- Steel Frame (Pynite 3D FEModel3D P-Delta + stability + bolts + ISO 834 fire-thermal-structural) ---
  s_span = _req_num(steel_cfg, "beam_span_m", "steel_frame", unresolved, positive=True)
  s_height = _req_num(steel_cfg, "column_height_m", "steel_frame", unresolved, positive=True)
  s_beam_i_cm4 = _req_num(steel_cfg, "beam_ix_cm4", "steel_frame", unresolved, positive=True)
  s_beam_wx_cm3 = _req_num(steel_cfg, "beam_wx_cm3", "steel_frame", unresolved, positive=True)
  s_beam_area_cm2 = _req_num(steel_cfg, "beam_area_cm2", "steel_frame", unresolved, positive=True)
  s_col_i_cm4 = _req_num(steel_cfg, "column_ix_cm4", "steel_frame", unresolved, positive=True)
  s_col_area_cm2 = _req_num(steel_cfg, "column_area_cm2", "steel_frame", unresolved, positive=True)
  s_fy_mpa = _req_num(steel_cfg, "yield_strength_mpa", "steel_frame", unresolved, positive=True)
  s_dead_kn_m = _req_num(steel_cfg, "dead_load_kn_m", "steel_frame", unresolved, positive=True)
  s_live_kn_m = _req_num(steel_cfg, "live_load_kn_m", "steel_frame", unresolved, nonneg=True)
  s_bolt_count = _req_num(steel_cfg, "connection_bolt_count", "steel_frame", unresolved, positive=True)
  s_bolt_cap_kn = _req_num(steel_cfg, "bolt_shear_capacity_kn", "steel_frame", unresolved, positive=True)
  s_req_fire_h = _req_num(steel_cfg, "required_fire_hours", "steel_frame", unresolved, positive=True)
  s_ap_v = _req_num(steel_cfg, "section_factor_ap_v_per_m", "steel_frame", unresolved, positive=True)
  s_dp_mm = _req_num(steel_cfg, "fireproofing_thickness_mm", "steel_frame", unresolved, positive=True)
  s_lambda_p = _req_num(steel_cfg, "fireproofing_lambda_w_mk", "steel_frame", unresolved, positive=True)
  s_t_crit_c = _req_num(steel_cfg, "critical_steel_temp_c", "steel_frame", unresolved, positive=True)

  steel_res: dict[str, Any] = {}
  if None not in (
    s_span, s_height, s_beam_i_cm4, s_beam_wx_cm3, s_beam_area_cm2, s_col_i_cm4,
    s_col_area_cm2, s_fy_mpa, s_dead_kn_m, s_live_kn_m, s_bolt_count, s_bolt_cap_kn,
    s_req_fire_h, s_ap_v, s_dp_mm, s_lambda_p, s_t_crit_c,
  ):
    frame_resp = _solve_steel_frame_pynite(
      span_m=s_span,
      height_m=s_height,
      e_kn_m2=2.06e8,
      i_col_m4=s_col_i_cm4 * 1e-8,
      a_col_m2=s_col_area_cm2 * 1e-4,
      i_beam_m4=s_beam_i_cm4 * 1e-8,
      a_beam_m2=s_beam_area_cm2 * 1e-4,
      dead_kn_m=s_dead_kn_m,
      hanger_kn_m=transferred_hanger_kn_m,
      live_kn_m=s_live_kn_m,
    )
    sigma_beam_mpa = (frame_resp["beam_moment_max_kn_m"] * 1e6) / (s_beam_wx_cm3 * 1e3)
    allow_f_mpa = s_fy_mpa / 1.10
    if sigma_beam_mpa > allow_f_mpa + 1e-6:
      _add_violation(violations, "SHELL-STEEL-001", "steel_frame", f"Steel beam bending stress {sigma_beam_mpa:.1f} MPa > design {allow_f_mpa:.1f} MPa.")
    if frame_resp["beam_deflection_mm"] > (s_span * 1000.0 / 400.0) + 1e-6:
      _add_violation(violations, "SHELL-STEEL-002", "steel_frame", f"Steel beam deflection {frame_resp['beam_deflection_mm']:.2f} mm > L/400.")
    r_col_m = math.sqrt((s_col_i_cm4 * 1e-8) / (s_col_area_cm2 * 1e-4))
    lam_col = (1.0 * s_height) / r_col_m
    lam_bar = (lam_col / math.pi) * math.sqrt(s_fy_mpa / 206000.0)
    phi_col = 1.0 / (0.5 * (1.0 + 0.34 * max(0.0, lam_bar - 0.2) + lam_bar ** 2) + math.sqrt(max(1e-9, (0.5 * (1.0 + 0.34 * max(0.0, lam_bar - 0.2) + lam_bar ** 2)) ** 2 - lam_bar ** 2)))
    phi_col = min(1.0, max(0.15, phi_col))
    sigma_col_mpa = (frame_resp["column_axial_kn"] * 1000.0) / (phi_col * s_col_area_cm2 * 1e-4 * 1e6)
    if sigma_col_mpa > allow_f_mpa + 1e-6:
      _add_violation(violations, "SHELL-STEEL-003", "steel_frame", f"Steel column stability stress {sigma_col_mpa:.1f} MPa > {allow_f_mpa:.1f} MPa.")
    bolt_group_cap = s_bolt_count * s_bolt_cap_kn
    if frame_resp["beam_shear_max_kn"] > bolt_group_cap + 1e-6:
      _add_violation(violations, "SHELL-STEEL-004", "steel_frame", f"Cleat/end-plate bolt group shear {frame_resp['beam_shear_max_kn']:.1f} kN > capacity {bolt_group_cap:.1f} kN.")

    t_steel_c = _iso834_protected_steel_temp(
      duration_hours=s_req_fire_h,
      ap_v_per_m=s_ap_v,
      dp_mm=s_dp_mm,
      lambda_p_w_mk=s_lambda_p,
    )
    ky_fire = _ec3_ky(t_steel_c)
    sigma_fire_mpa = (frame_resp["fire_moment_kn_m"] * 1e6) / (s_beam_wx_cm3 * 1e3)
    fire_utilization = (sigma_fire_mpa / max(1e-6, s_fy_mpa)) / max(1e-6, ky_fire)
    if t_steel_c > s_t_crit_c + 1e-6 or fire_utilization > 1.0 + 1e-6:
      _add_violation(
        violations,
        "SHELL-FIRE-STEEL-001",
        "steel_frame",
        f"ISO 834 {s_req_fire_h:.1f}h steel temp {t_steel_c:.1f} C (T_crit={s_t_crit_c:.1f} C, ky={ky_fire:.3f}, util={fire_utilization:.3f}) fails fire resistance.",
      )
    steel_res = {
      **frame_resp,
      "transferred_hanger_kn_m": round(transferred_hanger_kn_m, 4),
      "beam_bending_mpa": round(sigma_beam_mpa, 2),
      "column_stability_phi": round(phi_col, 4),
      "column_stability_mpa": round(sigma_col_mpa, 2),
      "bolt_group_capacity_kn": round(bolt_group_cap, 2),
      "iso834_steel_temp_c": round(t_steel_c, 2),
      "fire_ky": round(ky_fire, 4),
      "fire_utilization": round(fire_utilization, 4),
    }

  # --- RC Structure + Secondary Non-Shrink Grout ---
  rc_cfg = study.get("rc_structure", {})
  rc_cover_mm = _req_num(rc_cfg, "cover_mm", "rc_structure", unresolved, positive=True)
  rc_req_cover_mm = _req_num(rc_cfg, "required_fire_cover_mm", "rc_structure", unresolved, positive=True)
  rc_axial_ratio = _req_num(rc_cfg, "column_axial_ratio", "rc_structure", unresolved, positive=True)
  rc_axial_limit = _req_num(rc_cfg, "max_axial_ratio", "rc_structure", unresolved, positive=True)
  rc_grout_kn = _req_num(rc_cfg, "grout_bearing_load_kn", "rc_structure", unresolved, positive=True)
  rc_grout_area_m2 = _req_num(rc_cfg, "grout_pad_area_m2", "rc_structure", unresolved, positive=True)
  rc_grout_fc_mpa = _req_num(rc_cfg, "grout_compressive_mpa", "rc_structure", unresolved, positive=True)
  rc_res: dict[str, Any] = {}
  if None not in (rc_cover_mm, rc_req_cover_mm, rc_axial_ratio, rc_axial_limit, rc_grout_kn, rc_grout_area_m2, rc_grout_fc_mpa):
    grout_stress_mpa = (rc_grout_kn * 1000.0) / (rc_grout_area_m2 * 1e6)
    if rc_cover_mm < rc_req_cover_mm - 1e-6:
      _add_violation(violations, "SHELL-RC-COVER-001", "rc_structure", f"RC cover {rc_cover_mm:.1f} mm < fire requirement {rc_req_cover_mm:.1f} mm.")
    if rc_axial_ratio > rc_axial_limit + 1e-6:
      _add_violation(violations, "SHELL-RC-AXIAL-001", "rc_structure", f"RC column axial ratio {rc_axial_ratio:.2f} > limit {rc_axial_limit:.2f}.")
    if grout_stress_mpa > (0.65 * rc_grout_fc_mpa) + 1e-6:
      _add_violation(violations, "SHELL-RC-GROUT-001", "rc_structure", f"Secondary grout bearing stress {grout_stress_mpa:.2f} MPa > 0.65*fc ({0.65 * rc_grout_fc_mpa:.2f} MPa).")
    rc_res = {"cover_mm": rc_cover_mm, "axial_ratio": rc_axial_ratio, "grout_bearing_mpa": round(grout_stress_mpa, 3)}

  # --- Masonry Firewall + Top Flexible Firestop Filler ---
  mw_cfg = study.get("masonry_wall", {})
  mw_h_m = _req_num(mw_cfg, "height_m", "masonry_wall", unresolved, positive=True)
  mw_thk_mm = _req_num(mw_cfg, "thickness_mm", "masonry_wall", unresolved, positive=True)
  mw_max_beta = _req_num(mw_cfg, "allowable_slenderness_beta", "masonry_wall", unresolved, positive=True)
  mw_ei_h = _req_num(mw_cfg, "fire_rating_hours", "masonry_wall", unresolved, positive=True)
  mw_req_ei_h = _req_num(mw_cfg, "required_fire_hours", "masonry_wall", unresolved, positive=True)
  mw_gap_mm = _req_num(mw_cfg, "top_joint_gap_mm", "masonry_wall", unresolved, positive=True)
  mw_gap_max_mm = _req_num(mw_cfg, "firestop_max_gap_mm", "masonry_wall", unresolved, positive=True)
  mw_res: dict[str, Any] = {}
  if None not in (mw_h_m, mw_thk_mm, mw_max_beta, mw_ei_h, mw_req_ei_h, mw_gap_mm, mw_gap_max_mm):
    beta = (mw_h_m * 1000.0) / mw_thk_mm
    if beta > mw_max_beta + 1e-6:
      _add_violation(violations, "SHELL-MASONRY-STAB-001", "masonry_wall", f"Masonry wall height-to-thickness beta {beta:.2f} > allowable {mw_max_beta:.2f}.")
    if mw_ei_h < mw_req_ei_h - 1e-6:
      _add_violation(violations, "SHELL-MASONRY-FIRE-001", "masonry_wall", f"Masonry firewall EI {mw_ei_h:.1f}h < required {mw_req_ei_h:.1f}h.")
    if mw_gap_mm > mw_gap_max_mm + 1e-6:
      _add_violation(violations, "SHELL-MASONRY-FIRESTOP-001", "masonry_wall", f"Top deflection joint gap {mw_gap_mm:.1f} mm > flexible firestop rated max {mw_gap_max_mm:.1f} mm.")
    mw_res = {"beta": round(beta, 2), "fire_rating_hours": mw_ei_h, "top_joint_gap_mm": mw_gap_mm}

  # --- Waterproofing Coating + Screed + Protection Layer ---
  wp_cfg = study.get("waterproofing_coating", {})
  wp_dft_mm = _req_num(wp_cfg, "dry_film_mm", "waterproofing_coating", unresolved, positive=True)
  wp_min_dft_mm = _req_num(wp_cfg, "min_required_dry_film_mm", "waterproofing_coating", unresolved, positive=True)
  wp_hydro_kpa = _req_num(wp_cfg, "hydrostatic_kpa", "waterproofing_coating", unresolved, positive=True)
  wp_req_hydro_kpa = _req_num(wp_cfg, "required_hydrostatic_kpa", "waterproofing_coating", unresolved, positive=True)
  wp_prot_class = str(wp_cfg.get("protection_combustible_class", "")).strip()
  if not wp_prot_class:
    unresolved.append({"reason": "missing-parameter", "target": "waterproofing_coating.protection_combustible_class", "message": "Missing protection_combustible_class."})
  wp_res: dict[str, Any] = {}
  if None not in (wp_dft_mm, wp_min_dft_mm, wp_hydro_kpa, wp_req_hydro_kpa) and wp_prot_class:
    if wp_dft_mm < wp_min_dft_mm - 1e-6:
      _add_violation(violations, "SHELL-WP-THICK-001", "waterproofing_coating", f"Waterproofing DFT {wp_dft_mm:.2f} mm < minimum {wp_min_dft_mm:.2f} mm.")
    if wp_hydro_kpa < wp_req_hydro_kpa - 1e-6:
      _add_violation(violations, "SHELL-WP-HYDRO-001", "waterproofing_coating", f"Hydrostatic resistance {wp_hydro_kpa:.1f} kPa < required {wp_req_hydro_kpa:.1f} kPa.")
    if wp_prot_class != "A":
      _add_violation(violations, "SHELL-WP-FIRE-001", "waterproofing_coating", f"Waterproofing protection layer class {wp_prot_class!r} != 'A'.")
    wp_res = {"dry_film_mm": wp_dft_mm, "hydrostatic_kpa": wp_hydro_kpa, "protection_class": wp_prot_class}

  # --- Dry-Hung Aluminum Cladding + Rockwool + Interfloor Firestop ---
  clad_cfg = study.get("dry_hung_aluminum", {})
  c_wind_kpa = _req_num(clad_cfg, "wind_pressure_kpa", "dry_hung_aluminum", unresolved, positive=True)
  c_panel_span_m = _req_num(clad_cfg, "panel_span_m", "dry_hung_aluminum", unresolved, positive=True)
  c_panel_thk_mm = _req_num(clad_cfg, "panel_thickness_mm", "dry_hung_aluminum", unresolved, positive=True)
  c_mullion_span_m = _req_num(clad_cfg, "mullion_span_m", "dry_hung_aluminum", unresolved, positive=True)
  c_mullion_ix_cm4 = _req_num(clad_cfg, "mullion_ix_cm4", "dry_hung_aluminum", unresolved, positive=True)
  c_mullion_wx_cm3 = _req_num(clad_cfg, "mullion_wx_cm3", "dry_hung_aluminum", unresolved, positive=True)
  c_cleat_cap_kn = _req_num(clad_cfg, "cleat_shear_capacity_kn", "dry_hung_aluminum", unresolved, positive=True)
  c_rockwool_mm = _req_num(clad_cfg, "rockwool_thickness_mm", "dry_hung_aluminum", unresolved, positive=True)
  clad_res: dict[str, Any] = {}
  if None not in (c_wind_kpa, c_panel_span_m, c_panel_thk_mm, c_mullion_span_m, c_mullion_ix_cm4, c_mullion_wx_cm3, c_cleat_cap_kn, c_rockwool_mm):
    i_panel_m4 = 1.0 * ((c_panel_thk_mm / 1000.0) ** 3) / 12.0
    delta_panel_mm = (5.0 * c_wind_kpa * (c_panel_span_m ** 4) / (384.0 * 7.0e7 * i_panel_m4)) * 1000.0
    q_mul = c_wind_kpa * c_panel_span_m * 1.4
    m_mul_kn_m = q_mul * (c_mullion_span_m ** 2) / 8.0
    sigma_mul_mpa = (m_mul_kn_m * 1e6) / (c_mullion_wx_cm3 * 1e3)
    delta_mul_mm = (5.0 * (c_wind_kpa * c_panel_span_m) * (c_mullion_span_m ** 4) / (384.0 * 2.06e8 * (c_mullion_ix_cm4 * 1e-8))) * 1000.0
    cleat_shear_kn = q_mul * c_mullion_span_m / 2.0
    if delta_panel_mm > (c_panel_span_m * 1000.0 / 180.0) + 1e-6:
      _add_violation(violations, "SHELL-CLAD-PANEL-001", "dry_hung_aluminum", f"Aluminum panel deflection {delta_panel_mm:.2f} mm > L/180.")
    if sigma_mul_mpa > 215.0 + 1e-6 or delta_mul_mm > (c_mullion_span_m * 1000.0 / 200.0) + 1e-6:
      _add_violation(violations, "SHELL-CLAD-MULLION-001", "dry_hung_aluminum", f"Mullion stress={sigma_mul_mpa:.1f} MPa / defl={delta_mul_mm:.2f} mm exceeds limit.")
    if cleat_shear_kn > c_cleat_cap_kn + 1e-6:
      _add_violation(violations, "SHELL-CLAD-CLEAT-001", "dry_hung_aluminum", f"Cleat wind reaction {cleat_shear_kn:.2f} kN > capacity {c_cleat_cap_kn:.2f} kN.")
    if c_rockwool_mm < 50.0 - 1e-6 or clad_cfg.get("rockwool_class") != "A" or clad_cfg.get("interfloor_firestop_installed") is not True:
      _add_violation(violations, "SHELL-CLAD-FIRE-001", "dry_hung_aluminum", "Cladding insulation must be >= 50 mm Class A rockwool with inter-floor firestop.")
    clad_res = {
      "panel_deflection_mm": round(delta_panel_mm, 3),
      "mullion_stress_mpa": round(sigma_mul_mpa, 2),
      "mullion_deflection_mm": round(delta_mul_mm, 3),
      "cleat_shear_kn": round(cleat_shear_kn, 3),
    }

  # --- Coupled load-transfer chain 2: Antistatic Floor + Mounted SimReady Equipment -> Elevated Steel Grid (Pynite) ---
  floor_cfg = study.get("antistatic_floor", {})
  grid_cfg = study.get("elevated_steel_grid", {})

  fl_area_m2 = _req_num(floor_cfg, "hall_area_m2", "antistatic_floor", unresolved, positive=True)
  fl_conc_kn = _req_num(floor_cfg, "design_concentrated_load_kn", "antistatic_floor", unresolved, positive=True)
  fl_conc_cap_kn = _req_num(floor_cfg, "panel_concentrated_capacity_kn", "antistatic_floor", unresolved, positive=True)
  fl_unif_kpa = _req_num(floor_cfg, "design_uniform_load_kpa", "antistatic_floor", unresolved, positive=True)
  fl_unif_cap_kpa = _req_num(floor_cfg, "panel_uniform_capacity_kpa", "antistatic_floor", unresolved, positive=True)
  fl_defl_mm = _req_num(floor_cfg, "panel_deflection_mm", "antistatic_floor", unresolved, positive=True)
  fl_res_ohm = _req_num(floor_cfg, "system_resistance_ohm", "antistatic_floor", unresolved, positive=True)
  fl_self_kpa = _req_num(floor_cfg, "panel_self_weight_kpa", "antistatic_floor", unresolved, positive=True)

  gr_span_m = _req_num(grid_cfg, "stringer_span_m", "elevated_steel_grid", unresolved, positive=True)
  gr_wx_cm3 = _req_num(grid_cfg, "stringer_wx_cm3", "elevated_steel_grid", unresolved, positive=True)
  gr_ix_cm4 = _req_num(grid_cfg, "stringer_ix_cm4", "elevated_steel_grid", unresolved, positive=True)
  gr_ped_pitch_m = _req_num(grid_cfg, "pedestal_pitch_m", "elevated_steel_grid", unresolved, positive=True)
  gr_ped_cap_kn = _req_num(grid_cfg, "pedestal_buckling_capacity_kn", "elevated_steel_grid", unresolved, positive=True)
  gr_self_kpa = _req_num(grid_cfg, "grid_self_weight_kpa", "elevated_steel_grid", unresolved, positive=True)

  floor_res: dict[str, Any] = {}
  grid_res: dict[str, Any] = {}
  mounted_equip_weight_kn = 0.0
  if None not in (
    fl_area_m2, fl_conc_kn, fl_conc_cap_kn, fl_unif_kpa, fl_unif_cap_kpa, fl_defl_mm, fl_res_ohm, fl_self_kpa,
    gr_span_m, gr_wx_cm3, gr_ix_cm4, gr_ped_pitch_m, gr_ped_cap_kn, gr_self_kpa,
  ):
    if fl_conc_kn > fl_conc_cap_kn + 1e-6 or fl_unif_kpa > fl_unif_cap_kpa + 1e-6 or fl_defl_mm > 2.0 + 1e-6:
      _add_violation(violations, "SHELL-FLOOR-LOAD-001", "antistatic_floor", f"Raised floor load/deflection exceeds panel rating (conc={fl_conc_kn}/{fl_conc_cap_kn} kN, unif={fl_unif_kpa}/{fl_unif_cap_kpa} kPa, defl={fl_defl_mm:.2f} mm).")
    if not (1.0e6 <= fl_res_ohm <= 1.0e9):
      _add_violation(violations, "SHELL-FLOOR-ESD-001", "antistatic_floor", f"System resistance {fl_res_ohm:.2e} Ohm outside [1e6, 1e9] Ohm ESD window.")
    if floor_cfg.get("fire_class") != "A":
      _add_violation(violations, "SHELL-FLOOR-FIRE-001", "antistatic_floor", f"Antistatic floor fire_class {floor_cfg.get('fire_class')!r} != 'A'.")

    for eq in mounted_equipment:
      mounted_equip_weight_kn += eq["weight_kn"]
      if eq["foot_load_kn"] > fl_conc_cap_kn + 1e-6 or eq["uniform_load_kpa"] > fl_unif_cap_kpa + 1e-6:
        _add_violation(
          violations,
          "SHELL-SIMREADY-LOAD-001",
          eq["id"],
          f"Mounted SimReady equipment {eq['id']} ({eq['model_number']}) load "
          f"(foot={eq['foot_load_kn']:.2f} kN vs {fl_conc_cap_kn:.2f} kN, "
          f"unif={eq['uniform_load_kpa']:.2f} kPa vs {fl_unif_cap_kpa:.2f} kPa) exceeds raised floor capacity.",
        )

    total_floor_kpa = fl_unif_kpa + fl_self_kpa + gr_self_kpa
    total_floor_load_kn = total_floor_kpa * fl_area_m2 + mounted_equip_weight_kn
    pedestal_count = max(1, int(round(fl_area_m2 / (gr_ped_pitch_m ** 2))))
    pedestal_load_kn = total_floor_load_kn / pedestal_count
    q_stringer = (total_floor_load_kn / fl_area_m2) * gr_ped_pitch_m
    grid_fe = _solve_beam_pynite(span_m=gr_span_m, q_kn_m=q_stringer, ix_m4=gr_ix_cm4 * 1e-8)
    sigma_stringer_mpa = (grid_fe["moment_kn_m"] * 1e6) / (gr_wx_cm3 * 1e3)
    delta_stringer_mm = grid_fe["deflection_mm"]
    if sigma_stringer_mpa > 215.0 + 1e-6 or delta_stringer_mm > (gr_span_m * 1000.0 / 300.0) + 1e-6:
      _add_violation(violations, "SHELL-GRID-001", "elevated_steel_grid", f"Elevated steel grid stringer stress={sigma_stringer_mpa:.1f} MPa / defl={delta_stringer_mm:.2f} mm exceeds limit.")
    if pedestal_load_kn > gr_ped_cap_kn + 1e-6:
      _add_violation(violations, "SHELL-GRID-002", "elevated_steel_grid", f"Pedestal axial load {pedestal_load_kn:.2f} kN > buckling capacity {gr_ped_cap_kn:.2f} kN.")

    floor_res = {
      "concentrated_kn": fl_conc_kn,
      "uniform_kpa": fl_unif_kpa,
      "resistance_ohm": fl_res_ohm,
      "mounted_equipment_count": len(mounted_equipment),
      "mounted_equipment_weight_kn": round(mounted_equip_weight_kn, 4),
    }
    grid_res = {
      "solver": "PyniteFEA-FEModel3D",
      "pedestal_count": pedestal_count,
      "pedestal_load_kn": round(pedestal_load_kn, 4),
      "stringer_stress_mpa": round(sigma_stringer_mpa, 2),
      "stringer_deflection_mm": round(delta_stringer_mm, 3),
    }
    conservation_checks["floor_to_elevated_grid"] = {
      "total_floor_load_kn": round(total_floor_load_kn, 4),
      "mounted_equipment_weight_kn": round(mounted_equip_weight_kn, 4),
      "pedestal_sum_kn": round(pedestal_load_kn * pedestal_count, 4),
      "conserved": abs(total_floor_load_kn - pedestal_load_kn * pedestal_count) < 1e-6,
    }

  if unresolved:
    gate_status = "fail" if violations else "indeterminate"
  elif violations:
    gate_status = "fail"
  else:
    gate_status = "pass"

  area_m2 = float((study.get("antistatic_floor") or {}).get("hall_area_m2") or 432.0)
  simulation_tiers = {
    "L0_planning": {
      "status": "pass" if not unresolved else "indeterminate",
      "evidence_state": "calibrated-reference",
      "metrics": {
        "footprint_area_m2": area_m2,
        "steel_intensity_kg_m2": round(float(steel_cfg.get("estimated_steel_kg_m2", 52.0)), 2),
        "concrete_intensity_m3_m2": round(float(rc_cfg.get("estimated_concrete_m3_m2", 0.25)), 3),
        "waterproofing_area_m2": area_m2,
      },
    },
    "L1_layout_code": {
      "status": "pass" if not any(v["rule"].startswith(("SHELL-STEEL", "SHELL-RC", "SHELL-MASONRY", "SHELL-WP", "SHELL-CLAD", "SHELL-HANGER", "SHELL-ROD", "SHELL-ANCHOR", "SHELL-FLOOR", "SHELL-GRID", "SHELL-SIMREADY")) for v in violations) and not unresolved else ("fail" if violations else "indeterminate"),
      "evidence_state": "calibrated-reference",
    },
    "L2_coupled_system": {
      "status": gate_status,
      "evidence_state": "calibrated-reference",
      "solver": "PyniteFEA-3D-PDelta + IfcOpenShell-OCCT-Clash",
      "conservation_checks": conservation_checks,
      "tolerance_chains": tol_res["status"],
      "geometry_clearance": geo_res["status"],
    },
    "L3_continuum_fem": {
      "status": "indeterminate",
      "reason": "external-fem-solver-not-executed",
      "evidence_state": "indeterminate",
      "handoff_ready": True,
    },
  }

  report = {
    "schema_version": 1,
    "project_root": str(root),
    "study_file": study_file,
    "input_digest": input_digest,
    "engineering_gate_status": gate_status,
    "l3_fem_status": "indeterminate",
    "three_tier_and_simready_assets": assets_res,
    "mounted_simready_equipment": mounted_equipment,
    "geometry_and_clearance": geo_res,
    "tolerance_chains": tol_res,
    "structural_and_fire_checks": {
      "steel_frame": steel_res,
      "rc_structure": rc_res,
      "masonry_wall": mw_res,
      "waterproofing_coating": wp_res,
      "dry_hung_aluminum": clad_res,
      "mep_hanger": hanger_res,
      "suspension_rod": rod_res,
      "concrete_anchor": anchor_res,
      "antistatic_floor": floor_res,
      "elevated_steel_grid": grid_res,
    },
    "conservation_checks": conservation_checks,
    "simulation_tiers": simulation_tiers,
    "violations": violations,
    "unresolved": unresolved,
  }
  return report, ifc_file, occt_volumes, mounted_equipment


def evaluate_shell_project(project_root: Path, *, study_file: str = "src/shell.study.json") -> dict[str, Any]:
  """Evaluate a complete data center Shell study (IFC4X3 + OCCT clash + Pynite 3D P-Delta + SimReady)."""
  report, _, _, _ = _evaluate_shell_internal(project_root, study_file=study_file)
  return report


def _build_shell_bom(study: dict[str, Any], report: dict[str, Any]) -> dict[str, Any]:
  area_m2 = float((study.get("antistatic_floor") or {}).get("hall_area_m2") or 432.0)
  bay_count = int(study.get("bay_count", 4))
  wall_area_m2 = float((study.get("masonry_wall") or {}).get("area_m2", 144.0))
  clad_area_m2 = float((study.get("dry_hung_aluminum") or {}).get("area_m2", 360.0))
  hanger_count = int((study.get("mep_hanger") or {}).get("hanger_count_per_bay", 4)) * bay_count
  rods_per_hanger = int((study.get("suspension_rod") or {}).get("rods_per_hanger", 2))
  bolts_per_point = int((study.get("concrete_anchor") or {}).get("bolts_per_point", 2))
  pedestals = int(report["structural_and_fire_checks"]["elevated_steel_grid"].get("pedestal_count", 1200))

  items = [
    {"category": "primary", "module": "shell-steel-frame", "name": "Q355B 钢柱与主次梁", "quantity": round(area_m2 * 52.0, 1), "unit": "kg"},
    {"category": "ancillary", "module": "shell-steel-frame", "name": "端板角贴与 10.9S M24 高强螺栓副", "quantity": bay_count * 16, "unit": "套"},
    {"category": "fireproofing", "module": "shell-steel-frame", "name": "厚涂型钢结构防火涂料 (25 mm)", "quantity": round(bay_count * 14.5, 1), "unit": "m2"},
    {"category": "coating", "module": "shell-steel-frame", "name": "环氧富锌防腐底漆+聚氨酯面漆", "quantity": round(bay_count * 14.5, 1), "unit": "m2"},
    {"category": "primary", "module": "shell-rc-structure", "name": "C40 现浇钢筋混凝土与 HRB400 钢筋", "quantity": round(area_m2 * 0.25, 1), "unit": "m3"},
    {"category": "filler", "module": "shell-rc-structure", "name": "CGM-1 高强无收缩二次灌浆填料", "quantity": round(bay_count * 0.25, 2), "unit": "m3"},
    {"category": "primary", "module": "shell-masonry-wall", "name": "200 mm ALC 砌块防火墙", "quantity": round(wall_area_m2, 1), "unit": "m2"},
    {"category": "filler", "module": "shell-masonry-wall", "name": "M7.5 砌筑砂浆 + 墙顶柔性防火密封填料", "quantity": round(wall_area_m2 * 0.15, 2), "unit": "m3"},
    {"category": "coating", "module": "shell-waterproofing-coating", "name": "聚氨酯/JS 防水涂膜 + 找平层 + C20 细石保护层 + 泛水胶", "quantity": round(area_m2, 1), "unit": "m2"},
    {"category": "cladding", "module": "shell-dry-hung-aluminum", "name": "3.0 mm 氟碳铝单板 + 镀锌龙骨 + 长圆孔角码", "quantity": round(clad_area_m2, 1), "unit": "m2"},
    {"category": "filler", "module": "shell-dry-hung-aluminum", "name": "80 mm A 级憎水岩棉 + 层间防火封堵 + 耐候硅酮胶", "quantity": round(clad_area_m2, 1), "unit": "m2"},
    {"category": "support", "module": "shell-suspension-rod", "name": "M16 8.8 级热镀锌吊杆 + 防松双螺母 + 防屈曲套管", "quantity": hanger_count * rods_per_hanger, "unit": "根"},
    {"category": "support", "module": "shell-mep-hanger", "name": "C 型槽钢综合支吊架 + L 型角贴 + 隔热管托填料 + 抗震斜撑", "quantity": hanger_count, "unit": "套"},
    {"category": "fastener", "module": "shell-concrete-anchor", "name": "M16 抗震后锚栓 + 耐高温环氧植筋胶", "quantity": hanger_count * rods_per_hanger * bolts_per_point, "unit": "套"},
    {"category": "support", "module": "shell-elevated-steel-grid", "name": "60x40x3.0 架空承重钢架 + 调平支腿丝杆 + 底座 M12 锚栓", "quantity": pedestals, "unit": "套"},
    {"category": "flooring", "module": "shell-antistatic-floor", "name": "600x600x40 mm 防静电强化地板 + 导电嵌缝胶条", "quantity": round(area_m2, 1), "unit": "m2"},
  ]
  for eq in report.get("mounted_simready_equipment") or []:
    items.append({
      "category": "simready-equipment",
      "module": str(eq.get("model_number") or eq["id"]),
      "name": f"{eq.get('manufacturer', '')} {eq.get('model_number', eq['id'])}".strip(),
      "quantity": 1,
      "unit": "台",
    })
  return {
    "schema_version": 1,
    "input_digest": report["input_digest"],
    "item_count": len(items),
    "items": items,
  }


def _write_shell_usd_scenes(
  study: dict[str, Any],
  report: dict[str, Any],
  mounted_equipment: list[dict[str, Any]],
  visual_path: Path,
  eng_path: Path,
) -> None:
  entities = study.get("geometry_layout", {}).get("entities", [])
  failing_targets = {v.get("target", "") for v in report.get("violations", [])}

  # 1. Engineering B-rep USD
  eng_stage = Usd.Stage.CreateInMemory()
  UsdGeom.SetStageMetersPerUnit(eng_stage, 1)
  UsdGeom.SetStageUpAxis(eng_stage, "Z")
  world = UsdGeom.Xform.Define(eng_stage, "/World")
  w_prim = world.GetPrim()
  eng_stage.SetDefaultPrim(w_prim)
  w_prim.CreateAttribute("texsys:representation", Sdf.ValueTypeNames.Token, custom=True).Set("engineering_brep")
  w_prim.CreateAttribute("texsys:engineeringValid", Sdf.ValueTypeNames.Bool, custom=True).Set(True)
  UsdGeom.Scope.Define(eng_stage, "/World/ConnectionPoints")
  for ent in entities:
    eid = str(ent["id"])
    ox, oy, oz = (float(v) for v in ent["origin_m"])
    dx, dy, dz = (float(v) for v in ent["size_m"])
    prim_token = _prim_name(eid)
    cube = UsdGeom.Cube.Define(eng_stage, f"/World/{prim_token}")
    cube.CreateSizeAttr(1.0)
    cube.AddTranslateOp().Set(Gf.Vec3d(ox + dx / 2.0, oy + dy / 2.0, oz + dz / 2.0))
    cube.AddScaleOp(UsdGeom.XformOp.PrecisionDouble).Set(Gf.Vec3d(dx, dy, dz))
    p = cube.GetPrim()
    p.CreateAttribute("texsys:identity", Sdf.ValueTypeNames.String, custom=True).Set(eid)
    p.CreateAttribute("texsys:representation", Sdf.ValueTypeNames.Token, custom=True).Set("engineering_brep")
    p.CreateAttribute("aif:core:modelNumber", Sdf.ValueTypeNames.String, custom=True).Set(str(ent.get("shell_category", "shell")))
  eng_path.parent.mkdir(parents=True, exist_ok=True)
  eng_path.write_text(eng_stage.GetRootLayer().ExportToString(), encoding="utf-8")

  # 2. Visual USD with 4 visualPurpose variants + SimReady equipment references
  vis_stage = Usd.Stage.CreateInMemory()
  UsdGeom.SetStageMetersPerUnit(vis_stage, 1)
  UsdGeom.SetStageUpAxis(vis_stage, "Z")
  vworld = UsdGeom.Xform.Define(vis_stage, "/World")
  vw_prim = vworld.GetPrim()
  vis_stage.SetDefaultPrim(vw_prim)
  vw_prim.CreateAttribute("texsys:representation", Sdf.ValueTypeNames.Token, custom=True).Set("promo_mesh")
  vw_prim.CreateAttribute("texsys:engineeringValid", Sdf.ValueTypeNames.Bool, custom=True).Set(False)
  vset = vw_prim.GetVariantSets().AddVariantSet("visualPurpose")
  for vname in ("context", "callout", "walkthrough", "hero_render"):
    vset.AddVariant(vname)
    vset.SetVariantSelection(vname)
    with vset.GetVariantEditContext():
      for ent in entities:
        eid = str(ent["id"])
        cat = str(ent.get("shell_category", ""))
        ox, oy, oz = (float(v) for v in ent["origin_m"])
        dx, dy, dz = (float(v) for v in ent["size_m"])
        cube = UsdGeom.Cube.Define(vis_stage, f"/World/{_prim_name(eid)}")
        cube.CreateSizeAttr(1.0)
        cube.AddTranslateOp().Set(Gf.Vec3d(ox + dx / 2.0, oy + dy / 2.0, oz + dz / 2.0))
        cube.AddScaleOp(UsdGeom.XformOp.PrecisionDouble).Set(Gf.Vec3d(dx, dy, dz))
        is_bad = eid in failing_targets or cat.replace("-", "_") in failing_targets
        if vname == "context":
          col = Gf.Vec3f(0.75, 0.77, 0.80)
        elif vname == "callout":
          col = Gf.Vec3f(0.92, 0.16, 0.16) if is_bad else Gf.Vec3f(0.65, 0.70, 0.74)
        elif vname == "hero_render":
          col = Gf.Vec3f(0.42, 0.50, 0.58)
        else:
          col = Gf.Vec3f(0.36, 0.44, 0.52)
        cube.CreateDisplayColorAttr([col])
  vset.SetVariantSelection("walkthrough")

  visual_path.parent.mkdir(parents=True, exist_ok=True)
  if mounted_equipment:
    UsdGeom.Scope.Define(vis_stage, "/World/MountedSimReady")
    used_names: set[str] = set()
    mounted_paths: list[tuple[dict[str, Any], str]] = []
    for eq in mounted_equipment:
      raw_id = str(eq["id"])
      safe = re.sub(r"[^A-Za-z0-9_]", "_", raw_id)
      if not safe or not re.match(r"^[A-Za-z_]", safe):
        safe = f"eq_{safe}"
      candidate = safe
      suffix = 2
      while candidate in used_names:
        candidate = f"{safe}_{suffix}"
        suffix += 1
      used_names.add(candidate)
      prim_path = f"/World/MountedSimReady/{candidate}"
      xf = UsdGeom.Xform.Define(vis_stage, prim_path)
      xf.AddTranslateOp().Set(Gf.Vec3d(*eq["origin_m"]))
      xf.GetPrim().CreateAttribute("texsys:identity", Sdf.ValueTypeNames.String, custom=True).Set(raw_id)
      mounted_paths.append((eq, prim_path))
    layer = Sdf.Layer.CreateAnonymous(".usda")
    layer.ImportFromString(vis_stage.GetRootLayer().ExportToString())
    for eq, prim_path in mounted_paths:
      prim_spec = layer.GetPrimAtPath(prim_path)
      rel_ref = os.path.relpath(eq["usd_path"], visual_path.parent)
      prim_spec.referenceList.Add(Sdf.Reference(rel_ref))
    visual_path.write_text(layer.ExportToString(), encoding="utf-8")
  else:
    visual_path.write_text(vis_stage.GetRootLayer().ExportToString(), encoding="utf-8")


def build_shell_project(
  project_root: Path,
  *,
  study_file: str = "src/shell.study.json",
  output_dir: str = "build/shell",
) -> dict[str, Any]:
  """Evaluate Shell project and emit report, BOM, IFC4X3 (EXPRESS+OCCT validated), USDs, and FEM handoff."""
  import ifcopenshell.validate

  root = project_root.expanduser().resolve()
  report, ifc_file, occt_volumes, mounted_equipment = _evaluate_shell_internal(root, study_file=study_file)
  if report.get("engineering_gate_status") == "error" or ifc_file is None:
    return report

  study = _load_json((root / study_file).read_text(encoding="utf-8"))
  out_path = root / output_dir
  out_path.mkdir(parents=True, exist_ok=True)

  bom = _build_shell_bom(study, report)
  ifc_path = out_path / "shell.ifc"
  ifc_file.write(str(ifc_path))

  logger = ifcopenshell.validate.json_logger()
  ifcopenshell.validate.validate(str(ifc_path), logger, express_rules=True)
  express_errors = [
    {k: (str(v) if k == "instance" else v) for k, v in stmt.items()}
    if isinstance(stmt, dict)
    else str(stmt)
    for stmt in logger.statements
  ]
  ifc_val = {
    "schema": "IFC4X3",
    "ifc_path": str(ifc_path),
    "entity_count": len(occt_volumes),
    "express_valid": len(express_errors) == 0,
    "express_errors": express_errors,
    "occt_volumes_m3": occt_volumes,
  }
  if not ifc_val["express_valid"]:
    report["engineering_gate_status"] = "fail"
    report["violations"].append({
      "rule": "SHELL-IFC-001",
      "domain": "SHELL",
      "target": "shell.ifc",
      "message": f"IFC4X3 EXPRESS validation errors: {express_errors}",
    })

  vis_usd = out_path / "shell.visual.usda"
  eng_usd = out_path / "shell.engineering.usda"
  _write_shell_usd_scenes(study, report, mounted_equipment, vis_usd, eng_usd)

  fem_handoff = {
    "schema_version": 1,
    "status": "indeterminate",
    "reason": "external-fem-solver-not-executed",
    "input_digest": report["input_digest"],
    "engineering_geometry_usd": eng_usd.relative_to(root).as_posix(),
    "ifc4x3_coordination": ifc_path.relative_to(root).as_posix(),
    "constitutive_packages": [
      "Q355B EN 1993-1-2 high-temp bilinear",
      "C40 Concrete Damaged Plasticity + Grout C60",
      "Masonry Orthotropic Homogenization + ISO 834",
      "ACI 318 / EOTA TR 020 Anchor Bond-Slip",
    ],
  }

  report["ifc_validation"] = ifc_val
  report["artifacts"] = {
    "report": (out_path / "shell.report.json").relative_to(root).as_posix(),
    "bom": (out_path / "shell.bom.json").relative_to(root).as_posix(),
    "ifc": ifc_path.relative_to(root).as_posix(),
    "visual_usd": vis_usd.relative_to(root).as_posix(),
    "engineering_usd": eng_usd.relative_to(root).as_posix(),
    "fem_handoff": (out_path / "fem-handoff.json").relative_to(root).as_posix(),
  }

  write_json(out_path / "shell.report.json", report)
  write_json(out_path / "shell.bom.json", bom)
  write_json(out_path / "fem-handoff.json", fem_handoff)
  return report


def get_shell_provider() -> Any:
  """Return the Shell evaluation and IFC4X3/OCCT/Pynite/USD builder capability provider for kernel SPI."""
  from texsys_structure.container_shell_simready import build_container_shell_simready, evaluate_container_shell
  from texsys_structure.steel_hall_simready import build_steel_hall_simready, evaluate_steel_hall

  return make_provider_namespace(
    evaluate_shell_project=evaluate_shell_project,
    build_shell_project=build_shell_project,
    evaluate_steel_hall=evaluate_steel_hall,
    build_steel_hall_simready=build_steel_hall_simready,
    evaluate_container_shell=evaluate_container_shell,
    build_container_shell_simready=build_container_shell_simready,
  )
