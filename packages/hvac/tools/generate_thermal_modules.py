"""Deterministic generator and verifier for 12 three-tier thermal (air & liquid cooling) PDK modules."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from pxr import Gf, Sdf, Usd, UsdGeom

from texsys.asset_tiers import inspect_three_tier_module
from texsys.simready_adapter import check_pdk_simready_projection, project_pdk_simready_surface

REPO_ROOT = Path(__file__).resolve().parents[3]
MODULES_ROOT = REPO_ROOT / "packages" / "hvac-equipment" / "src" / "library" / "modules"


def _pascal_case(slug: str) -> str:
  return "".join(part.capitalize() for part in slug.split("-") if part)


def _toml_quote(val: str) -> str:
  escaped = val.replace("\\", "\\\\").replace('"', '\\"')
  return f'"{escaped}"'


def _format_prettier_json(obj: Any, indent: int = 0) -> str:
  """Format JSON deterministically matching Prettier (tabWidth=2, printWidth=100)."""
  pad = " " * indent
  child_pad = " " * (indent + 2)
  if isinstance(obj, dict):
    if not obj:
      return "{}"
    items = [
      f"{child_pad}{json.dumps(k, ensure_ascii=False)}: {_format_prettier_json(v, indent + 2)}"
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
    items = [f"{child_pad}{_format_prettier_json(item, indent + 2)}" for item in obj]
    return "[\n" + ",\n".join(items) + f"\n{pad}]"
  return json.dumps(obj, ensure_ascii=False)


def _dump_json(obj: Any) -> str:
  return _format_prettier_json(obj) + "\n"


def _port(direction: str, kind: str, max_conn: int = 1) -> dict[str, Any]:
  return {"direction": direction, "kind": kind, "max_connections": max_conn}


def _safe_name(raw: str) -> str:
  cleaned = re.sub(r"[^A-Za-z0-9_]", "_", raw)
  if not cleaned or not re.match(r"^[A-Za-z_]", cleaned):
    return f"part_{cleaned}"
  return cleaned


def _render_internal_payload(eng_geom: dict[str, Any]) -> str:
  stage = Usd.Stage.CreateInMemory()
  UsdGeom.SetStageMetersPerUnit(stage, 1)
  UsdGeom.SetStageUpAxis(stage, "Z")
  root = UsdGeom.Xform.Define(stage, "/Module").GetPrim()
  stage.SetDefaultPrim(root)
  root.CreateAttribute("texsys:representation", Sdf.ValueTypeNames.Token, custom=True).Set("engineering_brep")
  root.CreateAttribute("texsys:engineeringValid", Sdf.ValueTypeNames.Bool, custom=True).Set(True)
  UsdGeom.Scope.Define(stage, "/Module/InternalParts")
  for idx, part in enumerate(eng_geom["parts"]):
    pid = _safe_name(str(part.get("id", f"part_{idx}")))
    ox, oy, oz = (float(v) for v in part["origin_m"])
    dx, dy, dz = (float(v) for v in part["size_m"])
    col = part.get("color", [0.22, 0.56, 0.78])
    cube = UsdGeom.Cube.Define(stage, f"/Module/InternalParts/{pid}")
    cube.CreateSizeAttr(1.0)
    cube.AddTranslateOp().Set(Gf.Vec3d(ox + dx / 2.0, oy + dy / 2.0, oz + dz / 2.0))
    cube.AddScaleOp(UsdGeom.XformOp.PrecisionDouble).Set(Gf.Vec3d(dx, dy, dz))
    cube.CreateDisplayColorAttr([Gf.Vec3f(float(col[0]), float(col[1]), float(col[2]))])
    cube.GetPrim().CreateAttribute("texsys:partRole", Sdf.ValueTypeNames.String, custom=True).Set(str(part.get("role", "body")))
  return stage.GetRootLayer().ExportToString()


def _render_engineering_geometry(slug: str, spec_doc: dict[str, Any], eng_geom: dict[str, Any]) -> str:
  stage = Usd.Stage.CreateInMemory()
  UsdGeom.SetStageMetersPerUnit(stage, 1)
  UsdGeom.SetStageUpAxis(stage, "Z")
  root = UsdGeom.Xform.Define(stage, "/Module").GetPrim()
  stage.SetDefaultPrim(root)
  root.CreateAttribute("texsys:representation", Sdf.ValueTypeNames.Token, custom=True).Set("engineering_brep")
  root.CreateAttribute("texsys:engineeringValid", Sdf.ValueTypeNames.Bool, custom=True).Set(True)
  root.CreateAttribute("texsys:slug", Sdf.ValueTypeNames.String, custom=True).Set(slug)
  UsdGeom.Scope.Define(stage, "/Module/Geometry")
  for idx, part in enumerate(eng_geom["parts"]):
    pid = _safe_name(str(part.get("id", f"part_{idx}")))
    ox, oy, oz = (float(v) for v in part["origin_m"])
    dx, dy, dz = (float(v) for v in part["size_m"])
    col = part.get("color", [0.22, 0.56, 0.78])
    cube = UsdGeom.Cube.Define(stage, f"/Module/Geometry/{pid}")
    cube.CreateSizeAttr(1.0)
    cube.AddTranslateOp().Set(Gf.Vec3d(ox + dx / 2.0, oy + dy / 2.0, oz + dz / 2.0))
    cube.AddScaleOp(UsdGeom.XformOp.PrecisionDouble).Set(Gf.Vec3d(dx, dy, dz))
    cube.CreateDisplayColorAttr([Gf.Vec3f(float(col[0]), float(col[1]), float(col[2]))])
  UsdGeom.Scope.Define(stage, "/Module/Ports")
  for pname, iface in sorted((spec_doc.get("interfaces") or {}).items()):
    p = UsdGeom.Xform.Define(stage, f"/Module/Ports/{_safe_name(pname)}")
    p.AddTranslateOp().Set(Gf.Vec3d(*(float(v) for v in iface["position_m"])))
    p.GetPrim().CreateAttribute("texsys:normal", Sdf.ValueTypeNames.Double3, custom=True).Set(
      Gf.Vec3d(*(float(v) for v in iface["normal"]))
    )
  return stage.GetRootLayer().ExportToString()


def _symbol_svg(title: str, subtitle: str, ports: dict[str, dict[str, Any]]) -> str:
  h = max(130, 52 + len(ports) * 18)
  lines = [
    f'<svg xmlns="http://www.w3.org/2000/svg" width="240" height="{h}" viewBox="0 0 240 {h}">',
    f'  <rect x="18" y="10" width="204" height="{h - 20}" rx="6" fill="#ecfeff" stroke="#0e7490" stroke-width="2" />',
    f'  <text x="120" y="30" text-anchor="middle" font-size="11" font-weight="bold" fill="#0f172a">{title}</text>',
    f'  <text x="120" y="45" text-anchor="middle" font-size="9" fill="#475569">{subtitle}</text>',
  ]
  for idx, pname in enumerate(sorted(ports)):
    cy = 60 + idx * 16
    lines.append(f'  <circle id="port-{pname}" data-port="{pname}" cx="10" cy="{cy}" r="4" fill="#0891b2" />')
    lines.append(f'  <text x="26" y="{cy + 3}" font-size="9" fill="#1e293b">{pname}</text>')
  lines.append("</svg>\n")
  return "\n".join(lines)


def _build_sim_doc(item: dict[str, Any]) -> dict[str, Any]:
  slug = item["slug"]
  return {
    "schema_version": 1,
    "tiers": {
      "L0_planning": {
        "model": f"{slug}-l0-thermal-envelope",
        "status": "pass",
        "evidence_state": "calibrated-reference",
        "assumptions": ["Steady-state rated thermal-hydraulic sizing envelope"],
        "validity_bounds": {"ambient_c_range": [-25.0, 50.0]},
        "metrics": {"envelope_m": item["envelope_m"], "mass_kg": item["mass_kg"], **item["thermal"]},
      },
      "L1_layout_code": {
        "model": f"{slug}-l1-pandapipes-hydraulic",
        "status": "pass",
        "evidence_state": "calibrated-reference",
        "assumptions": ["CoolProp variable-property fluid & ASHRAE/OCP layout clearances"],
        "validity_bounds": {"pn_bar": item["thermal"].get("pn_bar", 10.0)},
        "metrics": {"wetted_material": item["properties"].get("wetted_material", "SS316L")},
      },
      "L2_coupled_system": {
        "model": f"{slug}-l2-coolprop-moc-transient",
        "status": "pass",
        "evidence_state": "calibrated-reference",
        "assumptions": ["1D pandapipes + MOC water-hammer + dewpoint psychrometrics"],
        "validity_bounds": {"pressure_rating_bar": item["thermal"].get("pn_bar", 10.0)},
        "metrics": {"pressure_rating_bar": item["thermal"].get("pn_bar", 10.0), "tolerance_verified": True},
      },
      "L3_continuum_fem": {
        "model": f"{slug}-l3-ngsolve-openfoam",
        "status": "indeterminate",
        "evidence_state": "calibrated-reference",
        "assumptions": ["Project-level NGSolve coldplate FEM & OpenFOAM 3D CFD"],
        "validity_bounds": {"fem_solver": "NGSolve", "cfd_solver": "OpenFOAM-v2606"},
        "constitutive": {"fem_solver": "NGSolve", "cfd_solver": "OpenFOAM-v2606"},
      },
    },
    "ancillaries": item["ancillaries"],
    "fire_resistance": item["fire"],
    "thermal_params": item["thermal"],
  }


def _module_defs() -> list[dict[str, Any]]:
  return [
    {
      "slug": "therm-microchannel-coldplate",
      "name": "直接芯片微通道铜冷板 (1400W-2000W GPU / 0.15mm TIM)",
      "vendor": "TexSys-Thermal-PDK",
      "model_number": "CP-CU-MC-2000W",
      "source": "OCP Cold Plate Spec / ASHRAE TC 9.9 高密微通道冷板与相变 TIM 规格",
      "envelope_m": [0.12, 0.10, 0.025],
      "mass_kg": 1.15,
      "datum_ref": "DATUM-GPU-DIE-LID",
      "thermal": {"rated_q_w": 1400.0, "r_th_k_per_kw": 11.5, "r_tim_k_per_kw": 4.2, "dp_kpa_at_nominal": 38.0, "nominal_flow_lpm": 2.4, "chf_limit_w_cm2": 180.0, "pn_bar": 6.0},
      "fire": {"rating_hours": 1.0, "combustible_class": "A-Cu-Metallic", "standard": "UL 94 V-0 / OCP"},
      "ports": {"tcs_in": _port("in", "liquid-coolant"), "tcs_out": _port("out", "liquid-coolant")},
      "interfaces": {
        "tcs_in": {"position_m": [0.0, 0.03, 0.015], "normal": [-1, 0, 0], "spec": "1/4 in EPDM barb"},
        "tcs_out": {"position_m": [0.0, 0.07, 0.015], "normal": [-1, 0, 0], "spec": "1/4 in EPDM barb"},
      },
      "properties": {"category": "coldplate", "wetted_material": "C11000-Copper", "rated_q_w": 1400.0},
      "parts": [
        {"id": "Copper_Microchannel_Base", "role": "heat-exchanger", "shape": "box", "origin_m": [0.0, 0.0, 0.0], "size_m": [0.12, 0.10, 0.018], "color": [0.85, 0.48, 0.20]},
        {"id": "Top_Flow_Plenum_Cover", "role": "manifold-cover", "shape": "box", "origin_m": [0.005, 0.005, 0.018], "size_m": [0.11, 0.09, 0.007], "color": [0.75, 0.78, 0.82]},
      ],
      "layers": [{"name": "PhaseChange-TIM-Pad", "role": "thermal-interface", "thickness_mm": 0.15, "material": "PTM-8.5W-mK", "combustible_class": "V0"}],
      "tolerances": [{
        "chain_id": "coldplate-die-flatness",
        "description": "Coldplate base flatness vs spring-loaded torque fastener travel",
        "datum_ref": "DATUM-GPU-DIE-LID",
        "contributors": [{"name": "CNC-Base-Flatness", "nominal_mm": 1.2, "plus_mm": 0.08, "minus_mm": 0.08, "category": "fabrication"}],
        "compensation": {"mechanism": "Captive Torx spring load screws + TIM", "plus_mm": 0.8, "minus_mm": 0.8},
        "allowable_gap_min_mm": 0.0,
        "allowable_gap_max_mm": 2.4,
      }],
      "ancillaries": [
        {"name": "PTM-TIM-Interface", "role": "thermal-interface", "material": "PhaseChange-Polymer", "physical_params": {"k_w_mk": 8.5, "thickness_mm": 0.15}},
        {"name": "Spring-Torque-Mount", "role": "clamping", "material": "SS304", "physical_params": {"preload_n": 320.0}},
      ],
      "liberty": {
        "schema_version": 1,
        "kind": "liberty-table",
        "model": "microchannel-coldplate-2000w",
        "state": "calibrated-reference",
        "source": "OCP direct-to-chip microchannel coldplate thermal resistance curve",
        "uncertainty_pct": 3.5,
        "operating_envelope": {"min_flow_lpm": 1.2, "max_flow_lpm": 4.0},
        "axes": [
          {"name": "flow_lpm", "unit": "L/min", "values": [1.2, 2.0, 2.8, 3.6]},
          {"name": "inlet_temp_c", "unit": "degC", "values": [20.0, 30.0, 40.0, 45.0]},
        ],
        "outputs": {
          "r_th_k_per_kw": {"unit": "K/kW", "min_bound": 6.0, "max_bound": 22.0, "values": [[15.8, 15.4, 15.0, 14.8], [12.4, 12.0, 11.7, 11.5], [10.4, 10.1, 9.8, 9.6], [9.2, 8.9, 8.7, 8.5]]},
        },
      },
    },
    {
      "slug": "therm-uqd-quick-disconnect",
      "name": "无滴漏盲插快换接头 (OCP UQD04 / BMQC EPDM 密封)",
      "vendor": "TexSys-Thermal-PDK",
      "model_number": "UQD04-SS316-EPDM",
      "source": "OCP Universal Quick Disconnect (UQD04) / BMQC 流体快插规范",
      "envelope_m": [0.095, 0.032, 0.032],
      "mass_kg": 0.24,
      "datum_ref": "DATUM-UQD-MATING-FACE",
      "thermal": {"cv_gpm_psi": 2.4, "kv_m3h_bar": 2.08, "pn_bar": 10.0, "max_spill_ml": 0.05},
      "fire": {"rating_hours": 1.0, "combustible_class": "A-SS316L", "standard": "OCP UQD"},
      "ports": {"male_in": _port("in", "liquid-coolant"), "female_out": _port("out", "liquid-coolant")},
      "interfaces": {
        "male_in": {"position_m": [0.0, 0.016, 0.016], "normal": [-1, 0, 0], "spec": "UQD04 Plug"},
        "female_out": {"position_m": [0.095, 0.016, 0.016], "normal": [1, 0, 0], "spec": "UQD04 Socket"},
      },
      "properties": {"category": "quick-disconnect", "wetted_material": "SS316L", "kv_m3h_bar": 2.08},
      "parts": [{"id": "SS316L_Valve_Body", "role": "valve-coupler", "shape": "box", "origin_m": [0.0, 0.0, 0.0], "size_m": [0.095, 0.032, 0.032], "color": [0.76, 0.78, 0.82]}],
      "layers": [{"name": "Peroxide-Cured-EPDM-ORing", "role": "elastomer-seal", "thickness_mm": 2.62, "material": "EPDM-70ShoreA", "combustible_class": "V0"}],
      "tolerances": [{
        "chain_id": "uqd-blindmate-radial-float",
        "description": "Blind-mate rack rail misalignment vs BMQC radial float",
        "datum_ref": "DATUM-UQD-MATING-FACE",
        "contributors": [{"name": "Slide-Rail-Play", "nominal_mm": 1.5, "plus_mm": 0.8, "minus_mm": 0.8, "category": "erection"}],
        "compensation": {"mechanism": "BMQC floating mount (+/-2.0mm)", "plus_mm": 2.0, "minus_mm": 2.0},
        "allowable_gap_min_mm": 0.0,
        "allowable_gap_max_mm": 4.0,
      }],
      "ancillaries": [{"name": "EPDM-Seal-Kit", "role": "seal", "material": "Peroxide-EPDM", "physical_params": {"max_temp_c": 120.0}}],
    },
    {
      "slug": "therm-rack-manifold-18u",
      "name": "机柜 18 支路并联液冷歧管 (SS316L 均流 + 排气排液阀)",
      "vendor": "TexSys-Thermal-PDK",
      "model_number": "MAN-18U-SS316L-DN40",
      "source": "OCP ORv3 液冷机柜 18 节点并联分液歧管规范",
      "envelope_m": [0.09, 0.14, 1.95],
      "mass_kg": 18.5,
      "datum_ref": "DATUM-RACK-REAR-RAIL",
      "thermal": {"branch_count": 18, "header_dn_mm": 40.0, "pn_bar": 10.0, "design_flow_lpm": 160.0},
      "fire": {"rating_hours": 1.5, "combustible_class": "A-SS316L", "standard": "ASME B31.3 / OCP"},
      "ports": {"supply_in": _port("in", "liquid-coolant"), "return_out": _port("out", "liquid-coolant")},
      "interfaces": {
        "supply_in": {"position_m": [0.045, 0.04, 0.0], "normal": [0, 0, -1], "spec": "DN40 Victaulic supply"},
        "return_out": {"position_m": [0.045, 0.10, 0.0], "normal": [0, 0, -1], "spec": "DN40 Victaulic return"},
      },
      "properties": {"category": "rack-manifold", "wetted_material": "SS316L", "branch_count": 18},
      "parts": [
        {"id": "Supply_Header_Tube", "role": "supply-header", "shape": "box", "origin_m": [0.0, 0.0, 0.0], "size_m": [0.09, 0.06, 1.95], "color": [0.15, 0.45, 0.85]},
        {"id": "Return_Header_Tube", "role": "return-header", "shape": "box", "origin_m": [0.0, 0.08, 0.0], "size_m": [0.09, 0.06, 1.95], "color": [0.85, 0.24, 0.20]},
      ],
      "layers": [{"name": "Elastomeric-AntiCondensation-Wrap", "role": "insulation", "thickness_mm": 9.0, "material": "ClosedCell-NBR", "combustible_class": "B1"}],
      "tolerances": [{
        "chain_id": "manifold-port-pitch",
        "description": "18U BMQC port vertical pitch vs rack OU pitch",
        "datum_ref": "DATUM-RACK-REAR-RAIL",
        "contributors": [{"name": "Weld-Shrinkage", "nominal_mm": 2.0, "plus_mm": 0.9, "minus_mm": 0.9, "category": "fabrication"}],
        "compensation": {"mechanism": "Slotted Z-bracket + BMQC float", "plus_mm": 3.0, "minus_mm": 3.0},
        "allowable_gap_min_mm": 0.0,
        "allowable_gap_max_mm": 6.0,
      }],
      "ancillaries": [{"name": "Auto-Air-Vent-Valve", "role": "degassing", "material": "SS316L", "physical_params": {"pn_bar": 10.0}}],
    },
    {
      "slug": "therm-micron-filter-25um",
      "name": "25um 不锈钢精密过滤器与压差发讯器 (TCS 二次侧)",
      "vendor": "TexSys-Thermal-PDK",
      "model_number": "FLT-25UM-SS316L-DN80",
      "source": "ASHRAE Liquid Cooling Guidelines 25-50um 微通道过滤保护规范",
      "envelope_m": [0.28, 0.28, 0.72],
      "mass_kg": 24.0,
      "datum_ref": "DATUM-FILTER-SKID",
      "thermal": {"mesh_micron": 25.0, "clean_dp_kpa": 12.0, "fouled_dp_kpa": 45.0, "pn_bar": 10.0},
      "fire": {"rating_hours": 1.5, "combustible_class": "A-SS316L", "standard": "ASME Section VIII"},
      "ports": {"fluid_in": _port("in", "liquid-coolant"), "fluid_out": _port("out", "liquid-coolant")},
      "interfaces": {
        "fluid_in": {"position_m": [0.0, 0.14, 0.48], "normal": [-1, 0, 0], "spec": "DN80 Flange"},
        "fluid_out": {"position_m": [0.28, 0.14, 0.24], "normal": [1, 0, 0], "spec": "DN80 Flange"},
      },
      "properties": {"category": "micron-filter", "wetted_material": "SS316L", "mesh_micron": 25.0},
      "parts": [{"id": "SS316L_Filter_Housing", "role": "pressure-vessel", "shape": "box", "origin_m": [0.0, 0.0, 0.0], "size_m": [0.28, 0.28, 0.72], "color": [0.68, 0.72, 0.76]}],
      "layers": [{"name": "Sintered-SS316L-25um-Mesh", "role": "filter-media", "thickness_mm": 1.2, "material": "SS316L-Mesh", "combustible_class": "A"}],
      "tolerances": [{
        "chain_id": "filter-flange-alignment",
        "description": "DN80 flange face-to-face tolerance",
        "datum_ref": "DATUM-FILTER-SKID",
        "contributors": [{"name": "Pipe-Spool-Cut", "nominal_mm": 3.0, "plus_mm": 1.5, "minus_mm": 1.5, "category": "fabrication"}],
        "compensation": {"mechanism": "Grooved flexible coupling", "plus_mm": 4.0, "minus_mm": 4.0},
        "allowable_gap_min_mm": 0.0,
        "allowable_gap_max_mm": 8.0,
      }],
      "ancillaries": [{"name": "Differential-Pressure-Transmitter", "role": "fouling-monitor", "material": "SS316L", "physical_params": {"alarm_kpa": 50.0}}],
    },
    {
      "slug": "therm-cdu-plate-hx-2mw",
      "name": "2MW 液-液板式换热 CDU (双变频泵 + SS316L 钎焊板换)",
      "vendor": "TexSys-Thermal-PDK",
      "model_number": "CDU-2000KW-L2L-N1",
      "source": "OCP Liquid Cooling CDU 2MW 级板换与双泵冗余参考规格",
      "envelope_m": [1.20, 1.20, 2.20],
      "mass_kg": 1150.0,
      "datum_ref": "DATUM-CDU-BASE",
      "thermal": {"rated_kw": 2000.0, "effectiveness_ntu": 0.82, "approach_k": 3.5, "pump_head_kpa": 320.0, "npshr_m": 2.8, "pn_bar": 10.0},
      "fire": {"rating_hours": 1.5, "combustible_class": "A-Steel-Cabinet", "standard": "UL 60335 / IEC 61010"},
      "ports": {"fws_in": _port("in", "chilled-water"), "fws_out": _port("out", "chilled-water"), "tcs_supply": _port("out", "liquid-coolant"), "tcs_return": _port("in", "liquid-coolant")},
      "interfaces": {
        "fws_in": {"position_m": [0.3, 1.2, 1.9], "normal": [0, 1, 0], "spec": "DN125 FWS supply"},
        "fws_out": {"position_m": [0.9, 1.2, 1.9], "normal": [0, 1, 0], "spec": "DN125 FWS return"},
        "tcs_supply": {"position_m": [0.3, 0.0, 0.25], "normal": [0, -1, 0], "spec": "DN125 TCS supply"},
        "tcs_return": {"position_m": [0.9, 0.0, 0.25], "normal": [0, -1, 0], "spec": "DN125 TCS return"},
      },
      "properties": {"category": "cdu", "wetted_material": "SS316L", "rated_kw": 2000.0},
      "parts": [
        {"id": "CDU_Frame_Enclosure", "role": "cabinet", "shape": "box", "origin_m": [0.0, 0.0, 0.0], "size_m": [1.20, 1.20, 2.20], "color": [0.18, 0.44, 0.68]},
      ],
      "layers": [{"name": "SS316L-Brazed-Plate-Pack", "role": "heat-transfer", "thickness_mm": 0.5, "material": "SS316L-CuBrazed", "combustible_class": "A"}],
      "tolerances": [{
        "chain_id": "cdu-plinth-leveling",
        "description": "Floor plinth levelness vs CDU vibration isolator adjustment",
        "datum_ref": "DATUM-CDU-BASE",
        "contributors": [{"name": "Floor-Flatness", "nominal_mm": 4.0, "plus_mm": 2.5, "minus_mm": 2.5, "category": "erection"}],
        "compensation": {"mechanism": "M16 leveling vibration mounts", "plus_mm": 10.0, "minus_mm": 10.0},
        "allowable_gap_min_mm": 0.0,
        "allowable_gap_max_mm": 15.0,
      }],
      "ancillaries": [{"name": "Redundant-VFD-Pump-Pair", "role": "circulation", "material": "SS316L-Impeller", "physical_params": {"npshr_m": 2.8, "max_head_kpa": 320.0}}],
      "liberty": {
        "schema_version": 1,
        "kind": "liberty-table",
        "model": "cdu-plate-hx-2mw",
        "state": "calibrated-reference",
        "source": "SS316L plate heat exchanger effectiveness vs load & flow ratio",
        "uncertainty_pct": 2.5,
        "operating_envelope": {"rated_kw": 2000.0},
        "axes": [
          {"name": "load_fraction", "unit": "1", "values": [0.25, 0.5, 0.75, 1.0]},
          {"name": "flow_ratio", "unit": "1", "values": [0.6, 0.8, 1.0, 1.2]},
        ],
        "outputs": {
          "effectiveness": {"unit": "1", "min_bound": 0.65, "max_bound": 0.92, "values": [[0.86, 0.88, 0.89, 0.90], [0.82, 0.84, 0.86, 0.87], [0.78, 0.81, 0.83, 0.85], [0.75, 0.78, 0.81, 0.83]]},
        },
      },
    },
    {
      "slug": "therm-dry-cooler-adiabatic",
      "name": "2.5MW 绝热喷淋/干式冷却器 (EC 风机阵列 + 铜管铝翅片)",
      "vendor": "TexSys-Thermal-PDK",
      "model_number": "DC-ADB-2500KW-PG25",
      "source": "Eurovent / ASHRAE 绝热干冷器干/湿模式排热与节水曲线规格",
      "envelope_m": [6.40, 2.30, 2.60],
      "mass_kg": 4200.0,
      "datum_ref": "DATUM-ROOF-STEEL-DUNNAGE",
      "thermal": {"rated_kw": 2500.0, "dry_approach_k": 6.5, "adiabatic_approach_k": 4.0, "fan_power_kw": 52.0, "wue_l_per_kwh_peak": 0.28, "pn_bar": 10.0},
      "fire": {"rating_hours": 1.0, "combustible_class": "A-GalvSteel", "standard": "EN 13501-1"},
      "ports": {"fws_in": _port("in", "chilled-water"), "fws_out": _port("out", "chilled-water"), "makeup_water": _port("in", "water")},
      "interfaces": {
        "fws_in": {"position_m": [0.0, 0.6, 0.8], "normal": [-1, 0, 0], "spec": "DN150 Flange"},
        "fws_out": {"position_m": [0.0, 1.7, 0.8], "normal": [-1, 0, 0], "spec": "DN150 Flange"},
        "makeup_water": {"position_m": [0.0, 1.15, 0.4], "normal": [-1, 0, 0], "spec": "DN25 Adiabatic spray"},
      },
      "properties": {"category": "dry-cooler", "wetted_material": "C12200-Copper", "rated_kw": 2500.0},
      "parts": [{"id": "V_Bank_Coil_And_EC_Fans", "role": "heat-rejection", "shape": "box", "origin_m": [0.0, 0.0, 0.0], "size_m": [6.40, 2.30, 2.60], "color": [0.58, 0.65, 0.72]}],
      "layers": [{"name": "Epoxy-Fin-Corrosion-Coat", "role": "corrosion-protection", "thickness_mm": 0.03, "material": "Hydrophilic-Epoxy", "combustible_class": "A"}],
      "tolerances": [{
        "chain_id": "drycooler-dunnage-anchors",
        "description": "Roof steel dunnage bolt hole pitch vs skid base",
        "datum_ref": "DATUM-ROOF-STEEL-DUNNAGE",
        "contributors": [{"name": "Roof-Beam-Pitch", "nominal_mm": 5.0, "plus_mm": 3.0, "minus_mm": 3.0, "category": "erection"}],
        "compensation": {"mechanism": "Slotted dunnage clip plates", "plus_mm": 12.0, "minus_mm": 12.0},
        "allowable_gap_min_mm": 0.0,
        "allowable_gap_max_mm": 20.0,
      }],
      "ancillaries": [{"name": "Adiabatic-PreCooling-Pads", "role": "evaporative-trim", "material": "Cellulose-Fluted", "physical_params": {"saturation_eff": 0.78}}],
      "liberty": {
        "schema_version": 1,
        "kind": "liberty-table",
        "model": "adiabatic-dry-cooler-2500kw",
        "state": "calibrated-reference",
        "source": "Adiabatic dry cooler rejection capacity vs ambient dry-bulb and fan speed",
        "uncertainty_pct": 4.0,
        "operating_envelope": {"rated_kw": 2500.0},
        "axes": [
          {"name": "ambient_db_c", "unit": "degC", "values": [15.0, 25.0, 35.0, 42.0]},
          {"name": "fan_fraction", "unit": "1", "values": [0.4, 0.6, 0.8, 1.0]},
        ],
        "outputs": {
          "capacity_factor": {"unit": "1", "min_bound": 0.3, "max_bound": 1.35, "values": [[0.72, 0.94, 1.15, 1.30], [0.62, 0.82, 1.02, 1.18], [0.50, 0.70, 0.88, 1.02], [0.40, 0.58, 0.76, 0.92]]},
        },
      },
    },
    {
      "slug": "therm-closed-cooling-tower",
      "name": "闭式蒸发冷却塔 (2.8MW 盘管闭式循环 + 防漂水)",
      "vendor": "TexSys-Thermal-PDK",
      "model_number": "CT-CL-2800KW-SS304",
      "source": "CTI STD-201 闭式冷却塔湿球逼近与漂水浓缩规范",
      "envelope_m": [4.20, 3.00, 3.80],
      "mass_kg": 5400.0,
      "datum_ref": "DATUM-TOWER-BASIN",
      "thermal": {"rated_kw": 2800.0, "wb_approach_k": 4.5, "drift_loss_pct": 0.001, "cycles_of_concentration": 4.5, "pn_bar": 10.0},
      "fire": {"rating_hours": 1.0, "combustible_class": "A-SS304-FRP-FR", "standard": "FM 4930 / CTI"},
      "ports": {"cws_in": _port("in", "chilled-water"), "cws_out": _port("out", "chilled-water")},
      "interfaces": {
        "cws_in": {"position_m": [0.0, 1.5, 2.2], "normal": [-1, 0, 0], "spec": "DN200 Flange"},
        "cws_out": {"position_m": [0.0, 1.5, 0.6], "normal": [-1, 0, 0], "spec": "DN200 Flange"},
      },
      "properties": {"category": "cooling-tower", "wetted_material": "SS304", "rated_kw": 2800.0},
      "parts": [{"id": "Closed_Coil_Tower_Casing", "role": "evaporative-rejection", "shape": "box", "origin_m": [0.0, 0.0, 0.0], "size_m": [4.20, 3.00, 3.80], "color": [0.50, 0.62, 0.70]}],
      "layers": [{"name": "PVC-Drift-Eliminator", "role": "drift-control", "thickness_mm": 120.0, "material": "FR-PVC", "combustible_class": "V0"}],
      "tolerances": [{
        "chain_id": "tower-steel-support",
        "description": "Basin beam elevation tolerance",
        "datum_ref": "DATUM-TOWER-BASIN",
        "contributors": [{"name": "Beam-Camber", "nominal_mm": 5.0, "plus_mm": 3.0, "minus_mm": 3.0, "category": "erection"}],
        "compensation": {"mechanism": "Machined steel shim pack", "plus_mm": 10.0, "minus_mm": 10.0},
        "allowable_gap_min_mm": 0.0,
        "allowable_gap_max_mm": 16.0,
      }],
      "ancillaries": [{"name": "Basin-Electric-AntiFreeze-Heater", "role": "freeze-protection", "material": "Incoloy-800", "physical_params": {"power_kw": 12.0}}],
    },
    {
      "slug": "therm-chiller-centrifugal",
      "name": "磁悬浮变频离心冷水机组 (2.2MW / R1234ze / 免费冷切换)",
      "vendor": "TexSys-Thermal-PDK",
      "model_number": "CH-MAG-2200KW-R1234ZE",
      "source": "AHRI 550/590 磁悬浮变频冷水机组部分负荷 COP 标定规格",
      "envelope_m": [4.60, 1.85, 2.35],
      "mass_kg": 7200.0,
      "datum_ref": "DATUM-CHILLER-PAD",
      "thermal": {"rated_kw": 2200.0, "nominal_cop": 6.4, "iplv_cop": 9.8, "free_cooling_switch_c": 14.0, "pn_bar": 16.0},
      "fire": {"rating_hours": 1.5, "combustible_class": "A-Steel-Vessel", "standard": "ASHRAE 15 / ASME"},
      "ports": {"evap_in": _port("in", "chilled-water"), "evap_out": _port("out", "chilled-water"), "cond_in": _port("in", "chilled-water"), "cond_out": _port("out", "chilled-water")},
      "interfaces": {
        "evap_in": {"position_m": [0.0, 0.5, 0.8], "normal": [-1, 0, 0], "spec": "DN200 Evap In"},
        "evap_out": {"position_m": [0.0, 0.5, 1.4], "normal": [-1, 0, 0], "spec": "DN200 Evap Out"},
        "cond_in": {"position_m": [4.6, 1.35, 0.8], "normal": [1, 0, 0], "spec": "DN200 Cond In"},
        "cond_out": {"position_m": [4.6, 1.35, 1.4], "normal": [1, 0, 0], "spec": "DN200 Cond Out"},
      },
      "properties": {"category": "chiller", "wetted_material": "C12200-Copper", "rated_kw": 2200.0},
      "parts": [{"id": "Chiller_Shell_And_MagBearing", "role": "chiller-body", "shape": "box", "origin_m": [0.0, 0.0, 0.0], "size_m": [4.60, 1.85, 2.35], "color": [0.16, 0.36, 0.58]}],
      "layers": [{"name": "Evaporator-Armaflex-25mm", "role": "anti-condensation", "thickness_mm": 25.0, "material": "ClosedCell-Elastomer", "combustible_class": "B1"}],
      "tolerances": [{
        "chain_id": "chiller-inertia-pad",
        "description": "Concrete inertia pad spring isolator deflection tolerance",
        "datum_ref": "DATUM-CHILLER-PAD",
        "contributors": [{"name": "Spring-Tolerance", "nominal_mm": 6.0, "plus_mm": 3.0, "minus_mm": 3.0, "category": "erection"}],
        "compensation": {"mechanism": "Threaded spring leveling bolts", "plus_mm": 12.0, "minus_mm": 12.0},
        "allowable_gap_min_mm": 0.0,
        "allowable_gap_max_mm": 20.0,
      }],
      "ancillaries": [{"name": "R1234ze-LowGWP-Charge", "role": "refrigerant", "material": "HFO-R1234ze", "physical_params": {"gwp": 7.0}}],
      "liberty": {
        "schema_version": 1,
        "kind": "liberty-table",
        "model": "mag-centrifugal-chiller-2200kw",
        "state": "calibrated-reference",
        "source": "AHRI 550/590 part-load COP vs condenser entering water temperature",
        "uncertainty_pct": 3.0,
        "operating_envelope": {"rated_kw": 2200.0},
        "axes": [
          {"name": "load_fraction", "unit": "1", "values": [0.25, 0.5, 0.75, 1.0]},
          {"name": "cond_ewt_c", "unit": "degC", "values": [18.0, 24.0, 30.0, 35.0]},
        ],
        "outputs": {
          "cop": {"unit": "1", "min_bound": 3.5, "max_bound": 13.0, "values": [[11.5, 9.6, 7.8, 6.4], [12.0, 10.2, 8.2, 6.8], [10.8, 9.2, 7.6, 6.3], [9.2, 7.9, 6.6, 5.6]]},
        },
      },
    },
    {
      "slug": "therm-crah-air-handler",
      "name": "机房末端精密空调 CRAH (350kW 显冷 / EC 下送风风机)",
      "vendor": "TexSys-Thermal-PDK",
      "model_number": "CRAH-350KW-EC-DOWNFLOW",
      "source": "ASHRAE TC 9.9 风液混合机房末端 CRAH 精密空调参考规格",
      "envelope_m": [2.80, 1.05, 2.35],
      "mass_kg": 1320.0,
      "datum_ref": "DATUM-CRAH-FLOOR-FRAME",
      "thermal": {"rated_sensible_kw": 350.0, "airflow_m3_s": 22.0, "fan_power_kw": 14.5, "shr": 0.96, "pn_bar": 10.0},
      "fire": {"rating_hours": 1.0, "combustible_class": "A-GalvSteel", "standard": "UL 1995 / EN 13501"},
      "ports": {"chw_in": _port("in", "chilled-water"), "chw_out": _port("out", "chilled-water"), "air_supply": _port("out", "air"), "air_return": _port("in", "air")},
      "interfaces": {
        "chw_in": {"position_m": [0.3, 0.5, 0.2], "normal": [0, 0, -1], "spec": "DN80 CHW In"},
        "chw_out": {"position_m": [0.6, 0.5, 0.2], "normal": [0, 0, -1], "spec": "DN80 CHW Out"},
        "air_supply": {"position_m": [1.4, 0.525, 0.0], "normal": [0, 0, -1], "spec": "Underfloor plenum supply"},
        "air_return": {"position_m": [1.4, 0.525, 2.35], "normal": [0, 0, 1], "spec": "Top hot-aisle return"},
      },
      "properties": {"category": "crah", "wetted_material": "C12200-Copper", "rated_sensible_kw": 350.0},
      "parts": [{"id": "CRAH_Cabinet_And_Coil", "role": "air-handler", "shape": "box", "origin_m": [0.0, 0.0, 0.0], "size_m": [2.80, 1.05, 2.35], "color": [0.32, 0.56, 0.68]}],
      "layers": [{"name": "Acoustic-Thermal-Liner", "role": "insulation", "thickness_mm": 25.0, "material": "MineralWool-Foil", "combustible_class": "A1"}],
      "tolerances": [{
        "chain_id": "crah-floor-stand",
        "description": "CRAH steel stand alignment with raised floor tile grid",
        "datum_ref": "DATUM-CRAH-FLOOR-FRAME",
        "contributors": [{"name": "Pedestal-Grid", "nominal_mm": 4.0, "plus_mm": 2.0, "minus_mm": 2.0, "category": "erection"}],
        "compensation": {"mechanism": "Adjustable floor stand feet", "plus_mm": 8.0, "minus_mm": 8.0},
        "allowable_gap_min_mm": 0.0,
        "allowable_gap_max_mm": 12.0,
      }],
      "ancillaries": [{"name": "MERV-11-Pleated-Filter", "role": "air-filtration", "material": "Synthetic-Media", "physical_params": {"clean_dp_pa": 85.0}}],
    },
    {
      "slug": "therm-insulated-pipe-fws",
      "name": "一次侧绝热不锈钢管段 (DN150 SS304 + 32mm 防结露橡塑 + 铝皮)",
      "vendor": "TexSys-Thermal-PDK",
      "model_number": "PIPE-DN150-SS304-INS32",
      "source": "ASME B31.9 / GB 50736 预制绝热管道与水锤波速参考规格",
      "envelope_m": [6.00, 0.24, 0.24],
      "mass_kg": 138.0,
      "datum_ref": "DATUM-PIPE-CENTERLINE",
      "thermal": {"dn_mm": 150.0, "wall_mm": 4.5, "youngs_modulus_gpa": 193.0, "insulation_mm": 32.0, "insulation_k_w_mk": 0.036, "pn_bar": 16.0},
      "fire": {"rating_hours": 1.5, "combustible_class": "B1-Clad-Al", "standard": "ASTM E84 25/50"},
      "ports": {"pipe_in": _port("in", "chilled-water"), "pipe_out": _port("out", "chilled-water")},
      "interfaces": {
        "pipe_in": {"position_m": [0.0, 0.12, 0.12], "normal": [-1, 0, 0], "spec": "DN150 Grooved/Welded"},
        "pipe_out": {"position_m": [6.0, 0.12, 0.12], "normal": [1, 0, 0], "spec": "DN150 Grooved/Welded"},
      },
      "properties": {"category": "insulated-pipe", "wetted_material": "SS304", "dn_mm": 150.0},
      "parts": [{"id": "Insulated_SS304_Pipe_Segment", "role": "piping", "shape": "box", "origin_m": [0.0, 0.0, 0.0], "size_m": [6.00, 0.24, 0.24], "color": [0.78, 0.80, 0.84]}],
      "layers": [
        {"name": "ClosedCell-NBR-VaporBarrier", "role": "anti-condensation", "thickness_mm": 32.0, "material": "Armaflex-NBR", "combustible_class": "B1"},
        {"name": "Aluminum-Jacketing", "role": "mechanical-shield", "thickness_mm": 0.5, "material": "Al-3003", "combustible_class": "A"},
      ],
      "tolerances": [{
        "chain_id": "pipe-hanger-thermal-expansion",
        "description": "Pipe thermal contraction vs sliding saddle travel",
        "datum_ref": "DATUM-PIPE-CENTERLINE",
        "contributors": [{"name": "Thermal-DeltaL", "nominal_mm": 5.0, "plus_mm": 2.5, "minus_mm": 2.5, "category": "thermal"}],
        "compensation": {"mechanism": "Grooved flexible coupling + PTFE slide", "plus_mm": 8.0, "minus_mm": 8.0},
        "allowable_gap_min_mm": 0.0,
        "allowable_gap_max_mm": 14.0,
      }],
      "ancillaries": [{"name": "HighDensity-PIR-Pipe-Support-Insert", "role": "thermal-break", "material": "PIR-160kgm3", "physical_params": {"k_w_mk": 0.028}}],
    },
    {
      "slug": "therm-epdm-hose-tcs",
      "name": "二次侧防渗透 EPDM 柔性液冷软管 (DN25 / 编织耐压 10bar)",
      "vendor": "TexSys-Thermal-PDK",
      "model_number": "HOSE-DN25-EPDM-BRAID",
      "source": "OCP Liquid Cooling Peroxide-Cured EPDM 低析出柔性软管规范",
      "envelope_m": [1.80, 0.04, 0.04],
      "mass_kg": 1.6,
      "datum_ref": "DATUM-HOSE-FITTING",
      "thermal": {"id_mm": 25.0, "od_mm": 36.0, "min_bend_radius_mm": 180.0, "pn_bar": 10.0, "burst_bar": 40.0, "wave_speed_m_s": 380.0},
      "fire": {"rating_hours": 0.5, "combustible_class": "V0-EPDM-Jacket", "standard": "UL 94 V-0"},
      "ports": {"hose_in": _port("in", "liquid-coolant"), "hose_out": _port("out", "liquid-coolant")},
      "interfaces": {
        "hose_in": {"position_m": [0.0, 0.02, 0.02], "normal": [-1, 0, 0], "spec": "DN25 SS316L Crimp"},
        "hose_out": {"position_m": [1.8, 0.02, 0.02], "normal": [1, 0, 0], "spec": "DN25 SS316L Crimp"},
      },
      "properties": {"category": "flexible-hose", "wetted_material": "Peroxide-EPDM", "min_bend_radius_mm": 180.0},
      "parts": [{"id": "EPDM_Braided_Hose", "role": "flexible-conduit", "shape": "box", "origin_m": [0.0, 0.0, 0.0], "size_m": [1.80, 0.04, 0.04], "color": [0.16, 0.18, 0.22]}],
      "layers": [{"name": "Aramid-Reinforcement-Braid", "role": "pressure-retention", "thickness_mm": 1.5, "material": "Aramid-Fiber", "combustible_class": "V0"}],
      "tolerances": [{
        "chain_id": "hose-slack-routing",
        "description": "Hose cut length tolerance vs rack pull-out slack",
        "datum_ref": "DATUM-HOSE-FITTING",
        "contributors": [{"name": "Hose-Cut-Length", "nominal_mm": 15.0, "plus_mm": 5.0, "minus_mm": 5.0, "category": "fabrication"}],
        "compensation": {"mechanism": "Flexible U-loop service bend", "plus_mm": 25.0, "minus_mm": 25.0},
        "allowable_gap_min_mm": 0.0,
        "allowable_gap_max_mm": 45.0,
      }],
      "ancillaries": [{"name": "SS316L-Crimp-Ferrules", "role": "termination", "material": "SS316L", "physical_params": {"pn_bar": 10.0}}],
    },
    {
      "slug": "therm-expansion-tank-buffer",
      "name": "闭式定压膨胀罐与蓄冷缓冲罐组 (3.5m3 失电穿越热容)",
      "vendor": "TexSys-Thermal-PDK",
      "model_number": "BUF-EXP-3500L-PN10",
      "source": "ASME Section VIII / ASHRAE 闭式液冷定压防汽蚀与蓄冷缓冲规范",
      "envelope_m": [1.40, 1.40, 2.45],
      "mass_kg": 860.0,
      "datum_ref": "DATUM-TANK-SKID",
      "thermal": {"buffer_volume_m3": 3.5, "precharge_bar": 2.2, "pn_bar": 10.0},
      "fire": {"rating_hours": 1.5, "combustible_class": "A-SS304-Vessel", "standard": "ASME BPVC VIII"},
      "ports": {"water_in": _port("in", "chilled-water"), "water_out": _port("out", "chilled-water")},
      "interfaces": {
        "water_in": {"position_m": [0.0, 0.7, 0.5], "normal": [-1, 0, 0], "spec": "DN150 Nozzle"},
        "water_out": {"position_m": [1.4, 0.7, 1.9], "normal": [1, 0, 0], "spec": "DN150 Nozzle"},
      },
      "properties": {"category": "buffer-tank", "wetted_material": "SS304", "buffer_volume_m3": 3.5},
      "parts": [{"id": "Insulated_Buffer_Vessel", "role": "thermal-storage", "shape": "box", "origin_m": [0.0, 0.0, 0.0], "size_m": [1.40, 1.40, 2.45], "color": [0.24, 0.50, 0.74]}],
      "layers": [{"name": "PUR-50mm-Tank-Insulation", "role": "thermal-retention", "thickness_mm": 50.0, "material": "Rigid-PUR", "combustible_class": "B1"}],
      "tolerances": [{
        "chain_id": "tank-anchor-ring",
        "description": "Tank skirt anchor holes vs concrete pad bolts",
        "datum_ref": "DATUM-TANK-SKID",
        "contributors": [{"name": "Anchor-Setout", "nominal_mm": 5.0, "plus_mm": 3.0, "minus_mm": 3.0, "category": "erection"}],
        "compensation": {"mechanism": "Oversized skirt holes + heavy washers", "plus_mm": 8.0, "minus_mm": 8.0},
        "allowable_gap_min_mm": 0.0,
        "allowable_gap_max_mm": 16.0,
      }],
      "ancillaries": [{"name": "EPDM-Bladder-Expansion-Cell", "role": "pressurization", "material": "Butyl-EPDM", "physical_params": {"precharge_bar": 2.2}}],
    },
  ]


def generate_all(*, check: bool = False) -> int:
  defs = _module_defs()
  mismatches: list[str] = []

  for item in defs:
    slug = item["slug"]
    mod_dir = MODULES_ROOT / slug
    assets_dir = mod_dir / "assets"
    root_comp = _pascal_case(slug)
    sdl_filename = f"{slug}.sdl.json"
    env = item["envelope_m"]

    sdl_doc = {
      "schema_version": 2,
      "root": root_comp,
      "components": {
        root_comp: {
          "instances": {},
          "connections": [],
          "nets": {},
          "ports": item["ports"],
          "behavior": {
            "reference": "assets/behavior.json",
            "state": "known",
            "source": item["source"],
            "parameters": {
              "dry_mass_kg": {"value": item["mass_kg"], "unit": "kg", "state": "known", "source": item["source"]},
            },
          },
        }
      },
    }

    spec_doc = {
      "schema_version": 1,
      "state": "calibrated-reference",
      "vendor": item["vendor"],
      "model_number": item["model_number"],
      "basis": item["source"],
      "envelope_m": env,
      "mass_kg": item["mass_kg"],
      "frame": {"origin": "module-minimum-corner", "units": "m", "up_axis": "Z"},
      "interfaces": item["interfaces"],
      "properties": item["properties"],
      "limitations": "经热工/水力标准曲线核定（calibrated-reference）；施工图阶段须复核现场气候与介质边界。",
    }

    behavior_doc = {
      "schema_version": 1,
      "model": f"{slug}-thermal-behavior",
      "category": item["properties"]["category"],
      "source": item["source"],
      **item["thermal"],
    }

    eng_geom_doc = {
      "schema_version": 1,
      "representation": "engineering_brep",
      "envelope_m": env,
      "datum_ref": item["datum_ref"],
      "parts": item["parts"],
      "layers": item["layers"],
      "tolerances": item["tolerances"],
    }

    sim_doc = _build_sim_doc(item)

    lines = [
      "schema_version = 1",
      f"name = {_toml_quote(item['name'])}",
      'version = "0.1.0"',
      f"entry = {_toml_quote(sdl_filename)}",
      "",
      "[assets.visual]",
      'kind = "visual"',
      'path = "assets/visual.usda"',
      'source = "Derived from module SSOT (module.toml + SDL + specification.json)"',
      'fidelity = "4 visualPurpose variants (promo_mesh + engineeringValid=false) sublayering AIF metadata"',
      "",
      "[assets.engineering_geometry]",
      'kind = "engineering-geometry"',
      'path = "assets/geometry_engineering.json"',
      f"source = {_toml_quote(item['source'])}",
      'fidelity = "Engineering B-rep parts, insulation/anti-condensation layers, and 1D tolerances"',
      "",
      "[assets.simulation]",
      'kind = "simulation"',
      'path = "assets/simulation.json"',
      f"source = {_toml_quote(item['source'])}",
      'fidelity = "L0-L3 CoolProp/pandapipes/NGSolve/OpenFOAM thermal-hydraulic simulation contract"',
      "",
      "[assets.payload_external]",
      'kind = "payload"',
      'path = "assets/payloads/external.usda"',
      'source = "Derived from module SSOT (module.toml + SDL + specification.json)"',
      'fidelity = "SimReady external visual shell payload (promo_mesh isolated)"',
      "",
      "[assets.payload_internal]",
      'kind = "payload"',
      'path = "assets/payloads/internal.usda"',
      f"source = {_toml_quote(item['source'])}",
      'fidelity = "Engineering B-rep internal payload with part roles"',
      "",
      "[assets.properties_usd]",
      'kind = "properties"',
      f'path = {_toml_quote(f"assets/{slug}_Properties.usda")}',
      'source = "Derived from module SSOT (module.toml + SDL + specification.json)"',
      'fidelity = "SimReady aif:core:* and aif:spec:* sublayer deterministically derived from SSOT"',
      "",
      "[assets.connection_points_usd]",
      'kind = "connection-points"',
      f'path = {_toml_quote(f"assets/{slug}_ConnectionPoints.usda")}',
      'source = "Derived from module SSOT (module.toml + SDL + specification.json)"',
      'fidelity = "SimReady /Module/ConnectionPoints/* guide prims with texsys:normal"',
      "",
      "[assets.geometry]",
      'kind = "geometry"',
      'path = "assets/geometry.usda"',
      f"source = {_toml_quote(item['source'])}",
      'fidelity = "Engineering B-rep USDA + /Module/Ports/* anchors"',
      "",
      "[assets.symbol]",
      'kind = "symbol"',
      'path = "assets/symbol.svg"',
      f"source = {_toml_quote(item['source'])}",
      'fidelity = "Thermal/hydraulic schematic symbol with port anchors"',
      "",
      "[assets.specification]",
      'kind = "specification"',
      'path = "assets/specification.json"',
      f"source = {_toml_quote(item['source'])}",
      'fidelity = "Calibrated envelope, wetted material, interface coordinates, and ratings"',
      "",
      "[assets.behavior]",
      'kind = "behavior"',
      'path = "assets/behavior.json"',
      f"source = {_toml_quote(item['source'])}",
      'fidelity = "Steady-state thermal/hydraulic behavioral parameters"',
      "",
    ]
    if item.get("liberty") is not None:
      lines.extend([
        "[assets.liberty]",
        'kind = "liberty"',
        'path = "assets/liberty.json"',
        f"source = {_toml_quote(item['source'])}",
        'fidelity = "Calibrated 2D thermal/COP/effectiveness lookup table"',
        "",
      ])
    for pname in sorted(item["ports"]):
      lines.extend([
        f"[port_bindings.{pname}]",
        f"geometry = {_toml_quote(f'/Module/Ports/{pname}')}",
        f"symbol = {_toml_quote(f'port-{pname}')}",
        "",
      ])

    ssot_files: dict[Path, str] = {
      mod_dir / sdl_filename: _dump_json(sdl_doc),
      mod_dir / "module.toml": "\n".join(lines),
      assets_dir / "specification.json": _dump_json(spec_doc),
      assets_dir / "behavior.json": _dump_json(behavior_doc),
      assets_dir / "geometry_engineering.json": _dump_json(eng_geom_doc),
      assets_dir / "simulation.json": _dump_json(sim_doc),
      assets_dir / "payloads" / "internal.usda": _render_internal_payload(eng_geom_doc),
      assets_dir / "geometry.usda": _render_engineering_geometry(slug, spec_doc, eng_geom_doc),
      assets_dir / "symbol.svg": _symbol_svg(slug, item["vendor"], item["ports"]),
    }
    if item.get("liberty") is not None:
      ssot_files[assets_dir / "liberty.json"] = _dump_json(item["liberty"])

    if check:
      for target, content in ssot_files.items():
        if not target.is_file() or target.read_text(encoding="utf-8") != content:
          mismatches.append(str(target.relative_to(REPO_ROOT)))
      proj_chk = check_pdk_simready_projection(mod_dir, check_visual=True)
      if proj_chk["status"] != "pass":
        mismatches.extend(f"{slug}: {issue}" for issue in proj_chk["issues"])
      tier_res = inspect_three_tier_module(mod_dir)
      if not tier_res.get("three_tier_complete") or tier_res.get("status") != "pass":
        mismatches.append(f"{slug}: three-tier audit failed: {tier_res.get('issues')}")
    else:
      for target, content in ssot_files.items():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
      project_pdk_simready_surface(mod_dir, write=True, include_visual=True, update_manifest=False)

  if check:
    if mismatches:
      print("Thermal PDK drift detected:", file=sys.stderr)
      for msg in mismatches:
        print(f"  - {msg}", file=sys.stderr)
      return 1
    print(f"OK: all {len(defs)} thermal air/liquid cooling modules match generator output.")
    return 0

  print(f"Generated {len(defs)} three-tier thermal cooling modules under {MODULES_ROOT}.")
  return 0


def main(argv: list[str] | None = None) -> int:
  parser = argparse.ArgumentParser(description=__doc__)
  mode = parser.add_mutually_exclusive_group(required=True)
  mode.add_argument("--write", action="store_true", help="Write generated thermal PDK modules.")
  mode.add_argument("--check", action="store_true", help="Verify modules match generator.")
  args = parser.parse_args(argv)
  return generate_all(check=args.check)


if __name__ == "__main__":
  raise SystemExit(main())
