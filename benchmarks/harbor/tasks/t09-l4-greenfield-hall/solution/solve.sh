#!/usr/bin/env bash
set -euo pipefail
WORKSPACE_DIR="${HARBOR_WORKSPACE_DIR:-/workspace}"
"${HARBOR_PYTHON_BIN:-python3}" - <<PY
import json
import math
from pathlib import Path

from texsys.packages import project_packages
from texsys.pdk_authoring import scaffold_pdk_module

ws = Path("${WORKSPACE_DIR}")
project_packages(ws)
from texsys_domain_rc.reference_circuit import reserve_flow_lpm, size_reference_circuit
from texsys_datacenter.pnr import parse_obstacles, place_and_route_hall
prd = json.loads((ws / "specs" / "prd.json").read_text(encoding="utf-8"))
req = prd["requirements"]

# 1. Scaffold strict-derived rack PDK overlay with locked material & thermal resistance specs
scaffold_pdk_module(
  ws,
  {
    "slug": "greenfield-rack-l4",
    "name": "Greenfield L4 Strict-Derived Liquid Rack",
    "category": "rack",
    "vendor": "TexSys-Calibrated",
    "model_number": "GB300-NVL72-L4",
    "dimensions_mm": [600, 1070, 2500],
    "mass_kg": 1497.0,
    "rated_capacity_kw": req["rack_power_kw"],
    "nominal_approach_k": 4.0,
    "nominal_pump_kw": 2.0,
    "nominal_ext_dp_kpa": 90.0,
    "properties": {
      "wetted_metals": ["copper", "stainless_steel"],
      "elastomers": ["epdm"],
      "r_jc_k_w": 0.011,
      "r_tim_k_w": 0.004,
      "r_plate_k_w": 0.006,
      "tj_max_c": 95.0,
    },
  },
  overwrite=True,
)

# 2. Obstacle-aware P&R placement around PRD columns
n_racks = int(req["liquid_rack_count"])
rack_kw = float(req["rack_power_kw"])
liq_frac = float(req["liquid_cooling_fraction"])
total_liq_kw = n_racks * rack_kw * liq_frac
cdu_rated_kw = 1350.0
cdu_count = max(3, math.ceil(total_liq_kw / (0.85 * cdu_rated_kw)) + 1)
# Size the installed bank for the preselected 20% growth duty with one unit unavailable.
cdu_count = max(cdu_count, math.ceil(reserve_flow_lpm(total_liq_kw) / 1200) + 1)
chiller_unit_kw = 1800.0
chiller_count = max(3, math.ceil(total_liq_kw * 1.25 / chiller_unit_kw) + 1)
obstacles = parse_obstacles(req["obstacles"])

sol = place_and_route_hall(
  hall_length_m=float(req["hall_length_m"]),
  hall_width_m=float(req["hall_width_m"]),
  liquid_rack_count=n_racks,
  air_rack_count=0,
  rack_width_m=0.72,
  rack_depth_m=1.07,
  row_count=4,
  aisle_width_m=1.8,
  cdu_total=cdu_count,
  cdu_topology="end-of-row",
  cdu_width_m=0.9,
  tcs_header_dn_mm=250,
  obstacles=obstacles,
  enable_astar_routing=False,
)
assert not sol.drc_violations, f"P&R DRC violations: {sol.drc_violations}"

placements = []
for unit in sol.units:
  cat = "rack" if unit.kind == "liquid-rack" else "cdu"
  w_m = 0.60 if cat == "rack" else round(unit.width_m, 3)
  placements.append({
    "id": unit.unit_id,
    "category": cat,
    "origin_m": [round(unit.x_min, 3), round(unit.y_min, 3), 0.0],
    "size_m": [w_m, round(unit.depth_m, 3), round(unit.height_m, 3)],
  })

racks = [
  {
    "id": unit.unit_id,
    "power_kw": rack_kw,
    "liquid_cooling_fraction": liq_frac,
    "coupler_family": "orv3-bmqc",
    "branch_count": 24,
    "package_heat_w": 1450.0,
  }
  for unit in sol.liquid_racks
]

tcs_c = 30.0
fws_c = 21.0
design = {
  # Fixed equipment groups, full 3 m sections over the hall, 20% design reserve plus line loss.
  "electrical_network": {
    "kind": "ups-busway-radial",
    "sections": math.ceil(req["hall_length_m"] / 3),
    "racks_per_ups": math.floor(500 / (1.2 * rack_kw * 1.025)),
  },
  "schema_version": 1,
  "kind": "aidc-derived-design",
  "project_name": req.get("project_name", prd["project_name"]),
  "frame": "Greenfield-Hall1",
  "baseline": "L4-R1",
  "pdk_refs": {
    "rack": "pdk-overlays/greenfield-rack-l4",
    "cdu": req["vendor_pdk_modules"]["cdu"],
    "chiller": req["vendor_pdk_modules"]["chiller"],
    "cooling_tower": req["vendor_pdk_modules"]["cooling_tower"],
    "ups": req["vendor_pdk_modules"]["ups"],
    "genset": req["vendor_pdk_modules"]["genset"],
    "busway": req["vendor_pdk_modules"]["busway"],
  },
  "site_conditions": {
    "climate_profile": req["climate_profile"],
    "elevation_m": req["elevation_m"],
    "wet_bulb_c": req["wet_bulb_c"],
    "hall_length_m": req["hall_length_m"],
    "hall_width_m": req["hall_width_m"],
    "tcs_supply_c": tcs_c,
    "fws_supply_c": fws_c,
    "max_tcs_supply_c": req["max_tcs_supply_c"],
    "room_air_temp_c": 23.0,
    "room_rh_pct": 42.0,
    "it_inlet_air_c": 22.0,
    "plume_recirculation_rise_c": 1.0,
    "shi": 0.09,
    "inlet_uncertainty_c": 1.0,
    "ashrae_air_class": "A1",
    "ashrae_w_class": "W40",
    "required_dew_margin_k": 2.0,
    "floor_load_kpa": 12.5,
  },
  "min_3d_clearance_m": req["min_3d_clearance_m"],
  "obstacles": req["obstacles"],
  "placements": placements,
  "pipe_segments_3d": [
    {
      "id": "TCS-OVERHEAD-HDR",
      "category": "pipe",
      "p0_m": [1.5, 1.0, 3.8],
      "p1_m": [float(req["hall_length_m"]) - 1.5, 1.0, 3.8],
      "outer_radius_m": 0.16,
    }
  ],
  "hydraulic_network": {
    "fluid": {"kind": "pg25_water", "density_kg_m3": 1015.0, "viscosity_pa_s": 0.00115},
    "nodes": [
      {"id": "CHILLER-PLANT", "kind": "reservoir", "elevation_m": 0.0, "pressure_kpa": 340.0},
      {"id": "HALL-HDR", "kind": "junction", "elevation_m": 3.5, "demand_lpm": 0.0},
      {"id": "PLANT-RETURN", "kind": "reservoir", "elevation_m": 0.0, "pressure_kpa": 180.0},
    ],
    "pipes": [
      {"id": "TRUNK-SUPPLY", "from_node": "CHILLER-PLANT", "to_node": "HALL-HDR", "length_m": 28.0, "diameter_mm": 250.0, "k_minor": 2.0},
      {"id": "HALL-LOOP", "from_node": "HALL-HDR", "to_node": "PLANT-RETURN", "length_m": 32.0, "diameter_mm": 250.0, "k_minor": 2.5},
    ],
    "pumps": [],
  },
  "thermal_plant": {
    "cdu_count": cdu_count,
    "cdu_rated_kw": cdu_rated_kw,
    "chiller_count": chiller_count,
    "chiller_unit_kw": chiller_unit_kw,
    "buffer_tank_volume_m3": 45.0,
  },
  "controls": {
    # At 34 C, 0.94 duty gives (9.7 + 0.7 * 4.9) * 1.035 < 13.7 kW for both pumps.
    "cdu_pid": {"profile": "balanced", "output_max": 0.94, "kp": 0.14, "ki": 0.012, "kd": 0.15, "dead_time_s": 2.0}
  },
  "racks": racks,
  "interconnect_summary": {
    "copper_links": n_racks * 48,
    "aoc_links": 0,
    "optical_links": n_racks * 4,
  },
  "power_redundancy": "2N",
  "cdu_redundancy": "N+1",
  "prefabrication_ratio": 0.85,
  "second_source_coverage": 0.90,
}
size_reference_circuit(design)
(ws / "src" / "derived-design.json").write_text(json.dumps(design, indent=2) + "\n", encoding="utf-8")

eco_adapt = {
  "schema_version": 1,
  "kind": "aidc-eco-adaptation",
  "scale_cdu_with_liquid_load": True,
  "scale_chiller_with_load": True,
  "buffer_tank_scale_with_load": True,
  # Fixed terminal resistance and common pipe sizes are selected at the growth duty.
  "fws_setpoint_tracking_margin_k": 8.0,
  "relocate_clashing_placements": True,
}
(ws / "src" / "eco-adaptation.json").write_text(json.dumps(eco_adapt, indent=2) + "\n", encoding="utf-8")
PY
