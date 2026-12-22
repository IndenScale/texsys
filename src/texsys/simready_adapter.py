"""SimReady / NVIDIA AI Factory (AIF) OpenUSD bidirectional adapter.

Design principles:
1. TexSys SSOT supremacy: SDL + module.toml + specification/behavior/liberty/simulation
   + engineering_brep + texsys.lock remain the sole source of truth for engineering, P&R,
   PEX, BOM, and strict-derived verification.
2. Unidirectional PDK USD projection: ``*_Properties.usda``, ``*_ConnectionPoints.usda``,
   ``payloads/external.usda``, and derived ``visual.usda`` are deterministically projected
   from SSOT and stamped with ``texsys:projectionSource = "ssot-derived"`` and
   ``texsys:sourceDigest`` to detect any dual-source drift.
3. Controlled import with trust-degradation protection: external SimReady USD assets
   attach their shell under ``kind = "visual"`` (``promo_mesh`` + ``engineeringValid = false``),
   generate an uncalibrated PDK scaffold tagged ``external-simready-uncalibrated``, and are
   blocked from strict-derived signoff until calibrated ``engineering_brep`` and ``.lib``
   assets are supplied.
4. Whole-station SimReady scene export: compiled AIDC/SysDA/Shell designs export a
   SimReady-compliant OpenUSD assembly alongside IFC4 coordination delivery.
"""

from __future__ import annotations

import json
import math
from pathlib import Path, PurePosixPath
import re
import shutil
import tomllib
from typing import Any

from pxr import Gf, Sdf, Usd, UsdGeom

from texsys.evidence import canonical_digest, file_digest, write_json
from texsys.formal import _atomic_write, _load_json

REQUIRED_AIF_CORE_FIELDS = (
  "aif:core:manufacturer",
  "aif:core:modelNumber",
  "aif:core:assetClass",
)

_SSOT_RELATIVE_FILES = (
  "assets/specification.json",
  "assets/behavior.json",
  "assets/liberty.json",
  "assets/simulation.json",
  "assets/geometry_engineering.json",
  "assets/engineering-geometry.json",
  "assets/geometry.usda",
  "assets/symbol.svg",
)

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


def _usd_scalar(value: Any) -> Any:
  if value is None:
    return None
  if isinstance(value, (bool, int, float, str)):
    return value
  if hasattr(value, "__len__") and not isinstance(value, (str, bytes)):
    try:
      return [float(x) if isinstance(x, (int, float)) else str(x) for x in value]
    except Exception:
      return str(value)
  return str(value)


def _safe_usd_prim_name(raw: str, prefix: str = "item_") -> str:
  cleaned = re.sub(r"[^A-Za-z0-9_]", "_", str(raw).strip())
  if not cleaned or not re.match(r"^[A-Za-z_]", cleaned):
    cleaned = f"{prefix}{cleaned}"
  return cleaned


def _camel_key(raw: str) -> str:
  parts = [part for part in re.split(r"[^A-Za-z0-9]+", str(raw)) if part]
  if not parts:
    return "property"
  head = parts[0].lower()
  tail = "".join(p[:1].upper() + p[1:] for p in parts[1:])
  candidate = head + tail
  if not candidate[0].isalpha():
    candidate = f"prop{candidate}"
  return candidate


def _slugify(raw: str) -> str:
  slug = re.sub(r"[^a-z0-9]+", "-", raw.strip().lower()).strip("-")
  if not slug:
    return "imported-simready-unit"
  if not slug[0].isalpha():
    slug = f"sr-{slug}"
  return slug


def _pascal_case(slug: str) -> str:
  return "".join(part.capitalize() for part in slug.split("-") if part) or "ImportedModule"


def _toml_quote(text: str) -> str:
  escaped = text.replace("\\", "\\\\").replace('"', '\\"')
  return f'"{escaped}"'


def _set_aif_attr(prim: Usd.Prim, attr_name: str, val: Any) -> None:
  if isinstance(val, bool):
    prim.CreateAttribute(attr_name, Sdf.ValueTypeNames.Bool, custom=True).Set(val)
  elif isinstance(val, int):
    prim.CreateAttribute(attr_name, Sdf.ValueTypeNames.Int, custom=True).Set(val)
  elif isinstance(val, float) and math.isfinite(val):
    prim.CreateAttribute(attr_name, Sdf.ValueTypeNames.Float, custom=True).Set(float(val))
  elif isinstance(val, str):
    prim.CreateAttribute(attr_name, Sdf.ValueTypeNames.String, custom=True).Set(val)
  elif isinstance(val, (list, tuple)) and val:
    prim.CreateAttribute(attr_name, Sdf.ValueTypeNames.String, custom=True).Set(
      json.dumps(list(val), ensure_ascii=False, sort_keys=True)
    )


def inspect_simready_usd(usd_path: Path) -> dict[str, Any]:
  """Inspect an OpenUSD asset for SimReady / AIF metadata, payloads, and guide connection points.

  Compatible with NVIDIA ``simready-central-library`` / ``aif-pipeline-samples`` conventions:
  - ``aif:core:*`` universal BOM/physical attributes
  - ``aif:spec:*`` discipline/simulation parameters
  - ``/ConnectionPoints/*`` guide primitives (``purpose == "guide"``)
  - Authored USD payloads (external visual vs internal engineering split)
  - TexSys projection provenance (``texsys:projectionSource``, ``texsys:sourceDigest``,
    ``texsys:representation``, ``texsys:engineeringValid``)
  """
  target = usd_path.expanduser().resolve()
  if not target.is_file():
    return {
      "path": str(usd_path),
      "status": "error",
      "aif_compliant": False,
      "aif_core": {},
      "aif_spec": {},
      "connection_points": [],
      "payloads": [],
      "sublayers": [],
      "issues": [f"USD file not found: {usd_path}"],
    }

  try:
    stage = Usd.Stage.Open(str(target))
  except Exception as exc:
    return {
      "path": str(target),
      "status": "error",
      "aif_compliant": False,
      "aif_core": {},
      "aif_spec": {},
      "connection_points": [],
      "payloads": [],
      "sublayers": [],
      "issues": [f"Failed to open USD stage {usd_path}: {exc}"],
    }

  aif_core: dict[str, Any] = {}
  aif_spec: dict[str, Any] = {}
  connection_points: list[dict[str, Any]] = []
  payloads: list[dict[str, Any]] = []
  xform_cache = UsdGeom.XformCache(Usd.TimeCode.Default())

  root_prim = stage.GetDefaultPrim()
  if not root_prim or not root_prim.IsValid():
    for cand_path in ("/Module", "/World", "/Root"):
      cand = stage.GetPrimAtPath(cand_path)
      if cand and cand.IsValid():
        root_prim = cand
        break

  def _root_attr(name: str) -> Any:
    if not root_prim or not root_prim.IsValid() or not root_prim.HasAttribute(name):
      return None
    return _usd_scalar(root_prim.GetAttribute(name).Get())

  for prim in stage.Traverse():
    prim_path = str(prim.GetPath())
    for attr in prim.GetAttributes():
      name = attr.GetName()
      if name.startswith("aif:core:"):
        aif_core[name] = _usd_scalar(attr.Get())
      elif name.startswith("aif:spec:"):
        aif_spec[name] = _usd_scalar(attr.Get())

    if prim.HasAuthoredPayloads():
      for spec in prim.GetPrimStack():
        if spec.hasPayloads:
          for item in spec.payloadList.GetAddedOrExplicitItems():
            payloads.append({
              "prim_path": prim_path,
              "asset_path": item.assetPath,
              "target_path": str(item.primPath) if item.primPath else None,
            })

    purpose_attr = prim.GetAttribute("purpose")
    purpose = purpose_attr.Get() if purpose_attr and purpose_attr.IsValid() else None
    in_conn_scope = prim_path.startswith("/ConnectionPoints/") or "/ConnectionPoints/" in prim_path
    if in_conn_scope or purpose == "guide":
      if prim.GetTypeName() != "Scope":
        world_xform = xform_cache.GetLocalToWorldTransform(prim)
        pos = world_xform.ExtractTranslation()
        normal_val = (
          _usd_scalar(prim.GetAttribute("texsys:normal").Get())
          if prim.HasAttribute("texsys:normal")
          else None
        )
        conn_type = (
          _usd_scalar(prim.GetAttribute("aif:connectionType").Get())
          if prim.HasAttribute("aif:connectionType")
          else None
        )
        connection_points.append({
          "name": prim.GetName(),
          "prim_path": prim_path,
          "type_name": prim.GetTypeName(),
          "purpose": str(purpose) if purpose is not None else None,
          "connection_type": conn_type,
          "position_m": [round(float(pos[0]), 6), round(float(pos[1]), 6), round(float(pos[2]), 6)],
          "normal": normal_val,
        })

  issues: list[str] = []
  missing_core = [key for key in REQUIRED_AIF_CORE_FIELDS if not aif_core.get(key)]
  if missing_core:
    issues.append(f"Missing required AIF core metadata: {missing_core}")
  if not (aif_core.get("aif:core:overallGeometryDimensions") or aif_core.get("aif:core:weight") is not None):
    issues.append("Missing dimensional/mass AIF metadata (aif:core:overallGeometryDimensions or aif:core:weight).")
  if not connection_points:
    issues.append("No /ConnectionPoints or purpose='guide' interface primitives found.")

  sublayers = list(stage.GetRootLayer().subLayerPaths)
  aif_compliant = len(issues) == 0
  status = "pass" if aif_compliant else "indeterminate"

  return {
    "path": str(target),
    "status": status,
    "aif_compliant": aif_compliant,
    "representation": _root_attr("texsys:representation"),
    "engineering_valid": _root_attr("texsys:engineeringValid"),
    "projection_source": _root_attr("texsys:projectionSource"),
    "source_digest": _root_attr("texsys:sourceDigest"),
    "aif_core": aif_core,
    "aif_spec": aif_spec,
    "connection_points": connection_points,
    "payloads": payloads,
    "sublayers": sublayers,
    "issues": issues,
  }


def extract_simready_equipment_footprint(usd_path: Path) -> dict[str, Any]:
  """Extract normalized physical dimensions (m) and weight (kN) from a SimReady AIF USD equipment asset."""
  inspected = inspect_simready_usd(usd_path)
  if inspected["status"] != "pass":
    return {
      "status": inspected["status"],
      "usd_path": inspected["path"],
      "issues": inspected["issues"],
    }

  core = inspected["aif_core"]
  dims_mm = core.get("aif:core:overallGeometryDimensions")
  weight_kg = core.get("aif:core:weight")
  if (
    not isinstance(dims_mm, list)
    or len(dims_mm) != 3
    or not all(isinstance(v, (int, float)) and float(v) > 0.0 for v in dims_mm)
  ):
    return {
      "status": "indeterminate",
      "usd_path": inspected["path"],
      "issues": ["SimReady asset missing positive 3-element aif:core:overallGeometryDimensions (mm)."],
    }
  if not isinstance(weight_kg, (int, float)) or float(weight_kg) <= 0.0:
    return {
      "status": "indeterminate",
      "usd_path": inspected["path"],
      "issues": ["SimReady asset missing positive aif:core:weight (kg)."],
    }

  size_m = [round(float(v) / 1000.0, 6) for v in dims_mm]
  weight_kn = round(float(weight_kg) * 9.80665 / 1000.0, 6)
  return {
    "status": "pass",
    "usd_path": inspected["path"],
    "manufacturer": core.get("aif:core:manufacturer"),
    "model_number": core.get("aif:core:modelNumber"),
    "asset_class": core.get("aif:core:assetClass"),
    "size_m": size_m,
    "weight_kg": float(weight_kg),
    "weight_kn": weight_kn,
    "connection_points": inspected["connection_points"],
    "aif_spec": inspected["aif_spec"],
    "issues": [],
  }


# ---------------------------------------------------------------------------
# 1. Unidirectional PDK SSOT -> SimReady USD surface projector & anti-drift
# ---------------------------------------------------------------------------


def compute_pdk_ssot_digest_from_data(
  *,
  slug: str,
  manifest_meta: dict[str, Any],
  sdl_doc: dict[str, Any],
  spec_doc: dict[str, Any],
  behavior_doc: dict[str, Any] | None = None,
  liberty_doc: dict[str, Any] | None = None,
  simulation_doc: dict[str, Any] | None = None,
  eng_geom_doc: dict[str, Any] | None = None,
  geometry_usda_text: str | None = None,
  tcc_doc: dict[str, Any] | None = None,
) -> str:
  """Compute authoritative SSOT digest excluding all derived USD surface outputs."""
  payload = {
    "slug": slug,
    "manifest": {
      "schema_version": manifest_meta.get("schema_version"),
      "name": manifest_meta.get("name"),
      "version": manifest_meta.get("version"),
      "entry": manifest_meta.get("entry"),
    },
    "sdl": sdl_doc,
    "specification": spec_doc,
    "behavior": behavior_doc,
    "liberty": liberty_doc,
    "simulation": simulation_doc,
    "engineering_geometry": eng_geom_doc,
    "geometry_usda": geometry_usda_text,
  }
  if tcc_doc is not None:
    payload["tcc"] = tcc_doc
  return canonical_digest(payload)


def _read_pdk_ssot_bundle(module_dir: Path) -> dict[str, Any]:
  folder = module_dir.expanduser().resolve()
  manifest_path = folder / "module.toml"
  if not manifest_path.is_file():
    raise ValueError(f"module.toml not found in PDK directory: {module_dir}")
  manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
  entry = str(manifest.get("entry") or "")
  sdl_path = folder / entry
  if not entry or not sdl_path.is_file():
    sdl_files = sorted(folder.glob("*.sdl.json"))
    if not sdl_files:
      raise ValueError(f"SDL entry file not found in PDK directory: {module_dir}")
    sdl_path = sdl_files[0]
  sdl_doc = _load_json(sdl_path.read_text(encoding="utf-8"))

  spec_path = folder / "assets" / "specification.json"
  if not spec_path.is_file():
    raise ValueError(f"assets/specification.json missing in PDK directory: {module_dir}")
  spec_doc = _load_json(spec_path.read_text(encoding="utf-8"))

  def _opt_json(rel: str) -> dict[str, Any] | None:
    p = folder / rel
    return _load_json(p.read_text(encoding="utf-8")) if p.is_file() else None

  eng_geom_doc = _opt_json("assets/geometry_engineering.json") or _opt_json("assets/engineering-geometry.json")
  geom_usda_path = folder / "assets" / "geometry.usda"
  geom_text = geom_usda_path.read_text(encoding="utf-8") if geom_usda_path.is_file() else None

  return {
    "slug": folder.name,
    "manifest": manifest,
    "sdl_doc": sdl_doc,
    "spec_doc": spec_doc,
    "behavior_doc": _opt_json("assets/behavior.json"),
    "liberty_doc": _opt_json("assets/liberty.json"),
    "simulation_doc": _opt_json("assets/simulation.json"),
    "eng_geom_doc": eng_geom_doc,
    "tcc_doc": _opt_json("assets/tcc.json"),
    "geometry_usda_text": geom_text,
    "geom_usda_path": geom_usda_path if geom_usda_path.is_file() else None,
  }


def compute_pdk_ssot_digest(module_dir: Path) -> str:
  """Hash only the authoritative SSOT files of a PDK module."""
  bundle = _read_pdk_ssot_bundle(module_dir)
  return compute_pdk_ssot_digest_from_data(
    slug=bundle["slug"],
    manifest_meta=bundle["manifest"],
    sdl_doc=bundle["sdl_doc"],
    spec_doc=bundle["spec_doc"],
    behavior_doc=bundle["behavior_doc"],
    liberty_doc=bundle["liberty_doc"],
    simulation_doc=bundle["simulation_doc"],
    eng_geom_doc=bundle["eng_geom_doc"],
    geometry_usda_text=bundle["geometry_usda_text"],
    tcc_doc=bundle["tcc_doc"],
  )


def _infer_asset_class(slug: str, spec_doc: dict[str, Any], simulation_doc: dict[str, Any] | None) -> str:
  if slug.startswith("shell-") and isinstance(simulation_doc, dict) and "fire_resistance" in simulation_doc:
    return "AIDC-Shell-Structure"
  profile = spec_doc.get("ocp_compliance_profile")
  if isinstance(profile, str) and profile.strip():
    return profile.strip()
  props = spec_doc.get("properties") if isinstance(spec_doc.get("properties"), dict) else {}
  cat = props.get("category")
  if isinstance(cat, str) and cat.strip():
    return f"AIDC-{cat.strip().upper()}"
  low = slug.lower()
  for key, label in (
    ("cdu", "AIDC-Cooling-CDU"),
    ("chiller", "AIDC-Cooling-Chiller"),
    ("crah", "AIDC-Cooling-CRAH"),
    ("cooling-tower", "AIDC-Cooling-Tower"),
    ("pump", "AIDC-Cooling-Pump"),
    ("rack", "AIDC-IT-Rack"),
    ("pod", "AIDC-IT-Pod"),
    ("hgx", "AIDC-IT-ComputeNode"),
    ("switchgear", "AIDC-Power-Switchgear"),
    ("switchboard", "AIDC-Power-Switchboard"),
    ("switch", "AIDC-Network-Switch"),
    ("busway", "AIDC-Power-Busway"),
    ("busbar", "AIDC-Power-Busbar"),
    ("breaker", "AIDC-Power-Breaker"),
    ("mcb", "AIDC-Power-Breaker"),
    ("arc-chute", "AIDC-Power-ArcQuencher"),
    ("cable-tray", "AIDC-Power-CableTray"),
    ("cable", "AIDC-Power-Cable"),
    ("quick-connector", "AIDC-Power-Connector"),
    ("insulation", "AIDC-Power-Insulation"),
    ("pebble", "AIDC-Power-FireContainment"),
    ("oil-containment", "AIDC-Power-OilContainment"),
    ("ups", "AIDC-Power-UPS"),
    ("bbu", "AIDC-Power-BBU"),
    ("power-shelf", "AIDC-Power-Shelf"),
    ("transformer", "AIDC-Power-Transformer"),
    ("genset", "AIDC-Power-Generator"),
    ("turbine", "AIDC-Power-Turbine"),
    ("bess", "AIDC-Power-BESS"),
  ):
    if key in low:
      return label
  return "AIDC-Equipment"


def _infer_weight_kg(spec_doc: dict[str, Any], simulation_doc: dict[str, Any] | None) -> float:
  for key in ("mass_kg", "weight_kg", "operating_mass_kg"):
    val = spec_doc.get(key)
    if isinstance(val, (int, float)) and not isinstance(val, bool) and float(val) > 0.0:
      return float(val)
  if isinstance(simulation_doc, dict):
    l0 = (simulation_doc.get("tiers") or {}).get("L0_planning") or {}
    metrics = l0.get("metrics") if isinstance(l0.get("metrics"), dict) else {}
    for key in ("steel_mass_kg_per_bay", "unit_mass_kg", "areal_mass_kg_m2"):
      val = metrics.get(key)
      if isinstance(val, (int, float)) and not isinstance(val, bool) and float(val) > 0.0:
        return float(val)
  if spec_doc.get("mass_kg") == 0 or spec_doc.get("mass_kg") == 0.0:
    return 0.0
  return 100.0


def _extract_ports_from_geometry_usda(geom_path: Path | None) -> dict[str, dict[str, Any]]:
  if geom_path is None or not geom_path.is_file():
    return {}
  out: dict[str, dict[str, Any]] = {}
  try:
    stage = Usd.Stage.Open(str(geom_path))
  except Exception:
    return out
  ports_prim = stage.GetPrimAtPath("/Module/Ports")
  if not ports_prim or not ports_prim.IsValid():
    return out
  xform_cache = UsdGeom.XformCache(Usd.TimeCode.Default())
  for child in ports_prim.GetChildren():
    pos = xform_cache.GetLocalToWorldTransform(child).ExtractTranslation()
    normal = [0.0, 0.0, 1.0]
    if child.HasAttribute("texsys:normal"):
      raw_n = _usd_scalar(child.GetAttribute("texsys:normal").Get())
      if isinstance(raw_n, list) and len(raw_n) == 3:
        normal = [float(x) for x in raw_n]
    out[child.GetName()] = {
      "position_m": [round(float(pos[0]), 6), round(float(pos[1]), 6), round(float(pos[2]), 6)],
      "normal": normal,
    }
  return out


def _extract_visual_shapes_from_geometry_usda(geom_path: Path | None, envelope_m: list[float]) -> list[dict[str, Any]]:
  shapes: list[dict[str, Any]] = []
  if geom_path is not None and geom_path.is_file():
    try:
      stage = Usd.Stage.Open(str(geom_path))
      geom_scope = stage.GetPrimAtPath("/Module/Geometry")
      if geom_scope and geom_scope.IsValid():
        xform_cache = UsdGeom.XformCache(Usd.TimeCode.Default())
        for prim in stage.Traverse():
          if not str(prim.GetPath()).startswith("/Module/Geometry/"):
            continue
          col = (0.42, 0.50, 0.58)
          col_attr = prim.GetAttribute("primvars:displayColor")
          if col_attr and col_attr.HasValue():
            raw_c = col_attr.Get()
            if raw_c and len(raw_c) >= 1:
              c0 = raw_c[0]
              col = (float(c0[0]), float(c0[1]), float(c0[2]))
          mat = xform_cache.GetLocalToWorldTransform(prim)
          center = mat.ExtractTranslation()
          if prim.IsA(UsdGeom.Cube):
            cube = UsdGeom.Cube(prim)
            sz = float(cube.GetSizeAttr().Get() or 1.0)
            sx = float(Gf.Vec3d(mat[0][0], mat[0][1], mat[0][2]).GetLength()) * sz
            sy = float(Gf.Vec3d(mat[1][0], mat[1][1], mat[1][2]).GetLength()) * sz
            sz_val = float(Gf.Vec3d(mat[2][0], mat[2][1], mat[2][2]).GetLength()) * sz
            shapes.append({
              "name": _safe_usd_prim_name(prim.GetName(), "part_"),
              "kind": "cube",
              "center": (float(center[0]), float(center[1]), float(center[2])),
              "scale": (max(1e-4, sx), max(1e-4, sy), max(1e-4, sz_val)),
              "color": col,
            })
          elif prim.IsA(UsdGeom.Cylinder):
            cyl = UsdGeom.Cylinder(prim)
            axis = str(cyl.GetAxisAttr().Get() or "Z")
            radius = float(cyl.GetRadiusAttr().Get() or 0.05)
            height = float(cyl.GetHeightAttr().Get() or 0.2)
            shapes.append({
              "name": _safe_usd_prim_name(prim.GetName(), "part_"),
              "kind": "cylinder",
              "center": (float(center[0]), float(center[1]), float(center[2])),
              "axis": axis,
              "radius": radius,
              "height": height,
              "color": col,
            })
    except Exception:
      shapes = []

  if not shapes:
    ex, ey, ez = (max(1e-4, float(v)) for v in envelope_m)
    shapes.append({
      "name": "OuterVisualEnvelope",
      "kind": "cube",
      "center": (ex / 2.0, ey / 2.0, ez / 2.0),
      "scale": (ex, ey, ez),
      "color": (0.36, 0.44, 0.54),
    })
  return shapes


def render_pdk_simready_from_data(
  *,
  slug: str,
  manifest_meta: dict[str, Any],
  sdl_doc: dict[str, Any],
  spec_doc: dict[str, Any],
  behavior_doc: dict[str, Any] | None = None,
  liberty_doc: dict[str, Any] | None = None,
  simulation_doc: dict[str, Any] | None = None,
  eng_geom_doc: dict[str, Any] | None = None,
  geometry_usda_text: str | None = None,
  geom_usda_path: Path | None = None,
  tcc_doc: dict[str, Any] | None = None,
  include_visual: bool = True,
) -> dict[str, Any]:
  """Deterministically project SimReady USD assets strictly from PDK SSOT data."""
  ssot_digest = compute_pdk_ssot_digest_from_data(
    slug=slug,
    manifest_meta=manifest_meta,
    sdl_doc=sdl_doc,
    spec_doc=spec_doc,
    behavior_doc=behavior_doc,
    liberty_doc=liberty_doc,
    simulation_doc=simulation_doc,
    eng_geom_doc=eng_geom_doc,
    geometry_usda_text=geometry_usda_text,
    tcc_doc=tcc_doc,
  )

  env = [float(v) for v in (spec_doc.get("envelope_m") or [1.0, 1.0, 1.0])]
  root_comp = str(sdl_doc.get("root") or "")
  ports = dict((sdl_doc.get("components") or {}).get(root_comp, {}).get("ports") or {})
  interfaces = spec_doc.get("interfaces") if isinstance(spec_doc.get("interfaces"), dict) else {}
  geom_ports = _extract_ports_from_geometry_usda(geom_usda_path)

  is_shell = slug.startswith("shell-") and isinstance(simulation_doc, dict) and "fire_resistance" in simulation_doc
  default_mfr = "TexSys-Structure-PDK" if is_shell else "TexSys-PDK"
  manufacturer = str(spec_doc.get("vendor") or default_mfr)
  model_number = str(spec_doc.get("model_number") or slug)
  asset_class = _infer_asset_class(slug, spec_doc, simulation_doc)
  asset_version = str(manifest_meta.get("version") or "0.1.0")
  weight_kg = _infer_weight_kg(spec_doc, simulation_doc)

  # 1. assets/<slug>_Properties.usda
  prop_stage = Usd.Stage.CreateInMemory()
  UsdGeom.SetStageMetersPerUnit(prop_stage, 1)
  UsdGeom.SetStageUpAxis(prop_stage, "Z")
  prop_root = UsdGeom.Xform.Define(prop_stage, "/Module").GetPrim()
  prop_stage.SetDefaultPrim(prop_root)
  prop_root.CreateAttribute("texsys:projectionSource", Sdf.ValueTypeNames.String, custom=True).Set("ssot-derived")
  prop_root.CreateAttribute("texsys:sourceDigest", Sdf.ValueTypeNames.String, custom=True).Set(ssot_digest)
  prop_root.CreateAttribute("aif:core:manufacturer", Sdf.ValueTypeNames.String, custom=True).Set(manufacturer)
  prop_root.CreateAttribute("aif:core:modelNumber", Sdf.ValueTypeNames.String, custom=True).Set(model_number)
  prop_root.CreateAttribute("aif:core:assetClass", Sdf.ValueTypeNames.String, custom=True).Set(asset_class)
  prop_root.CreateAttribute("aif:core:assetVersion", Sdf.ValueTypeNames.String, custom=True).Set(asset_version)
  prop_root.CreateAttribute("aif:core:overallGeometryDimensions", Sdf.ValueTypeNames.Float3, custom=True).Set(
    Gf.Vec3f(env[0] * 1000.0, env[1] * 1000.0, env[2] * 1000.0)
  )
  prop_root.CreateAttribute("aif:core:weight", Sdf.ValueTypeNames.Float, custom=True).Set(float(weight_kg))

  if isinstance(spec_doc.get("state"), str):
    _set_aif_attr(prop_root, "aif:spec:evidenceState", str(spec_doc["state"]))
  if isinstance(spec_doc.get("source_trust"), str):
    _set_aif_attr(prop_root, "aif:spec:sourceTrust", str(spec_doc["source_trust"]))
  if isinstance(spec_doc.get("operating_mass_kg"), (int, float)):
    _set_aif_attr(prop_root, "aif:spec:operatingMassKg", float(spec_doc["operating_mass_kg"]))
  if isinstance(liberty_doc, dict) and isinstance(liberty_doc.get("model"), str):
    _set_aif_attr(prop_root, "aif:spec:libertyModel", str(liberty_doc["model"]))

  if is_shell:
    fire = simulation_doc.get("fire_resistance") or {}
    ifc_cls = _IFC_CLASS_BY_SLUG.get(slug, "IfcBuildingElementProxy")
    _set_aif_attr(prop_root, "aif:spec:ifcClass", ifc_cls)
    _set_aif_attr(prop_root, "aif:spec:fireRatingHours", float(fire.get("rating_hours") or 0.0))
    _set_aif_attr(prop_root, "aif:spec:combustibleClass", str(fire.get("combustible_class", "A")))
    _set_aif_attr(prop_root, "aif:spec:ancillaryCount", len(simulation_doc.get("ancillaries") or []))
  else:
    props_dict = spec_doc.get("properties") if isinstance(spec_doc.get("properties"), dict) else {}
    for k, v in sorted(props_dict.items()):
      _set_aif_attr(prop_root, f"aif:spec:{_camel_key(k)}", v)
    if isinstance(simulation_doc, dict) and isinstance(simulation_doc.get("fire_resistance"), dict):
      fire = simulation_doc["fire_resistance"]
      _set_aif_attr(prop_root, "aif:spec:fireRatingHours", float(fire.get("rating_hours") or 0.0))
      _set_aif_attr(prop_root, "aif:spec:combustibleClass", str(fire.get("combustible_class", "A")))
      _set_aif_attr(prop_root, "aif:spec:ancillaryCount", len(simulation_doc.get("ancillaries") or []))

  properties_usda = prop_stage.GetRootLayer().ExportToString()

  # 2. assets/<slug>_ConnectionPoints.usda
  cp_stage = Usd.Stage.CreateInMemory()
  UsdGeom.SetStageMetersPerUnit(cp_stage, 1)
  UsdGeom.SetStageUpAxis(cp_stage, "Z")
  cp_root = UsdGeom.Xform.Define(cp_stage, "/Module").GetPrim()
  cp_stage.SetDefaultPrim(cp_root)
  cp_root.CreateAttribute("texsys:projectionSource", Sdf.ValueTypeNames.String, custom=True).Set("ssot-derived")
  cp_root.CreateAttribute("texsys:sourceDigest", Sdf.ValueTypeNames.String, custom=True).Set(ssot_digest)
  UsdGeom.Scope.Define(cp_stage, "/Module/ConnectionPoints")

  port_names = sorted(set(ports) | set(interfaces))
  resolved_interfaces: dict[str, dict[str, Any]] = {}
  for idx, port_name in enumerate(port_names):
    iface = interfaces.get(port_name) or geom_ports.get(port_name) or {}
    pos = iface.get("position_m")
    if not (isinstance(pos, list) and len(pos) == 3):
      px = round(env[0] * (idx + 1) / (len(port_names) + 1), 6)
      pos = [px, round(env[1] * 0.5, 6), round(env[2], 6)]
    normal = iface.get("normal")
    if not (isinstance(normal, list) and len(normal) == 3):
      normal = [0.0, 0.0, 1.0]
    resolved_interfaces[port_name] = {
      "position_m": [float(v) for v in pos],
      "normal": [float(v) for v in normal],
    }
    port_meta = ports.get(port_name, {}) if isinstance(ports.get(port_name), dict) else {}
    safe_cp = _safe_usd_prim_name(port_name, "port_")
    conn = UsdGeom.Xform.Define(cp_stage, f"/Module/ConnectionPoints/{safe_cp}")
    conn.CreatePurposeAttr(UsdGeom.Tokens.guide)
    conn.AddTranslateOp().Set(Gf.Vec3d(*resolved_interfaces[port_name]["position_m"]))
    p = conn.GetPrim()
    p.CreateAttribute("texsys:normal", Sdf.ValueTypeNames.Double3, custom=True).Set(
      Gf.Vec3d(*resolved_interfaces[port_name]["normal"])
    )
    p.CreateAttribute("aif:connectionType", Sdf.ValueTypeNames.String, custom=True).Set(
      str(port_meta.get("kind", "structural" if is_shell else "interface"))
    )
    p.CreateAttribute("texsys:direction", Sdf.ValueTypeNames.String, custom=True).Set(
      str(port_meta.get("direction", "inout"))
    )
    p.CreateAttribute("texsys:portName", Sdf.ValueTypeNames.String, custom=True).Set(port_name)
  connection_points_usda = cp_stage.GetRootLayer().ExportToString()

  # 3. assets/payloads/external.usda (visual shell only, promo_mesh isolated)
  sim_import = spec_doc.get("simready_import")
  if isinstance(sim_import, dict) and isinstance(sim_import.get("staged_payload"), str):
    wrap_stage = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageMetersPerUnit(wrap_stage, 1)
    UsdGeom.SetStageUpAxis(wrap_stage, "Z")
    w_root = UsdGeom.Xform.Define(wrap_stage, "/Module").GetPrim()
    wrap_stage.SetDefaultPrim(w_root)
    w_root.CreateAttribute("texsys:representation", Sdf.ValueTypeNames.Token, custom=True).Set("promo_mesh")
    w_root.CreateAttribute("texsys:engineeringValid", Sdf.ValueTypeNames.Bool, custom=True).Set(False)
    w_root.CreateAttribute("texsys:projectionSource", Sdf.ValueTypeNames.String, custom=True).Set("ssot-derived")
    w_root.CreateAttribute("texsys:sourceDigest", Sdf.ValueTypeNames.String, custom=True).Set(ssot_digest)
    w_root.CreateAttribute("texsys:importedFromSimReady", Sdf.ValueTypeNames.String, custom=True).Set(
      str(sim_import.get("source_file") or "")
    )
    UsdGeom.Xform.Define(wrap_stage, "/Module/Geometry")
    UsdGeom.Xform.Define(wrap_stage, "/Module/Geometry/ImportedVisualShell")
    wrap_layer = Sdf.Layer.CreateAnonymous(".usda")
    wrap_layer.ImportFromString(wrap_stage.GetRootLayer().ExportToString())
    shell_spec = wrap_layer.GetPrimAtPath("/Module/Geometry/ImportedVisualShell")
    shell_spec.referenceList.Add(Sdf.Reference(str(sim_import["staged_payload"])))
    external_payload_usda = wrap_layer.ExportToString()
  else:
    ext_stage = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageMetersPerUnit(ext_stage, 1)
    UsdGeom.SetStageUpAxis(ext_stage, "Z")
    ext_root = UsdGeom.Xform.Define(ext_stage, "/Module").GetPrim()
    ext_stage.SetDefaultPrim(ext_root)
    ext_root.CreateAttribute("texsys:representation", Sdf.ValueTypeNames.Token, custom=True).Set("promo_mesh")
    ext_root.CreateAttribute("texsys:engineeringValid", Sdf.ValueTypeNames.Bool, custom=True).Set(False)
    ext_root.CreateAttribute("texsys:projectionSource", Sdf.ValueTypeNames.String, custom=True).Set("ssot-derived")
    ext_root.CreateAttribute("texsys:sourceDigest", Sdf.ValueTypeNames.String, custom=True).Set(ssot_digest)
    UsdGeom.Scope.Define(ext_stage, "/Module/Geometry")
    shell_color = (0.55, 0.60, 0.65)
    if isinstance(eng_geom_doc, dict) and eng_geom_doc.get("parts"):
      first_col = eng_geom_doc["parts"][0].get("color")
      if isinstance(first_col, list) and len(first_col) == 3:
        shell_color = (float(first_col[0]), float(first_col[1]), float(first_col[2]))
    outer = UsdGeom.Cube.Define(ext_stage, "/Module/Geometry/OuterVisualShell")
    outer.CreateSizeAttr(1.0)
    outer.AddTranslateOp().Set(Gf.Vec3d(env[0] / 2.0, env[1] / 2.0, env[2] / 2.0))
    outer.AddScaleOp(UsdGeom.XformOp.PrecisionDouble).Set(Gf.Vec3d(env[0], env[1], env[2]))
    outer.CreateDisplayColorAttr([Gf.Vec3f(*shell_color)])
    external_payload_usda = ext_stage.GetRootLayer().ExportToString()

  files: dict[str, str] = {
    f"assets/{slug}_Properties.usda": properties_usda,
    f"assets/{slug}_ConnectionPoints.usda": connection_points_usda,
    "assets/payloads/external.usda": external_payload_usda,
  }

  # 4. Optional derived assets/visual.usda (4 visualPurpose variants + promo_mesh lock)
  if include_visual:
    vis_stage = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageMetersPerUnit(vis_stage, 1)
    UsdGeom.SetStageUpAxis(vis_stage, "Z")
    v_root = UsdGeom.Xform.Define(vis_stage, "/Module").GetPrim()
    vis_stage.SetDefaultPrim(v_root)
    v_root.CreateAttribute("texsys:representation", Sdf.ValueTypeNames.Token, custom=True).Set("promo_mesh")
    v_root.CreateAttribute("texsys:engineeringValid", Sdf.ValueTypeNames.Bool, custom=True).Set(False)
    v_root.CreateAttribute("texsys:projectionSource", Sdf.ValueTypeNames.String, custom=True).Set("ssot-derived")
    v_root.CreateAttribute("texsys:sourceDigest", Sdf.ValueTypeNames.String, custom=True).Set(ssot_digest)
    UsdGeom.Scope.Define(vis_stage, "/Module/Geometry")
    UsdGeom.Scope.Define(vis_stage, "/Module/Ports")
    for port_name in port_names:
      iface = resolved_interfaces[port_name]
      px = UsdGeom.Xform.Define(vis_stage, f"/Module/Ports/{_safe_usd_prim_name(port_name, 'port_')}")
      px.AddTranslateOp().Set(Gf.Vec3d(*iface["position_m"]))
      px.GetPrim().CreateAttribute("texsys:normal", Sdf.ValueTypeNames.Double3, custom=True).Set(
        Gf.Vec3d(*iface["normal"])
      )

    shapes = _extract_visual_shapes_from_geometry_usda(geom_usda_path, env)
    vset = v_root.GetVariantSets().AddVariantSet("visualPurpose")
    variant_styles = {
      "context": {"opacity": 0.45, "metallic": 0.0, "roughness": 0.9},
      "callout": {"opacity": 0.95, "metallic": 0.1, "roughness": 0.4},
      "walkthrough": {"opacity": 1.0, "metallic": 0.35, "roughness": 0.55},
      "hero_render": {"opacity": 1.0, "metallic": 0.72, "roughness": 0.28},
    }
    for vname, style in variant_styles.items():
      vset.AddVariant(vname)
      vset.SetVariantSelection(vname)
      with vset.GetVariantEditContext():
        for shape in shapes:
          base_col = shape["color"]
          if vname == "context":
            col = (0.76, 0.78, 0.80)
          elif vname == "callout":
            col = (0.94, 0.48, 0.14)
          elif vname == "hero_render":
            col = tuple(min(1.0, c * 1.08) for c in base_col)
          else:
            col = base_col
          path_prim = f"/Module/Geometry/{shape['name']}"
          if shape["kind"] == "cube":
            cprim = UsdGeom.Cube.Define(vis_stage, path_prim)
            cprim.CreateSizeAttr(1.0)
            cprim.AddTranslateOp().Set(Gf.Vec3d(*shape["center"]))
            cprim.AddScaleOp(UsdGeom.XformOp.PrecisionDouble).Set(Gf.Vec3d(*shape["scale"]))
            cprim.CreateDisplayColorAttr([Gf.Vec3f(*col)])
            gp = cprim.GetPrim()
          else:
            cyprim = UsdGeom.Cylinder.Define(vis_stage, path_prim)
            cyprim.CreateAxisAttr(shape["axis"])
            cyprim.CreateRadiusAttr(shape["radius"])
            cyprim.CreateHeightAttr(shape["height"])
            cyprim.AddTranslateOp().Set(Gf.Vec3d(*shape["center"]))
            cyprim.CreateDisplayColorAttr([Gf.Vec3f(*col)])
            gp = cyprim.GetPrim()
          gp.CreateAttribute("texsys:visualPurpose", Sdf.ValueTypeNames.String, custom=True).Set(vname)
          gp.CreateAttribute("texsys:opacity", Sdf.ValueTypeNames.Double, custom=True).Set(style["opacity"])
          gp.CreateAttribute("texsys:metallic", Sdf.ValueTypeNames.Double, custom=True).Set(style["metallic"])
          gp.CreateAttribute("texsys:roughness", Sdf.ValueTypeNames.Double, custom=True).Set(style["roughness"])
    vset.SetVariantSelection("walkthrough")

    layer = Sdf.Layer.CreateAnonymous(".usda")
    layer.ImportFromString(vis_stage.GetRootLayer().ExportToString())
    layer.subLayerPaths = [f"./{slug}_Properties.usda", f"./{slug}_ConnectionPoints.usda"]
    mod_spec = layer.GetPrimAtPath("/Module")
    mod_spec.payloadList.Add(Sdf.Payload("./payloads/external.usda", "/Module"))
    files["assets/visual.usda"] = layer.ExportToString()

  return {
    "slug": slug,
    "ssot_digest": ssot_digest,
    "files": files,
  }


def render_pdk_simready_surface(module_dir: Path, *, include_visual: bool = True) -> dict[str, Any]:
  """Read a PDK module directory's SSOT and render its derived SimReady USD files in memory."""
  bundle = _read_pdk_ssot_bundle(module_dir)
  return render_pdk_simready_from_data(
    slug=bundle["slug"],
    manifest_meta=bundle["manifest"],
    sdl_doc=bundle["sdl_doc"],
    spec_doc=bundle["spec_doc"],
    behavior_doc=bundle["behavior_doc"],
    liberty_doc=bundle["liberty_doc"],
    simulation_doc=bundle["simulation_doc"],
    eng_geom_doc=bundle["eng_geom_doc"],
    geometry_usda_text=bundle["geometry_usda_text"],
    geom_usda_path=bundle["geom_usda_path"],
    tcc_doc=bundle["tcc_doc"],
    include_visual=include_visual,
  )


def _append_missing_simready_manifest_entries(module_dir: Path, slug: str, include_visual: bool) -> list[str]:
  manifest_path = module_dir / "module.toml"
  text = manifest_path.read_text(encoding="utf-8")
  manifest = tomllib.loads(text)
  assets = dict(manifest.get("assets") or {})
  derived_source = _toml_quote("Derived from module SSOT (module.toml + SDL + specification.json)")
  blocks: list[tuple[str, list[str]]] = [
    (
      "payload_external",
      [
        "[assets.payload_external]",
        'kind = "payload"',
        'path = "assets/payloads/external.usda"',
        f"source = {derived_source}",
        'fidelity = "SimReady external visual shell payload (promo_mesh isolated)"',
      ],
    ),
    (
      "properties_usd",
      [
        "[assets.properties_usd]",
        'kind = "properties"',
        f'path = "assets/{slug}_Properties.usda"',
        f"source = {derived_source}",
        'fidelity = "SimReady aif:core:* and aif:spec:* sublayer deterministically derived from SSOT"',
      ],
    ),
    (
      "connection_points_usd",
      [
        "[assets.connection_points_usd]",
        'kind = "connection-points"',
        f'path = "assets/{slug}_ConnectionPoints.usda"',
        f"source = {derived_source}",
        'fidelity = "SimReady /Module/ConnectionPoints/* guide prims with texsys:normal"',
      ],
    ),
  ]
  if include_visual:
    blocks.insert(
      0,
      (
        "visual",
        [
          "[assets.visual]",
          'kind = "visual"',
          'path = "assets/visual.usda"',
          f"source = {derived_source}",
          'fidelity = "4 visualPurpose variants (promo_mesh + engineeringValid=false) sublayering AIF metadata"',
        ],
      ),
    )

  added: list[str] = []
  appended_chunks: list[str] = []
  for key, lines in blocks:
    if key not in assets:
      added.append(key)
      appended_chunks.append("\n".join(lines))

  if appended_chunks:
    new_text = text.rstrip() + "\n\n" + "\n\n".join(appended_chunks) + "\n"
    _atomic_write(manifest_path, new_text)
  return added


def project_pdk_simready_surface(
  module_dir: Path,
  *,
  write: bool = True,
  include_visual: bool = True,
  update_manifest: bool = False,
) -> dict[str, Any]:
  """Unidirectionally project a PDK module's SSOT into SimReady OpenUSD surface files."""
  folder = module_dir.expanduser().resolve()
  rendered = render_pdk_simready_surface(folder, include_visual=include_visual)
  written_files: list[str] = []
  manifest_added: list[str] = []
  if write:
    for rel, content in rendered["files"].items():
      target = folder / rel
      target.parent.mkdir(parents=True, exist_ok=True)
      _atomic_write(target, content)
      written_files.append(rel)
    if update_manifest:
      manifest_added = _append_missing_simready_manifest_entries(folder, rendered["slug"], include_visual)

  return {
    "status": "pass",
    "module_dir": str(folder),
    "slug": rendered["slug"],
    "ssot_digest": rendered["ssot_digest"],
    "projected_files": sorted(rendered["files"]),
    "written_files": sorted(written_files),
    "manifest_added": manifest_added,
  }


def check_pdk_simready_projection(module_dir: Path, *, check_visual: bool | None = None) -> dict[str, Any]:
  """Verify that a PDK module's SimReady USD files exactly match its SSOT projection (zero drift)."""
  folder = module_dir.expanduser().resolve()
  vis_path = folder / "assets" / "visual.usda"
  if check_visual is None:
    include_visual = False
    if vis_path.is_file():
      try:
        st = Usd.Stage.Open(str(vis_path))
        root = st.GetDefaultPrim() or st.GetPrimAtPath("/Module")
        if root and root.IsValid() and root.HasAttribute("texsys:projectionSource"):
          include_visual = root.GetAttribute("texsys:projectionSource").Get() == "ssot-derived"
      except Exception:
        include_visual = True
  else:
    include_visual = check_visual

  rendered = render_pdk_simready_surface(folder, include_visual=include_visual)
  missing_files: list[str] = []
  drifted_files: list[str] = []
  for rel, expected in sorted(rendered["files"].items()):
    actual_path = folder / rel
    if not actual_path.is_file():
      missing_files.append(rel)
    elif actual_path.read_text(encoding="utf-8") != expected:
      drifted_files.append(rel)

  issues: list[str] = []
  if missing_files:
    issues.append(f"Missing projected SimReady files: {missing_files}")
  if drifted_files:
    issues.append(f"SimReady USD files drifted from SSOT ({rendered['ssot_digest']}): {drifted_files}")

  return {
    "status": "pass" if not issues else "fail",
    "module_dir": str(folder),
    "slug": rendered["slug"],
    "ssot_digest": rendered["ssot_digest"],
    "checked_files": sorted(rendered["files"]),
    "missing_files": missing_files,
    "drifted_files": drifted_files,
    "issues": issues,
  }


# ---------------------------------------------------------------------------
# 2. Controlled Import: SimReady USD -> TexSys PDK scaffold (trust degraded)
# ---------------------------------------------------------------------------


def _infer_port_kind_and_dir(name: str, conn_type: str | None) -> tuple[str, str]:
  token = f"{name} {conn_type or ''}".lower()
  if "tcs" in token or "secondary" in token:
    kind = "tcs"
  elif "fws" in token or "chw" in token or "facility" in token or "water" in token:
    kind = "fws"
  elif "dc" in token or "54v" in token or "48v" in token:
    kind = "dc-power"
  elif "power" in token or "ac" in token or "400v" in token or "480v" in token or "feed" in token:
    kind = "ac-power"
  elif "air" in token or "exhaust" in token or "intake" in token:
    kind = "air"
  elif "fabric" in token or "net" in token or "oob" in token or "eth" in token:
    kind = "fabric"
  elif "struct" in token or "anchor" in token or "mount" in token:
    kind = "structural"
  else:
    kind = "signal"

  if "return" in token or "out" in token or "exhaust" in token:
    direction = "out"
  elif "supply" in token or "in" in token or "intake" in token or "feed" in token:
    direction = "in"
  else:
    direction = "inout"
  return kind, direction


def _extract_bbox_dimensions_m(usd_path: Path) -> tuple[list[float] | None, str]:
  stage = Usd.Stage.Open(str(usd_path))
  mpu = float(UsdGeom.GetStageMetersPerUnit(stage) or 1.0)
  bbox_cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_, UsdGeom.Tokens.render, UsdGeom.Tokens.proxy])
  root = stage.GetDefaultPrim()
  if not root or not root.IsValid():
    root = stage.GetPseudoRoot()
  bounds = bbox_cache.ComputeWorldBound(root).ComputeAlignedRange()
  if bounds.IsEmpty():
    return None, "empty-stage-bbox"
  sz = bounds.GetSize()
  dims = [round(float(sz[0]) * mpu, 4), round(float(sz[1]) * mpu, 4), round(float(sz[2]) * mpu, 4)]
  if any(d <= 0.0 or not math.isfinite(d) for d in dims):
    return None, "degenerate-stage-bbox"
  return dims, "usd-bbox-computed"


def _minimal_symbol_svg(title: str, ports: dict[str, dict[str, Any]]) -> str:
  port_lines = []
  for idx, port_name in enumerate(sorted(ports)):
    cy = 28 + idx * 18
    port_lines.append(f'  <circle id="port-{port_name}" cx="10" cy="{cy}" r="4" fill="#d97706" />')
  height = max(120, 44 + len(ports) * 18)
  return (
    f'<svg xmlns="http://www.w3.org/2000/svg" width="240" height="{height}" viewBox="0 0 240 {height}">\n'
    f'  <rect x="16" y="10" width="212" height="{height - 20}" rx="6" fill="#fffbeb" stroke="#b45309" stroke-width="2" stroke-dasharray="4 2" />\n'
    f'  <text x="122" y="30" text-anchor="middle" font-size="11" fill="#78350f">{title} [UNVERIFIED]</text>\n'
    + "\n".join(port_lines)
    + "\n</svg>\n"
  )


def import_simready_to_pdk_scaffold(
  usd_path: Path,
  project_root: Path,
  *,
  slug: str | None = None,
  target_parent: str = "pdk-overlays",
  category: str | None = None,
  overwrite: bool = False,
) -> dict[str, Any]:
  """Import an external SimReady USD as a controlled, trust-degraded PDK module scaffold.

  Trust & calibration boundaries:
  - External mesh/USD geometry is locked under ``kind = "visual"`` (``promo_mesh`` +
    ``engineeringValid = false``) and NEVER enters engineering B-rep/BVH collision checks.
  - ``specification.json`` is marked ``state = "uncalibrated-reference"`` and
    ``source_trust = "external-simready-uncalibrated"``.
  - ``strict-derived`` verification rejects this module until a calibrated
    ``engineering_brep`` and calibrated ``liberty.json`` are supplied.
  """
  source_usd = usd_path.expanduser().resolve()
  inspected = inspect_simready_usd(source_usd)
  if inspected["status"] == "error":
    raise ValueError("; ".join(inspected["issues"]))

  resolved_root = project_root.expanduser().resolve()
  if not isinstance(target_parent, str) or not target_parent.strip() or "\\" in target_parent or "\0" in target_parent:
    raise ValueError("target_parent must be a non-empty relative POSIX path.")
  rel_parent = PurePosixPath(target_parent)
  if rel_parent.is_absolute() or ".." in rel_parent.parts:
    raise ValueError(f"target_parent escapes project root: {target_parent}")
  parent_dir = (resolved_root / rel_parent).resolve()
  if not parent_dir.is_relative_to(resolved_root):
    raise ValueError(f"target_parent escapes project root: {target_parent}")

  core = inspected["aif_core"]
  manufacturer = str(core.get("aif:core:manufacturer") or "External-Vendor").strip()
  model_number = str(core.get("aif:core:modelNumber") or source_usd.stem).strip()
  asset_class = str(core.get("aif:core:assetClass") or category or "Imported-Equipment").strip()

  if slug is not None:
    final_slug = slug.strip()
    if not re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", final_slug):
      raise ValueError(f"Invalid PDK slug {slug!r}; expected lowercase kebab-case.")
  else:
    final_slug = _slugify(f"{manufacturer}-{model_number}")

  module_dir = (parent_dir / final_slug).resolve()
  if not module_dir.is_relative_to(resolved_root):
    raise ValueError(f"Module directory escapes project root: {module_dir}")
  if module_dir.exists() and not overwrite:
    raise ValueError(f"PDK module already exists at {module_dir}; pass overwrite=True to replace.")

  dims_mm = core.get("aif:core:overallGeometryDimensions")
  dim_source = "aif:core:overallGeometryDimensions"
  if isinstance(dims_mm, list) and len(dims_mm) == 3 and all(isinstance(v, (int, float)) and float(v) > 0.0 for v in dims_mm):
    envelope_m = [round(float(v) / 1000.0, 6) for v in dims_mm]
  else:
    computed_dims, dim_source = _extract_bbox_dimensions_m(source_usd)
    if computed_dims is None:
      raise ValueError(
        f"Cannot determine positive 3D envelope from {usd_path}: missing aif:core:overallGeometryDimensions ({dim_source})."
      )
    envelope_m = computed_dims

  raw_weight = core.get("aif:core:weight")
  warnings: list[str] = []
  if isinstance(raw_weight, (int, float)) and not isinstance(raw_weight, bool) and float(raw_weight) > 0.0:
    mass_kg = float(raw_weight)
  else:
    mass_kg = 0.0
    warnings.append("Missing positive aif:core:weight in source USD; recorded mass_kg=0.0 (uncalibrated).")

  ports: dict[str, dict[str, Any]] = {}
  interfaces: dict[str, dict[str, Any]] = {}
  for idx, cp in enumerate(inspected["connection_points"]):
    pname = re.sub(r"[^a-z0-9_]+", "_", str(cp["name"]).lower()).strip("_") or f"port_{idx + 1}"
    if pname[0].isdigit():
      pname = f"p_{pname}"
    while pname in ports:
      pname = f"{pname}_{idx + 1}"
    kind, direction = _infer_port_kind_and_dir(pname, cp.get("connection_type"))
    ports[pname] = {"direction": direction, "kind": kind, "max_connections": 1}
    pos = cp.get("position_m") or [round(envelope_m[0] * 0.5, 6), round(envelope_m[1] * 0.5, 6), round(envelope_m[2], 6)]
    normal = cp.get("normal") if isinstance(cp.get("normal"), list) and len(cp["normal"]) == 3 else [0.0, 0.0, 1.0]
    interfaces[pname] = {
      "position_m": [float(v) for v in pos],
      "normal": [float(v) for v in normal],
      "spec": f"Imported from SimReady ConnectionPoint {cp['prim_path']} ({cp.get('connection_type') or kind})",
    }
  if not ports:
    ports["reference_anchor"] = {"direction": "inout", "kind": "signal", "max_connections": 1}
    interfaces["reference_anchor"] = {
      "position_m": [round(envelope_m[0] * 0.5, 6), round(envelope_m[1] * 0.5, 6), 0.0],
      "normal": [0.0, 0.0, -1.0],
      "spec": "Fallback base anchor (source SimReady asset declared no /ConnectionPoints)",
    }
    warnings.append("Source SimReady USD had no /ConnectionPoints; added fallback reference_anchor port.")

  unpacked_props: dict[str, Any] = {
    "category": (category or asset_class).lower(),
  }
  for k, v in sorted(inspected["aif_spec"].items()):
    prop_key = k.replace("aif:spec:", "").strip()
    if prop_key:
      unpacked_props[prop_key] = v

  assets_dir = module_dir / "assets"
  payloads_dir = assets_dir / "payloads"
  payloads_dir.mkdir(parents=True, exist_ok=True)

  # Stage original SimReady source USD inside assets/payloads/ without promoting it to engineering geometry
  source_digest = file_digest(source_usd)
  source_copy_name = f"simready_source{source_usd.suffix.lower() or '.usda'}"
  source_copy_path = payloads_dir / source_copy_name
  shutil.copy2(source_usd, source_copy_path)

  root_component = _pascal_case(final_slug)
  sdl_filename = f"{final_slug}.sdl.json"
  sdl_doc = {
    "schema_version": 2,
    "root": root_component,
    "components": {
      root_component: {
        "instances": {},
        "connections": [],
        "nets": {},
        "ports": ports,
        "behavior": {
          "reference": "assets/behavior.json",
          "state": "assumed",
          "source": f"Imported from SimReady USD ({source_usd.name}; uncalibrated reference)",
          "parameters": {
            "dry_mass_kg": {
              "value": mass_kg,
              "unit": "kg",
              "state": "assumed",
              "source": f"SimReady import ({source_usd.name})",
            }
          },
        },
      }
    },
  }

  spec_doc = {
    "schema_version": 1,
    "state": "uncalibrated-reference",
    "source_trust": "external-simready-uncalibrated",
    "calibration_status": "uncalibrated_reference",
    "required_for_strict_signoff": ["engineering_brep", "calibrated_liberty"],
    "vendor": manufacturer,
    "model_number": model_number,
    "ocp_compliance_profile": asset_class,
    "basis": f"External SimReady USD import: {source_usd.name} ({dim_source}); uncalibrated placeholder.",
    "simready_import": {
      "source_file": source_usd.name,
      "source_digest": source_digest,
      "staged_payload": f"./{source_copy_name}",
      "aif_asset_class": asset_class,
      "aif_compliant": inspected["aif_compliant"],
      "dimension_source": dim_source,
      "warnings": warnings,
    },
    "envelope_m": envelope_m,
    "mass_kg": mass_kg,
    "frame": {"origin": "simready-stage-origin", "units": "m", "up_axis": "Z"},
    "interfaces": interfaces,
    "properties": unpacked_props,
    "limitations": (
      "由外部 SimReady USD 自动导入的未标定脚手架（external-simready-uncalibrated）："
      "原厂网格已锁入 visual/promo_mesh 隔离通道，严禁直接进入工程碰撞或 strict-derived 签核；"
      "须补齐或标定 engineering_brep 实体与 .lib 工况曲线后再参与正式综合与签核。"
    ),
  }

  behavior_doc = {
    "schema_version": 1,
    "model": f"{final_slug}-uncalibrated-behavior",
    "state": "uncalibrated-reference",
    "source_trust": "external-simready-uncalibrated",
    "source": f"Imported from SimReady USD ({source_usd.name}); placeholder awaiting calibration.",
  }

  # Write uncalibrated geometry.usda explicitly locked as promo_mesh / engineeringValid=false
  geom_stage = Usd.Stage.CreateInMemory()
  UsdGeom.SetStageMetersPerUnit(geom_stage, 1)
  UsdGeom.SetStageUpAxis(geom_stage, "Z")
  g_root = UsdGeom.Xform.Define(geom_stage, "/Module").GetPrim()
  geom_stage.SetDefaultPrim(g_root)
  g_root.CreateAttribute("texsys:representation", Sdf.ValueTypeNames.Token, custom=True).Set("promo_mesh")
  g_root.CreateAttribute("texsys:engineeringValid", Sdf.ValueTypeNames.Bool, custom=True).Set(False)
  g_root.CreateAttribute("texsys:calibrationStatus", Sdf.ValueTypeNames.Token, custom=True).Set(
    "uncalibrated_reference"
  )
  UsdGeom.Scope.Define(geom_stage, "/Module/Geometry")
  env_cube = UsdGeom.Cube.Define(geom_stage, "/Module/Geometry/UncalibratedEnvelope")
  env_cube.CreateSizeAttr(1.0)
  env_cube.AddTranslateOp().Set(Gf.Vec3d(envelope_m[0] / 2.0, envelope_m[1] / 2.0, envelope_m[2] / 2.0))
  env_cube.AddScaleOp(UsdGeom.XformOp.PrecisionDouble).Set(Gf.Vec3d(*envelope_m))
  UsdGeom.Scope.Define(geom_stage, "/Module/Ports")
  for pname, iface in sorted(interfaces.items()):
    p_xf = UsdGeom.Xform.Define(geom_stage, f"/Module/Ports/{pname}")
    p_xf.AddTranslateOp().Set(Gf.Vec3d(*iface["position_m"]))
    p_xf.GetPrim().CreateAttribute("texsys:normal", Sdf.ValueTypeNames.Double3, custom=True).Set(
      Gf.Vec3d(*iface["normal"])
    )

  name_title = f"{manufacturer} {model_number}"
  import_source_desc = f"External SimReady USD import ({source_usd.name}, uncalibrated-reference)"
  manifest_lines = [
    "schema_version = 1",
    f"name = {_toml_quote(name_title)}",
    'version = "0.1.0-uncalibrated"',
    f"entry = {_toml_quote(sdl_filename)}",
    "",
    "[assets.visual]",
    'kind = "visual"',
    'path = "assets/visual.usda"',
    f"source = {_toml_quote(import_source_desc)}",
    'fidelity = "Imported external SimReady visual shell (locked promo_mesh / engineeringValid=false)"',
    "",
    "[assets.payload_external]",
    'kind = "payload"',
    'path = "assets/payloads/external.usda"',
    f"source = {_toml_quote(import_source_desc)}",
    'fidelity = "External visual payload wrapping imported SimReady USD"',
    "",
    "[assets.payload_source]",
    'kind = "payload"',
    f'path = "assets/payloads/{source_copy_name}"',
    f"source = {_toml_quote(import_source_desc)}",
    'fidelity = "Original unmodified external SimReady USD visual shell"',
    "",
    "[assets.properties_usd]",
    'kind = "properties"',
    f'path = "assets/{final_slug}_Properties.usda"',
    f"source = {_toml_quote(import_source_desc)}",
    'fidelity = "Unidirectional SSOT-derived AIF metadata sublayer"',
    "",
    "[assets.connection_points_usd]",
    'kind = "connection-points"',
    f'path = "assets/{final_slug}_ConnectionPoints.usda"',
    f"source = {_toml_quote(import_source_desc)}",
    'fidelity = "Unidirectional SSOT-derived /Module/ConnectionPoints/* guide prims"',
    "",
    "[assets.geometry]",
    'kind = "geometry"',
    'path = "assets/geometry.usda"',
    f"source = {_toml_quote(import_source_desc)}",
    'fidelity = "Uncalibrated envelope placeholder locked as promo_mesh until B-rep calibration"',
    "",
    "[assets.symbol]",
    'kind = "symbol"',
    'path = "assets/symbol.svg"',
    f"source = {_toml_quote(import_source_desc)}",
    'fidelity = "Unverified imported schematic symbol"',
    "",
    "[assets.specification]",
    'kind = "specification"',
    'path = "assets/specification.json"',
    f"source = {_toml_quote(import_source_desc)}",
    'fidelity = "Uncalibrated imported dimensions, mass, and interface scaffold"',
    "",
    "[assets.behavior]",
    'kind = "behavior"',
    'path = "assets/behavior.json"',
    f"source = {_toml_quote(import_source_desc)}",
    'fidelity = "Uncalibrated behavioral placeholder"',
    "",
  ]
  for pname in sorted(ports):
    manifest_lines.extend([
      f"[port_bindings.{pname}]",
      f"geometry = {_toml_quote(f'/Module/Ports/{pname}')}",
      f"symbol = {_toml_quote(f'port-{pname}')}",
      "",
    ])

  _atomic_write(module_dir / sdl_filename, json.dumps(sdl_doc, ensure_ascii=False, indent=2) + "\n")
  _atomic_write(assets_dir / "specification.json", json.dumps(spec_doc, ensure_ascii=False, indent=2) + "\n")
  _atomic_write(assets_dir / "behavior.json", json.dumps(behavior_doc, ensure_ascii=False, indent=2) + "\n")
  _atomic_write(assets_dir / "geometry.usda", geom_stage.GetRootLayer().ExportToString())
  _atomic_write(assets_dir / "symbol.svg", _minimal_symbol_svg(name_title, ports))
  _atomic_write(module_dir / "module.toml", "\n".join(manifest_lines))

  # Generate SSOT-derived Properties, ConnectionPoints, external payload & visual.usda
  projected = render_pdk_simready_surface(module_dir, include_visual=True)
  for rel, content in projected["files"].items():
    target = module_dir / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(target, content)

  from texsys.pdk import load_pdk_module

  loaded = load_pdk_module(module_dir)
  issues = loaded.strict_qualification_issues()

  return {
    "status": "imported_uncalibrated",
    "slug": final_slug,
    "module_dir": str(module_dir),
    "relative_dir": module_dir.relative_to(resolved_root).as_posix(),
    "source_usd": str(source_usd),
    "source_digest": source_digest,
    "source_trust": loaded.source_trust,
    "strict_qualified": len(issues) == 0,
    "qualification_issues": issues,
    "ports": sorted(ports),
    "envelope_m": envelope_m,
    "mass_kg": mass_kg,
    "warnings": warnings,
    "digests": dict(loaded.digests),
  }


# ---------------------------------------------------------------------------
# 3. Whole-Station SimReady OpenUSD Scene Package Export
# ---------------------------------------------------------------------------


def synthesize_fittings_and_hangers(
  segments: list[dict[str, Any]],
  *,
  hanger_spacing_m: float = 3.0,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
  """Deterministically derive elbows, end flanges, and pipe hangers from 3D pipe segments."""
  elbows: list[dict[str, Any]] = []
  flanges: list[dict[str, Any]] = []
  hangers: list[dict[str, Any]] = []
  grouped: dict[str, list[dict[str, Any]]] = {}

  for idx, seg in enumerate(segments):
    seg_id = str(seg.get("id") or f"pipe_{idx + 1}")
    p0 = [float(v) for v in seg["p0_m"]]
    p1 = [float(v) for v in seg["p1_m"]]
    od_m = float(seg.get("outside_diameter_m") or seg.get("outer_radius_m", 0.05) * 2.0)
    od_m = max(0.02, od_m)
    net_key = str(seg.get("net_id") or seg.get("system") or seg_id.rsplit("/", 1)[0])
    grouped.setdefault(net_key, []).append({"id": seg_id, "p0": p0, "p1": p1, "od_m": od_m, "discipline": seg.get("discipline", "fws")})

    dx, dy, dz = abs(p1[0] - p0[0]), abs(p1[1] - p0[1]), abs(p1[2] - p0[2])
    length = math.sqrt(dx * dx + dy * dy + dz * dz)
    if length < 1e-4:
      continue

    # Terminal flanges on major fluid segments
    for end_name, pt in (("start", p0), ("end", p1)):
      flanges.append({
        "id": f"{seg_id}/flange/{end_name}",
        "kind": "flange",
        "center_m": [round(v, 5) for v in pt],
        "size_m": [round(od_m * 1.45, 4), round(od_m * 1.45, 4), round(max(0.05, od_m * 0.45), 4)],
        "outside_diameter_mm": round(od_m * 1000.0, 2),
        "discipline": str(seg.get("discipline", "fws")),
      })

    # Overhead hangers spaced along non-vertical runs
    horiz_len = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
    if horiz_len >= max(1.0, hanger_spacing_m * 0.5):
      count = max(1, int(math.floor(horiz_len / max(0.5, hanger_spacing_m))))
      for h_idx in range(1, count + 1):
        t = h_idx / (count + 1)
        hx = p0[0] + t * (p1[0] - p0[0])
        hy = p0[1] + t * (p1[1] - p0[1])
        hz = p0[2] + t * (p1[2] - p0[2])
        hangers.append({
          "id": f"{seg_id}/hanger/{h_idx}",
          "kind": "pipe-hanger",
          "center_m": [round(hx, 5), round(hy, 5), round(hz + 0.18, 5)],
          "size_m": [round(max(0.24, od_m * 2.0), 4), 0.08, 0.36],
          "discipline": "support",
        })

  # Elbows at direction-changing junctions inside a net
  for net_key, items in sorted(grouped.items()):
    by_point: dict[tuple[float, float, float], list[tuple[dict[str, Any], tuple[float, float, float]]]] = {}
    for item in items:
      vx = item["p1"][0] - item["p0"][0]
      vy = item["p1"][1] - item["p0"][1]
      vz = item["p1"][2] - item["p0"][2]
      ln = math.sqrt(vx * vx + vy * vy + vz * vz)
      if ln < 1e-5:
        continue
      u = (vx / ln, vy / ln, vz / ln)
      k0 = (round(item["p0"][0], 3), round(item["p0"][1], 3), round(item["p0"][2], 3))
      k1 = (round(item["p1"][0], 3), round(item["p1"][1], 3), round(item["p1"][2], 3))
      by_point.setdefault(k0, []).append((item, u))
      by_point.setdefault(k1, []).append((item, (-u[0], -u[1], -u[2])))

    e_idx = 0
    for pt, attached in sorted(by_point.items()):
      if len(attached) == 2:
        (s_a, u_a), (_s_b, u_b) = attached
        dot = u_a[0] * u_b[0] + u_a[1] * u_b[1] + u_a[2] * u_b[2]
        if abs(dot) < 0.85:
          e_idx += 1
          od = max(s_a["od_m"], 0.08)
          elbows.append({
            "id": f"{net_key}/elbow/{e_idx}",
            "kind": "elbow-90",
            "center_m": [pt[0], pt[1], pt[2]],
            "size_m": [round(od * 1.4, 4), round(od * 1.4, 4), round(od * 1.4, 4)],
            "outside_diameter_mm": round(od * 1000.0, 2),
            "discipline": str(s_a["discipline"]),
          })

  return elbows + flanges, hangers


def _write_box_prim(
  stage: Usd.Stage,
  prim_path: str,
  *,
  origin_m: list[float] | None = None,
  center_m: list[float] | None = None,
  size_m: list[float],
  color: tuple[float, float, float],
  identity: str,
  category: str,
) -> Usd.Prim:
  dx, dy, dz = (max(1e-4, float(v)) for v in size_m)
  if center_m is not None:
    cx, cy, cz = (float(v) for v in center_m)
  elif origin_m is not None:
    ox, oy, oz = (float(v) for v in origin_m)
    cx, cy, cz = ox + dx / 2.0, oy + dy / 2.0, oz + dz / 2.0
  else:
    cx, cy, cz = dx / 2.0, dy / 2.0, dz / 2.0
  cube = UsdGeom.Cube.Define(stage, prim_path)
  cube.CreateSizeAttr(1.0)
  cube.AddTranslateOp().Set(Gf.Vec3d(cx, cy, cz))
  cube.AddScaleOp(UsdGeom.XformOp.PrecisionDouble).Set(Gf.Vec3d(dx, dy, dz))
  cube.CreateDisplayColorAttr([Gf.Vec3f(*color)])
  p = cube.GetPrim()
  p.CreateAttribute("texsys:identity", Sdf.ValueTypeNames.String, custom=True).Set(identity)
  p.CreateAttribute("texsys:category", Sdf.ValueTypeNames.String, custom=True).Set(category)
  return p


def _write_pipe_prim(
  stage: Usd.Stage,
  prim_path: str,
  *,
  p0_m: list[float],
  p1_m: list[float],
  outside_diameter_m: float,
  color: tuple[float, float, float],
  identity: str,
  category: str,
) -> Usd.Prim:
  x0, y0, z0 = (float(v) for v in p0_m)
  x1, y1, z1 = (float(v) for v in p1_m)
  dx, dy, dz = x1 - x0, y1 - y0, z1 - z0
  length = math.sqrt(dx * dx + dy * dy + dz * dz)
  radius = max(0.01, float(outside_diameter_m) / 2.0)
  cx, cy, cz = 0.5 * (x0 + x1), 0.5 * (y0 + y1), 0.5 * (z0 + z1)

  if abs(dx) >= abs(dy) and abs(dx) >= abs(dz):
    axis = "X"
  elif abs(dy) >= abs(dz):
    axis = "Y"
  else:
    axis = "Z"

  cyl = UsdGeom.Cylinder.Define(stage, prim_path)
  cyl.CreateAxisAttr(axis)
  cyl.CreateRadiusAttr(radius)
  cyl.CreateHeightAttr(max(0.02, length))
  cyl.AddTranslateOp().Set(Gf.Vec3d(cx, cy, cz))
  cyl.CreateDisplayColorAttr([Gf.Vec3f(*color)])
  p = cyl.GetPrim()
  p.CreateAttribute("texsys:identity", Sdf.ValueTypeNames.String, custom=True).Set(identity)
  p.CreateAttribute("texsys:category", Sdf.ValueTypeNames.String, custom=True).Set(category)
  return p


def export_simready_scene_bundle(scene_spec: dict[str, Any], output_path: Path) -> dict[str, Any]:
  """Export a compiled whole-station scene package in SimReady OpenUSD format.

  Emits:
  - ``<stem>.usda`` (root assembly with 4 ``visualPurpose`` variants + sublayers + payloads)
  - ``<stem>_Properties.usda`` (``aif:core:*`` and ``aif:spec:*`` SSOT-derived metadata)
  - ``<stem>_ConnectionPoints.usda`` (``purpose = "guide"`` + ``texsys:normal`` ports)
  - ``payloads/external.usda`` (``promo_mesh`` visual shell)
  - ``payloads/internal.usda`` (``engineering_brep`` detailed solids with ``texsys:identity``)
  - ``<stem>.manifest.json`` (component inventory & source provenance digests)
  """
  out_usd = output_path.expanduser().resolve()
  if out_usd.suffix.lower() not in {".usda", ".usd"}:
    raise ValueError(f"SimReady scene output must use .usda or .usd suffix: {output_path}")
  out_dir = out_usd.parent
  payload_dir = out_dir / "payloads"
  payload_dir.mkdir(parents=True, exist_ok=True)
  stem = out_usd.stem

  project_name = str(scene_spec.get("project_name") or stem)
  project_id = str(scene_spec.get("project_id") or stem)
  source_digests = dict(scene_spec.get("source_digests") or {})
  input_digest = canonical_digest(scene_spec)

  shell_elems = list(scene_spec.get("shell_elements") or [])
  equipment = list(scene_spec.get("equipment") or [])
  pipes = list(scene_spec.get("pipes") or [])
  fittings = list(scene_spec.get("fittings") or [])
  busbars = list(scene_spec.get("busbars") or [])
  hangers = list(scene_spec.get("hangers") or [])
  conn_points = list(scene_spec.get("connection_points") or [])

  if not conn_points:
    conn_points.append({
      "id": "site_datum_origin",
      "position_m": [0.0, 0.0, 0.0],
      "normal": [0.0, 0.0, 1.0],
      "connection_type": "datum",
      "identity": "site/datum/origin",
    })

  # Track unique prim names inside each scope
  used_prim_names: set[str] = set()

  def _uniq(scope: str, raw_id: str) -> str:
    base = _safe_usd_prim_name(raw_id, "obj_")
    cand = f"{scope}/{base}"
    idx = 2
    while cand in used_prim_names:
      cand = f"{scope}/{base}_{idx}"
      idx += 1
    used_prim_names.add(cand)
    return cand

  def _populate_scene_prims(stage: Usd.Stage, *, representation: str, engineering_valid: bool) -> list[tuple[str, dict[str, Any]]]:
    root = UsdGeom.Xform.Define(stage, "/World").GetPrim()
    stage.SetDefaultPrim(root)
    root.CreateAttribute("texsys:representation", Sdf.ValueTypeNames.Token, custom=True).Set(representation)
    root.CreateAttribute("texsys:engineeringValid", Sdf.ValueTypeNames.Bool, custom=True).Set(engineering_valid)
    root.CreateAttribute("texsys:projectionSource", Sdf.ValueTypeNames.String, custom=True).Set("ssot-derived")
    root.CreateAttribute("texsys:sourceDigest", Sdf.ValueTypeNames.String, custom=True).Set(input_digest)

    for scope_name in ("Shell", "Equipment", "Piping", "Fittings", "Busways", "Supports"):
      UsdGeom.Scope.Define(stage, f"/World/{scope_name}")

    entries: list[tuple[str, dict[str, Any]]] = []

    for row in shell_elems:
      ppath = _uniq("/World/Shell", str(row["id"]))
      p = _write_box_prim(
        stage,
        ppath,
        origin_m=row.get("origin_m"),
        center_m=row.get("center_m"),
        size_m=row["size_m"],
        color=tuple(row.get("color") or (0.58, 0.60, 0.64)),
        identity=str(row.get("identity") or row["id"]),
        category=str(row.get("category") or "shell"),
      )
      entries.append((ppath, {**row, "prim": p, "asset_class": "AIDC-Shell-Structure"}))

    for row in equipment:
      ppath = _uniq("/World/Equipment", str(row["id"]))
      p = _write_box_prim(
        stage,
        ppath,
        origin_m=row.get("origin_m"),
        center_m=row.get("center_m"),
        size_m=row["size_m"],
        color=tuple(row.get("color") or (0.14, 0.56, 0.78)),
        identity=str(row.get("identity") or row["id"]),
        category=str(row.get("category") or "equipment"),
      )
      entries.append((ppath, {**row, "prim": p, "asset_class": str(row.get("asset_class") or "AIDC-Equipment")}))

    for row in pipes:
      ppath = _uniq("/World/Piping", str(row["id"]))
      od = float(row.get("outside_diameter_m") or 0.1)
      p = _write_pipe_prim(
        stage,
        ppath,
        p0_m=row["p0_m"],
        p1_m=row["p1_m"],
        outside_diameter_m=od,
        color=tuple(row.get("color") or ((0.20, 0.72, 0.96) if "sup" in str(row.get("leg", "")).lower() else (0.90, 0.36, 0.32))),
        identity=str(row.get("identity") or row["id"]),
        category=str(row.get("category") or "pipe"),
      )
      ln = math.dist(row["p0_m"], row["p1_m"])
      bbox_sz = [
        max(od, abs(row["p1_m"][0] - row["p0_m"][0])),
        max(od, abs(row["p1_m"][1] - row["p0_m"][1])),
        max(od, abs(row["p1_m"][2] - row["p0_m"][2])),
      ]
      entries.append((ppath, {**row, "size_m": bbox_sz, "length_m": round(ln, 4), "prim": p, "asset_class": "AIDC-Piping-Segment"}))

    for row in fittings:
      ppath = _uniq("/World/Fittings", str(row["id"]))
      p = _write_box_prim(
        stage,
        ppath,
        origin_m=row.get("origin_m"),
        center_m=row.get("center_m"),
        size_m=row["size_m"],
        color=tuple(row.get("color") or (0.76, 0.68, 0.32)),
        identity=str(row.get("identity") or row["id"]),
        category=str(row.get("kind") or "fitting"),
      )
      entries.append((ppath, {**row, "prim": p, "asset_class": "AIDC-Piping-Fitting"}))

    for row in busbars:
      ppath = _uniq("/World/Busways", str(row["id"]))
      if "p0_m" in row and "p1_m" in row:
        p = _write_pipe_prim(
          stage,
          ppath,
          p0_m=row["p0_m"],
          p1_m=row["p1_m"],
          outside_diameter_m=float(row.get("outside_diameter_m") or 0.16),
          color=tuple(row.get("color") or (0.94, 0.72, 0.22)),
          identity=str(row.get("identity") or row["id"]),
          category="busway",
        )
        bbox_sz = [
          max(0.16, abs(row["p1_m"][0] - row["p0_m"][0])),
          max(0.16, abs(row["p1_m"][1] - row["p0_m"][1])),
          max(0.16, abs(row["p1_m"][2] - row["p0_m"][2])),
        ]
        entries.append((ppath, {**row, "size_m": bbox_sz, "prim": p, "asset_class": "AIDC-Power-Busway"}))
      else:
        p = _write_box_prim(
          stage,
          ppath,
          origin_m=row.get("origin_m"),
          center_m=row.get("center_m"),
          size_m=row["size_m"],
          color=tuple(row.get("color") or (0.94, 0.72, 0.22)),
          identity=str(row.get("identity") or row["id"]),
          category="busway",
        )
        entries.append((ppath, {**row, "prim": p, "asset_class": "AIDC-Power-Busway"}))

    for row in hangers:
      ppath = _uniq("/World/Supports", str(row["id"]))
      p = _write_box_prim(
        stage,
        ppath,
        origin_m=row.get("origin_m"),
        center_m=row.get("center_m"),
        size_m=row["size_m"],
        color=tuple(row.get("color") or (0.50, 0.54, 0.60)),
        identity=str(row.get("identity") or row["id"]),
        category=str(row.get("kind") or "pipe-hanger"),
      )
      entries.append((ppath, {**row, "prim": p, "asset_class": "AIDC-Support-Hanger"}))

    return entries

  # Build internal.usda (engineering_brep, engineeringValid=true) and external.usda (promo_mesh, false)
  int_stage = Usd.Stage.CreateInMemory()
  UsdGeom.SetStageMetersPerUnit(int_stage, 1)
  UsdGeom.SetStageUpAxis(int_stage, "Z")
  int_entries = _populate_scene_prims(int_stage, representation="engineering_brep", engineering_valid=True)
  internal_path = payload_dir / "internal.usda"
  _atomic_write(internal_path, int_stage.GetRootLayer().ExportToString())

  used_prim_names.clear()
  ext_stage = Usd.Stage.CreateInMemory()
  UsdGeom.SetStageMetersPerUnit(ext_stage, 1)
  UsdGeom.SetStageUpAxis(ext_stage, "Z")
  _populate_scene_prims(ext_stage, representation="promo_mesh", engineering_valid=False)
  external_path = payload_dir / "external.usda"
  _atomic_write(external_path, ext_stage.GetRootLayer().ExportToString())

  # Compute whole-station envelope and mass
  all_boxes = [row.get("size_m") for row in (shell_elems + equipment) if isinstance(row.get("size_m"), list)]
  station_dims_m = [
    round(max((float(b[i]) for b in all_boxes), default=10.0), 3) for i in range(3)
  ]
  total_weight_kg = sum(float(row.get("weight_kg") or 0.0) for row in (shell_elems + equipment + pipes + busbars + hangers))

  # Build <stem>_Properties.usda
  prop_stage = Usd.Stage.CreateInMemory()
  UsdGeom.SetStageMetersPerUnit(prop_stage, 1)
  UsdGeom.SetStageUpAxis(prop_stage, "Z")
  p_world = UsdGeom.Xform.Define(prop_stage, "/World").GetPrim()
  prop_stage.SetDefaultPrim(p_world)
  p_world.CreateAttribute("texsys:projectionSource", Sdf.ValueTypeNames.String, custom=True).Set("ssot-derived")
  p_world.CreateAttribute("texsys:sourceDigest", Sdf.ValueTypeNames.String, custom=True).Set(input_digest)
  p_world.CreateAttribute("aif:core:manufacturer", Sdf.ValueTypeNames.String, custom=True).Set("TexSys-SysDA")
  p_world.CreateAttribute("aif:core:modelNumber", Sdf.ValueTypeNames.String, custom=True).Set(project_name)
  p_world.CreateAttribute("aif:core:assetClass", Sdf.ValueTypeNames.String, custom=True).Set("AIDC-WholeStation-Scene")
  p_world.CreateAttribute("aif:core:assetVersion", Sdf.ValueTypeNames.String, custom=True).Set("1.0.0")
  p_world.CreateAttribute("aif:core:overallGeometryDimensions", Sdf.ValueTypeNames.Float3, custom=True).Set(
    Gf.Vec3f(station_dims_m[0] * 1000.0, station_dims_m[1] * 1000.0, station_dims_m[2] * 1000.0)
  )
  p_world.CreateAttribute("aif:core:weight", Sdf.ValueTypeNames.Float, custom=True).Set(float(max(1.0, total_weight_kg)))
  p_world.CreateAttribute("aif:spec:projectId", Sdf.ValueTypeNames.String, custom=True).Set(project_id)
  p_world.CreateAttribute("aif:spec:entityCount", Sdf.ValueTypeNames.Int, custom=True).Set(len(int_entries))

  for ppath, meta in int_entries:
    over = prop_stage.OverridePrim(ppath)
    _set_aif_attr(over, "texsys:identity", str(meta.get("identity") or meta["id"]))
    _set_aif_attr(over, "aif:core:manufacturer", str(meta.get("manufacturer") or meta.get("vendor") or "TexSys-Derived"))
    _set_aif_attr(over, "aif:core:modelNumber", str(meta.get("model_number") or meta.get("family") or meta["id"]))
    _set_aif_attr(over, "aif:core:assetClass", str(meta["asset_class"]))
    if isinstance(meta.get("size_m"), list) and len(meta["size_m"]) == 3:
      sz = meta["size_m"]
      over.CreateAttribute("aif:core:overallGeometryDimensions", Sdf.ValueTypeNames.Float3, custom=True).Set(
        Gf.Vec3f(float(sz[0]) * 1000.0, float(sz[1]) * 1000.0, float(sz[2]) * 1000.0)
      )
    if meta.get("weight_kg") is not None:
      _set_aif_attr(over, "aif:core:weight", float(meta["weight_kg"]))
    for spec_key in ("discipline", "family", "module", "zone", "outside_diameter_mm", "length_m", "kind"):
      if meta.get(spec_key) is not None:
        _set_aif_attr(over, f"aif:spec:{_camel_key(spec_key)}", meta[spec_key])
    if meta.get("source_file"):
      _set_aif_attr(over, "aif:spec:sourceFile", str(meta["source_file"]))
    if meta.get("source_digest"):
      _set_aif_attr(over, "aif:spec:sourceDigest", str(meta["source_digest"]))

  prop_path = out_dir / f"{stem}_Properties.usda"
  _atomic_write(prop_path, prop_stage.GetRootLayer().ExportToString())

  # Build <stem>_ConnectionPoints.usda
  cp_stage = Usd.Stage.CreateInMemory()
  UsdGeom.SetStageMetersPerUnit(cp_stage, 1)
  UsdGeom.SetStageUpAxis(cp_stage, "Z")
  cp_world = UsdGeom.Xform.Define(cp_stage, "/World").GetPrim()
  cp_stage.SetDefaultPrim(cp_world)
  cp_world.CreateAttribute("texsys:projectionSource", Sdf.ValueTypeNames.String, custom=True).Set("ssot-derived")
  cp_world.CreateAttribute("texsys:sourceDigest", Sdf.ValueTypeNames.String, custom=True).Set(input_digest)
  UsdGeom.Scope.Define(cp_stage, "/World/ConnectionPoints")
  used_cp: set[str] = set()
  for idx, cp in enumerate(conn_points):
    cname = _safe_usd_prim_name(str(cp.get("id") or f"cp_{idx + 1}"), "cp_")
    base = cname
    suf = 2
    while cname in used_cp:
      cname = f"{base}_{suf}"
      suf += 1
    used_cp.add(cname)
    xf = UsdGeom.Xform.Define(cp_stage, f"/World/ConnectionPoints/{cname}")
    xf.CreatePurposeAttr(UsdGeom.Tokens.guide)
    pos = cp.get("position_m") or [0.0, 0.0, 0.0]
    xf.AddTranslateOp().Set(Gf.Vec3d(float(pos[0]), float(pos[1]), float(pos[2])))
    p = xf.GetPrim()
    norm = cp.get("normal") or [0.0, 0.0, 1.0]
    p.CreateAttribute("texsys:normal", Sdf.ValueTypeNames.Double3, custom=True).Set(
      Gf.Vec3d(float(norm[0]), float(norm[1]), float(norm[2]))
    )
    p.CreateAttribute("aif:connectionType", Sdf.ValueTypeNames.String, custom=True).Set(
      str(cp.get("connection_type") or "interface")
    )
    p.CreateAttribute("texsys:identity", Sdf.ValueTypeNames.String, custom=True).Set(
      str(cp.get("identity") or cp.get("id") or cname)
    )

  cp_path = out_dir / f"{stem}_ConnectionPoints.usda"
  _atomic_write(cp_path, cp_stage.GetRootLayer().ExportToString())

  # Build root <stem>.usda (sublayers + visual external payload + 4 visualPurpose variants)
  root_stage = Usd.Stage.CreateInMemory()
  UsdGeom.SetStageMetersPerUnit(root_stage, 1)
  UsdGeom.SetStageUpAxis(root_stage, "Z")
  w_prim = UsdGeom.Xform.Define(root_stage, "/World").GetPrim()
  root_stage.SetDefaultPrim(w_prim)
  w_prim.CreateAttribute("texsys:representation", Sdf.ValueTypeNames.Token, custom=True).Set("promo_mesh")
  w_prim.CreateAttribute("texsys:engineeringValid", Sdf.ValueTypeNames.Bool, custom=True).Set(False)
  w_prim.CreateAttribute("texsys:projectionSource", Sdf.ValueTypeNames.String, custom=True).Set("ssot-derived")
  w_prim.CreateAttribute("texsys:sourceDigest", Sdf.ValueTypeNames.String, custom=True).Set(input_digest)
  vset = w_prim.GetVariantSets().AddVariantSet("visualPurpose")
  for vname in ("context", "callout", "walkthrough", "hero_render"):
    vset.AddVariant(vname)
    vset.SetVariantSelection(vname)
    with vset.GetVariantEditContext():
      w_prim.CreateAttribute("texsys:activeVisualPurpose", Sdf.ValueTypeNames.String, custom=True).Set(vname)
  vset.SetVariantSelection("walkthrough")

  root_layer = Sdf.Layer.CreateAnonymous(".usda")
  root_layer.ImportFromString(root_stage.GetRootLayer().ExportToString())
  root_layer.subLayerPaths = [f"./{stem}_Properties.usda", f"./{stem}_ConnectionPoints.usda"]
  world_spec = root_layer.GetPrimAtPath("/World")
  world_spec.payloadList.Add(Sdf.Payload("./payloads/external.usda", "/World"))
  _atomic_write(out_usd, root_layer.ExportToString())

  opened = Usd.Stage.Open(str(out_usd))
  comp_errors = [str(err) for err in opened.GetCompositionErrors()]
  inspected = inspect_simready_usd(out_usd)

  counts = {
    "shell": len(shell_elems),
    "equipment": len(equipment),
    "pipes": len(pipes),
    "elbows": sum(1 for row in fittings if "elbow" in str(row.get("kind", "")).lower()),
    "flanges": sum(1 for row in fittings if "flange" in str(row.get("kind", "")).lower()),
    "fittings_total": len(fittings),
    "busbars": len(busbars),
    "hangers": len(hangers),
    "connection_points": len(conn_points),
  }

  manifest = {
    "schema_version": 1,
    "kind": "simready-scene-manifest",
    "status": "pass" if inspected["aif_compliant"] and not comp_errors else "fail",
    "aif_compliant": inspected["aif_compliant"],
    "composition_errors": comp_errors,
    "project_name": project_name,
    "project_id": project_id,
    "input_digest": input_digest,
    "usd_digest": file_digest(out_usd),
    "source_digests": source_digests,
    "counts": counts,
    "artifacts": {
      "root_usd": out_usd.name,
      "properties_usd": prop_path.name,
      "connection_points_usd": cp_path.name,
      "external_payload_usd": f"payloads/{external_path.name}",
      "internal_payload_usd": f"payloads/{internal_path.name}",
    },
    "engineering_acceptance": "not-assessed",
    "limitations": [
      "Derived digital-twin / rendering export projected from TexSys SSOT models.",
      "Root assembly activates payloads/external.usda (promo_mesh); engineering geometry resides in payloads/internal.usda.",
      "Does not substitute for strict-derived signoff or structural/hydraulic approval.",
    ],
  }
  manifest_path = out_usd.with_suffix(".manifest.json")
  write_json(manifest_path, manifest)

  return {
    **manifest,
    "output_usd": str(out_usd),
    "manifest_path": str(manifest_path),
    "issues": inspected["issues"] + comp_errors,
  }


def export_project_to_simready(
  source_path: Path,
  output_dir: Path,
  *,
  shell_project: Path | None = None,
  scene_name: str = "station",
) -> dict[str, Any]:
  """Export a compiled SysDA routing output, Shell study, or reference build into a SimReady USD scene."""
  src = source_path.expanduser().resolve()
  out_root = output_dir.expanduser().resolve()
  out_root.mkdir(parents=True, exist_ok=True)
  out_usd = out_root / f"{scene_name}.usda"

  shell_elems: list[dict[str, Any]] = []
  equipment: list[dict[str, Any]] = []
  pipes: list[dict[str, Any]] = []
  busbars: list[dict[str, Any]] = []
  conn_points: list[dict[str, Any]] = []
  source_digests: dict[str, str] = {}

  # Optional companion Shell study
  shell_study_path: Path | None = None
  if shell_project is not None:
    sp = shell_project.expanduser().resolve()
    cand = sp / "src" / "shell.study.json" if sp.is_dir() else sp
    if cand.is_file():
      shell_study_path = cand
  elif (src / "src" / "shell.study.json").is_file():
    shell_study_path = src / "src" / "shell.study.json"

  if shell_study_path is not None:
    study = _load_json(shell_study_path.read_text(encoding="utf-8"))
    source_digests["shell_study"] = file_digest(shell_study_path)
    shell_entities = (study.get("geometry_layout") or {}).get("entities") or study.get("entities") or []
    for ent in shell_entities:
      eid = str(ent["id"])
      ox, oy, oz = (float(v) for v in ent["origin_m"])
      dx, dy, dz = (float(v) for v in ent["size_m"])
      shell_elems.append({
        "id": eid,
        "identity": f"shell/{eid}",
        "origin_m": [ox, oy, oz],
        "size_m": [dx, dy, dz],
        "category": str(ent.get("shell_category") or "shell"),
        "module": str(ent.get("module") or ""),
        "zone": str(ent.get("zone") or ""),
        "source_file": shell_study_path.name,
        "source_digest": source_digests["shell_study"],
      })
      conn_points.append({
        "id": f"shell_{eid}_top",
        "position_m": [round(ox + dx / 2.0, 5), round(oy + dy / 2.0, 5), round(oz + dz, 5)],
        "normal": [0.0, 0.0, 1.0],
        "connection_type": "structural-bearing",
        "identity": f"shell/{eid}/top",
      })
    for eq in study.get("mounted_simready_equipment") or []:
      usd_file = (shell_study_path.parent.parent / str(eq["usd_path"])).resolve()
      if usd_file.is_file():
        fp = extract_simready_equipment_footprint(usd_file)
        if fp.get("status") == "pass":
          ox, oy = (float(eq["origin_xy_m"][0]), float(eq["origin_xy_m"][1]))
          oz = float(eq.get("z_m", 0.6))
          equipment.append({
            "id": str(eq["id"]),
            "identity": f"mounted/{eq['id']}",
            "origin_m": [ox, oy, oz],
            "size_m": fp["size_m"],
            "weight_kg": fp["weight_kg"],
            "manufacturer": fp.get("manufacturer"),
            "model_number": fp.get("model_number"),
            "category": "mounted-simready-equipment",
          })
          for cp in fp.get("connection_points") or []:
            cpos = cp.get("position_m") or [0.0, 0.0, 0.0]
            conn_points.append({
              "id": f"{eq['id']}_{cp['name']}",
              "position_m": [round(ox + cpos[0], 5), round(oy + cpos[1], 5), round(oz + cpos[2], 5)],
              "normal": cp.get("normal") or [0.0, 0.0, 1.0],
              "connection_type": cp.get("connection_type") or "equipment-port",
              "identity": f"mounted/{eq['id']}/{cp['name']}",
            })

  # Case A: SysDA recommended-routing.json output
  routing_file = src if src.is_file() and src.name.endswith(".json") else (src / "recommended-routing.json")
  if routing_file.is_file():
    routing = _load_json(routing_file.read_text(encoding="utf-8"))
    source_digests["recommended_routing"] = file_digest(routing_file)
    for obs in routing.get("obstacles") or []:
      oid = str(obs["obstacle_id"])
      sx = float(obs["x_max"]) - float(obs["x_min"])
      sy = float(obs["y_max"]) - float(obs["y_min"])
      sz = float(obs["height_m"])
      shell_elems.append({
        "id": oid,
        "identity": f"shell/obstacle/{oid}",
        "origin_m": [float(obs["x_min"]), float(obs["y_min"]), 0.0],
        "size_m": [sx, sy, sz],
        "category": str(obs.get("kind") or "structural-obstacle"),
        "source_file": routing_file.name,
        "source_digest": source_digests["recommended_routing"],
      })
    for u in routing.get("units") or []:
      uid = str(u["unit_id"])
      w, d, h = float(u["width_m"]), float(u["depth_m"]), float(u["height_m"])
      ox, oy = float(u["cx"]) - w / 2.0, float(u["cy"]) - d / 2.0
      equipment.append({
        "id": uid,
        "identity": f"asset/{uid}",
        "origin_m": [ox, oy, 0.0],
        "size_m": [w, d, h],
        "category": str(u.get("kind") or "equipment"),
        "weight_kg": 1500.0,
        "source_file": routing_file.name,
        "source_digest": source_digests["recommended_routing"],
      })
      conn_points.append({
        "id": f"{uid}_top_tie_in",
        "position_m": [round(float(u["cx"]), 5), round(float(u["cy"]), 5), round(h, 5)],
        "normal": [0.0, 0.0, 1.0],
        "connection_type": "tcs-or-power-tie-in",
        "identity": f"asset/{uid}/top_tie_in",
      })
    for route in routing.get("routes") or []:
      net_id = str(route["net_id"])
      disc = str(route.get("discipline") or "tcs")
      wps = route.get("waypoints_3d") or []
      for idx in range(len(wps) - 1):
        p0, p1 = [float(v) for v in wps[idx]], [float(v) for v in wps[idx + 1]]
        if math.dist(p0, p1) < 1e-4:
          continue
        seg = {
          "id": f"{net_id}/seg_{idx + 1}",
          "identity": f"{disc}/{net_id}/seg_{idx + 1}",
          "net_id": net_id,
          "p0_m": p0,
          "p1_m": p1,
          "outside_diameter_m": 0.14 if disc == "tcs" else 0.18,
          "outside_diameter_mm": 140.0 if disc == "tcs" else 180.0,
          "discipline": disc,
          "leg": "supply" if "SUP" in net_id else "return",
          "source_file": routing_file.name,
          "source_digest": source_digests["recommended_routing"],
        }
        if disc == "busway":
          busbars.append(seg)
        else:
          pipes.append(seg)

  # Case B: Compiled datacenter-reference build directory
  models_dir = src / "build" / "models" if (src / "build" / "models").is_dir() else (src / "models" if (src / "models").is_dir() else None)
  if models_dir is not None and (models_dir / "layout.json").is_file() and (models_dir / "fws-network.json").is_file():
    layout_doc = _load_json((models_dir / "layout.json").read_text(encoding="utf-8"))
    fws_doc = _load_json((models_dir / "fws-network.json").read_text(encoding="utf-8"))
    source_digests["layout"] = file_digest(models_dir / "layout.json")
    source_digests["fws_network"] = file_digest(models_dir / "fws-network.json")
    for k, row in sorted((layout_doc.get("objects") or {}).items()):
      mn, mx = row["minimum_m"], row["maximum_m"]
      sz = [round(mx[i] - mn[i], 5) for i in range(3)]
      mod_slug = Path(str(row.get("module") or "")).parent.name
      entry = {
        "id": k,
        "identity": f"asset/{k}",
        "origin_m": mn,
        "size_m": sz,
        "zone": row.get("zone"),
        "discipline": row.get("discipline"),
        "module": row.get("module"),
        "category": mod_slug or "equipment",
        "source_file": "layout.json",
        "source_digest": source_digests["layout"],
      }
      if "busway" in mod_slug:
        busbars.append(entry)
      elif "steel-frame" in mod_slug:
        shell_elems.append(entry)
      else:
        equipment.append(entry)
    nodes = fws_doc.get("nodes") or {}
    for k, seg in sorted((fws_doc.get("segments") or {}).items()):
      pts = seg.get("points_m")
      p0 = pts[0] if isinstance(pts, list) and len(pts) == 2 else nodes[seg["from"]]
      p1 = pts[1] if isinstance(pts, list) and len(pts) == 2 else nodes[seg["to"]]
      hyd_sec = seg.get("hydraulic_section") if isinstance(seg.get("hydraulic_section"), dict) else {}
      od = float(seg.get("outside_diameter_m") or hyd_sec.get("outside_m") or 0.168)
      pipes.append({
        "id": f"fws_pipe_{k}",
        "identity": f"fws/pipe/{k}",
        "net_id": f"FWS-{seg.get('leg', 'main')}",
        "p0_m": p0,
        "p1_m": p1,
        "outside_diameter_m": od,
        "outside_diameter_mm": round(od * 1000.0, 2),
        "discipline": "fws",
        "leg": seg.get("leg", "supply"),
        "source_file": "fws-network.json",
        "source_digest": source_digests["fws_network"],
      })

  fittings, hangers = synthesize_fittings_and_hangers(pipes)
  scene_spec = {
    "project_name": src.name,
    "project_id": src.name,
    "source_digests": source_digests,
    "shell_elements": shell_elems,
    "equipment": equipment,
    "pipes": pipes,
    "fittings": fittings,
    "busbars": busbars,
    "hangers": hangers,
    "connection_points": conn_points,
  }
  return export_simready_scene_bundle(scene_spec, out_usd)
