"""Modular ISO 40ft & Wide-Body Prefab Data-Center Container Shell + Pluggable Fit-Out SimReady Engine.

Separates the reusable structural/architectural Container Shell (ISO 1161 corner castings,
chassis side/cross-members, corrugated Corten-A outer skin, A1 rockwool fire/thermal lining,
doors, louvers, raised floor plenum, overhead MEP rails, and standardized external ConnectionPoints)
from pluggable domain fit-out profiles (liquid_cooling_it, air_cooling_it, power_distribution,
panama_power, bess_battery, empty_shell).

Verifies structural lifting/stacking/deflection via Pynite 3D, ISO 834 fire protection,
gross weight & CG balance, interior service clearances, IFC4X3 EXPRESS + OCCT 3D clash,
and emits a multi-layer SimReady OpenUSD package (external/internal payloads + cutaway variant).
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import re
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from Pynite import FEModel3D
from pxr import Gf, Sdf, Usd, UsdGeom, UsdPhysics, UsdShade, Vt

from texsys.evidence import canonical_digest, write_json
from texsys.formal import _load_json
from texsys.simready_adapter import inspect_simready_usd
from texsys_structure.projection_checks import merge_projection, verify_ifc_projection
from texsys_structure.occt_brep_library import BrepPartGeometry, build_part_brep, export_assembly_step, mesh_fidelity
from texsys_structure.shell import _ec3_ky, _iso834_protected_steel_temp

STEEL_DENSITY_KG_M3 = 7850.0
ROCKWOOL_DENSITY_KG_M3 = 100.0
# Project FMEA target INV-STR-001 for this reference model. The original
# 1.25 multiplier is retained in the report as a discrepancy, not a rating.
LIFT_FACTOR = 1.5


@dataclass(frozen=True)
class ContainerPreset:
  preset_id: str
  label: str
  length_m: float
  width_m: float
  height_m: float
  wall_lining_m: float
  floor_stack_m: float
  roof_stack_m: float
  raised_floor_m: float
  max_gross_weight_kg: float
  min_aisle_m: float
  stack_tiers: int
  cross_member_count: int


SHELL_PRESETS: dict[str, ContainerPreset] = {
  "iso_40ft_hc": ContainerPreset(
    preset_id="iso_40ft_hc",
    label="ISO 40ft High-Cube Container (ISO 668 / ISO 1161)",
    length_m=12.192,
    width_m=2.438,
    height_m=2.896,
    wall_lining_m=0.095,
    floor_stack_m=0.180,
    roof_stack_m=0.140,
    raised_floor_m=0.0,
    max_gross_weight_kg=30480.0,
    min_aisle_m=0.72,
    stack_tiers=3,
    cross_member_count=19,
  ),
  "wide_prefab_cabin": ContainerPreset(
    preset_id="wide_prefab_cabin",
    label="Prefabricated Wide-Body AIDC Cabin (12.2m x 3.2m x 3.4m)",
    length_m=12.200,
    width_m=3.200,
    height_m=3.400,
    wall_lining_m=0.110,
    floor_stack_m=0.220,
    roof_stack_m=0.160,
    raised_floor_m=0.300,
    max_gross_weight_kg=45000.0,
    min_aisle_m=0.95,
    stack_tiers=2,
    cross_member_count=20,
  ),
}

VALID_FITOUT_PROFILES = (
  "empty_shell",
  "liquid_cooling_it",
  "air_cooling_it",
  "power_distribution",
  "panama_power",
  "bess_battery",
)


def _guid(seed: str) -> str:
  import ifcopenshell.guid

  return ifcopenshell.guid.compress(uuid5(NAMESPACE_URL, f"texsys-container:{seed}").hex)


def _prim_name(raw: str) -> str:
  cleaned = re.sub(r"[^A-Za-z0-9_]", "_", raw)
  if not cleaned or not re.match(r"^[A-Za-z_]", cleaned):
    return f"p_{cleaned}"
  return cleaned


def _add_violation(violations: list[dict[str, Any]], rule: str, target: str, message: str) -> None:
  violations.append({"rule": rule, "domain": "CONTAINER-SHELL", "target": target, "message": message})


def _box_mesh(origin: tuple[float, float, float], size: tuple[float, float, float]) -> tuple[list[Gf.Vec3f], list[int], list[int]]:
  """Build a watertight 8-vertex, 6-quad-face closed box mesh in world coordinates."""
  ox, oy, oz = origin
  dx, dy, dz = size
  pts = [
    Gf.Vec3f(ox, oy, oz),
    Gf.Vec3f(ox + dx, oy, oz),
    Gf.Vec3f(ox + dx, oy + dy, oz),
    Gf.Vec3f(ox, oy + dy, oz),
    Gf.Vec3f(ox, oy, oz + dz),
    Gf.Vec3f(ox + dx, oy, oz + dz),
    Gf.Vec3f(ox + dx, oy + dy, oz + dz),
    Gf.Vec3f(ox, oy + dy, oz + dz),
  ]
  counts = [4, 4, 4, 4, 4, 4]
  indices = [
    0, 3, 2, 1,  # bottom (-Z)
    4, 5, 6, 7,  # top (+Z)
    0, 1, 5, 4,  # front (-Y)
    2, 3, 7, 6,  # back (+Y)
    0, 4, 7, 3,  # left (-X)
    1, 2, 6, 5,  # right (+X)
  ]
  return pts, counts, indices


def _resolve_shell_geometry(spec: dict[str, Any]) -> tuple[ContainerPreset, dict[str, float]]:
  shell_cfg = spec["shell"]
  preset_key = shell_cfg["preset"]
  base = SHELL_PRESETS[preset_key]
  preset = ContainerPreset(
    preset_id=preset_key,
    label=str(shell_cfg.get("label", base.label)),
    length_m=float(shell_cfg.get("length_m", base.length_m)),
    width_m=float(shell_cfg.get("width_m", base.width_m)),
    height_m=float(shell_cfg.get("height_m", base.height_m)),
    wall_lining_m=float(shell_cfg.get("wall_lining_m", base.wall_lining_m)),
    floor_stack_m=float(shell_cfg.get("floor_stack_m", base.floor_stack_m)),
    roof_stack_m=float(shell_cfg.get("roof_stack_m", base.roof_stack_m)),
    raised_floor_m=float(shell_cfg.get("raised_floor_m", base.raised_floor_m)),
    max_gross_weight_kg=float(shell_cfg.get("max_gross_weight_kg", base.max_gross_weight_kg)),
    min_aisle_m=float(shell_cfg.get("min_aisle_m", base.min_aisle_m)),
    stack_tiers=int(shell_cfg.get("stack_tiers", base.stack_tiers)),
    cross_member_count=int(shell_cfg.get("cross_member_count", base.cross_member_count)),
  )
  interior = {
    "x_min": preset.wall_lining_m + 0.08,
    "x_max": preset.length_m - (preset.wall_lining_m + 0.08),
    "y_min": preset.wall_lining_m,
    "y_max": preset.width_m - preset.wall_lining_m,
    "z_floor": preset.floor_stack_m + preset.raised_floor_m,
    "z_ceiling": preset.height_m - preset.roof_stack_m,
  }
  interior["clear_length_m"] = round(interior["x_max"] - interior["x_min"], 4)
  interior["clear_width_m"] = round(interior["y_max"] - interior["y_min"], 4)
  interior["clear_height_m"] = round(interior["z_ceiling"] - interior["z_floor"], 4)
  return preset, interior


def _build_shell_parts(preset: ContainerPreset, interior: dict[str, float]) -> list[dict[str, Any]]:
  """Generate parametric external + internal structural/envelope parts of the reusable Container Shell."""
  L, W, H = preset.length_m, preset.width_m, preset.height_m
  parts: list[dict[str, Any]] = []

  def _add(
    pid: str,
    sku: str,
    layer: str,
    role: str,
    material: str,
    ifc_class: str,
    predef: str,
    origin: tuple[float, float, float],
    size: tuple[float, float, float],
    mass_kg: float,
    color: tuple[float, float, float],
  ) -> None:
    parts.append(
      {
        "id": pid,
        "sku": sku,
        "layer": layer,  # "external" | "internal_shell" | "fitout"
        "role": role,
        "material": material,
        "ifc_class": ifc_class,
        "predef": predef,
        "origin_m": [round(origin[0], 4), round(origin[1], 4), round(origin[2], 4)],
        "size_m": [round(size[0], 4), round(size[1], 4), round(size[2], 4)],
        "mass_kg": round(mass_kg, 2),
        "color": list(color),
      }
    )

  # 1. 8x ISO 1161 Forged Steel Corner Castings (External structural anchors)
  cc = (0.178, 0.162, 0.118)
  for ix, x0 in (("F", 0.0), ("R", L - cc[0])):
    for iy, y0 in (("L", 0.0), ("R", W - cc[1])):
      for iz, z0 in (("B", 0.0), ("T", H - cc[2])):
        _add(
          f"ISO_CC_{ix}{iy}{iz}",
          "ISO1161-CASTING-SCW480",
          "external",
          "corner-casting",
          "SCW480-CastSteel",
          "IfcMechanicalFastener",
          "USERDEFINED",
          (x0, y0, z0),
          cc,
          11.2,
          (0.22, 0.24, 0.28),
        )

  # 2. 4x Corner Posts + 2x Bottom Side Rails + 2x Top Side Rails + Front/Rear Headers
  post_h = H - 2.0 * cc[2] - 0.01
  for ix, x0 in (("F", 0.01), ("R", L - 0.16)):
    for iy, y0 in (("L", 0.01), ("R", W - 0.16)):
      _add(
        f"POST_{ix}{iy}",
        "RHS-150x150x10-CORTEN",
        "external",
        "corner-post",
        "Corten-A-S355J2W",
        "IfcColumn",
        "COLUMN",
        (x0, y0, cc[2] + 0.005),
        (0.15, 0.15, post_h),
        118.0,
        (0.18, 0.30, 0.44),
      )

  rail_len = L - 2.0 * cc[0] - 0.01
  for iy, y0 in (("L", 0.0), ("R", W - 0.14)):
    _add(
      f"BOTTOM_RAIL_{iy}",
      "C160x65x8-CORTEN",
      "external",
      "bottom-side-rail",
      "Corten-A-S355J2W",
      "IfcBeam",
      "BEAM",
      (cc[0] + 0.005, y0, 0.01),
      (rail_len, 0.14, 0.16),
      295.0,
      (0.18, 0.30, 0.44),
    )
    _add(
      f"TOP_RAIL_{iy}",
      "RHS-120x80x6-CORTEN",
      "external",
      "top-side-rail",
      "Corten-A-S355J2W",
      "IfcBeam",
      "BEAM",
      (cc[0] + 0.005, y0, H - 0.125),
      (rail_len, 0.12, 0.115),
      215.0,
      (0.18, 0.30, 0.44),
    )

  # 3. External Corrugated Corten-A Cladding (Left/Right Walls, Front Wall, Roof, Rear Double Doors, Utility Bulkhead)
  skin_t = 0.032
  wall_h = H - 0.30
  _add(
    "EXT_WALL_LEFT",
    "CORTEN-CORRUGATED-2MM",
    "external",
    "corrugated-wall",
    "Corten-A-Painted",
    "IfcWall",
    "SOLIDWALL",
    (0.18, 0.0, 0.175),
    (L - 0.36, skin_t, wall_h),
    420.0,
    (0.24, 0.38, 0.52),
  )
  # Right wall split around side escape door (x in [9.6, 10.6])
  _add(
    "EXT_WALL_RIGHT_A",
    "CORTEN-CORRUGATED-2MM",
    "external",
    "corrugated-wall",
    "Corten-A-Painted",
    "IfcWall",
    "SOLIDWALL",
    (0.18, W - skin_t, 0.175),
    (9.35, skin_t, wall_h),
    340.0,
    (0.24, 0.38, 0.52),
  )
  _add(
    "EXT_ESCAPE_DOOR",
    "FIRE-PANIC-DOOR-900x2100",
    "external",
    "escape-door",
    "GalvSteel-FireRated",
    "IfcDoor",
    "DOOR",
    (9.58, W - 0.055, 0.18),
    (0.96, 0.055, 2.12),
    68.0,
    (0.78, 0.80, 0.82),
  )
  _add(
    "EXT_WALL_RIGHT_B",
    "CORTEN-CORRUGATED-2MM",
    "external",
    "corrugated-wall",
    "Corten-A-Painted",
    "IfcWall",
    "SOLIDWALL",
    (10.58, W - skin_t, 0.175),
    (L - 10.76, skin_t, wall_h),
    65.0,
    (0.24, 0.38, 0.52),
  )
  _add(
    "EXT_ROOF_DECK",
    "CORTEN-ROOF-CORRUGATED",
    "external",
    "corrugated-roof",
    "Corten-A-Painted",
    "IfcRoof",
    "FLAT_ROOF",
    (0.18, 0.145, H - 0.045),
    (L - 0.36, W - 0.29, 0.045),
    460.0,
    (0.26, 0.40, 0.54),
  )
  _add(
    "EXT_FRONT_BULKHEAD",
    "CORTEN-FRONT-PANEL",
    "external",
    "front-wall",
    "Corten-A-Painted",
    "IfcWall",
    "SOLIDWALL",
    (0.0, 0.175, 0.13),
    (0.04, W - 0.35, H - 0.26),
    125.0,
    (0.20, 0.34, 0.48),
  )
  _add(
    "EXT_UTILITY_TAP_BOX",
    "MEP-BULKHEAD-IP65",
    "external",
    "utility-interface-box",
    "SS304-NEMA4X",
    "IfcBuildingElementProxy",
    "USERDEFINED",
    (-0.22, 0.35, 0.45),
    (0.21, 1.40, 1.20),
    85.0,
    (0.70, 0.74, 0.78),
  )
  _add(
    "EXT_RAIN_HOOD_LOUVER",
    "RAIN-HOOD-LOUVER-1200x650",
    "external",
    "rain-hood-louver",
    "GalvSteel-Painted",
    "IfcBuildingElementProxy",
    "USERDEFINED",
    (-0.20, 0.45, 1.75),
    (0.19, 1.20, 0.65),
    42.0,
    (0.58, 0.62, 0.66),
  )
  _add(
    "EXT_FWS_SUPPLY_FLANGE",
    "FLANGE-DN150-PN16-SS304",
    "external",
    "dn150-flange",
    "SS304-Machined",
    "IfcPipeFitting",
    "JUNCTION",
    (-0.15, 1.82, 0.65),
    (0.14, 0.285, 0.285),
    18.5,
    (0.16, 0.46, 0.84),
  )
  _add(
    "EXT_FWS_RETURN_FLANGE",
    "FLANGE-DN150-PN16-SS304",
    "external",
    "dn150-flange",
    "SS304-Machined",
    "IfcPipeFitting",
    "JUNCTION",
    (-0.15, 1.82, 1.10),
    (0.14, 0.285, 0.285),
    18.5,
    (0.84, 0.24, 0.20),
  )
  # Rear Double Cargo Doors (2 leaves)
  door_w = (W - 0.38) / 2.0 - 0.01
  _add(
    "EXT_CARGO_DOOR_L",
    "ISO-CARGO-DOOR-LEAF",
    "external",
    "cargo-door",
    "Corten-A-Painted",
    "IfcDoor",
    "DOOR",
    (L - 0.05, 0.18, 0.14),
    (0.05, door_w, H - 0.28),
    110.0,
    (0.20, 0.34, 0.48),
  )
  _add(
    "EXT_CARGO_DOOR_R",
    "ISO-CARGO-DOOR-LEAF",
    "external",
    "cargo-door",
    "Corten-A-Painted",
    "IfcDoor",
    "DOOR",
    (L - 0.05, 0.20 + door_w, 0.14),
    (0.05, door_w, H - 0.28),
    110.0,
    (0.20, 0.34, 0.48),
  )

  # 4. Internal Structural Chassis: Transverse Floor Cross-Members + Checker-Plate Subfloor
  n_xm = preset.cross_member_count
  xm_span_y = W - 0.31
  xm_step = (L - 0.70) / max(n_xm - 1, 1)
  for idx in range(n_xm):
    x_pos = 0.32 + idx * xm_step
    _add(
      f"CHASSIS_XM_{idx + 1:02d}",
      "C120x50x5-Q355B",
      "internal_shell",
      "floor-cross-member",
      "Q355B-Steel",
      "IfcBeam",
      "JOIST",
      (x_pos, 0.155, 0.02),
      (0.055, xm_span_y, 0.12),
      26.5,
      (0.36, 0.40, 0.44),
    )

  _add(
    "INT_SUBFLOOR_DECK",
    "CHECKER-PLATE-3MM-Q235",
    "internal_shell",
    "subfloor-deck",
    "Q235B-AntiSlip",
    "IfcSlab",
    "FLOOR",
    (0.20, 0.155, 0.148),
    (L - 0.40, W - 0.31, 0.025),
    480.0,
    (0.45, 0.48, 0.52),
  )

  # 5. Internal Fire/Thermal Insulation Lining (A1 Rockwool + Galvanized Interior Liner)
  ins_t = max(0.05, preset.wall_lining_m - skin_t - 0.01)
  lin_z0 = preset.floor_stack_m + 0.005
  lin_h = H - preset.roof_stack_m - lin_z0 - 0.01
  _add(
    "INT_LINING_LEFT",
    "ROCKWOOL-A1-80MM-GALV",
    "internal_shell",
    "thermal-fire-lining",
    "A1-Rockwool-GalvSteel",
    "IfcCovering",
    "INSULATION",
    (0.20, skin_t + 0.005, lin_z0),
    (L - 0.40, ins_t, lin_h),
    260.0,
    (0.86, 0.88, 0.90),
  )
  _add(
    "INT_LINING_RIGHT",
    "ROCKWOOL-A1-80MM-GALV",
    "internal_shell",
    "thermal-fire-lining",
    "A1-Rockwool-GalvSteel",
    "IfcCovering",
    "INSULATION",
    (0.20, W - skin_t - ins_t - 0.005, lin_z0),
    (9.30, ins_t, lin_h),
    210.0,
    (0.86, 0.88, 0.90),
  )
  _add(
    "INT_LINING_CEILING",
    "ROCKWOOL-A1-80MM-CEIL",
    "internal_shell",
    "ceiling-fire-lining",
    "A1-Rockwool-GalvSteel",
    "IfcCovering",
    "CEILING",
    (0.20, preset.wall_lining_m, H - preset.roof_stack_m + 0.01),
    (L - 0.40, W - 2.0 * preset.wall_lining_m, 0.08),
    240.0,
    (0.88, 0.90, 0.92),
  )

  # 6. Optional Raised Access Floor Static Plenum (for wide-body cabin or air-cooled spec)
  if preset.raised_floor_m >= 0.15:
    _add(
      "INT_RAISED_FLOOR_DECK",
      "ANTISTATIC-HPL-600X600",
      "internal_shell",
      "raised-access-floor",
      "SteelEncapsulated-HPL",
      "IfcCovering",
      "FLOORING",
      (interior["x_min"], interior["y_min"] + 0.01, preset.floor_stack_m + preset.raised_floor_m - 0.04),
      (interior["clear_length_m"], interior["clear_width_m"] - 0.02, 0.036),
      620.0,
      (0.70, 0.74, 0.78),
    )

  # 7. Overhead Unistrut MEP Hanger Rails (2x longitudinal C41x41 channels)
  rail_z = interior["z_ceiling"] - 0.055
  for idx, y_frac in enumerate((0.28, 0.72)):
    _add(
      f"INT_MEP_UNISTRUT_{idx + 1}",
      "UNISTRUT-C41x41-HDG",
      "internal_shell",
      "overhead-mep-rail",
      "HDG-Steel",
      "IfcMember",
      "STRINGER",
      (interior["x_min"], interior["y_min"] + interior["clear_width_m"] * y_frac, rail_z),
      (interior["clear_length_m"], 0.041, 0.041),
      42.0,
      (0.58, 0.62, 0.66),
    )

  return parts


def _build_fitout_parts(profile: str, preset: ContainerPreset, interior: dict[str, float]) -> list[dict[str, Any]]:
  """Generate pluggable domain fit-out equipment inside the Shell's exact interior clear volume."""
  if profile == "empty_shell":
    return []

  x0 = interior["x_min"] + 0.12
  y0 = interior["y_min"] + 0.08
  z0 = interior["z_floor"] + 0.01
  cw = interior["clear_width_m"]
  ch = interior["clear_height_m"]
  parts: list[dict[str, Any]] = []

  def _eq(
    eid: str,
    sku: str,
    role: str,
    origin: tuple[float, float, float],
    size: tuple[float, float, float],
    mass_kg: float,
    color: tuple[float, float, float],
    ifc_class: str = "IfcBuildingElementProxy",
    predef: str = "USERDEFINED",
  ) -> None:
    parts.append(
      {
        "id": eid,
        "sku": sku,
        "layer": "fitout",
        "role": role,
        "material": "Equipment-Assembly",
        "ifc_class": ifc_class,
        "predef": predef,
        "origin_m": [round(origin[0], 4), round(origin[1], 4), round(origin[2], 4)],
        "size_m": [round(size[0], 4), round(size[1], 4), round(size[2], 4)],
        "mass_kg": round(mass_kg, 2),
        "color": list(color),
      }
    )

  rack_h = min(2.22, ch - 0.34)
  rack_d = min(1.18, cw - preset.min_aisle_m - 0.16)
  mep_z = z0 + rack_h + 0.08

  if profile == "liquid_cooling_it":
    # End-bay CDU + 25um Filter + Buffer Tank + 8x Liquid Racks (with 18U Manifolds) + CRAH + Overhead Busway & FWS Pipes + Fire Cylinders
    _eq("FIT_CDU_2MW", "CDU-2000KW-L2L-N1", "cdu", (x0, y0, z0), (1.15, min(1.15, rack_d), min(2.15, rack_h)), 1150.0, (0.14, 0.46, 0.72), "IfcHeatExchanger", "PLATE")
    _eq("FIT_FILTER_25UM", "FLT-25UM-SS316L-DN80", "micron-filter", (x0 + 1.25, y0 + 0.25, z0), (0.28, 0.28, 0.72), 24.0, (0.68, 0.72, 0.76), "IfcFilter", "WATERFILTER")
    _eq("FIT_BUFFER_TANK", "BUF-EXP-1500L-PN10", "buffer-tank", (x0 + 1.65, y0, z0), (0.90, 0.90, min(2.10, rack_h)), 480.0, (0.22, 0.52, 0.74), "IfcTank", "EXPANSION")
    for idx in range(8):
      rx = x0 + 2.75 + idx * 0.68
      _eq(f"FIT_LC_RACK_{idx + 1:02d}", "ORV3-48OU-LC-RACK", "liquid-cooled-rack", (rx, y0, z0), (0.60, rack_d, rack_h), 1280.0, (0.12, 0.16, 0.22))
      _eq(f"FIT_MANIFOLD_{idx + 1:02d}", "MAN-18U-SS316L-DN40", "rack-manifold", (rx + 0.04, y0 + rack_d + 0.02, z0 + 0.08), (0.09, 0.08, rack_h - 0.20), 18.5, (0.16, 0.45, 0.85), "IfcPipeSegment", "RIGIDSEGMENT")
    _eq("FIT_CRAH_END", "CRAH-250KW-EC", "crah", (x0 + 8.35, y0, z0), (1.45, min(1.05, rack_d), min(2.15, rack_h)), 880.0, (0.30, 0.56, 0.68), "IfcUnitaryEquipment", "AIRHANDLER")
    _eq("FIT_FIRE_CYLINDERS", "FM200-2X120L-SKID", "fire-suppression", (x0 + 10.0, y0, z0), (0.85, 0.50, 1.65), 310.0, (0.82, 0.16, 0.16))
    # Overhead Busway + FWS Supply/Return Pipes
    _eq("FIT_BUSWAY_OVERHEAD", "KTC-1600A-BUSWAY", "busway", (x0 + 2.6, y0 + 0.20, mep_z), (6.0, 0.18, 0.14), 240.0, (0.82, 0.52, 0.18), "IfcCableSegment", "BUSBARSEGMENT")
    _eq("FIT_FWS_SUPPLY_PIPE", "PIPE-DN125-SS304-INS", "fws-pipe", (x0 + 0.2, y0 + 0.52, mep_z), (8.2, 0.16, 0.16), 195.0, (0.15, 0.45, 0.85), "IfcPipeSegment", "RIGIDSEGMENT")
    _eq("FIT_FWS_RETURN_PIPE", "PIPE-DN125-SS304-INS", "fws-pipe", (x0 + 0.2, y0 + 0.76, mep_z), (8.2, 0.16, 0.16), 195.0, (0.85, 0.24, 0.20), "IfcPipeSegment", "RIGIDSEGMENT")

  elif profile == "air_cooling_it":
    _eq("FIT_CRAH_A", "CRAH-300KW-EC", "crah", (x0, y0, z0), (1.50, min(1.05, rack_d), min(2.15, rack_h)), 920.0, (0.30, 0.56, 0.68), "IfcUnitaryEquipment", "AIRHANDLER")
    for idx in range(10):
      rx = x0 + 1.70 + idx * 0.68
      _eq(f"FIT_AIR_RACK_{idx + 1:02d}", "EIA-42U-AIR-RACK", "air-cooled-rack", (rx, y0, z0), (0.60, rack_d, rack_h), 780.0, (0.18, 0.22, 0.28))
    _eq("FIT_CRAH_B", "CRAH-300KW-EC", "crah", (x0 + 8.70, y0, z0), (1.50, min(1.05, rack_d), min(2.15, rack_h)), 920.0, (0.30, 0.56, 0.68), "IfcUnitaryEquipment", "AIRHANDLER")
    _eq("FIT_BUSWAY_A", "KTC-1600A-BUSWAY", "busway", (x0 + 1.6, y0 + 0.20, mep_z), (7.0, 0.18, 0.14), 260.0, (0.82, 0.52, 0.18), "IfcCableSegment", "BUSBARSEGMENT")
    _eq("FIT_CABLE_TRAY", "TRAY-LADDER-400", "cable-tray", (x0 + 1.6, y0 + 0.52, mep_z), (7.0, 0.35, 0.12), 110.0, (0.60, 0.64, 0.68), "IfcCableCarrierSegment", "CABLELADDERSEGMENT")

  elif profile == "power_distribution":
    _eq("FIT_MV_SWG_1", "MV-SWG-10KV-1250A", "mv-switchgear", (x0, y0, z0), (1.0, min(1.25, rack_d), min(2.15, rack_h)), 780.0, (0.36, 0.40, 0.46), "IfcElectricDistributionBoard", "SWITCHBOARD")
    _eq("FIT_MV_SWG_2", "MV-SWG-10KV-1250A", "mv-switchgear", (x0 + 1.15, y0, z0), (1.0, min(1.25, rack_d), min(2.15, rack_h)), 780.0, (0.36, 0.40, 0.46), "IfcElectricDistributionBoard", "SWITCHBOARD")
    _eq("FIT_DRY_TX_2500", "TRIHAL-2500KVA-DRY", "dry-transformer", (x0 + 2.45, y0, z0), (2.00, min(1.30, rack_d), min(2.10, rack_h)), 5200.0, (0.76, 0.46, 0.18), "IfcTransformer", "VOLTAGE")
    _eq("FIT_LV_MSB_A", "MSB-400V-4000A-UFES", "lv-switchboard", (x0 + 4.85, y0, z0), (2.40, min(1.15, rack_d), min(2.15, rack_h)), 1650.0, (0.28, 0.34, 0.42), "IfcElectricDistributionBoard", "SWITCHBOARD")
    _eq("FIT_LV_MSB_B", "MSB-400V-4000A-UFES", "lv-switchboard", (x0 + 7.45, y0, z0), (2.40, min(1.15, rack_d), min(2.15, rack_h)), 1650.0, (0.28, 0.34, 0.42), "IfcElectricDistributionBoard", "SWITCHBOARD")
    _eq("FIT_SHAPED_BUSBAR", "CU-TMY-3X100X10-Z", "shaped-busbar", (x0 + 4.45, y0 + 0.35, mep_z), (3.20, 0.24, 0.16), 120.0, (0.85, 0.50, 0.20), "IfcCableSegment", "BUSBARSEGMENT")
    _eq("FIT_FIRE_PWR", "NOVEC1230-SKID", "fire-suppression", (x0 + 10.1, y0, z0), (0.80, 0.50, 1.65), 290.0, (0.82, 0.16, 0.16))

  elif profile == "panama_power":
    _eq("FIT_PANAMA_TX_BAY", "PANAMA-10KV-PS-TX", "phase-shift-transformer", (x0, y0, z0), (2.40, min(1.30, rack_d), min(2.15, rack_h)), 5400.0, (0.20, 0.38, 0.62), "IfcTransformer", "RECTIFIER")
    for idx in range(4):
      px = x0 + 2.65 + idx * 1.35
      _eq(f"FIT_PANAMA_RECT_{idx + 1}", "PANAMA-800VDC-RECT-600KW", "dc-rectifier-bay", (px, y0, z0), (1.20, min(1.15, rack_d), min(2.15, rack_h)), 1120.0, (0.16, 0.48, 0.70), "IfcElectricDistributionBoard", "DISTRIBUTIONBOARD")
    _eq("FIT_PANAMA_DC_OUT", "DC-800V-OUT-CABINET", "dc-output-switchboard", (x0 + 8.15, y0, z0), (1.60, min(1.15, rack_d), min(2.15, rack_h)), 980.0, (0.28, 0.34, 0.42), "IfcElectricDistributionBoard", "SWITCHBOARD")
    _eq("FIT_PANAMA_DC_BUS", "DC-BUSBAR-800V-3200A", "dc-busbar", (x0 + 2.5, y0 + 0.30, mep_z), (6.5, 0.22, 0.16), 210.0, (0.85, 0.50, 0.20), "IfcCableSegment", "BUSBARSEGMENT")

  elif profile == "bess_battery":
    for idx in range(10):
      bx = x0 + idx * 0.82
      _eq(f"FIT_LFP_RACK_{idx + 1:02d}", "LFP-314AH-372KWH-RACK", "battery-rack", (bx, y0, z0), (0.74, min(1.10, rack_d), min(2.15, rack_h)), 1450.0, (0.18, 0.56, 0.38))
    _eq("FIT_BESS_PCS", "PCS-1500KW-BIDIR", "pcs-inverter", (x0 + 8.40, y0, z0), (1.40, min(1.15, rack_d), min(2.15, rack_h)), 1420.0, (0.28, 0.36, 0.44), "IfcElectricDistributionBoard", "SWITCHBOARD")
    _eq("FIT_BESS_CHILLER", "BESS-LIQUID-CHILLER-60KW", "bess-chiller", (x0 + 9.95, y0, z0), (0.95, min(1.00, rack_d), min(2.05, rack_h)), 480.0, (0.22, 0.52, 0.72), "IfcChiller", "AIRCOOLED")
    _eq("FIT_BESS_FIRE", "PERFLUOROHEXANONE-SKID", "fire-suppression", (x0 + 0.2, y0 + 0.30, mep_z), (8.0, 0.14, 0.14), 125.0, (0.82, 0.16, 0.16))

  return parts


def _run_pynite_container_frame(
  preset: ContainerPreset,
  gross_mass_kg: float,
  fire_hours: float,
  violations: list[dict[str, Any]],
) -> dict[str, Any]:
  """Run Pynite 3D chassis & corner-post frame analysis under 4-point corner lifting + ISO stacking + ISO 834 fire."""
  L, W, H = preset.length_m, preset.width_m, preset.height_m
  model = FEModel3D()
  model.add_material("CortenA", E=2.06e11, G=7.9e10, nu=0.30, rho=STEEL_DENSITY_KG_M3)
  # Bottom longitudinal C-rail + floor composite I_z/I_y, top rail, and corner post RHS150x150x10
  model.add_section("BottomRail", A=4.8e-3, Iy=1.4e-5, Iz=3.2e-5, J=1.8e-6)
  model.add_section("TopRail", A=2.8e-3, Iy=5.5e-6, Iz=9.5e-6, J=1.2e-6)
  model.add_section("CornerPost", A=5.6e-3, Iy=1.8e-5, Iz=1.8e-5, J=2.6e-5)
  model.add_section("SideWallWeb", A=3.2e-3, Iy=4.0e-6, Iz=4.0e-6, J=5.0e-7)

  # 8 corner nodes + mid-span nodes on bottom & top rails (stressed-skin corrugated side-wall truss action)
  model.add_node("N_FLB", 0.0, 0.0, 0.0)
  model.add_node("N_FRB", 0.0, W, 0.0)
  model.add_node("N_RLB", L, 0.0, 0.0)
  model.add_node("N_RRB", L, W, 0.0)
  model.add_node("N_MLB", L / 2.0, 0.0, 0.0)
  model.add_node("N_MRB", L / 2.0, W, 0.0)

  model.add_node("N_FLT", 0.0, 0.0, H)
  model.add_node("N_FRT", 0.0, W, H)
  model.add_node("N_RLT", L, 0.0, H)
  model.add_node("N_RRT", L, W, H)
  model.add_node("N_MLT", L / 2.0, 0.0, H)
  model.add_node("N_MRT", L / 2.0, W, H)

  for n in ("N_FLB", "N_FRB", "N_RLB", "N_RRB"):
    model.def_support(n, True, True, True, False, False, False)

  # Longitudinal rails + corner posts + end headers + corrugated side-wall stressed-skin shear diagonals
  for name, n1, n2, sec in (
    ("BL1", "N_FLB", "N_MLB", "BottomRail"),
    ("BL2", "N_MLB", "N_RLB", "BottomRail"),
    ("BR1", "N_FRB", "N_MRB", "BottomRail"),
    ("BR2", "N_MRB", "N_RRB", "BottomRail"),
    ("TL1", "N_FLT", "N_MLT", "TopRail"),
    ("TL2", "N_MLT", "N_RLT", "TopRail"),
    ("TR1", "N_FRT", "N_MRT", "TopRail"),
    ("TR2", "N_MRT", "N_RRT", "TopRail"),
    ("P_FL", "N_FLB", "N_FLT", "CornerPost"),
    ("P_FR", "N_FRB", "N_FRT", "CornerPost"),
    ("P_RL", "N_RLB", "N_RLT", "CornerPost"),
    ("P_RR", "N_RRB", "N_RRT", "CornerPost"),
    ("W_ML", "N_MLB", "N_MLT", "SideWallWeb"),
    ("W_MR", "N_MRB", "N_MRT", "SideWallWeb"),
    ("D_L1", "N_FLB", "N_MLT", "SideWallWeb"),
    ("D_L2", "N_MLT", "N_RLB", "SideWallWeb"),
    ("D_L3", "N_FLT", "N_MLB", "SideWallWeb"),
    ("D_L4", "N_MLB", "N_RLT", "SideWallWeb"),
    ("D_R1", "N_FRB", "N_MRT", "SideWallWeb"),
    ("D_R2", "N_MRT", "N_RRB", "SideWallWeb"),
    ("D_R3", "N_FRT", "N_MRB", "SideWallWeb"),
    ("D_R4", "N_MRB", "N_RRT", "SideWallWeb"),
    ("E_FB", "N_FLB", "N_FRB", "BottomRail"),
    ("E_RB", "N_RLB", "N_RRB", "BottomRail"),
    ("E_MB", "N_MLB", "N_MRB", "BottomRail"),
    ("E_FT", "N_FLT", "N_FRT", "TopRail"),
    ("E_RT", "N_RLT", "N_RRT", "TopRail"),
  ):
    model.add_member(name, n1, n2, "CortenA", sec)

  # Uniform gross load shared by both rails. No sling or local attachment model.
  q_rail_n_m = (gross_mass_kg * 9.81 * LIFT_FACTOR) / (2.0 * L)
  for mname in ("BL1", "BL2", "BR1", "BR2"):
    model.add_member_dist_load(mname, "Fz", -q_rail_n_m, -q_rail_n_m, case="Lift")

  # Corner stacking load on 4 top corner castings (stack_tiers - 1 containers above)
  stack_n_per_post = max(0, preset.stack_tiers - 1) * (preset.max_gross_weight_kg * 9.81 / 4.0)
  for n in ("N_FLT", "N_FRT", "N_RLT", "N_RRT"):
    model.add_node_load(n, "FZ", -stack_n_per_post, case="Stack")

  model.add_load_combo("ULS_LIFT_STACK", {"Lift": 1.0, "Stack": 1.0})
  model.analyze(check_statics=False)

  defl_mm = round(max(abs(model.nodes["N_MLB"].DZ["ULS_LIFT_STACK"]), abs(model.nodes["N_MRB"].DZ["ULS_LIFT_STACK"])) * 1000.0, 2)
  allow_defl_mm = round((L * 1000.0) / 300.0, 2)
  # Euler buckling capacity of RHS150x150x10 corner post (L_eff = H)
  p_cr_n = (math.pi ** 2 * 2.06e11 * 1.8e-5) / (H ** 2)
  fy_pa = 355.0e6
  p_yield_n = 5.6e-3 * fy_pa
  p_post_cap = min(p_cr_n, p_yield_n) * 0.85
  post_axial = max(abs(model.members[p].axial(0.0, "ULS_LIFT_STACK")) for p in ("P_FL", "P_FR", "P_RL", "P_RR"))
  post_util = round(post_axial / max(p_post_cap, 1.0), 4)

  if defl_mm > allow_defl_mm or post_util > 1.0:
    _add_violation(
      violations,
      "CNT-STRUCT-PYNITE-001",
      "container_frame",
      f"Pynite 3D container frame failed: mid-span deflection {defl_mm:.2f} mm (limit {allow_defl_mm:.1f} mm), corner-post util {post_util:.3f}.",
    )

  # ISO 834 protected steel frame temperature with rockwool lining (Ap/V ~ 140 m^-1, dp = 50mm A1 rockwool)
  steel_t_c = round(
    _iso834_protected_steel_temp(
      duration_hours=fire_hours,
      ap_v_per_m=140.0,
      dp_mm=50.0,
      lambda_p_w_mk=0.08,
      rho_p_kg_m3=ROCKWOOL_DENSITY_KG_M3,
    ),
    2,
  )
  ky = round(_ec3_ky(steel_t_c), 4)
  if steel_t_c > 550.0 or ky < 0.55:
    _add_violation(
      violations,
      "CNT-FIRE-001",
      "rockwool_fire_lining",
      f"ISO 834 {fire_hours:.1f}hr steel frame temperature {steel_t_c:.1f} C (k_y={ky:.3f}) breaches 550 C / 0.55 limit.",
    )

  return {
    "solver": "Pynite-FEModel3D",
    "lift_basis": {
      "factor": LIFT_FACTOR, "legacy_factor": 1.25,
      "source": "spec/standards/invariants-registry.json#INV-STR-001",
      "scope": "reference only: four corners, equal rail loads; rigging and local attachments not verified",
      "rail_load_n_m": q_rail_n_m,
    },
    "midspan_deflection_mm": defl_mm,
    "allowable_deflection_mm": allow_defl_mm,
    "corner_post_axial_kn": round(post_axial / 1000.0, 2),
    "corner_post_utilization": post_util,
    "iso834_fire_hours": fire_hours,
    "iso834_steel_temp_c": steel_t_c,
    "ec3_ky_factor": ky,
  }


def _build_ifc4x3_and_occt_clash(
  project_name: str,
  parts: list[dict[str, Any]],
  input_digest: str,
  violations: list[dict[str, Any]],
) -> tuple[Any, dict[str, float], list[dict[str, Any]]]:
  """Build IFC4X3 coordination model for all Shell + Fit-Out parts and run OCCT 3D clash on interior fit-out."""
  import ifcopenshell
  import ifcopenshell.api
  import ifcopenshell.geom
  import ifcopenshell.util.shape

  f = ifcopenshell.file(schema="IFC4X3")
  proj = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcProject", name=project_name)
  proj.GlobalId = _guid("project")
  proj.Description = input_digest
  ifcopenshell.api.run("unit.assign_unit", f, length={"is_metric": True, "raw": "METRE"})
  ctx = ifcopenshell.api.run("context.add_context", f, context_type="Model")
  body = ifcopenshell.api.run("context.add_context", f, context_type="Model", context_identifier="Body", target_view="MODEL_VIEW", parent=ctx)
  site = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcSite", name="Container-Site")
  site.GlobalId = _guid("site")
  bldg = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcBuilding", name=project_name)
  bldg.GlobalId = _guid("building")
  storey = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcBuildingStorey", name="Deck-L01")
  storey.GlobalId = _guid("storey")
  ifcopenshell.api.run("aggregate.assign_object", f, products=[site], relating_object=proj)
  ifcopenshell.api.run("aggregate.assign_object", f, products=[bldg], relating_object=site)
  ifcopenshell.api.run("aggregate.assign_object", f, products=[storey], relating_object=bldg)

  products_by_id: dict[str, Any] = {}
  guid_to_id: dict[str, str] = {}
  layer_by_id: dict[str, str] = {}

  for part in parts:
    eid = str(part["id"])
    ox, oy, oz = (float(v) for v in part["origin_m"])
    dx, dy, dz = (float(v) for v in part["size_m"])
    ifc_cls = str(part["ifc_class"])
    predef = str(part["predef"])
    prod = ifcopenshell.api.run("root.create_entity", f, ifc_class=ifc_cls, name=eid, predefined_type=predef)
    guid = _guid(f"part:{eid}")
    prod.GlobalId = guid
    prod.Tag = str(part["sku"])
    if predef == "USERDEFINED":
      prod.ObjectType = str(part["role"]).upper().replace("-", "_")
    ifcopenshell.api.run("spatial.assign_container", f, products=[prod], relating_structure=storey)

    prof = f.create_entity(
      "IfcRectangleProfileDef",
      ProfileType="AREA",
      XDim=dx,
      YDim=dy,
      Position=f.create_entity("IfcAxis2Placement2D", Location=f.create_entity("IfcCartesianPoint", Coordinates=(dx / 2.0, dy / 2.0))),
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
    rep_shape = f.create_entity("IfcShapeRepresentation", ContextOfItems=body, RepresentationIdentifier="Body", RepresentationType="SweptSolid", Items=[solid])
    prod.Representation = f.create_entity("IfcProductDefinitionShape", Representations=[rep_shape])
    ifcopenshell.api.run(
      "geometry.edit_object_placement",
      f,
      product=prod,
      matrix=[[1, 0, 0, ox], [0, 1, 0, oy], [0, 0, 1, oz], [0, 0, 0, 1]],
    )
    pset = ifcopenshell.api.run("pset.add_pset", f, product=prod, name="Texsys_Container")
    ifcopenshell.api.run(
      "pset.edit_pset",
      f,
      pset=pset,
      properties={"SKU": str(part["sku"]), "Layer": str(part["layer"]), "MassKg": float(part["mass_kg"]), "Digest": input_digest[:16]},
    )
    products_by_id[eid] = prod
    guid_to_id[guid] = eid
    layer_by_id[eid] = str(part["layer"])

  settings = ifcopenshell.geom.settings()
  tree = ifcopenshell.geom.tree()
  occt_volumes: dict[str, float] = {}
  iterator = ifcopenshell.geom.iterator(settings, f, 1)
  if iterator.initialize():
    while True:
      elem = iterator.get()
      tree.add_element(elem)
      eid = guid_to_id.get(elem.guid)
      if eid is not None:
        occt_volumes[eid] = round(float(ifcopenshell.util.shape.get_volume(elem.geometry)), 6)
      if not iterator.next():
        break

  # Check collisions among all fit-out equipment and between fit-out and internal/external shell
  fitout_prods = [p for eid, p in products_by_id.items() if layer_by_id[eid] == "fitout"]
  all_prods = list(products_by_id.values())
  seen: set[tuple[str, str]] = set()
  collisions: list[dict[str, Any]] = []
  if fitout_prods:
    for clash in tree.clash_intersection_many(fitout_prods, all_prods, tolerance=0.002, check_all=True):
      id_a = guid_to_id.get(clash.a.get_argument(0), clash.a.get_argument(0))
      id_b = guid_to_id.get(clash.b.get_argument(0), clash.b.get_argument(0))
      if id_a == id_b:
        continue
      pair = (min(id_a, id_b), max(id_a, id_b))
      if pair in seen:
        continue
      seen.add(pair)
      dist = round(float(clash.distance), 5)
      collisions.append({"a": pair[0], "b": pair[1], "penetration_m": dist})
      _add_violation(violations, "CNT-OCCT-CLASH-001", f"{pair[0]}<->{pair[1]}", f"OCCT 3D clash between {pair[0]} and {pair[1]} (penetration={dist:.4f} m).")

  return f, occt_volumes, collisions


def _write_simready_container_usd(
  out_dir: Path,
  stem: str,
  preset: ContainerPreset,
  interior: dict[str, float],
  profile: str,
  parts: list[dict[str, Any]],
  report: dict[str, Any],
  brep_by_id: dict[str, BrepPartGeometry] | None = None,
) -> Path:
  """Write multi-layer SimReady OpenUSD package (external shell + internal structural/MEP fitout + AIF + ConnectionPoints)."""
  payload_dir = out_dir / "payloads"
  payload_dir.mkdir(parents=True, exist_ok=True)
  digest = report["input_digest"]

  def _define_pbr_mat(stage: Usd.Stage, path: str, color: tuple[float, float, float], metallic: float, roughness: float) -> UsdShade.Material:
    mat = UsdShade.Material.Define(stage, path)
    sh = UsdShade.Shader.Define(stage, f"{path}/PreviewSurface")
    sh.CreateIdAttr("UsdPreviewSurface")
    sh.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*color))
    sh.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(metallic)
    sh.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(roughness)
    mat.CreateSurfaceOutput().ConnectToSource(sh.ConnectableAPI(), "surface")
    return mat

  def _write_mesh_payload(target: Path, selected_parts: list[dict[str, Any]], *, rep: str, eng_valid: bool, add_physics: bool) -> None:
    st = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageMetersPerUnit(st, 1)
    UsdGeom.SetStageUpAxis(st, "Z")
    root = UsdGeom.Xform.Define(st, "/World").GetPrim()
    st.SetDefaultPrim(root)
    root.CreateAttribute("texsys:representation", Sdf.ValueTypeNames.Token, custom=True).Set(rep)
    root.CreateAttribute("texsys:engineeringValid", Sdf.ValueTypeNames.Bool, custom=True).Set(eng_valid)
    root.CreateAttribute("texsys:projectionSource", Sdf.ValueTypeNames.String, custom=True).Set("ssot-derived")
    root.CreateAttribute("texsys:sourceDigest", Sdf.ValueTypeNames.String, custom=True).Set(digest)
    root.CreateAttribute("texsys:brepBackend", Sdf.ValueTypeNames.String, custom=True).Set("netgen-occt-7.8.1")
    UsdGeom.Scope.Define(st, "/World/Looks")
    UsdGeom.Scope.Define(st, "/World/Parts")
    mat_cache: dict[str, UsdShade.Material] = {}

    for part in selected_parts:
      pid = _prim_name(part["id"])
      bp = brep_by_id.get(str(part["id"])) if brep_by_id else None
      mesh = UsdGeom.Mesh.Define(st, f"/World/Parts/{pid}")
      if bp is not None:
        pts = [Gf.Vec3f(*p) for p in bp.mesh.points]
        counts = list(bp.mesh.face_vertex_counts)
        idxs = list(bp.mesh.face_vertex_indices)
        norms = [Gf.Vec3f(*n) for n in bp.mesh.normals]
        mesh.CreatePointsAttr(Vt.Vec3fArray(pts))
        mesh.CreateFaceVertexCountsAttr(Vt.IntArray(counts))
        mesh.CreateFaceVertexIndicesAttr(Vt.IntArray(idxs))
        if len(norms) == len(pts):
          mesh.CreateNormalsAttr(Vt.Vec3fArray(norms))
          mesh.SetNormalsInterpolation(UsdGeom.Tokens.vertex)
      else:
        pts, counts, idxs = _box_mesh(tuple(part["origin_m"]), tuple(part["size_m"]))
        mesh.CreatePointsAttr(Vt.Vec3fArray(pts))
        mesh.CreateFaceVertexCountsAttr(Vt.IntArray(counts))
        mesh.CreateFaceVertexIndicesAttr(Vt.IntArray(idxs))
      mesh.CreateSubdivisionSchemeAttr("none")
      col = tuple(float(c) for c in part["color"])
      mesh.CreateDisplayColorAttr([Gf.Vec3f(*col)])
      prim = mesh.GetPrim()
      prim.CreateAttribute("texsys:identity", Sdf.ValueTypeNames.String, custom=True).Set(str(part["id"]))
      prim.CreateAttribute("texsys:sku", Sdf.ValueTypeNames.String, custom=True).Set(str(part["sku"]))
      prim.CreateAttribute("texsys:layer", Sdf.ValueTypeNames.String, custom=True).Set(str(part["layer"]))
      prim.CreateAttribute("texsys:role", Sdf.ValueTypeNames.String, custom=True).Set(str(part["role"]))
      prim.CreateAttribute("texsys:brepBackend", Sdf.ValueTypeNames.String, custom=True).Set("netgen-occt-7.8.1")
      if add_physics:
        UsdPhysics.CollisionAPI.Apply(prim)
      mat_key = _prim_name(part["role"])
      if mat_key not in mat_cache:
        is_metal = part["layer"] != "internal_shell" or "Steel" in part["material"]
        mat_cache[mat_key] = _define_pbr_mat(st, f"/World/Looks/Mat_{mat_key}", col, 0.55 if is_metal else 0.1, 0.42 if is_metal else 0.78)
      UsdShade.MaterialBindingAPI.Apply(prim).Bind(mat_cache[mat_key])
    target.write_text(st.GetRootLayer().ExportToString(), encoding="utf-8")

  ext_parts = [p for p in parts if p["layer"] == "external"]
  int_parts = [p for p in parts if p["layer"] != "external"]
  _write_mesh_payload(payload_dir / "external.usda", ext_parts, rep="promo_mesh", eng_valid=False, add_physics=False)
  _write_mesh_payload(payload_dir / "internal.usda", int_parts, rep="promo_mesh", eng_valid=False, add_physics=False)

  # Properties sublayer (SimReady aif:core:* + aif:spec:*)
  prop_st = Usd.Stage.CreateInMemory()
  UsdGeom.SetStageMetersPerUnit(prop_st, 1)
  UsdGeom.SetStageUpAxis(prop_st, "Z")
  proot = UsdGeom.Xform.Define(prop_st, "/World").GetPrim()
  prop_st.SetDefaultPrim(proot)
  aif_attrs = {
    "aif:core:manufacturer": "TexSys-Modular-Shell",
    "aif:core:modelNumber": f"{preset.preset_id.upper()}-{profile.upper()}",
    "aif:core:assetClass": "AIDC-Modular-Container-Shell",
    "aif:core:version": "1.0.0",
    "aif:core:overallWidth": float(preset.width_m),
    "aif:core:overallDepth": float(preset.length_m),
    "aif:core:overallHeight": float(preset.height_m),
    "aif:core:weight": float(report["mass_summary"]["gross_mass_kg"]),
    "aif:spec:shellPreset": preset.preset_id,
    "aif:spec:fitoutProfile": profile,
    "aif:spec:tareMassKg": float(report["mass_summary"]["shell_tare_kg"]),
    "aif:spec:fitoutMassKg": float(report["mass_summary"]["fitout_mass_kg"]),
    "aif:spec:interiorClearLengthM": float(interior["clear_length_m"]),
    "aif:spec:interiorClearWidthM": float(interior["clear_width_m"]),
    "aif:spec:interiorClearHeightM": float(interior["clear_height_m"]),
    "aif:spec:fireRatingHours": float(report["structural_pynite"]["iso834_fire_hours"]),
  }
  for k, val in aif_attrs.items():
    vtype = Sdf.ValueTypeNames.Double if isinstance(val, float) else Sdf.ValueTypeNames.String
    proot.CreateAttribute(k, vtype, custom=True).Set(val)
  (out_dir / f"{stem}_Properties.usda").write_text(prop_st.GetRootLayer().ExportToString(), encoding="utf-8")

  # Standardized External ConnectionPoints sublayer (guide prims + texsys:normal)
  cp_st = Usd.Stage.CreateInMemory()
  UsdGeom.SetStageMetersPerUnit(cp_st, 1)
  UsdGeom.SetStageUpAxis(cp_st, "Z")
  croot = UsdGeom.Xform.Define(cp_st, "/World").GetPrim()
  cp_st.SetDefaultPrim(croot)
  cp_scope = UsdGeom.Scope.Define(cp_st, "/World/ConnectionPoints")
  cp_scope.CreatePurposeAttr("guide")

  conn_defs = [
    ("power_feed_a", (-0.22, 0.55, 1.35), (-1.0, 0.0, 0.0), "power-ac-or-mv"),
    ("power_feed_b", (-0.22, 0.85, 1.35), (-1.0, 0.0, 0.0), "power-ac-or-mv"),
    ("fws_supply_dn150", (-0.22, 1.25, 0.85), (-1.0, 0.0, 0.0), "liquid-fws-supply"),
    ("fws_return_dn150", (-0.22, 1.55, 0.85), (-1.0, 0.0, 0.0), "liquid-fws-return"),
    ("pe_grounding_lug", (-0.22, 0.40, 0.50), (-1.0, 0.0, 0.0), "grounding-pe"),
    ("oob_telemetry_fiber", (-0.22, 1.10, 1.45), (-1.0, 0.0, 0.0), "network-oob"),
    ("lift_twistlock_fl", (0.089, 0.081, preset.height_m), (0.0, 0.0, 1.0), "iso1161-lift"),
    ("lift_twistlock_fr", (0.089, preset.width_m - 0.081, preset.height_m), (0.0, 0.0, 1.0), "iso1161-lift"),
    ("lift_twistlock_rl", (preset.length_m - 0.089, 0.081, preset.height_m), (0.0, 0.0, 1.0), "iso1161-lift"),
    ("lift_twistlock_rr", (preset.length_m - 0.089, preset.width_m - 0.081, preset.height_m), (0.0, 0.0, 1.0), "iso1161-lift"),
  ]
  for cname, pos, norm, ctype in conn_defs:
    xf = UsdGeom.Xform.Define(cp_st, f"/World/ConnectionPoints/{cname}")
    xf.CreatePurposeAttr("guide")
    xf.AddTranslateOp().Set(Gf.Vec3d(*pos))
    p = xf.GetPrim()
    p.CreateAttribute("texsys:normal", Sdf.ValueTypeNames.Double3, custom=True).Set(Gf.Vec3d(*norm))
    p.CreateAttribute("aif:spec:connectionType", Sdf.ValueTypeNames.String, custom=True).Set(ctype)
  (out_dir / f"{stem}_ConnectionPoints.usda").write_text(cp_st.GetRootLayer().ExportToString(), encoding="utf-8")

  # Root Assembly USD composing sublayers + external/internal payloads + cutaway/visualPurpose variants
  root_st = Usd.Stage.CreateInMemory()
  UsdGeom.SetStageMetersPerUnit(root_st, 1)
  UsdGeom.SetStageUpAxis(root_st, "Z")
  w = UsdGeom.Xform.Define(root_st, "/World").GetPrim()
  root_st.SetDefaultPrim(w)
  w.CreateAttribute("texsys:representation", Sdf.ValueTypeNames.Token, custom=True).Set("promo_mesh")
  w.CreateAttribute("texsys:engineeringValid", Sdf.ValueTypeNames.Bool, custom=True).Set(False)
  w.CreateAttribute("texsys:projectionSource", Sdf.ValueTypeNames.String, custom=True).Set("ssot-derived")
  w.CreateAttribute("texsys:sourceDigest", Sdf.ValueTypeNames.String, custom=True).Set(digest)

  UsdGeom.Xform.Define(root_st, "/World/ExternalShell")
  UsdGeom.Xform.Define(root_st, "/World/InternalStructureAndFitout")

  vset = w.GetVariantSets().AddVariantSet("visualPurpose")
  for vname in ("context", "callout", "walkthrough", "hero_render"):
    vset.AddVariant(vname)
  vset.SetVariantSelection("walkthrough")

  cut_vset = w.GetVariantSets().AddVariantSet("shellVisibility")
  for mode in ("assembled", "cutaway_internal"):
    cut_vset.AddVariant(mode)
    cut_vset.SetVariantSelection(mode)
    with cut_vset.GetVariantEditContext():
      ext_prim = UsdGeom.Imageable(root_st.GetPrimAtPath("/World/ExternalShell"))
      ext_prim.CreateVisibilityAttr().Set("invisible" if mode == "cutaway_internal" else "inherited")
  cut_vset.SetVariantSelection("assembled")

  layer = Sdf.Layer.CreateAnonymous(".usda")
  layer.ImportFromString(root_st.GetRootLayer().ExportToString())
  layer.subLayerPaths = [f"./{stem}_Properties.usda", f"./{stem}_ConnectionPoints.usda"]
  layer.GetPrimAtPath("/World/ExternalShell").payloadList.Add(Sdf.Payload("./payloads/external.usda", "/World"))
  layer.GetPrimAtPath("/World/InternalStructureAndFitout").payloadList.Add(Sdf.Payload("./payloads/internal.usda", "/World"))

  root_usd = out_dir / f"{stem}.usda"
  root_usd.write_text(layer.ExportToString(), encoding="utf-8")
  return root_usd


def _container_input_gaps(spec: dict[str, Any]) -> list[dict[str, Any]]:
  """Do not invent a container, its occupants, extra masses or a fire rating."""
  gaps = []

  def missing(rule, target, field):
    gaps.append({"rule": rule, "target": target, "reason": "missing-or-invalid-container-input",
                 "field": field, "message": f"{target}: required {field} is missing or invalid."})

  def number(value):
    return type(value) in (int, float) and math.isfinite(value)

  shell = spec.get("shell") if isinstance(spec.get("shell"), dict) else {}
  fitout = spec.get("fitout") if isinstance(spec.get("fitout"), dict) else {}
  if not isinstance(shell.get("preset"), str) or shell["preset"] not in SHELL_PRESETS:
    missing("CNT-STRUCT-PYNITE-001", "container_frame", "shell.preset")
  if fitout.get("profile") not in VALID_FITOUT_PROFILES:
    missing("CNT-WEIGHT-001", "container_mass", "fitout.profile")
  if not number(shell.get("fire_rating_hours")) or shell["fire_rating_hours"] <= 0:
    missing("CNT-FIRE-001", "rockwool_fire_lining", "shell.fire_rating_hours")
  for key in ("length_m", "width_m", "height_m", "floor_stack_m", "roof_stack_m", "wall_lining_m",
              "raised_floor_m", "max_gross_weight_kg", "min_aisle_m", "stack_tiers", "cross_member_count"):
    if key not in shell:
      continue
    value = shell[key]
    if (not number(value) or value < 0 or (value == 0 and key != "raised_floor_m")
        or (key in {"stack_tiers", "cross_member_count"} and type(value) is not int)):
      missing("CNT-STRUCT-PYNITE-001", "container_frame", "shell." + key)
  extras = fitout.get("extra_equipment", [])
  if not isinstance(extras, list):
    missing("CNT-WEIGHT-001", "container_mass", "fitout.extra_equipment")
    return gaps
  seen = set()
  for i, extra in enumerate(extras):
    identity = extra.get("id") if isinstance(extra, dict) else None
    if not isinstance(identity, str) or not identity.strip() or identity in seen:
      missing("CNT-OCCT-CLASH-001", f"fitout.extra_equipment[{i}]", "id")
      continue
    seen.add(identity)
    if not number(extra.get("mass_kg")) or extra["mass_kg"] <= 0:
      missing("CNT-WEIGHT-001", identity, "mass_kg")
    for key in ("origin_m", "size_m"):
      vector = extra.get(key)
      if (not isinstance(vector, list) or len(vector) != 3
          or not all(number(v) and (key == "origin_m" or v > 0) for v in vector)):
        missing("CNT-OCCT-CLASH-001", identity, key)
  return gaps


def _evaluate_container_internal(project_root: Path, *, spec_file: str = "src/container.spec.json") -> tuple[dict[str, Any], ContainerPreset | None, dict[str, float], str, list[dict[str, Any]], Any | None, dict[str, float]]:
  root = project_root.expanduser().resolve()
  spec_path = root / spec_file
  if not spec_path.is_file():
    return (
      {
        "schema_version": 1,
        "status": "error",
        "violations": [],
        "unresolved": [{"reason": "missing-spec", "target": spec_file, "message": f"Container spec not found: {spec_file}"}],
      },
      None,
      {},
      "empty_shell",
      [],
      None,
      {},
    )

  spec = _load_json(spec_path.read_text(encoding="utf-8"))
  unresolved = _container_input_gaps(spec)
  if unresolved:
    return ({"schema_version": 1, "status": "indeterminate", "input_digest": canonical_digest(spec),
             "violations": [], "unresolved": unresolved}, None, {}, "", [], None, {})
  preset, interior = _resolve_shell_geometry(spec)
  profile = spec["fitout"]["profile"]
  violations: list[dict[str, Any]] = []

  shell_parts = _build_shell_parts(preset, interior)
  fitout_parts = _build_fitout_parts(profile, preset, interior)
  # Allow custom fit-out equipment injection or overrides in spec
  for extra in (spec.get("fitout") or {}).get("extra_equipment", []) or []:
    fitout_parts.append(
      {
        "id": str(extra["id"]),
        "sku": str(extra.get("sku", "CUSTOM-EQUIP")),
        "layer": "fitout",
        "role": str(extra.get("role", "custom-equipment")),
        "material": "Equipment-Assembly",
        "ifc_class": "IfcBuildingElementProxy",
        "predef": "USERDEFINED",
        "origin_m": [float(v) for v in extra["origin_m"]],
        "size_m": [float(v) for v in extra["size_m"]],
        "mass_kg": float(extra["mass_kg"]),
        "color": list(extra.get("color", [0.4, 0.5, 0.6])),
      }
    )

  all_parts = shell_parts + fitout_parts
  input_digest = canonical_digest({"spec": spec, "parts": all_parts, "lift_factor": LIFT_FACTOR})

  # 1. Gross Weight & Center-of-Gravity Balance Check
  shell_tare_kg = round(sum(p["mass_kg"] for p in shell_parts), 2)
  fitout_mass_kg = round(sum(p["mass_kg"] for p in fitout_parts), 2)
  gross_mass_kg = round(shell_tare_kg + fitout_mass_kg, 2)
  cg_x = sum(p["mass_kg"] * (p["origin_m"][0] + p["size_m"][0] / 2.0) for p in all_parts) / max(gross_mass_kg, 1.0)
  cg_ecc_ratio = round(abs(cg_x - preset.length_m / 2.0) / preset.length_m, 4)
  if gross_mass_kg > preset.max_gross_weight_kg or cg_ecc_ratio > 0.14:
    _add_violation(
      violations,
      "CNT-WEIGHT-001",
      "container_mass",
      f"Gross mass {gross_mass_kg:.1f} kg (max {preset.max_gross_weight_kg:.1f} kg) or longitudinal CG eccentricity {cg_ecc_ratio:.3f} (> 0.14) exceeded.",
    )

  # 2. Interior Envelope & Maintenance Aisle Clearance Check
  min_aisle_found = interior["clear_width_m"]
  for eq in fitout_parts:
    ox, oy, oz = eq["origin_m"]
    dx, dy, dz = eq["size_m"]
    if (
      ox < interior["x_min"] - 1e-4
      or ox + dx > interior["x_max"] + 1e-4
      or oy < interior["y_min"] - 1e-4
      or oy + dy > interior["y_max"] + 1e-4
      or oz < interior["z_floor"] - 1e-4
      or oz + dz > interior["z_ceiling"] + 1e-4
    ):
      _add_violation(
        violations,
        "CNT-CLEARANCE-001",
        eq["id"],
        f"Equipment {eq['id']} breaches Shell interior lined envelope.",
      )
    if oz < interior["z_floor"] + 1.8:
      aisle_y = interior["y_max"] - (oy + dy)
      min_aisle_found = min(min_aisle_found, aisle_y)

  if fitout_parts and min_aisle_found < preset.min_aisle_m - 1e-3:
    _add_violation(
      violations,
      "CNT-CLEARANCE-001",
      "service_aisle",
      f"Service aisle width {min_aisle_found:.3f} m < required {preset.min_aisle_m:.2f} m.",
    )

  # 3. Pynite 3D Structural Lifting / Stacking & ISO 834 Fire Check
  fire_hours = float(spec["shell"]["fire_rating_hours"])
  pynite_res = _run_pynite_container_frame(preset, gross_mass_kg, fire_hours, violations)

  # 4. IFC4X3 & OCCT 3D Clash Check
  ifc_file, occt_volumes, collisions = _build_ifc4x3_and_occt_clash(
    str(spec.get("project_name", root.name)), all_parts, input_digest, violations
  )

  status = "fail" if violations else ("indeterminate" if unresolved else "pass")
  report = {
    "schema_version": 1,
    "project_name": str(spec.get("project_name", root.name)),
    "spec_file": spec_file,
    "input_digest": input_digest,
    "status": status,
    "shell_preset": preset.preset_id,
    "fitout_profile": profile,
    "interior_envelope": interior,
    "mass_summary": {
      "shell_tare_kg": shell_tare_kg,
      "fitout_mass_kg": fitout_mass_kg,
      "gross_mass_kg": gross_mass_kg,
      "max_gross_weight_kg": preset.max_gross_weight_kg,
      "cg_x_m": round(cg_x, 3),
      "cg_eccentricity_ratio": cg_ecc_ratio,
    },
    "clearance_summary": {
      "min_service_aisle_m": round(min_aisle_found, 3),
      "required_aisle_m": preset.min_aisle_m,
    },
    "structural_pynite": pynite_res,
    "occt_clash": {
      "entity_count": len(occt_volumes),
      "collision_count": len(collisions),
      "collisions": collisions,
    },
    "violations": violations,
    "unresolved": unresolved,
  }
  return report, preset, interior, profile, all_parts, ifc_file, occt_volumes


def evaluate_container_shell(project_root: Path, *, spec_file: str = "src/container.spec.json") -> dict[str, Any]:
  """Evaluate a modular ISO 40ft or wide-body container Shell + pluggable fit-out spec."""
  report, *_ = _evaluate_container_internal(project_root, spec_file=spec_file)
  return report


def _build_container_bom(parts: list[dict[str, Any]]) -> dict[str, Any]:
  shell_counts: dict[str, dict[str, Any]] = {}
  fitout_counts: dict[str, dict[str, Any]] = {}
  for p in parts:
    bucket = fitout_counts if p["layer"] == "fitout" else shell_counts
    sku = str(p["sku"])
    if sku not in bucket:
      bucket[sku] = {"sku": sku, "role": p["role"], "material": p["material"], "quantity": 0, "total_mass_kg": 0.0}
    bucket[sku]["quantity"] += 1
    bucket[sku]["total_mass_kg"] = round(bucket[sku]["total_mass_kg"] + float(p["mass_kg"]), 2)
  return {
    "schema_version": 1,
    "shell_part_count": sum(v["quantity"] for v in shell_counts.values()),
    "fitout_part_count": sum(v["quantity"] for v in fitout_counts.values()),
    "shell_items": [shell_counts[k] for k in sorted(shell_counts)],
    "fitout_items": [fitout_counts[k] for k in sorted(fitout_counts)],
  }


def container_ifc_basis(parts):
  return [{key: p[key] for key in ("id", "sku", "ifc_class", "origin_m", "size_m")} for p in parts]


def review_container_ifc(path, input_digest, schedule):
  return verify_ifc_projection(path, input_digest, schedule, "CNT-IFC-001", "CONTAINER")


def build_container_shell_simready(
  project_root: Path,
  *,
  spec_file: str = "src/container.spec.json",
  output_dir: str = "build/container-simready",
) -> dict[str, Any]:
  """Build full modular Container Shell + Fit-Out SimReady OpenUSD package, IFC4X3 (EXPRESS+OCCT), BOM, and report."""
  root = project_root.expanduser().resolve()
  report, preset, interior, profile, parts, ifc_file, occt_volumes = _evaluate_container_internal(root, spec_file=spec_file)
  if report["status"] == "error" or preset is None or ifc_file is None:
    return report

  out_path = root / output_dir
  out_path.mkdir(parents=True, exist_ok=True)
  stem = _prim_name(f"{preset.preset_id}_{profile}")

  ifc_path = out_path / "container.ifc"
  ifc_file.write(str(ifc_path))
  ifc_val = review_container_ifc(ifc_path, report["input_digest"], container_ifc_basis(parts))
  merge_projection(report, "ifc_validation", ifc_val)

  try:
    brep_parts = [build_part_brep(p) for p in parts]
    fidelity = {p.part_id: mesh_fidelity(p.mesh, float(p.shape.mass)) for p in brep_parts}
    if len(fidelity) != len(parts) or any(v["status"] != "pass" for v in fidelity.values()):
      raise RuntimeError("Unverified or duplicate positioned display mesh")
  except (RuntimeError, ValueError) as error:
    report["status"] = "error"
    report.setdefault("unresolved", []).append({"target": "container.display", "reason": "invalid-display-tessellation",
                                                "message": str(error)})
    return report
  brep_by_id = {bp.part_id: bp for bp in brep_parts}
  step_path = out_path / "container.step"
  step_info = export_assembly_step(brep_parts, step_path)

  root_usd = _write_simready_container_usd(out_path, stem, preset, interior, profile, parts, report, brep_by_id=brep_by_id)
  simready_insp = inspect_simready_usd(root_usd)
  bom = _build_container_bom(parts)

  report["step_export"] = {
    **step_info,
    "step_path": step_path.relative_to(root).as_posix(),
  }
  report["brep_mesh_summary"] = {
    "display_only": True, "part_fidelity": fidelity,
    "backend": "netgen-occt-7.8.1",
    "part_count": len(brep_parts),
    "total_vertices": sum(bp.mesh.vertex_count for bp in brep_parts),
    "total_triangles": sum(bp.mesh.triangle_count for bp in brep_parts),
  }
  report["simready_inspection"] = {
    "status": simready_insp["status"],
    "aif_compliant": simready_insp["aif_compliant"],
    "connection_points": len(simready_insp["connection_points"]),
  }
  report["artifacts"] = {
    "report": (out_path / "container.report.json").relative_to(root).as_posix(),
    "bom": (out_path / "container.bom.json").relative_to(root).as_posix(),
    "ifc": ifc_path.relative_to(root).as_posix(),
    "step": step_path.relative_to(root).as_posix(),
    "simready_usd": root_usd.relative_to(root).as_posix(),
    "external_payload": (out_path / "payloads" / "external.usda").relative_to(root).as_posix(),
    "internal_payload": (out_path / "payloads" / "internal.usda").relative_to(root).as_posix(),
  }

  write_json(out_path / "container.report.json", report)
  write_json(out_path / "container.bom.json", bom)
  return report
