"""PB-02. Replayable concept screens. No external analysis fields or engineering approvals."""

from __future__ import annotations

from datetime import datetime, timezone
import re
import math
from pathlib import Path
from typing import Any

import numpy as np

from texsys.cross_layer_identity import (
  CrossLayerIdentityIndex,
  CrossLayerIdentityRecord,
  SourceLocationAnchor,
  svg_element_id,
)
from texsys.evidence import canonical_digest, finite_scalar, write_json
from texsys.formal import _load_json
from texsys.pyramid_source import BoundTrace, PyramidTraceValidationError, load_bounds, load_source, require
from texsys.status import combine_statuses
from texsys.usd_brep import encode_sdl_token

PYRAMID_TRACE_SCHEMA_VERSION = 2
VALID_EVAL_STATUSES = frozenset({"pass", "fail", "error", "indeterminate"})

# Logical keys resolved exclusively inside the project's verified dependency graph.
SIMREADY_ASSETS: dict[str, str] = {
  "liquid-rack": "packages/aidc-vendor-pdk/src/library/modules/supermicro-48u-dlc2-rack/assets/visual.usda",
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
}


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
    "shell_spec": "src/steel-hall.spec.json",
    "hall_length_m": hall_length_m,
    "hall_width_m": hall_width_m,
    "slab_soffit_z_m": slab_soffit_z_m,
    "min_headroom_z_m": 2.85,
    "columns": columns,
    "beams": beams,
    "fire_walls": fire_walls,
    "members": [*columns, *beams, *fire_walls],
  }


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
  d_m = (dn_mm / 1000.0) * 0.94
  area = 0.25 * math.pi * d_m * d_m
  f_darcy = 0.0175
  eff_wave_speed = wave_speed_m_s / math.sqrt(1.0 + max(0.0, surge_arrestor_compliance))
  dx = pipe_length_m / (n_nodes - 1)
  dt = dx / eff_wave_speed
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
    tau = max(0.0, 1.0 - ((t + dt) / valve_closure_s))
    q_new[-1] = q0 * (tau ** 1.25)
    h_new[-1] = cp_end - b_imp * q_new[-1]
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
  min_delay_s: float,
  max_hotspot_c: float,
  transformer_mva: float = 2.5,
  transformer_uk_pct: float = 6.0,
) -> dict[str, Any]:
  u_ll = 415.0
  z_tr_ohm = (transformer_uk_pct / 100.0) * (u_ll * u_ll) / (transformer_mva * 1e6)
  z_bus_ohm = float(busway_pex["z_total_mohm"]) / 1000.0
  z_total_ohm = math.hypot(
    0.25 * z_tr_ohm + float(busway_pex["r_ac_total_mohm"]) / 1000.0,
    0.96 * z_tr_ohm + float(busway_pex["x_total_mohm"]) / 1000.0,
  )
  ik3_ka = (1.05 * u_ll) / (math.sqrt(3.0) * max(1e-5, z_total_ohm)) / 1000.0
  ip_ka = 1.85 * math.sqrt(2.0) * ik3_ka
  spacing_m = float(busway_pex["phase_spacing_mm"]) / 1000.0
  lorentz_kn_per_m = (2e-7 * 0.866 * ((ip_ka * 1000.0) ** 2) / spacing_m) / 1000.0

  tcc_delta_s = upstream_delay_s - branch_delay_s
  pickup_ratio = upstream_pickup_a / max(1.0, branch_pickup_a)
  tcc_ok = (tcc_delta_s >= min_delay_s - 1e-9) and (pickup_ratio >= 1.25 - 1e-9)
  hotspot_c = float(busway_pex["hotspot_temp_c"])
  eddy_ok = hotspot_c <= max_hotspot_c
  lorentz_ok = lorentz_kn_per_m <= 145.0

  diags: list[dict[str, Any]] = []
  unsat: list[dict[str, Any]] = []
  if not lorentz_ok:
    diags.append({"code": "EEO-LORENTZ-LIMIT", "severity": "error", "domain": "EEO", "target": busway_pex["net_id"],
                  "message": f"{lorentz_kn_per_m:.3f} kN/m exceeds the reference limit 145 kN/m."})
    unsat.append({"rule": "EEO-LORENTZ-LIMIT", "target": busway_pex["net_id"]})
  if not tcc_ok:
    diags.append({
      "code": "EEO-TCC-SELECTIVITY-FAIL",
      "severity": "error",
      "domain": "EEO",
      "target": "SWG-01",
      "message": f"TCC coordination overlap: dt={tcc_delta_s:.2f}s (<{min_delay_s:g}s) or pickup ratio={pickup_ratio:.2f} (<1.25).",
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
      "message": f"Busbar eddy hotspot {hotspot_c:.1f} C > {max_hotspot_c:g} C screening limit.",
      "unsat_core_ref": f"eddy:{busway_pex.get('net_id', 'BUS-A')}",
      "sensitivity_ref": "phase_spacing_mm:+12mm,cross_section_mm2:+400mm2",
    })
    unsat.append({"rule": "EEO-BUSBAR-EDDY-HOTSPOT", "target": busway_pex.get("net_id", "BUS-A"), "hotspot_temp_c": round(hotspot_c, 2)})

  frames = [
    {
      "t_s": round(i * 0.04, 3),
      "fault_current_ka": round(ik3_ka * (1.0 if 0.04 <= i * 0.04 <= branch_delay_s + 0.04 else 0.0), 2),
      "busbar_hotspot_c": round(hotspot_c, 2),  # Steady PEX estimate only.
      "lorentz_kn_per_m": round(lorentz_kn_per_m if 0.04 <= i * 0.04 <= branch_delay_s + 0.04 else 0.0, 2),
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
    "diagnostics": diags,
    "unsat_core": unsat,
    "frames": frames,
  }


def _evaluate_10s_outage_thermal(
  *,
  synth: Any,
  equipment: list[dict],
  buffer_tank_m3: float,
  tcs_header_dn_mm: int,
  far_end_flow_ratio: float,
  outage_duration_s: float,
  liquid_kw: float,
  max_junction_c: float,
  min_chf: float,
) -> dict[str, Any]:
  chillers = [item for item in equipment if item["kind"] == "chiller"]
  extra_res = 0.045 if tcs_header_dn_mm <= 100 else 0.008
  cfg = synth.AidcPlantConfig(
    name="aidc-pyramid-space",
    design_it_liquid_kw=liquid_kw,
    tcs_supply_setpoint_c=32.0,
    fws_supply_setpoint_c=24.0,
    max_tcs_supply_c=45.0,
    max_rack_c=72.0,
    buffer_tank_volume_m3=buffer_tank_m3,
    pex_manifold_extra_resistance_kpa_per_kg2_s2=extra_res,
    chiller_unit_kw=chillers[0]["rated_kw"],
    chiller_count=len(chillers),
    cdus=tuple(synth.CduGreyBoxSpec(e["id"], rated_kw=e["rated_kw"], rated_flow_kg_s=32.0, approach_k=3.2)
               for e in equipment if e["kind"] == "cdu"),
    wet_bulb_c=25.5,
  )
  sc = synth.DynamicScenario(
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
  cosim_res = synth.run_aidc_cosim_scenario(cfg, sc)
  cosim_max_tcs_c = (cosim_res.get("thermal_limits") or {}).get("peak_tcs_supply_c")
  cosim_status = cosim_res.get("status", "indeterminate")
  if not finite_scalar(cosim_max_tcs_c):
    cosim_status = combine_statuses([cosim_status, "indeterminate"])
    cosim_max_tcs_c = None
  if not finite_scalar(far_end_flow_ratio) or far_end_flow_ratio <= 0:
    return {"status": "fail", "cosim_status": cosim_status, "cosim_max_tcs_c": cosim_max_tcs_c,
            "peak_coldplate_tj_c": None, "min_chf_margin": None, "frames": [], "proxy_status": "indeterminate",
            "reason": "no-residual-head"}
  rho_cp_buf = buffer_tank_m3 * 1024.0 * 3.92
  q_liq_kw = liquid_kw
  r_th_base_k = 33.0 / (far_end_flow_ratio ** 0.70)

  frames: list[dict[str, Any]] = []
  peak_tj_c = 0.0
  min_chf_margin = 9.99
  t_horizon = max(14.0, outage_duration_s + 4.0)
  n_samples = 24
  sample_times = {round(i * t_horizon / (n_samples - 1), 6) for i in range(n_samples)}
  sample_times.update((2.0, 2.0 + outage_duration_s))
  for t in sorted(sample_times):
    coast_floor = 0.42 + 0.36 * min(1.0, buffer_tank_m3 / 24.0)
    if 2.0 <= t <= 2.0 + outage_duration_s:
      dt_out = t - 2.0
      flow_mult = coast_floor + (1.0 - coast_floor) * math.exp(-dt_out / 1.8)
      loop_dt = (q_liq_kw * dt_out) / (rho_cp_buf + 480.0)
    elif t > 2.0 + outage_duration_s:
      dt_rec = t - (2.0 + outage_duration_s)
      flow_at_restart = coast_floor + (1.0 - coast_floor) * math.exp(-outage_duration_s / 1.8)
      flow_mult = 1.0 - (1.0 - flow_at_restart) * math.exp(-dt_rec / 2.2)
      loop_dt = ((q_liq_kw * outage_duration_s) / (rho_cp_buf + 480.0)) * math.exp(-dt_rec / 5.5)
    else:
      flow_mult = 1.0
      loop_dt = 0.0

    eff_flow = far_end_flow_ratio * flow_mult
    t_supply_c = 32.0 + loop_dt
    t_j_c = t_supply_c + r_th_base_k * ((far_end_flow_ratio / eff_flow) ** 0.58)
    subcool_factor = max(0.35, (108.0 - t_supply_c) / 76.0)
    chf_margin = 1.52 * (eff_flow ** 0.72) * subcool_factor
    peak_tj_c = max(peak_tj_c, t_j_c)
    min_chf_margin = min(min_chf_margin, chf_margin)
    frames.append({
      "t_s": t,
      "tcs_supply_c": round(t_supply_c, 2),
      "reference_flow_ratio_pct": round(eff_flow * 100.0, 1),
      "coldplate_tj_c": round(t_j_c, 2),
      "chf_margin": round(chf_margin, 3),
    })

  proxy = "pass" if peak_tj_c <= max_junction_c and min_chf_margin >= min_chf else "fail"
  return {
    "status": combine_statuses([proxy, cosim_status]),
    "proxy_status": proxy,
    "cosim_status": cosim_status,
    "reason": cosim_res.get("failures") or cosim_res.get("reason"),
    "cosim_max_tcs_c": cosim_max_tcs_c,
    "peak_coldplate_tj_c": round(peak_tj_c, 2),
    "max_junction_c": max_junction_c,
    "min_chf_margin": round(min_chf_margin, 3),
    "outage_duration_s": outage_duration_s,
    "frames": frames,
  }


def default_pyramid_scenarios(*, outage_duration_s: float = 10.0) -> list[dict[str, Any]]:
  return [
    {"scenario_id": "S0_steady", "title": "Rated Full-Load Steady State & Beam/Wall Clearance", "stimulus": {"it_load_pct": 100.0, "wet_bulb_c": 25.5}},
    {"scenario_id": "S1_n_minus_1", "title": "N-1 Single CDU Outage", "stimulus": {"it_load_pct": 100.0, "cdu_active": 1, "failed_unit": "CDU-02"}},
    {"scenario_id": "S2_grid_outage_10s", "title": f"{outage_duration_s:.0f}s Grid Outage Ride-Through & Coldplate CHF", "stimulus": {"outage_duration_s": outage_duration_s, "max_junction_c": 85.0, "min_chf_margin": 1.05}},
    {"scenario_id": "S3_moc_water_hammer", "title": "1D MOC Pump Trip / Valve Closure Water Hammer", "stimulus": {"valve_closure_s": 0.08, "max_pressure_kpa_g": 450.0}},
    {"scenario_id": "S4_short_circuit_tcc", "title": "3-Phase Short Circuit, TCC Selectivity & Busbar PEX Estimate", "stimulus": {"fault_type": "3ph_bolted", "min_tcc_delta_s": 0.20, "max_busbar_temp_c": 95.0}},
  ]


def explore_pyramid_space(
  intent: dict[str, Any] | None = None,
  *,
  workspace: Path | None = None,
  project_name: str | None = None,
  outage_duration_s: float | None = None,
  primary_beam_depth_m: float | None = None,
) -> dict[str, Any]:
  from texsys.providers import load_synthesis_provider  # noqa: PLC0415

  require(workspace is not None, "A trusted project root is required.", "PYRTRACE-UNBOUND")
  root = workspace.expanduser().resolve()
  overrides = {k: v for k, v in {"outage_duration_s": outage_duration_s,
                               "primary_beam_depth_m": primary_beam_depth_m}.items() if v is not None}
  try:
    intent_cfg, layout, snapshot = load_source(root, intent, overrides, SIMREADY_ASSETS)
  except (KeyError, TypeError, AttributeError, IndexError) as exc:
    raise PyramidTraceValidationError(f"Invalid source: {exc}", code="PYRTRACE-INPUT") from exc
  proj = intent_cfg["project_name"]
  require(project_name is None or project_name == proj, "Mismatched project name.")
  hall, thermal, electrical, hydro = (intent_cfg[k] for k in ("hall", "thermal", "electrical", "hydraulics"))
  outage_s = overrides.get("outage_duration_s", thermal["outage_duration_s"])
  beam_depth = overrides.get("primary_beam_depth_m", hall["primary_beam_depth_m"])
  slab_z = hall["slab_soffit_z_m"]
  structure = default_aidc_hall_structure(slab_soffit_z_m=slab_z, primary_beam_depth_m=beam_depth,
                                           secondary_beam_depth_m=hall["secondary_beam_depth_m"])
  equipment, cand_specs = layout["equipment"], layout["candidates"]
  scenarios = default_pyramid_scenarios(outage_duration_s=outage_s)
  s2, s3, s4 = [s["stimulus"] for s in scenarios[2:]]
  s2["max_junction_c"] = min(s2["max_junction_c"], thermal["max_coldplate_tj_c"])
  s2["min_chf_margin"] = max(s2["min_chf_margin"], thermal["min_chf_margin"])
  s3["max_pressure_kpa_g"] = min(s3["max_pressure_kpa_g"], hydro["max_moc_pressure_kpa_g"])
  s3["valve_closure_s"] = {c["candidate_id"]: c["params"]["valve_closure_s"] for c in cand_specs}
  s4["max_busbar_temp_c"] = min(s4["max_busbar_temp_c"], electrical["max_busbar_hotspot_c"])
  s4["min_tcc_delta_s"] = max(s4["min_tcc_delta_s"], electrical["min_tcc_selectivity_s"])
  current = electrical["busbar_rated_current_a"]
  normal = load_bounds(equipment, intent_cfg)
  outage = load_bounds(equipment, intent_cfg, failed=scenarios[1]["stimulus"]["failed_unit"])
  trace_source_digest = canonical_digest(snapshot)

  synth = load_synthesis_provider("datacenter", workspace=root)
  run_full_loop_pex = synth.run_full_loop_pex
  BeamAwareRouteRequest = synth.BeamAwareRouteRequest
  FirePartitionWall = synth.FirePartitionWall
  StructuralBeam = synth.StructuralBeam
  route_beam_aware_3d = synth.route_beam_aware_3d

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
    require({rd["net_id"] for rd in routes_dicts} == {req.net_id for req in requests}, "Missing routed net.")
    for rd in routes_dicts:
      req, = [r for r in requests if r.net_id == rd["net_id"]]
      rd["connected"] = all(math.dist(pt, target) <= 1e-4 for pt, target in
                            ((rd["waypoints"][0], req.start_xyz), (rd["waypoints"][-1], req.end_xyz)))
      if rd["discipline"] == "electrical":
        rd["rated_current_a"] = current
        rd["phase_spacing_mm"] = spacing_mm
        rd["cross_section_mm2"] = bus_cs
      elif rd["discipline"] == "tcs":
        rd["mass_flow_kg_s"] = 24.5

    pex_res = run_full_loop_pex(routes=routes_dicts, pump_head_kpa=210.0)
    tcs_a = next(h for h in pex_res["hydraulic"] if h["net_id"] == "TCS-SUPPLY-A")
    bus_a = next(e for e in pex_res["electrical"] if e["net_id"] == "BUS-A")

    input_digest = canonical_digest({"source": trace_source_digest, "candidate_id": cid, "params": params})
    cand_evals: dict[str, Any] = {}

    s0_status = combine_statuses([pnr_res.status, pex_res["status"], normal["status"],
                                  "fail" if tcs_a["dp_total_kpa"] > 140.0 else "pass"])
    s0_diags = [*pnr_res.diagnostics, *pex_res["diagnostics"], *normal["diagnostics"]]
    if tcs_a["dp_total_kpa"] > 140.0:
      s0_diags.append({"code": "TRC-HEADER-HEAD", "severity": "error", "domain": "TRC", "target": "TCS-SUPPLY-A",
                       "message": f"Pressure drop {tcs_a['dp_total_kpa']} kPa exceeds 140 kPa."})
    cand_evals["S0_steady"] = {
      "status": s0_status, "raw_tier_status": s0_status, "input_digest": input_digest,
      "solver_evidence": {"load_bounds": normal, "pnr_clash_count": pnr_res.clash_count, "tcs_dp_kpa": tcs_a["dp_total_kpa"], "tcs_ubend_count": tcs_a["ubend_count"], "busway_vdrop_pct": bus_a["voltage_drop_pct"]},
      "frames": [{"t_s": 0.0, "clash_count": pnr_res.clash_count, "tcs_dp_kpa": tcs_a["dp_total_kpa"]}],
      "diagnostics": s0_diags,
      "unsat_core": [{"rule": d["code"], "target": d["target"]} for d in s0_diags if d["severity"] == "error"],
      "sensitivity_hints": [],
    }

    n1_dp = tcs_a["dp_total_kpa"] * 1.48
    n1_t = 32.0 + (4.5 if dn_mm <= 100 else 2.1)
    s1_diags = list(outage["diagnostics"])
    if n1_t > 39.5 or n1_dp > 185.0:
      s1_diags.append({"code": "TRC-N1-HEAD-MARGIN", "severity": "error", "domain": "TRC", "target": "CDU-01",
                       "message": f"N-1 dp={n1_dp:.1f} kPa, supply={n1_t:.1f} C."})
    s1_status = combine_statuses([outage["status"], pex_res["summary"]["conservation_status"], "fail" if s1_diags else "pass"])
    cand_evals["S1_n_minus_1"] = {
      "status": s1_status, "raw_tier_status": s1_status, "input_digest": input_digest,
      "solver_evidence": {"load_bounds": outage, "n1_dp_kpa": round(n1_dp, 2), "n1_supply_c": round(n1_t, 2)},
      "frames": [{"t_s": 0.0, "cdu_supply_c": 32.0}, {"t_s": 5.0, "cdu_supply_c": round(n1_t, 2)}],
      "diagnostics": s1_diags,
      "unsat_core": [{"rule": d["code"], "target": d["target"]} for d in s1_diags],
      "sensitivity_hints": [],
    }

    s2_res = _evaluate_10s_outage_thermal(
      synth=synth, equipment=equipment, buffer_tank_m3=buf_m3, tcs_header_dn_mm=dn_mm,
      far_end_flow_ratio=tcs_a["far_end_flow_ratio"], outage_duration_s=outage_s, liquid_kw=normal["liquid_kw"],
      max_junction_c=s2["max_junction_c"], min_chf=s2["min_chf_margin"])
    s2_diags = []
    if s2_res["proxy_status"] != "pass":
      s2_diags.append({"code": "TRC-CHF-MARGIN-FAIL" if s2_res["frames"] else "TRC-NO-RESIDUAL-HEAD",
                       "severity": "error", "domain": "TRC", "target": "RACK-A12",
                       "message": f"{outage_s:g}s proxy Tj={s2_res['peak_coldplate_tj_c']} C, CHF={s2_res['min_chf_margin']}."})
    if s2_res["cosim_status"] != "pass":
      s2_diags.append({"code": "TRC-COSIM-" + s2_res["cosim_status"].upper(), "severity": "error", "domain": "TRC",
                       "target": "CDU-01", "message": str(s2_res["reason"])})
    cand_evals["S2_grid_outage_10s"] = {
      "status": s2_res["status"], "raw_tier_status": s2_res["status"], "input_digest": input_digest,
      "solver_evidence": {k: v for k, v in s2_res.items() if k not in {"status", "frames"}},
      "frames": s2_res["frames"], "diagnostics": s2_diags,
      "unsat_core": [{"rule": d["code"], "target": d["target"]} for d in s2_diags],
      "sensitivity_hints": [],
    }

    s3_res = _solve_1d_moc_water_hammer(
      pipe_length_m=tcs_a["total_length_m"], dn_mm=dn_mm, velocity_m_s=tcs_a["velocity_m_s"], wave_speed_m_s=tcs_a["moc_wave_speed_m_s"],
      valve_closure_s=params["valve_closure_s"], surge_arrestor_compliance=params["surge_arrestor_compliance"],
      max_allowable_kpa_g=s3["max_pressure_kpa_g"],
    )
    s3_diags = []
    for field, code, limit, sign in (("peak_pressure_kpa_g", "OVERPRESSURE", s3["max_pressure_kpa_g"], 1),
                                     ("min_pressure_kpa_g", "LOW-PRESSURE", 20.0, -1)):
      if sign * (s3_res[field] - limit) > 0:
        s3_diags.append({"code": "HYD-WATER-HAMMER-" + code, "severity": "error", "domain": "HYD", "target": "TCS-SUPPLY-A",
                         "message": f"{field}={s3_res[field]} kPa(g), limit={limit} kPa(g)."})
    cand_evals["S3_moc_water_hammer"] = {
      "status": s3_res["status"], "raw_tier_status": s3_res["status"], "input_digest": input_digest,
      "solver_evidence": {k: v for k, v in s3_res.items() if k not in {"frames", "status"}},
      "frames": s3_res["frames"], "diagnostics": s3_diags,
      "unsat_core": [{"rule": d["code"], "target": d["target"]} for d in s3_diags],
      "sensitivity_hints": [] if s3_res["status"] == "pass" else [{"param": "tcs_header_dn_mm", "delta": "100 -> 150 mm"}],
    }

    s4_res = _evaluate_short_circuit_and_tcc(
      busway_pex=bus_a, min_delay_s=s4["min_tcc_delta_s"], max_hotspot_c=s4["max_busbar_temp_c"],
      upstream_pickup_a=float(params["upstream_pickup_a"]), upstream_delay_s=float(params["upstream_delay_s"]),
      branch_pickup_a=float(params["branch_pickup_a"]), branch_delay_s=float(params["branch_delay_s"]),
    )
    cand_evals["S4_short_circuit_tcc"] = {
      "status": s4_res["status"], "raw_tier_status": s4_res["status"], "input_digest": input_digest,
      "solver_evidence": {"ik3_ka": s4_res["ik3_ka"], "ip_ka": s4_res["ip_ka"], "lorentz_kn_per_m": s4_res["lorentz_kn_per_m"], "tcc_delta_s": s4_res["tcc_delta_s"], "hotspot_temp_c": s4_res["hotspot_temp_c"]},
      "frames": s4_res["frames"], "diagnostics": s4_res["diagnostics"], "unsat_core": s4_res["unsat_core"],
      "sensitivity_hints": [] if s4_res["status"] == "pass" else [{"param": "upstream_delay_s", "delta": "+0.22s"}],
    }

    case_status = combine_statuses(ev["status"] for ev in cand_evals.values())
    all_pass = case_status == "pass"
    evaluations[cid] = cand_evals
    candidates_out.append({
      "candidate_id": cid, "label": spec.get("label", cid), "parent_candidate_id": spec.get("parent_candidate_id"),
      "input_digest": input_digest, "edit_diff": spec.get("edit_diff") or {}, "params": params,
      "engineering_status": case_status, "all_scenarios_pass": all_pass, "pareto_optimal": False,
      "violation_count": sum(len(ev["diagnostics"]) for ev in cand_evals.values()),
      "metrics_5d": {
        "capex_musd": params["capex_musd"], "pue": params["pue"], "wue": params["wue"],
        "geometric_clashes": pnr_res.clash_count,
        "safety_margin_score": None,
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

  indices = {}
  for cand in candidates_out:
    cid = cand["candidate_id"]
    idx = CrossLayerIdentityIndex(source_digest=trace_source_digest, root_prim="/World", candidate_id=cid)
    for kind, items, prefix, group in (
      ("equipment", equipment, "AidcHall.", "Equipment"), ("structure", structure["members"], "AidcHall.structure.", "Structure"),
      ("net", cand["routes"], "AidcHall.net.", "Routes"),
    ):
      for i, obj in enumerate(items):
        key = obj["net_id" if kind == "net" else "id"]
        ident = prefix + key
        pointer = f"/equipment/{i}" if kind == "equipment" else ""
        idx.register(CrossLayerIdentityRecord(
          identity=ident, kind=kind, candidate_id=cid, discipline=obj.get("discipline", "structure"),
          sdl_path=pointer, svg_id=svg_element_id(ident),
          source_location=SourceLocationAnchor(file="src/pyramid-layout.json", line=0, column=0, end_line=0,
                                               end_column=0, json_pointer=pointer) if pointer else None,
          representation="promo_mesh", simready_visual_usd=obj.get("visual_usd"),
          route_segment_ids=tuple(f"{cid}:{key}:seg:{j}" for j in range(len(obj.get("waypoints", []))-1)),
          usd_prim_path=f"/World/{group}/{encode_sdl_token(ident)}",
        ))
    for evaluation in evaluations[cid].values():
      for d in evaluation["diagnostics"]:
        for prefix in ("AidcHall.", "AidcHall.net.", "AidcHall.structure."):
          if prefix + d["target"] in idx.records:
            idx.attach_diagnostics(identity=prefix+d["target"], diagnostic_codes=(d["code"],),
                                   unsat_core_refs=(d["unsat_core_ref"],) if d.get("unsat_core_ref") else (),
                                   sensitivity_refs=(d["sensitivity_ref"],) if d.get("sensitivity_ref") else ())
            break
    indices[cid] = idx.to_dict()
  trace = BoundTrace({
    "schema_version": PYRAMID_TRACE_SCHEMA_VERSION, "kind": "texsys.pyramid_space_trace",
    "generated_at": _utc_now(), "project_name": proj, "source_digest": trace_source_digest, "snapshot": snapshot,
    "model_basis": {"thermal": "analytical outage proxy and parallel grey-box screening",
                    "flow": "imposed branch duty only, nodal balance unavailable",
                    "bus": "steady PEX at declared current with an independent lossless upper bound",
                    "moc": "single-phase reference, invalid after cavitation",
                    "required_missing": ["operating-point", "candidate-specific-fem", "candidate-specific-cfd", "calibration"]},
    "source_limits": {key: intent_cfg[key] for key in ("thermal", "hydraulics", "electrical")},
    "scope": "synthetic-screen", "engineering_valid": False, "signoff": "not-issued",
    "simready_assets": dict(SIMREADY_ASSETS), "structure": structure, "equipment": equipment,
    "scenarios": scenarios, "candidates": candidates_out, "evaluations": evaluations, "identity_indices": indices,
    "pareto_frontier": [c["candidate_id"] for c in candidates_out if c["pareto_optimal"]],
  }, root)
  trace["trace_digest"] = _content_digest(trace)
  return trace


def _content_digest(trace):
  return canonical_digest({k: v for k, v in trace.items() if k not in {"trace_digest", "generated_at"}})


def _check_cells(trace):
  candidates, scenarios, evaluations = (trace.get(key) for key in ("candidates", "scenarios", "evaluations"))
  require(isinstance(candidates, list) and candidates and isinstance(scenarios, list) and scenarios
          and isinstance(evaluations, dict), "Missing candidates, scenarios or evaluations.")
  ids = [c["candidate_id"] for c in candidates]
  sids = [s["scenario_id"] for s in scenarios]
  require(len(ids) == len(set(ids)) and len(sids) == len(set(sids)) and set(ids) == set(evaluations),
          "Duplicate or missing trace axes.")
  for c in candidates:
    cid = c["candidate_id"]
    digest = c.get("input_digest")
    require(isinstance(digest, str) and re.fullmatch("sha256:[0-9a-f]{64}", digest), f"Invalid digest: {cid}", "PYRTRACE-MISSING-DIGEST")
    require(set(evaluations[cid]) == set(sids), f"Scenario coverage mismatch: {cid}")
    for sid, ev in evaluations[cid].items():
      require(ev["status"] in VALID_EVAL_STATUSES, f"Unknown verdict {cid}/{sid}.")
      require(ev["raw_tier_status"] == ev["status"], f"Verdict changed: {cid}/{sid}", "PYRTRACE-INDETERMINATE-FOLD")
      require(ev.get("input_digest") == digest and isinstance(ev.get("solver_evidence"), dict) and ev["solver_evidence"],
              f"Unbound evidence {cid}/{sid}.", "PYRTRACE-MISSING-DIGEST")
    passed = all(e["status"] == "pass" for e in evaluations[cid].values())
    require(c.get("all_scenarios_pass") is passed and (not c["pareto_optimal"] or passed), f"Inconsistent outcome {cid}.")
  require(trace["pareto_frontier"] == [c["candidate_id"] for c in candidates if c["pareto_optimal"]], "Frontier mismatch.")


def validate_pyramid_trace(trace: dict[str, Any], *, workspace: Path | None = None, training: bool = False) -> dict[str, Any]:
  """Compare every derived field with a fresh run. Training history has no projection authority."""
  try:
    require(isinstance(trace, dict) and trace.get("kind") == "texsys.pyramid_space_trace", "Invalid trace type.")
    _check_cells(trace)
    if training and trace["schema_version"] == 1:
      require([s["scenario_id"] for s in trace["scenarios"]] == ["S0_rl_eval"] and
              all(c.get("step_idx") == i and c["candidate_id"] == f"step_{i:02}" for i, c in enumerate(trace["candidates"], 1)),
              "Legacy design traces must be regenerated.")
      scope = "unverified-training-history"
    else:
      require(trace["schema_version"] == PYRAMID_TRACE_SCHEMA_VERSION, "Regenerate legacy trace.", "PYRTRACE-LEGACY")
      root = workspace if workspace is not None else getattr(trace, "workspace", None)
      require(root is not None, "Explicit project binding required.", "PYRTRACE-UNBOUND")
      require(isinstance(trace.get("generated_at"), str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", trace["generated_at"]),
              "Missing UTC generation time.")
      require(_content_digest(trace) == trace["trace_digest"], "Altered trace.", "PYRTRACE-INTEGRITY")
      args = trace["snapshot"]["overrides"]
      require(isinstance(args, dict) and set(args) <= {"outage_duration_s", "primary_beam_depth_m"}, "Unexpected overrides.")
      rebuilt = explore_pyramid_space(workspace=root, **args)
      require(rebuilt["source_digest"] == trace["source_digest"], "Source, solver or dependency changed.", "PYRTRACE-STALE")
      require(rebuilt["trace_digest"] == trace["trace_digest"], "Trace differs from source replay.", "PYRTRACE-REPLAY")
      scope = rebuilt["scope"]
    return {"valid": True, "scope": scope, "engineering_valid": False, "candidate_count": len(trace["candidates"]),
            "scenario_count": len(trace["scenarios"]), "pareto_frontier": trace["pareto_frontier"]}
  except (KeyError, TypeError, IndexError, AttributeError, OverflowError) as exc:
    raise PyramidTraceValidationError(f"Malformed trace: {exc}") from exc


def select_candidate(trace, candidate_id=None):
  if candidate_id is None:
    candidate_id = (trace["pareto_frontier"] or [trace["candidates"][0]["candidate_id"]])[0]
  found = [c for c in trace["candidates"] if c["candidate_id"] == candidate_id]
  require(len(found) == 1, f"Unknown or ambiguous candidate {candidate_id}.")
  return found[0]


def save_pyramid_trace(trace: dict[str, Any], output_path: Path) -> Path:
  validate_pyramid_trace(trace)
  out = output_path.expanduser().resolve()
  write_json(out, trace)
  return out


def load_pyramid_trace(trace_path: Path, *, workspace: Path | None = None) -> BoundTrace:
  path = trace_path.expanduser().resolve()
  data = _load_json(path.read_text(encoding="utf-8"))
  if workspace is None and path.parent.name == "build":
    workspace = path.parent.parent
  validate_pyramid_trace(data, workspace=workspace)
  return BoundTrace(data, workspace.expanduser().resolve())


def project_trace(root: Path) -> BoundTrace:
  traces = sorted((root / "build").glob("*.pyrtrace.json"))
  require(len(traces) <= 1, "Ambiguous project traces. Select one explicitly or regenerate.")
  if not traces:
    return explore_pyramid_space(workspace=root)
  trace = load_pyramid_trace(traces[0], workspace=root)
  require(not trace["snapshot"]["overrides"], "A what-if trace cannot replace the project baseline.")
  return trace
