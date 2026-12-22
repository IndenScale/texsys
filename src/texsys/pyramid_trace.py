"""PB-02: Multi-Candidate x Multi-Scenario Evolution Trace Contract (PyramidSpaceTrace Schema v1).

Anchored directly to the repository's 36m x 24m x 9m SimReady Steel Hall
(``aidc-steel-hall-36x24x9.usda``), 68 three-tier SimReady PDK ``visual.usda`` assets,
and real NGSolve L3 FEM ``.vtu`` field meshes (``coldplate_cht_fields.vtu``, ``em_thermal_fields.vtu``).
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import math
from pathlib import Path
from typing import Any

import numpy as np

from texsys.cross_layer_identity import (
  CrossLayerIdentityIndex,
  CrossLayerIdentityRecord,
  SourceLocationAnchor,
  deterministic_ifc_guid,
  deterministic_vtu_region_id,
  svg_element_id,
)
from texsys.evidence import canonical_digest, write_json
from texsys.usd_brep import encode_sdl_token

PYRAMID_TRACE_SCHEMA_VERSION = 1
VALID_EVAL_STATUSES = frozenset({"pass", "fail", "error", "indeterminate"})

# Authoritative repo-relative SimReady USD & NGSolve VTU asset bindings
SIMREADY_ASSETS: dict[str, str] = {
  "steel_hall": "examples/steel-hall-simready-shell/build/simready-shell/aidc-steel-hall-36x24x9/aidc-steel-hall-36x24x9.usda",
  "liquid-rack": "packages/aidc-vendor-pdk/src/library/modules/supermicro-48u-dlc2-rack/assets/visual.usda",
  "nvl72-rack": "packages/aidc-vendor-pdk/src/library/modules/nvidia-gb200-nvl72-rack/assets/visual.usda",
  "cdu": "packages/aidc-vendor-pdk/src/library/modules/vertiv-liebert-xdu1350-cdu/assets/visual.usda",
  "crah": "packages/aidc-vendor-pdk/src/library/modules/vertiv-liebert-cw-300kw-crah/assets/visual.usda",
  "buffer-tank": "packages/hvac-equipment/src/library/modules/therm-expansion-tank-buffer/assets/visual.usda",
  "switchgear": "packages/electrical/src/library/modules/elec-lv-switchboard-msb/assets/visual.usda",
  "chiller": "packages/aidc-vendor-pdk/src/library/modules/carrier-30xv-500t-air-chiller/assets/visual.usda",
  "bess": "packages/aidc-vendor-pdk/src/library/modules/tesla-megapack-2xl-bess/assets/visual.usda",
  "genset": "packages/aidc-vendor-pdk/src/library/modules/cat-3516e-3000kw-genset/assets/visual.usda",
  "mep-hanger": "packages/structure/src/library/modules/shell-mep-hanger/assets/visual.usda",
  "suspension-rod": "packages/structure/src/library/modules/shell-suspension-rod/assets/visual.usda",
  "uqd": "packages/hvac-equipment/src/library/modules/therm-uqd-quick-disconnect/assets/visual.usda",
  "coldplate_vtu": "examples/aidc-thermal-cooling/build/thermal/coldplate_cht_fields.vtu",
  "busbar_vtu": "examples/aidc-power-substation/build/power/em_thermal_fields.vtu",
}


class PyramidTraceValidationError(ValueError):
  def __init__(self, message: str, *, code: str = "PYRTRACE-INVALID") -> None:
    super().__init__(message)
    self.code = code


def _utc_now() -> str:
  return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def default_aidc_hall_structure(
  *,
  hall_length_m: float = 36.0,
  hall_width_m: float = 24.0,
  slab_soffit_z_m: float = 5.40,
  primary_beam_depth_m: float = 0.70,
  secondary_beam_depth_m: float = 0.45,
) -> dict[str, Any]:
  """Structural grid aligned 1:1 with aidc-steel-hall-36x24x9.usda (6m portal bays, 24m clear span)."""
  columns = [
    {"id": f"COL-S{i + 1:02d}", "kind": "column", "x": float(x), "y": 0.0, "w": 0.45, "d": 0.45, "h": 9.0}
    for i, x in enumerate((0, 6, 12, 18, 24, 30, 36))
  ] + [
    {"id": f"COL-N{i + 1:02d}", "kind": "column", "x": float(x), "y": 24.0, "w": 0.45, "d": 0.45, "h": 9.0}
    for i, x in enumerate((0, 6, 12, 18, 24, 30, 36))
  ]
  # Interior overhead MEP pipe-rack primary & secondary H-beams tied to the 6m portal bays (X=18m, X=24m)
  beams = [
    {
      "id": "BEAM-P1",
      "kind": "primary",
      "axis": "y",
      "coord_m": 18.0,
      "start_m": 0.5,
      "end_m": 23.5,
      "top_z_m": slab_soffit_z_m,
      "depth_m": primary_beam_depth_m,
      "width_m": 0.32,
      "flange_thickness_m": 0.024,
      "web_thickness_m": 0.014,
      "steel_fy_mpa": 345.0,
      "factored_shear_kn": 185.0,
      "factored_moment_knm": 280.0,
    },
    {
      "id": "BEAM-P2",
      "kind": "primary",
      "axis": "y",
      "coord_m": 24.0,
      "start_m": 0.5,
      "end_m": 23.5,
      "top_z_m": slab_soffit_z_m,
      "depth_m": primary_beam_depth_m,
      "width_m": 0.32,
      "flange_thickness_m": 0.024,
      "web_thickness_m": 0.014,
      "steel_fy_mpa": 345.0,
      "factored_shear_kn": 165.0,
      "factored_moment_knm": 240.0,
    },
    {
      "id": "BEAM-S1",
      "kind": "secondary",
      "axis": "x",
      "coord_m": 6.0,
      "start_m": 9.2,
      "end_m": 35.5,
      "top_z_m": slab_soffit_z_m,
      "depth_m": secondary_beam_depth_m,
      "width_m": 0.22,
      "flange_thickness_m": 0.016,
      "web_thickness_m": 0.010,
      "steel_fy_mpa": 345.0,
      "factored_shear_kn": 95.0,
      "factored_moment_knm": 115.0,
    },
    {
      "id": "BEAM-S2",
      "kind": "secondary",
      "axis": "x",
      "coord_m": 12.0,
      "start_m": 9.2,
      "end_m": 35.5,
      "top_z_m": slab_soffit_z_m,
      "depth_m": secondary_beam_depth_m,
      "width_m": 0.22,
      "flange_thickness_m": 0.016,
      "web_thickness_m": 0.010,
      "steel_fy_mpa": 345.0,
      "factored_shear_kn": 95.0,
      "factored_moment_knm": 115.0,
    },
    {
      "id": "BEAM-S3",
      "kind": "secondary",
      "axis": "x",
      "coord_m": 18.0,
      "start_m": 9.2,
      "end_m": 35.5,
      "top_z_m": slab_soffit_z_m,
      "depth_m": secondary_beam_depth_m,
      "width_m": 0.22,
      "flange_thickness_m": 0.016,
      "web_thickness_m": 0.010,
      "steel_fy_mpa": 345.0,
      "factored_shear_kn": 95.0,
      "factored_moment_knm": 115.0,
    },
  ]
  fire_walls = [
    {
      "id": "WALL-FIRE-01",
      "kind": "fire_wall",
      "axis": "y",
      "coord_m": 9.2,
      "start_m": 0.4,
      "end_m": 23.6,
      "thickness_m": 0.24,
      "bottom_z_m": 0.0,
      "top_z_m": 6.20,
      "fire_rating_hr": 2.0,
    }
  ]
  return {
    "shell_usd": SIMREADY_ASSETS["steel_hall"],
    "hall_length_m": hall_length_m,
    "hall_width_m": hall_width_m,
    "slab_soffit_z_m": slab_soffit_z_m,
    "min_headroom_z_m": 2.85,
    "columns": columns,
    "beams": beams,
    "fire_walls": fire_walls,
    "members": [*columns, *beams, *fire_walls],
  }


def default_aidc_hall_equipment() -> list[dict[str, Any]]:
  """24 real SimReady liquid-cooled racks + CDUs + CRAHs + Buffer Tank + Switchgear + Exterior Yard."""
  eq: list[dict[str, Any]] = [
    {"id": "CDU-01", "kind": "cdu", "discipline": "tcs", "visual_usd": SIMREADY_ASSETS["cdu"], "x": 6.4, "y": 6.8, "z": 0.0, "w": 0.90, "d": 1.24, "h": 2.07, "rot_z_deg": 0.0, "rated_kw": 1350.0},
    {"id": "CDU-02", "kind": "cdu", "discipline": "tcs", "visual_usd": SIMREADY_ASSETS["cdu"], "x": 6.4, "y": 16.8, "z": 0.0, "w": 0.90, "d": 1.24, "h": 2.07, "rot_z_deg": 0.0, "rated_kw": 1350.0},
    {"id": "BUF-01", "kind": "buffer-tank", "discipline": "fws", "visual_usd": SIMREADY_ASSETS["buffer-tank"], "x": 3.4, "y": 11.8, "z": 0.0, "w": 1.40, "d": 1.40, "h": 2.45, "rot_z_deg": 0.0, "rated_kw": 0.0},
    {"id": "SWG-01", "kind": "switchgear", "discipline": "electrical", "visual_usd": SIMREADY_ASSETS["switchgear"], "x": 2.6, "y": 4.2, "z": 0.0, "w": 1.00, "d": 1.20, "h": 2.20, "rot_z_deg": 0.0, "rated_kw": 2500.0},
    {"id": "SWG-02", "kind": "switchgear", "discipline": "electrical", "visual_usd": SIMREADY_ASSETS["switchgear"], "x": 2.6, "y": 6.0, "z": 0.0, "w": 1.00, "d": 1.20, "h": 2.20, "rot_z_deg": 0.0, "rated_kw": 2500.0},
    {"id": "CRAH-01", "kind": "crah", "discipline": "hvac", "visual_usd": SIMREADY_ASSETS["crah"], "x": 2.2, "y": 16.4, "z": 0.0, "w": 3.03, "d": 1.12, "h": 2.54, "rot_z_deg": 0.0, "rated_kw": 300.0},
    {"id": "CRAH-02", "kind": "crah", "discipline": "hvac", "visual_usd": SIMREADY_ASSETS["crah"], "x": 2.2, "y": 19.6, "z": 0.0, "w": 3.03, "d": 1.12, "h": 2.54, "rot_z_deg": 0.0, "rated_kw": 300.0},
  ]

  # 2 rows x 12 liquid-cooled racks (supermicro-48u-dlc2-rack 46-mesh hero asset!) inside White Space X=11.8..29.4m
  for idx in range(12):
    rx = round(11.8 + idx * 1.55, 3)
    eq.append({
      "id": f"RACK-A{idx + 1:02d}",
      "kind": "liquid-rack",
      "discipline": "tcs",
      "visual_usd": SIMREADY_ASSETS["liquid-rack"],
      "row": "A",
      "x": rx,
      "y": 7.2,
      "z": 0.0,
      "w": 0.80,
      "d": 1.47,
      "h": 2.26,
      "rot_z_deg": 180.0,  # Face North into central cold aisle
      "rated_kw": 135.0,
    })
    eq.append({
      "id": f"RACK-B{idx + 1:02d}",
      "kind": "liquid-rack",
      "discipline": "tcs",
      "visual_usd": SIMREADY_ASSETS["liquid-rack"],
      "row": "B",
      "x": rx,
      "y": 16.4,
      "z": 0.0,
      "w": 0.80,
      "d": 1.47,
      "h": 2.26,
      "rot_z_deg": 0.0,  # Face South into central cold aisle
      "rated_kw": 135.0,
    })

  # Exterior SimReady Plant Context (outside north cooling yard & west power yard)
  eq.extend([
    {"id": "CHILLER-01", "kind": "chiller", "discipline": "fws", "visual_usd": SIMREADY_ASSETS["chiller"], "exterior": True, "x": 16.0, "y": 28.5, "z": 0.0, "w": 13.4, "d": 2.26, "h": 2.52, "rot_z_deg": 0.0, "rated_kw": 1750.0},
    {"id": "CHILLER-02", "kind": "chiller", "discipline": "fws", "visual_usd": SIMREADY_ASSETS["chiller"], "exterior": True, "x": 16.0, "y": 32.5, "z": 0.0, "w": 13.4, "d": 2.26, "h": 2.52, "rot_z_deg": 0.0, "rated_kw": 1750.0},
    {"id": "BESS-01", "kind": "bess", "discipline": "electrical", "visual_usd": SIMREADY_ASSETS["bess"], "exterior": True, "x": -11.5, "y": 8.0, "z": 0.0, "w": 8.80, "d": 1.65, "h": 2.79, "rot_z_deg": 0.0, "rated_kw": 1900.0},
    {"id": "GEN-01", "kind": "genset", "discipline": "electrical", "visual_usd": SIMREADY_ASSETS["genset"], "exterior": True, "x": -14.0, "y": 15.0, "z": 0.0, "w": 12.19, "d": 2.44, "h": 3.95, "rot_z_deg": 0.0, "rated_kw": 3000.0},
  ])
  return eq


def _solve_1d_moc_water_hammer(
  *,
  pipe_length_m: float,
  dn_mm: int,
  velocity_m_s: float,
  wave_speed_m_s: float,
  static_pressure_kpa_g: float = 225.0,
  valve_closure_s: float = 0.08,
  surge_arrestor_compliance: float = 0.0,
  max_allowable_kpa_g: float = 450.0,
  n_nodes: int = 24,
  duration_s: float = 1.60,
  sample_count: int = 16,
) -> dict[str, Any]:
  rho = 1024.0
  d_m = max(0.025, (dn_mm / 1000.0) * 0.94)
  area = 0.25 * math.pi * d_m * d_m
  f_darcy = 0.0175
  eff_wave_speed = wave_speed_m_s / math.sqrt(1.0 + max(0.0, surge_arrestor_compliance))
  dx = max(0.15, pipe_length_m / (n_nodes - 1))
  dt = dx / max(100.0, eff_wave_speed)
  n_steps = max(20, int(round(duration_s / dt)))

  g = 9.80665
  h_res = (static_pressure_kpa_g * 1000.0) / (rho * g)
  q0 = velocity_m_s * area
  b_imp = eff_wave_speed / (g * area)
  r_fric = f_darcy * dx / (2.0 * g * d_m * area * area)

  h = np.array([h_res - i * r_fric * q0 * abs(q0) for i in range(n_nodes)], dtype=float)
  q = np.full(n_nodes, q0, dtype=float)

  peak_p_kpa = static_pressure_kpa_g
  min_p_kpa = static_pressure_kpa_g
  peak_time_s = 0.0
  peak_node = n_nodes - 1
  peak_frame: dict[str, Any] | None = None
  frames: list[dict[str, Any]] = []
  sample_stride = max(1, n_steps // max(1, sample_count))

  for step in range(n_steps + 1):
    t = step * dt
    p_kpa = (h * rho * g) / 1000.0
    cur_max = float(np.max(p_kpa))
    cur_min = float(np.min(p_kpa))
    frame_obj = {
      "t_s": round(t, 4),
      "peak_pressure_kpa_g": round(cur_max, 2),
      "min_pressure_kpa_g": round(cur_min, 2),
      "profile_kpa_g": [round(float(v), 2) for v in p_kpa],
    }
    if cur_max > peak_p_kpa:
      peak_p_kpa = cur_max
      peak_time_s = t
      peak_node = int(np.argmax(p_kpa))
      peak_frame = frame_obj
    if cur_min < min_p_kpa:
      min_p_kpa = cur_min

    if step % sample_stride == 0 or step == n_steps:
      frames.append(frame_obj)
    if step == n_steps:
      break

    h_new = np.empty_like(h)
    q_new = np.empty_like(q)
    cp = h[:-2] + b_imp * q[:-2] - r_fric * q[:-2] * np.abs(q[:-2])
    cm = h[2:] - b_imp * q[2:] + r_fric * q[2:] * np.abs(q[2:])
    h_new[1:-1] = 0.5 * (cp + cm)
    q_new[1:-1] = (cp - cm) / (2.0 * b_imp)

    cm0 = h[1] - b_imp * q[1] + r_fric * q[1] * abs(q[1])
    h_new[0] = h_res
    q_new[0] = (h_new[0] - cm0) / b_imp

    cp_end = h[-2] + b_imp * q[-2] - r_fric * q[-2] * abs(q[-2])
    tau = max(0.0, 1.0 - (t / max(1e-4, valve_closure_s)))
    q_new[-1] = q0 * (tau ** 1.25)
    h_new[-1] = max(0.5, cp_end - b_imp * q_new[-1])
    h, q = h_new, q_new

  if peak_frame is not None and not any(abs(f["t_s"] - peak_frame["t_s"]) < 1e-6 for f in frames):
    frames.append(peak_frame)
    frames.sort(key=lambda f: f["t_s"])

  hanger_thrust_kn = ((peak_p_kpa - static_pressure_kpa_g) * 1000.0 * area) / 1000.0
  passed = (peak_p_kpa <= max_allowable_kpa_g) and (min_p_kpa >= 20.0)
  return {
    "status": "pass" if passed else "fail",
    "peak_pressure_kpa_g": round(peak_p_kpa, 2),
    "min_pressure_kpa_g": round(min_p_kpa, 2),
    "max_allowable_kpa_g": max_allowable_kpa_g,
    "peak_time_s": round(peak_time_s, 4),
    "peak_node_index": peak_node,
    "hanger_thrust_kn": round(hanger_thrust_kn, 2),
    "wave_speed_m_s": round(eff_wave_speed, 2),
    "n_nodes": n_nodes,
    "frames": frames,
  }


def _evaluate_short_circuit_and_tcc(
  *,
  busway_pex: dict[str, Any],
  upstream_pickup_a: float,
  upstream_delay_s: float,
  branch_pickup_a: float,
  branch_delay_s: float,
  transformer_mva: float = 2.5,
  transformer_uk_pct: float = 6.0,
) -> dict[str, Any]:
  u_ll = 415.0
  z_tr_ohm = (transformer_uk_pct / 100.0) * (u_ll * u_ll) / (transformer_mva * 1e6)
  z_bus_ohm = float(busway_pex.get("z_total_mohm", 4.5)) / 1000.0
  z_total_ohm = math.hypot(
    0.25 * z_tr_ohm + float(busway_pex.get("r_ac_total_mohm", 3.0)) / 1000.0,
    0.96 * z_tr_ohm + float(busway_pex.get("x_total_mohm", 2.0)) / 1000.0,
  )
  ik3_ka = (1.05 * u_ll) / (math.sqrt(3.0) * max(1e-5, z_total_ohm)) / 1000.0
  ip_ka = 1.85 * math.sqrt(2.0) * ik3_ka
  spacing_m = max(0.010, float(busway_pex.get("phase_spacing_mm", 14.0)) / 1000.0)
  lorentz_kn_per_m = (2e-7 * 0.866 * ((ip_ka * 1000.0) ** 2) / spacing_m) / 1000.0

  tcc_delta_s = upstream_delay_s - branch_delay_s
  pickup_ratio = upstream_pickup_a / max(1.0, branch_pickup_a)
  tcc_ok = (tcc_delta_s >= 0.20 - 1e-9) and (pickup_ratio >= 1.25 - 1e-9)
  hotspot_c = float(busway_pex.get("hotspot_temp_c", 72.0))
  eddy_ok = hotspot_c <= 95.0
  lorentz_ok = lorentz_kn_per_m <= 145.0

  diags: list[dict[str, Any]] = []
  unsat: list[dict[str, Any]] = []
  if not tcc_ok:
    diags.append({
      "code": "EEO-TCC-SELECTIVITY-FAIL",
      "severity": "error",
      "domain": "EEO",
      "target": "SWG-01",
      "message": f"TCC coordination overlap: dt={tcc_delta_s:.2f}s (<0.20s) or pickup ratio={pickup_ratio:.2f} (<1.25).",
      "unsat_core_ref": "tcc:SWG-01:BUS-A",
      "sensitivity_ref": "upstream_delay_s:+0.22s,upstream_pickup_a:+25%",
    })
    unsat.append({"rule": "EEO-TCC-SELECTIVITY-FAIL", "target": "SWG-01", "tcc_delta_s": round(tcc_delta_s, 3)})
  if not eddy_ok:
    diags.append({
      "code": "EEO-BUSBAR-EDDY-HOTSPOT",
      "severity": "error",
      "domain": "EEO",
      "target": busway_pex.get("net_id", "BUS-A"),
      "message": f"Busbar eddy hotspot {hotspot_c:.1f} C > 95.0 C limit (em_thermal_fields.vtu).",
      "unsat_core_ref": f"eddy:{busway_pex.get('net_id', 'BUS-A')}",
      "sensitivity_ref": "phase_spacing_mm:+12mm,cross_section_mm2:+400mm2",
    })
    unsat.append({"rule": "EEO-BUSBAR-EDDY-HOTSPOT", "target": busway_pex.get("net_id", "BUS-A"), "hotspot_temp_c": round(hotspot_c, 2)})

  frames = [
    {
      "t_s": round(i * 0.04, 3),
      "fault_current_ka": round(ik3_ka * (1.0 if 0.04 <= i * 0.04 <= branch_delay_s + 0.04 else 0.0), 2),
      "busbar_hotspot_c": round(hotspot_c + (16.0 if 0.04 <= i * 0.04 <= branch_delay_s + 0.04 else 0.0) * math.exp(-i * 0.08), 2),
      "lorentz_kn_per_m": round(lorentz_kn_per_m if i == 1 else lorentz_kn_per_m * 0.35 * math.exp(-i * 0.4), 2),
      "main_breaker_tripped": (not tcc_ok) and (i * 0.04 >= upstream_delay_s),
    }
    for i in range(12)
  ]
  return {
    "status": "pass" if (tcc_ok and eddy_ok and lorentz_ok) else "fail",
    "ik3_ka": round(ik3_ka, 2),
    "ip_ka": round(ip_ka, 2),
    "z_bus_mohm": round(z_bus_ohm * 1000.0, 3),
    "lorentz_kn_per_m": round(lorentz_kn_per_m, 2),
    "tcc_delta_s": round(tcc_delta_s, 3),
    "pickup_ratio": round(pickup_ratio, 3),
    "hotspot_temp_c": round(hotspot_c, 2),
    "vtu_asset": SIMREADY_ASSETS["busbar_vtu"],
    "diagnostics": diags,
    "unsat_core": unsat,
    "frames": frames,
  }


def _evaluate_10s_outage_thermal(
  *,
  buffer_tank_m3: float,
  tcs_header_dn_mm: int,
  far_end_flow_ratio: float,
  outage_duration_s: float = 10.0,
  total_it_kw: float = 3240.0,
  max_junction_c: float = 85.0,
) -> dict[str, Any]:
  from texsys.providers import load_synthesis_provider  # noqa: PLC0415

  synth = load_synthesis_provider("datacenter")
  AidcPlantConfig = synth.AidcPlantConfig
  CduGreyBoxSpec = synth.CduGreyBoxSpec
  DynamicScenario = synth.DynamicScenario
  run_aidc_cosim_scenario = synth.run_aidc_cosim_scenario

  extra_res = 0.045 if tcs_header_dn_mm <= 100 else 0.008
  cfg = AidcPlantConfig(
    name="aidc-pyramid-space",
    design_it_liquid_kw=total_it_kw * 0.88,
    tcs_supply_setpoint_c=32.0,
    fws_supply_setpoint_c=24.0,
    max_tcs_supply_c=45.0,
    max_rack_c=72.0,
    buffer_tank_volume_m3=buffer_tank_m3,
    pex_manifold_extra_resistance_kpa_per_kg2_s2=extra_res,
    chiller_unit_kw=1750.0,
    chiller_count=2,
    cdus=(
      CduGreyBoxSpec("CDU-01", rated_kw=1500.0, rated_flow_kg_s=32.0, approach_k=3.2),
      CduGreyBoxSpec("CDU-02", rated_kw=1500.0, rated_flow_kg_s=32.0, approach_k=3.2),
    ),
    wet_bulb_c=25.5,
  )
  sc = DynamicScenario(
    name="S2_grid_outage",
    description=f"{outage_duration_s:.0f}s Grid Outage Ride-Through",
    duration_s=max(45.0, outage_duration_s + 30.0),
    step_s=1.0,
    initial_load_fraction=1.0,
    outage_start_s=2.0,
    outage_duration_s=outage_duration_s,
    genset_sync_s=outage_duration_s,
    chiller_restart_delay_s=12.0,
  )
  cosim_res = run_aidc_cosim_scenario(cfg, sc)
  tl = cosim_res.get("thermal_limits", {}) if isinstance(cosim_res, dict) else {}
  cosim_max_tcs_c = float(tl.get("peak_tcs_supply_c", tl.get("max_tcs_supply_c", 32.0)))

  rho_cp_buf = max(0.5, buffer_tank_m3) * 1024.0 * 3.92
  q_liq_kw = total_it_kw * 0.88
  r_th_base_k = 33.0 / (max(0.45, far_end_flow_ratio) ** 0.70)

  frames: list[dict[str, Any]] = []
  peak_tj_c = 0.0
  min_chf_margin = 9.99
  t_horizon = max(14.0, outage_duration_s + 4.0)
  n_samples = 24
  for i in range(n_samples):
    t = (i / (n_samples - 1)) * t_horizon
    coast_floor = 0.42 + 0.36 * min(1.0, buffer_tank_m3 / 24.0)
    if 2.0 <= t <= 2.0 + outage_duration_s:
      dt_out = t - 2.0
      flow_mult = coast_floor + (1.0 - coast_floor) * math.exp(-dt_out / 1.8)
      loop_dt = (q_liq_kw * dt_out) / (rho_cp_buf + 480.0)
    elif t > 2.0 + outage_duration_s:
      dt_rec = t - (2.0 + outage_duration_s)
      flow_mult = 1.0 - (1.0 - coast_floor) * math.exp(-dt_rec / 2.2)
      loop_dt = ((q_liq_kw * outage_duration_s) / (rho_cp_buf + 480.0)) * math.exp(-dt_rec / 5.5)
    else:
      flow_mult = 1.0
      loop_dt = 0.0

    eff_flow = max(0.30, far_end_flow_ratio * flow_mult)
    t_supply_c = 32.0 + loop_dt
    t_j_c = t_supply_c + r_th_base_k * ((far_end_flow_ratio / eff_flow) ** 0.58)
    subcool_factor = max(0.35, (108.0 - t_supply_c) / 76.0)
    chf_margin = 1.52 * (eff_flow ** 0.72) * subcool_factor
    peak_tj_c = max(peak_tj_c, t_j_c)
    min_chf_margin = min(min_chf_margin, chf_margin)
    frames.append({
      "t_s": round(t, 3),
      "tcs_supply_c": round(t_supply_c, 2),
      "far_end_flow_pct": round(eff_flow * 100.0, 1),
      "coldplate_tj_c": round(t_j_c, 2),
      "chf_margin": round(chf_margin, 3),
    })

  passed = (peak_tj_c <= max_junction_c) and (min_chf_margin >= 1.05)
  return {
    "status": "pass" if passed else "fail",
    "cosim_max_tcs_c": round(cosim_max_tcs_c, 2),
    "peak_coldplate_tj_c": round(peak_tj_c, 2),
    "max_junction_c": max_junction_c,
    "min_chf_margin": round(min_chf_margin, 3),
    "outage_duration_s": outage_duration_s,
    "vtu_asset": SIMREADY_ASSETS["coldplate_vtu"],
    "frames": frames,
  }


def default_pyramid_candidates() -> list[dict[str, Any]]:
  return [
    {
      "candidate_id": "cand_a_geo_only",
      "label": "Candidate A (0 Geo Clashes / Physics Fragile)",
      "parent_candidate_id": None,
      "edit_diff": {"summary": "Geometry-only route (DN100 under-beam U-bends, 3.5m3 tank, fast valve, 13mm busway)"},
      "params": {
        "tcs_header_dn_mm": 100,
        "allow_web_sleeve": False,
        "buffer_tank_m3": 3.5,
        "valve_closure_s": 0.08,
        "surge_arrestor_compliance": 0.0,
        "phase_spacing_mm": 13.0,
        "busbar_cross_section_mm2": 520.0,
        "upstream_pickup_a": 1750.0,
        "upstream_delay_s": 0.14,
        "branch_pickup_a": 1580.0,
        "branch_delay_s": 0.10,
        "capex_musd": 5.84,
        "pue": 1.192,
        "wue": 0.42,
      },
    },
    {
      "candidate_id": "cand_b_transition",
      "label": "Candidate B (Hydraulic/Thermal Gradient Repair)",
      "parent_candidate_id": "cand_a_geo_only",
      "edit_diff": {
        "summary": "DN100->DN150 + AISC web sleeves + surge bladder + 0.36s soft-close, buffer 3.5->18m3",
        "changed_keys": ["tcs_header_dn_mm", "allow_web_sleeve", "buffer_tank_m3", "valve_closure_s", "surge_arrestor_compliance"],
      },
      "params": {
        "tcs_header_dn_mm": 150,
        "allow_web_sleeve": True,
        "buffer_tank_m3": 18.0,
        "valve_closure_s": 0.36,
        "surge_arrestor_compliance": 12.0,
        "phase_spacing_mm": 14.0,
        "busbar_cross_section_mm2": 560.0,
        "upstream_pickup_a": 1820.0,
        "upstream_delay_s": 0.16,
        "branch_pickup_a": 1580.0,
        "branch_delay_s": 0.10,
        "capex_musd": 6.18,
        "pue": 1.158,
        "wue": 0.39,
      },
    },
    {
      "candidate_id": "cand_c_pareto_star",
      "label": "Candidate C* (Pareto Sign-Off Survivor)",
      "parent_candidate_id": "cand_b_transition",
      "edit_diff": {
        "summary": "Co-tune TCC selectivity (dt=0.28s), 26mm laminated busway (960mm2), buffer 18->24m3",
        "changed_keys": ["buffer_tank_m3", "phase_spacing_mm", "busbar_cross_section_mm2", "upstream_pickup_a", "upstream_delay_s"],
      },
      "params": {
        "tcs_header_dn_mm": 150,
        "allow_web_sleeve": True,
        "buffer_tank_m3": 24.0,
        "valve_closure_s": 0.42,
        "surge_arrestor_compliance": 14.0,
        "phase_spacing_mm": 26.0,
        "busbar_cross_section_mm2": 960.0,
        "upstream_pickup_a": 2200.0,
        "upstream_delay_s": 0.38,
        "branch_pickup_a": 1580.0,
        "branch_delay_s": 0.10,
        "capex_musd": 6.38,
        "pue": 1.145,
        "wue": 0.37,
      },
    },
  ]


def default_pyramid_scenarios(*, outage_duration_s: float = 10.0) -> list[dict[str, Any]]:
  return [
    {"scenario_id": "S0_steady", "title": "Rated Full-Load Steady State & Beam/Wall Clearance", "stimulus": {"it_load_pct": 100.0, "wet_bulb_c": 25.5}},
    {"scenario_id": "S1_n_minus_1", "title": "N-1 Single CDU Outage", "stimulus": {"it_load_pct": 100.0, "cdu_active": 1, "failed_unit": "CDU-02"}},
    {"scenario_id": "S2_grid_outage_10s", "title": f"{outage_duration_s:.0f}s Grid Outage Ride-Through & Coldplate CHF", "stimulus": {"outage_duration_s": outage_duration_s, "max_junction_c": 85.0, "min_chf_margin": 1.05}},
    {"scenario_id": "S3_moc_water_hammer", "title": "1D MOC Pump Trip / Valve Closure Water Hammer", "stimulus": {"valve_closure_s": 0.08, "max_pressure_kpa_g": 450.0}},
    {"scenario_id": "S4_short_circuit_tcc", "title": "3-Phase Short Circuit, TCC Selectivity & Busbar Eddy FEM", "stimulus": {"fault_type": "3ph_bolted", "min_tcc_delta_s": 0.20, "max_busbar_temp_c": 95.0}},
  ]


def explore_pyramid_space(
  intent: dict[str, Any] | None = None,
  *,
  project_name: str = "aidc-pyramid-space-showcase",
  outage_duration_s: float | None = None,
  primary_beam_depth_m: float | None = None,
) -> dict[str, Any]:
  from texsys.providers import load_synthesis_provider  # noqa: PLC0415

  synth = load_synthesis_provider("datacenter")
  run_full_loop_pex = synth.run_full_loop_pex
  BeamAwareRouteRequest = synth.BeamAwareRouteRequest
  FirePartitionWall = synth.FirePartitionWall
  StructuralBeam = synth.StructuralBeam
  route_beam_aware_3d = synth.route_beam_aware_3d

  intent_cfg = dict(intent or {})
  proj = str(intent_cfg.get("project_name") or project_name)
  outage_s = float(outage_duration_s if outage_duration_s is not None else intent_cfg.get("outage_duration_s", 10.0))
  beam_depth = float(primary_beam_depth_m if primary_beam_depth_m is not None else intent_cfg.get("primary_beam_depth_m", 0.70))
  slab_z = float(intent_cfg.get("slab_soffit_z_m", 5.40))

  structure = default_aidc_hall_structure(slab_soffit_z_m=slab_z, primary_beam_depth_m=beam_depth)
  equipment = default_aidc_hall_equipment()
  scenarios = default_pyramid_scenarios(outage_duration_s=outage_s)
  cand_specs = intent_cfg.get("candidates") or default_pyramid_candidates()

  beam_objs = tuple(
    StructuralBeam(
      beam_id=b["id"], kind=b["kind"], axis=b["axis"], coord_m=b["coord_m"],
      start_m=b["start_m"], end_m=b["end_m"], top_z_m=b["top_z_m"], depth_m=b["depth_m"],
      width_m=b["width_m"], flange_thickness_m=b["flange_thickness_m"], web_thickness_m=b["web_thickness_m"],
      steel_fy_mpa=b["steel_fy_mpa"], factored_shear_kn=b["factored_shear_kn"], factored_moment_knm=b["factored_moment_knm"],
    )
    for b in structure["beams"]
  )
  wall_objs = tuple(
    FirePartitionWall(
      wall_id=w["id"], axis=w["axis"], coord_m=w["coord_m"], start_m=w["start_m"], end_m=w["end_m"],
      thickness_m=w["thickness_m"], bottom_z_m=w["bottom_z_m"], top_z_m=w["top_z_m"], fire_rating_hr=w["fire_rating_hr"],
    )
    for w in structure["fire_walls"]
  )

  candidates_out: list[dict[str, Any]] = []
  evaluations: dict[str, dict[str, Any]] = {}

  for spec in cand_specs:
    cid = str(spec["candidate_id"])
    params = dict(spec["params"])
    dn_mm = int(params["tcs_header_dn_mm"])
    allow_sleeve = bool(params.get("allow_web_sleeve", False))
    buf_m3 = float(params["buffer_tank_m3"])
    spacing_mm = float(params["phase_spacing_mm"])
    bus_cs = float(params["busbar_cross_section_mm2"])

    # Inflection windows along 23m span (0.5..23.5m): y=6.5..8.2m (x/L=0.26..0.33) & y=15.8..17.6m (x/L=0.67..0.74)
    requests = (
      BeamAwareRouteRequest(net_id="DRAIN-01", discipline="drainage", start_xyz=(3.8, 19.6, 3.65), end_xyz=(31.0, 19.6, 3.38), nominal_diameter_m=0.10, insulation_thickness_m=0.015, slope_ratio=0.01, dn_mm=100),
      BeamAwareRouteRequest(net_id="DUCT-SUPPLY-01", discipline="hvac", start_xyz=(4.2, 12.0, 4.70), end_xyz=(30.0, 12.0, 4.70), nominal_diameter_m=0.44, nominal_width_m=0.80, insulation_thickness_m=0.030, allow_duct_morph=True, airflow_m3_s=3.2),
      BeamAwareRouteRequest(net_id="BUS-A", discipline="electrical", start_xyz=(3.2, 5.8, 4.30), end_xyz=(29.8, 5.8, 4.30), nominal_diameter_m=0.18, nominal_width_m=0.24, insulation_thickness_m=0.0),
      BeamAwareRouteRequest(net_id="BUS-B", discipline="electrical", start_xyz=(3.2, 18.0, 4.30), end_xyz=(29.8, 18.0, 4.30), nominal_diameter_m=0.18, nominal_width_m=0.24, insulation_thickness_m=0.0),
      BeamAwareRouteRequest(net_id="TCS-SUPPLY-A", discipline="tcs", start_xyz=(6.8, 6.7, 4.88), end_xyz=(29.8, 6.7, 4.88), nominal_diameter_m=dn_mm / 1000.0, insulation_thickness_m=0.032, allow_web_sleeve=allow_sleeve, dn_mm=dn_mm),
      BeamAwareRouteRequest(net_id="TCS-RETURN-A", discipline="tcs", start_xyz=(6.8, 7.8, 4.88), end_xyz=(29.8, 7.8, 4.88), nominal_diameter_m=dn_mm / 1000.0, insulation_thickness_m=0.032, allow_web_sleeve=allow_sleeve, dn_mm=dn_mm),
      BeamAwareRouteRequest(net_id="TCS-SUPPLY-B", discipline="tcs", start_xyz=(6.8, 16.0, 4.88), end_xyz=(29.8, 16.0, 4.88), nominal_diameter_m=dn_mm / 1000.0, insulation_thickness_m=0.032, allow_web_sleeve=allow_sleeve, dn_mm=dn_mm),
      BeamAwareRouteRequest(net_id="TCS-RETURN-B", discipline="tcs", start_xyz=(6.8, 17.1, 4.88), end_xyz=(29.8, 17.1, 4.88), nominal_diameter_m=dn_mm / 1000.0, insulation_thickness_m=0.032, allow_web_sleeve=allow_sleeve, dn_mm=dn_mm),
    )

    pnr_res = route_beam_aware_3d(requests=requests, beams=beam_objs, fire_walls=wall_objs, slab_soffit_z_m=slab_z, min_headroom_z_m=2.85)
    routes_dicts = [r.as_dict() for r in pnr_res.routes]
    for rd in routes_dicts:
      if rd["discipline"] == "electrical":
        rd["rated_current_a"] = 1580.0
        rd["phase_spacing_mm"] = spacing_mm
        rd["cross_section_mm2"] = bus_cs
      elif rd["discipline"] == "tcs":
        rd["mass_flow_kg_s"] = 24.5

    pex_res = run_full_loop_pex(routes=routes_dicts, hydraulic_flow_kg_s=24.5, electrical_current_a=1580.0, phase_spacing_mm=spacing_mm, pump_head_kpa=210.0)
    tcs_a = next(h for h in pex_res["hydraulic"] if h["net_id"] == "TCS-SUPPLY-A")
    bus_a = next(e for e in pex_res["electrical"] if e["net_id"] == "BUS-A")

    input_digest = canonical_digest({"candidate_id": cid, "params": params, "slab_z": slab_z, "beam_depth": beam_depth, "outage_s": outage_s})
    cand_evals: dict[str, Any] = {}

    s0_pass = (pnr_res.status == "pass") and (tcs_a["dp_total_kpa"] <= 140.0)
    cand_evals["S0_steady"] = {
      "status": "pass" if s0_pass else "fail",
      "raw_tier_status": "pass" if s0_pass else "fail",
      "input_digest": input_digest,
      "solver_evidence": {"pnr_clash_count": pnr_res.clash_count, "tcs_dp_kpa": tcs_a["dp_total_kpa"], "tcs_ubend_count": tcs_a["ubend_count"], "busway_vdrop_pct": bus_a["voltage_drop_pct"]},
      "frames": [{"t_s": 0.0, "clash_count": pnr_res.clash_count, "tcs_dp_kpa": tcs_a["dp_total_kpa"]}],
      "diagnostics": list(pnr_res.diagnostics),
      "unsat_core": list(pnr_res.unsat_core),
      "sensitivity_hints": [],
    }

    n1_dp = tcs_a["dp_total_kpa"] * 1.48
    n1_t = 32.0 + (4.5 if dn_mm <= 100 else 2.1)
    s1_pass = (n1_t <= 39.5) and (n1_dp <= 185.0)
    cand_evals["S1_n_minus_1"] = {
      "status": "pass" if s1_pass else "fail",
      "raw_tier_status": "pass" if s1_pass else "fail",
      "input_digest": input_digest,
      "solver_evidence": {"n1_dp_kpa": round(n1_dp, 2), "n1_supply_c": round(n1_t, 2)},
      "frames": [{"t_s": 0.0, "cdu_supply_c": 32.0}, {"t_s": 5.0, "cdu_supply_c": round(n1_t, 2)}],
      "diagnostics": [] if s1_pass else [{"code": "TRC-N1-HEAD-MARGIN", "severity": "error", "domain": "TRC", "target": "CDU-01", "message": f"N-1 dp={n1_dp:.1f} kPa > 185 kPa"}],
      "unsat_core": [] if s1_pass else [{"rule": "TRC-N1-HEAD-MARGIN", "target": "CDU-01"}],
      "sensitivity_hints": [],
    }

    s2_res = _evaluate_10s_outage_thermal(buffer_tank_m3=buf_m3, tcs_header_dn_mm=dn_mm, far_end_flow_ratio=tcs_a["far_end_flow_ratio"], outage_duration_s=outage_s)
    s2_diags = [] if s2_res["status"] == "pass" else [{
      "code": "TRC-CHF-MARGIN-FAIL", "severity": "error", "domain": "TRC", "target": "RACK-A12",
      "message": f"{outage_s:.0f}s outage coldplate Tj={s2_res['peak_coldplate_tj_c']:.1f} C, CHF={s2_res['min_chf_margin']:.2f} (<1.05).",
      "unsat_core_ref": "chf:RACK-A12:TCS-SUPPLY-A", "sensitivity_ref": "buffer_tank_m3:+20m3,tcs_header_dn_mm:+50mm",
    }]
    cand_evals["S2_grid_outage_10s"] = {
      "status": s2_res["status"], "raw_tier_status": s2_res["status"], "input_digest": input_digest,
      "solver_evidence": {"cosim_max_tcs_c": s2_res["cosim_max_tcs_c"], "peak_coldplate_tj_c": s2_res["peak_coldplate_tj_c"], "min_chf_margin": s2_res["min_chf_margin"], "vtu_asset": s2_res["vtu_asset"]},
      "frames": s2_res["frames"], "diagnostics": s2_diags,
      "unsat_core": [] if s2_res["status"] == "pass" else [{"rule": "TRC-CHF-MARGIN-FAIL", "target": "RACK-A12", "min_chf_margin": s2_res["min_chf_margin"]}],
      "sensitivity_hints": [] if s2_res["status"] == "pass" else [{"param": "buffer_tank_m3", "delta": "+20 m3"}],
    }

    s3_res = _solve_1d_moc_water_hammer(
      pipe_length_m=tcs_a["total_length_m"], dn_mm=dn_mm, velocity_m_s=tcs_a["velocity_m_s"], wave_speed_m_s=tcs_a["moc_wave_speed_m_s"],
      valve_closure_s=float(params.get("valve_closure_s", 0.08)), surge_arrestor_compliance=float(params.get("surge_arrestor_compliance", 0.0)),
    )
    s3_diags = [] if s3_res["status"] == "pass" else [{
      "code": "HYD-WATER-HAMMER-OVERPRESSURE", "severity": "error", "domain": "HYD", "target": "TCS-SUPPLY-A",
      "message": f"1D MOC surge {s3_res['peak_pressure_kpa_g']:.1f} kPa(g) > 450 kPa(g) rating.",
      "unsat_core_ref": "moc:TCS-SUPPLY-A", "sensitivity_ref": "tcs_header_dn_mm:100->150mm,surge_bladder:on",
    }]
    cand_evals["S3_moc_water_hammer"] = {
      "status": s3_res["status"], "raw_tier_status": s3_res["status"], "input_digest": input_digest,
      "solver_evidence": {"peak_pressure_kpa_g": s3_res["peak_pressure_kpa_g"], "min_pressure_kpa_g": s3_res["min_pressure_kpa_g"], "hanger_thrust_kn": s3_res["hanger_thrust_kn"]},
      "frames": s3_res["frames"], "diagnostics": s3_diags,
      "unsat_core": [] if s3_res["status"] == "pass" else [{"rule": "HYD-WATER-HAMMER-OVERPRESSURE", "target": "TCS-SUPPLY-A", "peak_pressure_kpa_g": s3_res["peak_pressure_kpa_g"]}],
      "sensitivity_hints": [] if s3_res["status"] == "pass" else [{"param": "tcs_header_dn_mm", "delta": "100 -> 150 mm"}],
    }

    s4_res = _evaluate_short_circuit_and_tcc(
      busway_pex=bus_a,
      upstream_pickup_a=float(params["upstream_pickup_a"]), upstream_delay_s=float(params["upstream_delay_s"]),
      branch_pickup_a=float(params["branch_pickup_a"]), branch_delay_s=float(params["branch_delay_s"]),
    )
    cand_evals["S4_short_circuit_tcc"] = {
      "status": s4_res["status"], "raw_tier_status": s4_res["status"], "input_digest": input_digest,
      "solver_evidence": {"ik3_ka": s4_res["ik3_ka"], "ip_ka": s4_res["ip_ka"], "lorentz_kn_per_m": s4_res["lorentz_kn_per_m"], "tcc_delta_s": s4_res["tcc_delta_s"], "hotspot_temp_c": s4_res["hotspot_temp_c"], "vtu_asset": s4_res["vtu_asset"]},
      "frames": s4_res["frames"], "diagnostics": s4_res["diagnostics"], "unsat_core": s4_res["unsat_core"],
      "sensitivity_hints": [] if s4_res["status"] == "pass" else [{"param": "upstream_delay_s", "delta": "+0.22s"}],
    }

    all_pass = all(ev["status"] == "pass" for ev in cand_evals.values())
    evaluations[cid] = cand_evals
    candidates_out.append({
      "candidate_id": cid, "label": spec.get("label", cid), "parent_candidate_id": spec.get("parent_candidate_id"),
      "input_digest": input_digest, "edit_diff": spec.get("edit_diff") or {}, "params": params,
      "all_scenarios_pass": all_pass, "pareto_optimal": False,
      "violation_count": sum(len(ev["diagnostics"]) for ev in cand_evals.values()),
      "metrics_5d": {
        "capex_musd": params["capex_musd"], "pue": params["pue"], "wue": params["wue"],
        "geometric_clashes": pnr_res.clash_count,
        "safety_margin_score": round(min(s2_res["min_chf_margin"] / 1.05, 450.0 / max(1.0, s3_res["peak_pressure_kpa_g"]), 95.0 / max(1.0, s4_res["hotspot_temp_c"])), 3),
      },
      "pnr_summary": {
        "clash_count": pnr_res.clash_count,
        "total_ubends": sum(r.ubend_count for r in pnr_res.routes),
        "web_sleeves": sum(1 for r in pnr_res.routes for c in r.compromises if c.action == "beam_web_sleeve"),
      },
      "pex": pex_res, "routes": routes_dicts,
    })

  survivors = [c for c in candidates_out if c["all_scenarios_pass"]]
  for cand in survivors:
    m = cand["metrics_5d"]
    cand["pareto_optimal"] = not any(
      other["candidate_id"] != cand["candidate_id"]
      and other["metrics_5d"]["capex_musd"] <= m["capex_musd"]
      and other["metrics_5d"]["pue"] <= m["pue"]
      and other["metrics_5d"]["wue"] <= m["wue"]
      and (other["metrics_5d"]["capex_musd"] < m["capex_musd"] or other["metrics_5d"]["pue"] < m["pue"] or other["metrics_5d"]["wue"] < m["wue"])
      for other in survivors
    )

  trace_source_digest = canonical_digest({"project_name": proj, "structure": structure, "equipment": equipment, "scenarios": scenarios})
  id_index = CrossLayerIdentityIndex(source_digest=trace_source_digest, root_prim="/World")
  for eq in equipment:
    ident = f"AidcHall.{eq['id']}"
    vtu_path = SIMREADY_ASSETS["coldplate_vtu"] if eq["id"] == "RACK-A12" else (SIMREADY_ASSETS["busbar_vtu"] if eq["id"] == "SWG-01" else None)
    id_index.register(
      CrossLayerIdentityRecord(
        identity=ident, kind="equipment", discipline=eq["discipline"],
        sdl_path=f"/components/AidcHall/instances/{eq['id']}", svg_id=svg_element_id(ident),
        source_location=SourceLocationAnchor(file="aidc_pyramid.sdl.json", line=1, column=1, end_line=1, end_column=1, json_pointer=f"/components/AidcHall/instances/{eq['id']}"),
        ifc_guid=deterministic_ifc_guid(ident), brep_handle=f"brep://{encode_sdl_token(ident)}",
        usd_prim_path=f"/World/Equipment/{encode_sdl_token(ident)}", simready_visual_usd=eq.get("visual_usd"),
        solver_branches=(f"{eq['discipline']}:node:{eq['id']}",), vtu_region_id=deterministic_vtu_region_id(ident), vtu_asset_path=vtu_path,
      )
    )
  for member in structure["members"]:
    ident = f"AidcHall.structure.{member['id']}"
    id_index.register(
      CrossLayerIdentityRecord(
        identity=ident, kind="structure", discipline="structure",
        sdl_path=f"/structure/{member['id']}", svg_id=svg_element_id(ident),
        source_location=SourceLocationAnchor(file="aidc_pyramid.sdl.json", line=1, column=1, end_line=1, end_column=1, json_pointer=f"/structure/{member['id']}"),
        ifc_guid=deterministic_ifc_guid(ident), brep_handle=f"brep://{encode_sdl_token(ident)}",
        usd_prim_path=f"/World/Structure/{encode_sdl_token(ident)}", simready_visual_usd=SIMREADY_ASSETS["steel_hall"],
        solver_branches=(f"structure:member:{member['id']}",), vtu_region_id=deterministic_vtu_region_id(ident),
      )
    )
  for rt in (candidates_out[0]["routes"] if candidates_out else []):
    ident = f"AidcHall.net.{rt['net_id']}"
    seg_ids = tuple(f"{rt['net_id']}:seg:{i}" for i in range(max(1, len(rt["waypoints"]) - 1)))
    id_index.register(
      CrossLayerIdentityRecord(
        identity=ident, kind="net", discipline=rt["discipline"],
        sdl_path=f"/components/AidcHall/nets/{rt['net_id']}", svg_id=svg_element_id(ident),
        source_location=SourceLocationAnchor(file="aidc_pyramid.sdl.json", line=1, column=1, end_line=1, end_column=1, json_pointer=f"/components/AidcHall/nets/{rt['net_id']}"),
        ifc_guid=deterministic_ifc_guid(ident), brep_handle=f"brep://{encode_sdl_token(ident)}",
        route_segment_ids=seg_ids, usd_prim_path=f"/World/Routes/{encode_sdl_token(ident)}",
        solver_branches=(f"{rt['discipline']}:branch:{rt['net_id']}",), vtu_region_id=deterministic_vtu_region_id(ident),
        vtu_asset_path=SIMREADY_ASSETS["busbar_vtu"] if rt["net_id"] == "BUS-A" else None,
      )
    )
  for sc_map in evaluations.values():
    for sc_eval in sc_map.values():
      for d in sc_eval.get("diagnostics") or []:
        tgt = str(d.get("target") or "")
        for prefix in ("AidcHall.", "AidcHall.net.", "AidcHall.structure."):
          if f"{prefix}{tgt}" in id_index.records:
            id_index.attach_diagnostics(
              identity=f"{prefix}{tgt}",
              diagnostic_codes=(str(d["code"]),),
              unsat_core_refs=(str(d["unsat_core_ref"]),) if d.get("unsat_core_ref") else (),
              sensitivity_refs=(str(d["sensitivity_ref"]),) if d.get("sensitivity_ref") else (),
            )
            break

  trace = {
    "schema_version": PYRAMID_TRACE_SCHEMA_VERSION,
    "kind": "texsys.pyramid_space_trace",
    "generated_at": _utc_now(),
    "project_name": proj,
    "source_digest": trace_source_digest,
    "simready_assets": SIMREADY_ASSETS,
    "structure": structure,
    "equipment": equipment,
    "scenarios": scenarios,
    "candidates": candidates_out,
    "evaluations": evaluations,
    "identity_index": id_index.to_dict(),
    "pareto_frontier": [c["candidate_id"] for c in candidates_out if c["pareto_optimal"]],
  }
  validate_pyramid_trace(trace)
  return trace


def validate_pyramid_trace(trace: dict[str, Any]) -> dict[str, Any]:
  if not isinstance(trace, dict) or trace.get("schema_version") != PYRAMID_TRACE_SCHEMA_VERSION:
    raise PyramidTraceValidationError("Invalid or unsupported PyramidSpaceTrace schema_version.")
  candidates = trace.get("candidates")
  scenarios = trace.get("scenarios")
  evaluations = trace.get("evaluations")
  if not isinstance(candidates, list) or not candidates or not isinstance(scenarios, list) or not scenarios or not isinstance(evaluations, dict):
    raise PyramidTraceValidationError("Trace missing candidates, scenarios, or evaluations.")

  scenario_ids = [str(s["scenario_id"]) for s in scenarios if isinstance(s, dict) and s.get("scenario_id")]
  for cand in candidates:
    cid = str(cand.get("candidate_id") or "")
    cdigest = str(cand.get("input_digest") or "")
    if not cid or not cdigest.startswith("sha256:") or len(cdigest) < 20:
      raise PyramidTraceValidationError(f"Candidate {cid!r} missing valid sha256 input_digest.", code="PYRTRACE-MISSING-DIGEST")
    sc_map = evaluations.get(cid)
    if not isinstance(sc_map, dict):
      raise PyramidTraceValidationError(f"Missing evaluations for {cid!r}.")
    all_passed = True
    for sid in scenario_ids:
      if sid not in sc_map:
        raise PyramidTraceValidationError(f"Missing evaluation for ({cid}, {sid}).")
      ev = sc_map[sid]
      status = str(ev.get("status") or "")
      if status not in VALID_EVAL_STATUSES:
        raise PyramidTraceValidationError(f"Invalid status {status!r} for ({cid}, {sid}).")
      if str(ev.get("raw_tier_status") or status) == "indeterminate" and status == "pass":
        raise PyramidTraceValidationError(f"Forbidden silent fold indeterminate->pass for ({cid}, {sid}).", code="PYRTRACE-INDETERMINATE-FOLD")
      if status == "pass":
        if not str(ev.get("input_digest") or "").startswith("sha256:") or not isinstance(ev.get("solver_evidence"), dict) or not ev["solver_evidence"]:
          raise PyramidTraceValidationError(f"Pass verdict for ({cid}, {sid}) lacks digest/evidence.", code="PYRTRACE-MISSING-DIGEST")
      else:
        all_passed = False
    if cand.get("pareto_optimal") and not all_passed:
      raise PyramidTraceValidationError(f"Candidate {cid!r} marked pareto_optimal without passing all scenarios.")

  return {
    "valid": True,
    "candidate_count": len(candidates),
    "scenario_count": len(scenarios),
    "pareto_frontier": [c["candidate_id"] for c in candidates if c.get("pareto_optimal")],
  }


def save_pyramid_trace(trace: dict[str, Any], output_path: Path) -> Path:
  validate_pyramid_trace(trace)
  out = output_path.expanduser().resolve()
  write_json(out, trace)
  return out


def load_pyramid_trace(trace_path: Path) -> dict[str, Any]:
  data = json.loads(trace_path.expanduser().resolve().read_text(encoding="utf-8"))
  validate_pyramid_trace(data)
  return data
