"""First-class 1D Method-of-Characteristics (MOC) water-hammer & tray hot-swap solver.

Promoted from ``examples/tray-hotswap-multiphysics`` into ``texsys_datacenter`` so
AIDC projects and verification suites can invoke coupled 1D MOC transients,
BMQC/UQD closure surge, tray thermal transients, and CDU PID dynamics without
filesystem path dependencies on repository examples.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
from texsys_controls.pid import DiscretePidController, PidTuning

DEFAULT_RACK_GEOMETRY: dict[str, Any] = {
  "schema_version": 1,
  "model": "nvidia-gb300-nvl72-tray-hotswap-geometry",
  "state": "calibrated-reference",
  "source": "OCP ORv3 / NVIDIA GB300 NVL72 Rack Scale Mechanical & Liquid Cooling Reference + Vertiv XDU 1350 CDU Envelope",
  "units": {
    "length": "m",
    "pressure": "kPa",
    "temperature": "degC",
    "flow": "L/min",
    "power": "kW",
  },
  "rack": {
    "id": "RACK-NVL72-01",
    "width_m": 0.600,
    "depth_m": 1.068,
    "height_m": 2.495,
    "u_height_m": 0.04445,
    "base_z_m": 0.120,
    "compute_tray_count": 18,
    "nvswitch_tray_count": 9,
    "lower_compute_u_start": 6,
    "nvswitch_u_start": 16,
    "upper_compute_u_start": 26,
    "tray": {
      "width_m": 0.538,
      "depth_m": 0.860,
      "height_m": 0.042,
      "mass_kg": 38.0,
      "slide_stroke_m": 0.650,
      "rated_it_kw": 6.50,
      "liquid_heat_fraction": 0.90,
      "nominal_flow_lpm": 8.5,
      "cold_plate": {
        "channel_length_m": 1.60,
        "hydraulic_diameter_m": 0.0024,
        "internal_volume_l": 0.42,
        "metal_mass_kg": 4.8,
        "metal_cp_j_kgk": 385.0,
        "gpu_silicon_thermal_cap_j_k": 180.0,
        "r_jc_k_w": 0.0030,
        "nominal_h_w_k": 580.0,
        "max_junction_c": 85.0,
        "throttle_junction_c": 78.0,
        "max_working_pressure_kpa_g": 450.0,
        "nominal_dp_kpa": 48.0,
      },
    },
    "bmqc": {
      "model": "UQD04-BMQC-BlindMate",
      "bore_diameter_m": 0.0080,
      "valve_stroke_m": 0.012,
      "engagement_offset_m": 0.004,
      "full_open_cv_lpm_bar05": 14.5,
      "seat_leak_cv_lpm_bar05": 0.0005,
      "branch_hose_length_m": 0.35,
      "branch_hose_id_m": 0.010,
      "branch_hose_wave_speed_m_s": 420.0,
      "max_dynamic_pressure_kpa_g": 450.0,
      "min_safe_pressure_kpa_g": 20.0,
    },
    "manifold": {
      "material": "316L-Stainless-Steel",
      "youngs_modulus_gpa": 193.0,
      "poisson_ratio": 0.29,
      "inner_diameter_m": 0.0348,
      "wall_thickness_m": 0.00277,
      "length_m": 2.20,
      "bottom_z_m": 0.150,
      "top_z_m": 2.350,
      "supply_x_m": 0.485,
      "return_x_m": 0.545,
      "y_m": 0.995,
      "roughness_m": 0.000015,
      "discretization_nodes": 22,
    },
  },
  "cdu": {
    "id": "CDU-XDU1350-01",
    "nominal_supply_pressure_kpa_g": 220.0,
    "nominal_return_pressure_kpa_g": 115.0,
    "target_dp_kpa": 105.0,
    "nominal_supply_temp_c": 32.0,
    "pump_rated_head_kpa": 260.0,
    "pump_max_flow_lpm": 1200.0,
    "pump_inertia_tau_s": 0.35,
    "whip_hose": {
      "length_m": 3.50,
      "inner_diameter_m": 0.038,
      "wave_speed_m_s": 380.0,
      "minor_loss_k": 2.8,
    },
  },
  "coolant": {
    "name": "PG25-Treated-Water",
    "density_kg_m3": 1024.0,
    "cp_j_kgk": 3920.0,
    "viscosity_pa_s": 0.00165,
    "bulk_modulus_gpa": 2.25,
    "vapor_pressure_kpa_abs": 4.8,
    "atmospheric_pressure_kpa_abs": 101.325,
    "nominal_gas_fraction": 0.00015,
  },
  "limits": {
    "max_pressure_kpa_g": 450.0,
    "min_pressure_kpa_g": 20.0,
    "cavitation_pressure_kpa_g": -96.5,
    "max_neighbor_gpu_tj_c": 85.0,
    "warn_neighbor_gpu_tj_c": 78.0,
    "max_extracted_gpu_tj_c": 95.0,
    "max_neighbor_flow_drop_pct": 18.0,
    "max_dp_oscillation_kpa": 12.0,
    "safe_drain_power_kw": 0.45,
    "safe_drain_temp_c": 48.0,
  },
}


@dataclass(frozen=True)
class TrayGeometrySlot:
  index: int
  tray_id: str
  u_slot: int
  z_center_m: float
  manifold_node_idx: int


@dataclass(frozen=True)
class ExtractedRackPhysics:
  raw: dict[str, Any]
  trays: tuple[TrayGeometrySlot, ...]
  manifold_nodes: int
  manifold_dz_m: float
  manifold_area_m2: float
  manifold_wave_speed_m_s: float
  branch_area_m2: float
  uqd_area_m2: float
  branch_inertance_pa_s2_m3: float
  whip_area_m2: float
  whip_inertance_pa_s2_m3: float
  whip_resistance_pa_s2_m6: float
  cold_plate_k_pa_s2_m6: float
  bmqc_open_k_pa_s2_m6: float
  coolant_rho: float
  coolant_cp: float
  fluid_thermal_cap_j_k: float
  metal_thermal_cap_j_k: float
  silicon_thermal_cap_j_k: float
  manifold_volume_l: float
  total_rack_coolant_volume_l: float


@dataclass(frozen=True)
class MocHotswapConfig:
  """Operator hot-swap procedure timing and boundary configuration."""

  target_trays: tuple[int, ...] = (9,)
  t_total_s: float = 10.0
  t_drain_start_s: float = 0.5
  drain_duration_s: float = 1.2
  skip_drain: bool = False
  t_extract_start_s: float = 2.0
  extract_valve_time_s: float = 0.22
  extract_slide_time_s: float = 1.2
  t_insert_start_s: float = 5.5
  insert_slide_time_s: float = 1.2
  insert_valve_time_s: float = 0.22
  t_ramp_start_s: float = 7.5
  ramp_duration_s: float = 1.8
  inject_leak_at_s: float | None = None
  leak_tray: int = 9
  cdu_pid_profile: str = "balanced"
  gas_fraction_override: float | None = None
  cold_replacement_temp_c: float = 24.0


@dataclass
class TrayFsmState:
  tray_index: int
  state: str = "ONLINE"
  latch_locked: bool = True
  power_fraction: float = 1.0
  slide_m: float = 0.0
  valve_open: float = 1.0
  interlock_blocked: bool = False
  emergency_trip: bool = False


def compute_wave_speed(
  *,
  bulk_modulus_pa: float,
  rho: float,
  diameter_m: float,
  wall_thickness_m: float,
  youngs_modulus_pa: float,
  poisson_ratio: float,
  gas_fraction: float,
  reference_pressure_pa_abs: float,
) -> float:
  """Korteweg water-hammer wave speed with homogeneous entrained micro-gas correction."""
  gamma_gas = 1.4
  inv_k_eff = (1.0 - gas_fraction) / bulk_modulus_pa + gas_fraction / (gamma_gas * reference_pressure_pa_abs)
  k_eff = 1.0 / inv_k_eff
  psi = 1.0 - poisson_ratio * poisson_ratio
  denom = 1.0 + (k_eff * diameter_m / (youngs_modulus_pa * wall_thickness_m)) * psi
  return math.sqrt((k_eff / rho) / denom)


def extract_rack_physics_from_dict(
  raw: dict[str, Any],
  *,
  gas_fraction_override: float | None = None,
) -> ExtractedRackPhysics:
  """Derive 1D MOC acoustic, hydraulic, and thermal lumped parameters from rack geometry."""
  rack = raw["rack"]
  tray_spec = rack["tray"]
  cp_spec = tray_spec["cold_plate"]
  bmqc = rack["bmqc"]
  man = rack["manifold"]
  cdu = raw["cdu"]
  cool = raw["coolant"]

  rho = float(cool["density_kg_m3"])
  cp = float(cool["cp_j_kgk"])
  k_f = float(cool["bulk_modulus_gpa"]) * 1e9
  gas_frac = float(cool["nominal_gas_fraction"]) if gas_fraction_override is None else float(gas_fraction_override)
  p_ref_abs = (float(cdu["nominal_supply_pressure_kpa_g"]) + float(cool["atmospheric_pressure_kpa_abs"])) * 1e3

  d_man = float(man["inner_diameter_m"])
  e_wall = float(man["wall_thickness_m"])
  e_mod = float(man["youngs_modulus_gpa"]) * 1e9
  nu = float(man["poisson_ratio"])
  l_man = float(man["length_m"])
  n_nodes = int(man["discretization_nodes"])
  dz = l_man / (n_nodes - 1)
  a_man = math.pi * (d_man ** 2) / 4.0

  c_man = compute_wave_speed(
    bulk_modulus_pa=k_f,
    rho=rho,
    diameter_m=d_man,
    wall_thickness_m=e_wall,
    youngs_modulus_pa=e_mod,
    poisson_ratio=nu,
    gas_fraction=gas_frac,
    reference_pressure_pa_abs=p_ref_abs,
  )

  u_h = float(rack["u_height_m"])
  base_z = float(rack["base_z_m"])
  z_bot = float(man["bottom_z_m"])
  trays: list[TrayGeometrySlot] = []
  for i in range(1, 19):
    if i <= 9:
      u_slot = int(rack["lower_compute_u_start"]) + (i - 1)
    else:
      u_slot = int(rack["upper_compute_u_start"]) + (i - 10)
    z_c = base_z + (u_slot - 0.5) * u_h
    node_idx = max(1, min(n_nodes - 2, int(round((z_c - z_bot) / dz))))
    trays.append(
      TrayGeometrySlot(
        index=i,
        tray_id=f"tray-{i:02d}",
        u_slot=u_slot,
        z_center_m=z_c,
        manifold_node_idx=node_idx,
      )
    )

  q_nom_m3_s = float(tray_spec["nominal_flow_lpm"]) / 60000.0
  dp_cp_pa = float(cp_spec["nominal_dp_kpa"]) * 1e3
  k_cp = dp_cp_pa / (q_nom_m3_s ** 2)

  cv_each = float(bmqc["full_open_cv_lpm_bar05"])
  k_bmqc_pair = 2.0 * 1e5 * ((60000.0 / cv_each) ** 2)

  d_uqd = float(bmqc["bore_diameter_m"])
  a_uqd = math.pi * (d_uqd ** 2) / 4.0
  d_hose = float(bmqc["branch_hose_id_m"])
  a_hose = math.pi * (d_hose ** 2) / 4.0
  l_hose = float(bmqc["branch_hose_length_m"])
  l_cp = float(cp_spec["channel_length_m"])
  a_cp = float(cp_spec["internal_volume_l"]) * 1e-3 / l_cp
  branch_inertance = rho * (2.0 * l_hose / a_hose + l_cp / a_cp + 0.08 / a_uqd)

  whip = cdu["whip_hose"]
  d_whip = float(whip["inner_diameter_m"])
  a_whip = math.pi * (d_whip ** 2) / 4.0
  l_whip = float(whip["length_m"])
  whip_inertance = rho * l_whip / a_whip
  whip_k = float(whip["minor_loss_k"]) * rho / (2.0 * a_whip * a_whip)

  fluid_cap = float(cp_spec["internal_volume_l"]) * 1e-3 * rho * cp
  metal_cap = float(cp_spec["metal_mass_kg"]) * float(cp_spec["metal_cp_j_kgk"])
  si_cap = float(cp_spec["gpu_silicon_thermal_cap_j_k"])

  man_vol_l = a_man * l_man * 1000.0
  tot_vol_l = 2.0 * man_vol_l + 18.0 * float(cp_spec["internal_volume_l"]) + 2.0 * a_whip * l_whip * 1000.0

  return ExtractedRackPhysics(
    raw=raw,
    trays=tuple(trays),
    manifold_nodes=n_nodes,
    manifold_dz_m=dz,
    manifold_area_m2=a_man,
    manifold_wave_speed_m_s=c_man,
    branch_area_m2=a_hose,
    uqd_area_m2=a_uqd,
    branch_inertance_pa_s2_m3=branch_inertance,
    whip_area_m2=a_whip,
    whip_inertance_pa_s2_m3=whip_inertance,
    whip_resistance_pa_s2_m6=whip_k,
    cold_plate_k_pa_s2_m6=k_cp,
    bmqc_open_k_pa_s2_m6=k_bmqc_pair,
    coolant_rho=rho,
    coolant_cp=cp,
    fluid_thermal_cap_j_k=fluid_cap,
    metal_thermal_cap_j_k=metal_cap,
    silicon_thermal_cap_j_k=si_cap,
    manifold_volume_l=man_vol_l,
    total_rack_coolant_volume_l=tot_vol_l,
  )


def extract_rack_physics(
  geometry_path: Path | None = None,
  *,
  gas_fraction_override: float | None = None,
  header_length_m: float | None = None,
  header_dn_mm: int | None = None,
) -> ExtractedRackPhysics:
  """Load rack geometry (or calibrated reference default) and apply optional PEX header scaling."""
  raw = json.loads(geometry_path.read_text(encoding="utf-8")) if geometry_path else copy.deepcopy(DEFAULT_RACK_GEOMETRY)
  if header_length_m is not None:
    raw["cdu"]["whip_hose"]["length_m"] = max(2.0, min(18.0, 3.5 * (float(header_length_m) / 25.0)))
  if header_dn_mm is not None and int(header_dn_mm) > 0:
    raw["cdu"]["whip_hose"]["inner_diameter_m"] = max(
      0.025,
      min(0.075, 0.038 * ((float(header_dn_mm) / 200.0) ** 0.45)),
    )
  return extract_rack_physics_from_dict(raw, gas_fraction_override=gas_fraction_override)


def _bmqc_valve_opening(slide_m: float, engagement_offset_m: float, valve_stroke_m: float) -> float:
  if slide_m <= engagement_offset_m:
    return 1.0
  if slide_m >= engagement_offset_m + valve_stroke_m:
    return 0.0
  u = 1.0 - (slide_m - engagement_offset_m) / valve_stroke_m
  return max(0.0, min(1.0, u * u * (3.0 - 2.0 * u)))


def _make_cdu_pid(profile: str) -> DiscretePidController:
  if profile == "aggressive":
    tuning = PidTuning(
      kp=0.055,
      ki=0.14,
      kd=0.008,
      output_min=0.30,
      output_max=1.00,
      deadband=0.2,
      max_rate_per_s=2.5,
      derivative_filter_s=0.05,
      dead_time_s=0.25,
      reverse_acting=True,
      fail_safe_output=0.80,
    )
  else:
    tuning = PidTuning(
      kp=0.008,
      ki=0.015,
      kd=0.001,
      output_min=0.35,
      output_max=1.00,
      deadband=1.0,
      max_rate_per_s=0.35,
      derivative_filter_s=0.15,
      dead_time_s=0.05,
      reverse_acting=True,
      fail_safe_output=0.80,
    )
  return DiscretePidController(tuning, initial_output=0.72)


def run_hotswap_simulation(
  pex: ExtractedRackPhysics,
  ops: MocHotswapConfig,
  *,
  scenario_id: str = "moc-hotswap",
  scenario_name: str = "1D MOC Hotswap Signoff",
  record_frames: bool = False,
) -> dict[str, Any]:
  """Run coupled multi-rate 1D MOC water-hammer + thermal + interlock + CDU PID simulation."""
  raw = pex.raw
  rack = raw["rack"]
  tray_spec = rack["tray"]
  cp_spec = tray_spec["cold_plate"]
  bmqc = rack["bmqc"]
  cdu_spec = raw["cdu"]
  limits = raw["limits"]

  n_nodes = pex.manifold_nodes
  n_trays = 18
  tray_nodes = np.array([t.manifold_node_idx for t in pex.trays], dtype=int)

  rho = pex.coolant_rho
  cp_fluid = pex.coolant_cp
  c_wave = pex.manifold_wave_speed_m_s
  z_c = rho * c_wave / pex.manifold_area_m2
  dt_moc = pex.manifold_dz_m / c_wave

  d_man = float(rack["manifold"]["inner_diameter_m"])
  rf_dz = 0.022 * pex.manifold_dz_m * rho / (2.0 * d_man * pex.manifold_area_m2 * pex.manifold_area_m2)

  k_cp = pex.cold_plate_k_pa_s2_m6
  k_bmqc_open = pex.bmqc_open_k_pa_s2_m6
  i_branch = pex.branch_inertance_pa_s2_m3
  c_branch = float(bmqc["branch_hose_wave_speed_m_s"])
  a_uqd = pex.uqd_area_m2
  q_nom = float(tray_spec["nominal_flow_lpm"]) / 60000.0
  p_vap_g = (float(raw["coolant"]["vapor_pressure_kpa_abs"]) - float(raw["coolant"]["atmospheric_pressure_kpa_abs"])) * 1e3

  p_sup_nom = float(cdu_spec["nominal_supply_pressure_kpa_g"]) * 1e3
  p_ret_nom = float(cdu_spec["nominal_return_pressure_kpa_g"]) * 1e3
  dp_target_kpa = float(cdu_spec["target_dp_kpa"])
  t_sup_c = float(cdu_spec["nominal_supply_temp_c"])
  pump_tau = float(cdu_spec["pump_inertia_tau_s"])
  cdu_pid = _make_cdu_pid(ops.cdu_pid_profile)

  q_it_rated_w = float(tray_spec["rated_it_kw"]) * 1000.0 * float(tray_spec["liquid_heat_fraction"])
  r_jc = float(cp_spec["r_jc_k_w"])
  h_nom = float(cp_spec["nominal_h_w_k"])
  c_si = pex.silicon_thermal_cap_j_k
  c_cp = pex.metal_thermal_cap_j_k
  c_fl = pex.fluid_thermal_cap_j_k

  q_tray = np.full(n_trays, q_nom, dtype=float)
  q_total_0 = float(np.sum(q_tray))
  p_s = np.full(n_nodes, p_sup_nom, dtype=float)
  p_r = np.full(n_nodes, p_ret_nom, dtype=float)
  q_s_l = np.zeros(n_nodes, dtype=float)
  q_s_r = np.zeros(n_nodes, dtype=float)
  q_r_l = np.zeros(n_nodes, dtype=float)
  q_r_r = np.zeros(n_nodes, dtype=float)

  cum = 0.0
  for i in range(n_nodes):
    q_s_l[i] = -cum
    q_r_l[i] = cum
    for k in range(n_trays):
      if tray_nodes[k] == i:
        cum += q_tray[k]
    q_s_r[i] = -cum
    q_r_r[i] = cum
  q_whip_sup = q_total_0
  q_whip_ret = q_total_0

  dt_fl_0 = q_it_rated_w / (rho * cp_fluid * q_nom)
  t_fluid = np.full(n_trays, t_sup_c + dt_fl_0, dtype=float)
  t_cp = t_fluid + q_it_rated_w / h_nom
  t_j = t_cp + q_it_rated_w * r_jc

  pump_cmd = 0.72
  pump_speed = 0.72
  dp_whip_0 = pex.whip_resistance_pa_s2_m6 * q_total_0 * q_total_0
  cdu_head_0 = (p_sup_nom + dp_whip_0) - (p_ret_nom - dp_whip_0)

  fsms = [TrayFsmState(tray_index=i + 1) for i in range(n_trays)]
  target_set = set(ops.target_trays)
  slide_stroke = float(tray_spec["slide_stroke_m"])
  bmqc_offset = float(bmqc["engagement_offset_m"])
  bmqc_stroke = float(bmqc["valve_stroke_m"])
  safe_drain_p_frac = float(limits["safe_drain_power_kw"]) / float(tray_spec["rated_it_kw"])

  leak_tripped = False
  leak_isolation_factor = 1.0
  interlock_flags = {
    "drain_verified": True,
    "latch_permitted": True,
    "leak_detected": False,
    "overpressure_alarm": False,
    "cavitation_alarm": False,
    "overtemp_alarm": False,
    "pid_oscillation_alarm": False,
  }

  max_p_sup_kpa = p_sup_nom / 1e3
  max_uqd_surge_kpa = p_sup_nom / 1e3
  min_p_ret_kpa = p_ret_nom / 1e3
  max_neighbor_tj = float(np.max(t_j))
  max_target_tj = float(np.max(t_j))
  min_neighbor_flow_lpm = float(tray_spec["nominal_flow_lpm"])
  dp_history_post_extract: list[float] = []

  frames: list[dict[str, Any]] = []
  last_record_t = -1.0

  def _in_fast_window(t_s: float) -> bool:
    if abs(t_s - ops.t_extract_start_s) <= 0.15 or (
      ops.t_extract_start_s <= t_s <= ops.t_extract_start_s + ops.extract_valve_time_s + 0.55
    ):
      return True
    if (
      ops.t_insert_start_s + ops.insert_slide_time_s - ops.insert_valve_time_s - 0.10
      <= t_s
      <= ops.t_insert_start_s + ops.insert_slide_time_s + 0.55
    ):
      return True
    if ops.inject_leak_at_s is not None and ops.inject_leak_at_s <= t_s <= ops.inject_leak_at_s + 0.65:
      return True
    return False

  t = 0.0
  t_end = ops.t_total_s
  last_pid_t = 0.0
  pid_dt = 0.05
  uqd_port_p_kpa = np.full(n_trays, p_sup_nom / 1e3, dtype=float)
  swapped_cold: set[int] = set()
  cold_swapped_done: set[int] = set()

  node_to_trays: dict[int, list[int]] = {}
  for k in range(n_trays):
    node_to_trays.setdefault(int(tray_nodes[k]), []).append(k)

  neighbor_mask = np.array([(i + 1) not in target_set for i in range(n_trays)], dtype=bool)

  while t <= t_end + 1e-9:
    fast_mode = _in_fast_window(t)
    dt = dt_moc if fast_mode else 0.01

    if ops.inject_leak_at_s is not None and t >= ops.inject_leak_at_s and not leak_tripped:
      leak_tripped = True
      interlock_flags["leak_detected"] = True
    if leak_tripped:
      leak_isolation_factor = max(0.02, leak_isolation_factor - dt / 0.12)

    for idx in sorted(target_set):
      fsm = fsms[idx - 1]
      if not ops.skip_drain:
        if ops.t_drain_start_s <= t < ops.t_extract_start_s:
          frac = min(1.0, (t - ops.t_drain_start_s) / max(ops.drain_duration_s, 1e-3))
          fsm.power_fraction = max(0.04, 1.0 - 0.96 * frac)
          if fsm.state == "ONLINE":
            fsm.state = "DRAINING"
          if fsm.power_fraction <= safe_drain_p_frac and t_cp[idx - 1] <= float(limits["safe_drain_temp_c"]) + 10.0:
            fsm.state = "QUIESCED"
            fsm.latch_locked = False
      else:
        if t >= ops.t_extract_start_s - 0.15 and fsm.state == "ONLINE":
          interlock_flags["drain_verified"] = False
          interlock_flags["latch_permitted"] = False
          fsm.interlock_blocked = True

      if ops.t_extract_start_s <= t < ops.t_insert_start_s:
        if ops.skip_drain and not fsm.emergency_trip:
          fsm.emergency_trip = True
          fsm.state = "EMERGENCY_TRIP"
        dt_ex = t - ops.t_extract_start_s
        if ops.skip_drain:
          fsm.power_fraction = max(0.0, 1.0 - dt_ex / 0.35)
        if dt_ex <= ops.extract_valve_time_s:
          u = dt_ex / max(ops.extract_valve_time_s, 1e-4)
          fsm.slide_m = bmqc_offset + u * bmqc_stroke
        else:
          u2 = min(1.0, (dt_ex - ops.extract_valve_time_s) / max(ops.extract_slide_time_s - ops.extract_valve_time_s, 0.1))
          fsm.slide_m = bmqc_offset + bmqc_stroke + u2 * (slide_stroke - bmqc_offset - bmqc_stroke)
        fsm.valve_open = _bmqc_valve_opening(fsm.slide_m, bmqc_offset, bmqc_stroke)
        if not ops.skip_drain:
          if fsm.slide_m < slide_stroke - 0.01:
            fsm.state = "EXTRACTING"
          else:
            fsm.state = "EXTRACTED"
            swapped_cold.add(idx)

      if t >= ops.t_insert_start_s - 0.1 and idx in swapped_cold and idx not in cold_swapped_done and fsms[idx - 1].slide_m >= slide_stroke - 0.05:
        cold_swapped_done.add(idx)
        t_j[idx - 1] = ops.cold_replacement_temp_c
        t_cp[idx - 1] = ops.cold_replacement_temp_c
        t_fluid[idx - 1] = ops.cold_replacement_temp_c

      if ops.t_insert_start_s <= t < ops.t_ramp_start_s:
        dt_in = t - ops.t_insert_start_s
        pre_engage_t = max(0.1, ops.insert_slide_time_s - ops.insert_valve_time_s)
        if dt_in < pre_engage_t:
          u = dt_in / pre_engage_t
          fsm.slide_m = slide_stroke - u * (slide_stroke - (bmqc_offset + bmqc_stroke))
          if not fsm.emergency_trip:
            fsm.state = "INSERTING"
        elif dt_in <= ops.insert_slide_time_s:
          u2 = (dt_in - pre_engage_t) / max(ops.insert_valve_time_s, 1e-4)
          fsm.slide_m = (bmqc_offset + bmqc_stroke) * (1.0 - u2)
        else:
          fsm.slide_m = 0.0
          if not fsm.emergency_trip:
            fsm.state = "LEAK_CHECK"
            fsm.latch_locked = True
        fsm.valve_open = _bmqc_valve_opening(fsm.slide_m, bmqc_offset, bmqc_stroke)

      if t >= ops.t_ramp_start_s:
        if fsm.emergency_trip or leak_tripped:
          fsm.power_fraction = 0.0
          fsm.state = "FAULT_LOCKOUT"
        else:
          u = min(1.0, (t - ops.t_ramp_start_s) / max(ops.ramp_duration_s, 0.1))
          fsm.power_fraction = 0.04 + 0.96 * u
          fsm.state = "RAMPING" if u < 1.0 else "ONLINE"

    if t - last_pid_t >= pid_dt - 1e-9:
      dp_meas_kpa = float((p_s[-1] - p_r[-1]) / 1e3)
      pump_cmd = cdu_pid.step(float(t), dp_meas_kpa, float(dp_target_kpa), float(pid_dt), quality="good")
      last_pid_t = t

    pump_speed += (pump_cmd - pump_speed) * min(1.0, dt / pump_tau)
    q_tot_now = float(np.sum(q_tray))
    speed_ratio = pump_speed / 0.72
    p_cdu_sup = p_ret_nom + cdu_head_0 * (speed_ratio ** 2) - 0.08 * cdu_head_0 * ((q_tot_now / q_total_0) ** 2 - 1.0)
    p_cdu_ret = p_ret_nom

    q_prev = q_tray.copy()
    if fast_mode:
      cp_s = np.empty(n_nodes, dtype=float)
      cm_s = np.empty(n_nodes, dtype=float)
      cp_r = np.empty(n_nodes, dtype=float)
      cm_r = np.empty(n_nodes, dtype=float)

      cp_s[1:] = p_s[:-1] + z_c * q_s_r[:-1] - rf_dz * np.abs(q_s_r[:-1]) * q_s_r[:-1]
      cm_s[:-1] = p_s[1:] - z_c * q_s_l[1:] + rf_dz * np.abs(q_s_l[1:]) * q_s_l[1:]
      cp_r[1:] = p_r[:-1] + z_c * q_r_r[:-1] - rf_dz * np.abs(q_r_r[:-1]) * q_r_r[:-1]
      cm_r[:-1] = p_r[1:] - z_c * q_r_l[1:] + rf_dz * np.abs(q_r_l[1:]) * q_r_l[1:]

      p_s_bar = 0.5 * (cp_s + cm_s)
      p_r_bar = 0.5 * (cp_r + cm_r)

      q_lat = np.zeros(n_nodes, dtype=float)
      for ni, t_list in node_to_trays.items():
        dp_bar = p_s_bar[ni] - p_r_bar[ni]
        g_list: list[float] = []
        q0_list: list[float] = []
        for k in t_list:
          alpha = fsms[k].valve_open
          if leak_tripped and (k + 1) == ops.leak_tray:
            alpha *= leak_isolation_factor
          if alpha <= 1e-4:
            g_list.append(0.0)
            q0_list.append(q_tray[k] * math.exp(-dt / 0.004))
          else:
            k_tot = k_cp + k_bmqc_open / (alpha * alpha)
            g_k = 1.0 / max(i_branch / dt + k_tot * abs(q_tray[k]), 1e-6)
            g_list.append(g_k)
            q0_list.append(g_k * (i_branch / dt) * q_tray[k])
        sum_g = sum(g_list)
        sum_q0 = sum(q0_list)
        q_lat_i = (sum_q0 + sum_g * dp_bar) / (1.0 + z_c * sum_g)
        dp_actual = dp_bar - z_c * q_lat_i
        actual_sum = 0.0
        for k, g_k, q0_k in zip(t_list, g_list, q0_list, strict=True):
          q_new = max(0.0, q0_k + g_k * dp_actual)
          q_tray[k] = q_new
          actual_sum += q_new
        q_lat[ni] = actual_sum

      p_s_new = np.empty(n_nodes, dtype=float)
      p_r_new = np.empty(n_nodes, dtype=float)
      p_s_new[1:-1] = p_s_bar[1:-1] - 0.5 * z_c * q_lat[1:-1]
      p_r_new[1:-1] = p_r_bar[1:-1] + 0.5 * z_c * q_lat[1:-1]

      p_s_new[0] = cm_s[0]
      p_r_new[0] = cm_r[0]

      a_top = pex.whip_inertance_pa_s2_m3 / dt + pex.whip_resistance_pa_s2_m6 * abs(q_whip_sup) + z_c
      b_top = p_cdu_sup - cp_s[-1] + (pex.whip_inertance_pa_s2_m3 / dt) * q_whip_sup
      q_whip_sup = b_top / max(a_top, 1e-6)
      p_s_new[-1] = cp_s[-1] + z_c * q_whip_sup

      a_ret = pex.whip_inertance_pa_s2_m3 / dt + pex.whip_resistance_pa_s2_m6 * abs(q_whip_ret) + z_c
      b_ret = cp_r[-1] - p_cdu_ret + (pex.whip_inertance_pa_s2_m3 / dt) * q_whip_ret
      q_whip_ret = b_ret / max(a_ret, 1e-6)
      p_r_new[-1] = cp_r[-1] - z_c * q_whip_ret

      p_s_new = np.maximum(p_s_new, p_vap_g)
      p_r_new = np.maximum(p_r_new, p_vap_g)

      q_s_l[0] = 0.0
      q_s_r[0] = 0.0
      q_s_l[1:-1] = (cp_s[1:-1] - p_s_new[1:-1]) / z_c
      q_s_r[1:-1] = (p_s_new[1:-1] - cm_s[1:-1]) / z_c
      q_s_l[-1] = -q_whip_sup
      q_s_r[-1] = -q_whip_sup

      q_r_l[0] = 0.0
      q_r_r[0] = 0.0
      q_r_l[1:-1] = (cp_r[1:-1] - p_r_new[1:-1]) / z_c
      q_r_r[1:-1] = (p_r_new[1:-1] - cm_r[1:-1]) / z_c
      q_r_l[-1] = q_whip_ret
      q_r_r[-1] = q_whip_ret

      p_s = p_s_new
      p_r = p_r_new
    else:
      for k in range(n_trays):
        ni = tray_nodes[k]
        alpha = fsms[k].valve_open
        if leak_tripped and (k + 1) == ops.leak_tray:
          alpha *= leak_isolation_factor
        dp_node = max(0.0, p_s[ni] - p_r[ni])
        if alpha <= 1e-4:
          q_tray[k] = 0.0
        else:
          k_tot = k_cp + k_bmqc_open / (alpha * alpha)
          q_ss = math.sqrt(dp_node / max(k_tot, 1e-6))
          q_tray[k] += (q_ss - q_tray[k]) * min(1.0, dt / 0.04)

      q_lat = np.zeros(n_nodes, dtype=float)
      for k in range(n_trays):
        q_lat[tray_nodes[k]] += q_tray[k]

      q_tot = float(np.sum(q_tray))
      q_whip_sup = q_tot
      q_whip_ret = q_tot
      p_s[-1] = p_cdu_sup - pex.whip_resistance_pa_s2_m6 * q_tot * abs(q_tot)
      p_r[-1] = p_cdu_ret + pex.whip_resistance_pa_s2_m6 * q_tot * abs(q_tot)
      cum = 0.0
      for i in range(n_nodes):
        q_s_l[i] = -cum
        q_r_l[i] = cum
        cum += q_lat[i]
        q_s_r[i] = -cum
        q_r_r[i] = cum
      for i in range(n_nodes - 2, -1, -1):
        p_s[i] = p_s[i + 1] - rf_dz * abs(q_s_r[i]) * q_s_r[i]
        p_r[i] = p_r[i + 1] + rf_dz * abs(q_r_r[i]) * q_r_r[i]

    for k in range(n_trays):
      ni = tray_nodes[k]
      alpha = fsms[k].valve_open
      dq_dt = (q_tray[k] - q_prev[k]) / max(dt, 1e-6)
      local_surge_pa = 0.0
      if fast_mode and alpha < 0.99 and dq_dt < -1e-6:
        tau_sys = 2.0 * (float(rack["manifold"]["length_m"]) + float(cdu_spec["whip_hose"]["length_m"])) / c_wave
        v_uqd = abs(q_prev[k]) / a_uqd
        closure_factor = min(1.0, tau_sys / max(ops.extract_valve_time_s, 0.015))
        local_surge_pa = rho * c_branch * v_uqd * closure_factor * 0.45
      uqd_port_p_kpa[k] = (p_s[ni] + local_surge_pa) / 1e3

    for k in range(n_trays):
      p_gpu_w = q_it_rated_w * fsms[k].power_fraction
      flow_ratio = max(0.0, q_tray[k] / q_nom)
      h_eff = h_nom * max(0.06, flow_ratio ** 0.65)
      q_jc = (t_j[k] - t_cp[k]) / r_jc
      q_conv = h_eff * (t_cp[k] - t_fluid[k])
      q_adv = rho * cp_fluid * q_tray[k] * (t_fluid[k] - t_sup_c)
      q_amb = 25.0 * (t_cp[k] - 24.0) if fsms[k].slide_m > 0.1 else 0.0
      t_j[k] += dt * (p_gpu_w - q_jc) / c_si
      t_cp[k] += dt * (q_jc - q_conv - q_amb) / c_cp
      t_fluid[k] += dt * (q_conv - q_adv) / c_fl

    p_s_max_now = float(np.max(p_s)) / 1e3
    uqd_max_now = float(np.max(uqd_port_p_kpa))
    p_r_min_now = float(np.min(p_r)) / 1e3
    max_p_sup_kpa = max(max_p_sup_kpa, p_s_max_now)
    max_uqd_surge_kpa = max(max_uqd_surge_kpa, uqd_max_now)
    min_p_ret_kpa = min(min_p_ret_kpa, p_r_min_now)

    max_neighbor_tj = max(max_neighbor_tj, float(np.max(t_j[neighbor_mask])))
    max_target_tj = max(max_target_tj, float(np.max(t_j[~neighbor_mask])))
    min_neighbor_flow_lpm = min(min_neighbor_flow_lpm, float(np.min(q_tray[neighbor_mask])) * 60000.0)

    if ops.t_extract_start_s + 0.6 <= t <= ops.t_insert_start_s - 0.2:
      dp_history_post_extract.append((p_s[-1] - p_r[-1]) / 1e3)

    if max(p_s_max_now, uqd_max_now) > float(limits["max_pressure_kpa_g"]):
      interlock_flags["overpressure_alarm"] = True
    if p_r_min_now < float(limits["min_pressure_kpa_g"]):
      interlock_flags["cavitation_alarm"] = True
    if float(np.max(t_j[neighbor_mask])) > float(limits["max_neighbor_gpu_tj_c"]) or float(np.max(t_j[~neighbor_mask])) > float(
      limits["max_extracted_gpu_tj_c"]
    ):
      interlock_flags["overtemp_alarm"] = True

    if record_frames:
      rec_interval = 0.008 if fast_mode else 0.12
      if t - last_record_t >= rec_interval - 1e-9 or t + dt > t_end:
        last_record_t = t
        frames.append({"t_s": round(t, 4), "uqd_peak_p_kpa": round(uqd_max_now, 2)})

    t += dt

  dp_osc_kpa = (max(dp_history_post_extract) - min(dp_history_post_extract)) if len(dp_history_post_extract) > 10 else 0.0
  if dp_osc_kpa > float(limits["max_dp_oscillation_kpa"]):
    interlock_flags["pid_oscillation_alarm"] = True

  peak_pressure_kpa = max(max_p_sup_kpa, max_uqd_surge_kpa)
  neighbor_flow_drop_pct = max(0.0, (1.0 - min_neighbor_flow_lpm / float(tray_spec["nominal_flow_lpm"])) * 100.0)
  checks = {
    "water_hammer_pressure": {
      "value": round(float(peak_pressure_kpa), 2),
      "limit": float(limits["max_pressure_kpa_g"]),
      "unit": "kPa(g)",
      "pass": bool(peak_pressure_kpa <= float(limits["max_pressure_kpa_g"])),
    },
    "min_return_pressure_cavitation": {
      "value": round(float(min_p_ret_kpa), 2),
      "limit": float(limits["min_pressure_kpa_g"]),
      "unit": "kPa(g)",
      "pass": bool(min_p_ret_kpa >= float(limits["min_pressure_kpa_g"])),
    },
    "neighbor_gpu_max_tj": {
      "value": round(float(max_neighbor_tj), 2),
      "limit": float(limits["max_neighbor_gpu_tj_c"]),
      "unit": "degC",
      "pass": bool(max_neighbor_tj <= float(limits["max_neighbor_gpu_tj_c"])),
    },
    "target_gpu_max_tj": {
      "value": round(float(max_target_tj), 2),
      "limit": float(limits["max_extracted_gpu_tj_c"]),
      "unit": "degC",
      "pass": bool(max_target_tj <= float(limits["max_extracted_gpu_tj_c"])),
    },
    "neighbor_flow_stability": {
      "value": round(float(neighbor_flow_drop_pct), 2),
      "limit": float(limits["max_neighbor_flow_drop_pct"]),
      "unit": "%",
      "pass": bool(neighbor_flow_drop_pct <= float(limits["max_neighbor_flow_drop_pct"])),
    },
    "cdu_dp_oscillation": {
      "value": round(float(dp_osc_kpa), 2),
      "limit": float(limits["max_dp_oscillation_kpa"]),
      "unit": "kPa",
      "pass": bool(dp_osc_kpa <= float(limits["max_dp_oscillation_kpa"])),
    },
    "safety_interlock_clean": {
      "value": 0 if (interlock_flags["drain_verified"] and not interlock_flags["leak_detected"]) else 1,
      "limit": 0,
      "unit": "violations",
      "pass": bool(interlock_flags["drain_verified"] and not interlock_flags["leak_detected"]),
    },
  }
  overall_pass = all(c["pass"] for c in checks.values())
  return {
    "scenario_id": scenario_id,
    "scenario_name": scenario_name,
    "status": "pass" if overall_pass else "fail",
    "target_trays": list(ops.target_trays),
    "wave_speed_m_s": round(c_wave, 1),
    "dt_moc_ms": round(dt_moc * 1000.0, 3),
    "whip_length_m": round(float(cdu_spec["whip_hose"]["length_m"]), 3),
    "whip_inner_diameter_m": round(float(cdu_spec["whip_hose"]["inner_diameter_m"]), 4),
    "checks": checks,
    "interlocks_final": interlock_flags,
    "frames": frames,
  }


_MOC_SIM_CACHE: dict[tuple[Any, ...], dict[str, Any]] = {}


def run_hotswap_moc(
  concurrency: int,
  dripless_uqd: bool,
  tank_precharge_kpa: float = 185.0,
  *,
  header_length_m: float | None = None,
  header_dn_mm: int | None = None,
  gas_fraction_override: float | None = None,
  private_mode: bool = False,
  extract_valve_time_s: float | None = None,
  insert_valve_time_s: float | None = None,
) -> dict[str, Any]:
  """Calibrated tray experiment. Engineering callers must bind both valve times."""
  if type(concurrency) is not int or not 1 <= concurrency <= 4:
    raise ValueError("MOC concurrency outside calibrated 1..4 range")
  if type(dripless_uqd) is not bool or type(private_mode) is not bool:
    raise ValueError("MOC connector and mode must be booleans")
  for key, value in (("tank_precharge_kpa", tank_precharge_kpa), ("header_length_m", header_length_m),
                     ("header_dn_mm", header_dn_mm), ("extract_valve_time_s", extract_valve_time_s),
                     ("insert_valve_time_s", insert_valve_time_s)):
    if (value is not None or key == "tank_precharge_kpa") and (
        type(value) not in (int, float) or not math.isfinite(value) or value <= 0):
      raise ValueError(f"Invalid MOC input {key}")
  if gas_fraction_override is not None and not 0 <= gas_fraction_override < 1:
    raise ValueError("Invalid MOC gas fraction")
  if (extract_valve_time_s is None) != (insert_valve_time_s is None):
    raise ValueError("MOC needs both valve times")
  eff_conc = concurrency
  eff_gas = gas_fraction_override if gas_fraction_override is not None else (0.0018 if private_mode else None)
  ext_t = extract_valve_time_s or ((0.12 if private_mode else 0.22) if dripless_uqd else (0.020 if private_mode else 0.045))
  ins_t = insert_valve_time_s or ((0.14 if private_mode else 0.22) if dripless_uqd else (0.030 if private_mode else 0.055))
  if not 0.015 <= ext_t <= 1.2 or not 0.015 <= ins_t <= 1.1:
    raise ValueError("MOC valve time outside the slide and closure model")
  cache_key = (eff_conc, dripless_uqd, private_mode, header_length_m, header_dn_mm, eff_gas, ext_t, ins_t)

  if cache_key not in _MOC_SIM_CACHE:
    pex = extract_rack_physics(
      None,
      gas_fraction_override=eff_gas,
      header_length_m=header_length_m,
      header_dn_mm=header_dn_mm,
    )
    ops = MocHotswapConfig(
      target_trays=tuple(range(9, 9 + eff_conc)),
      extract_valve_time_s=ext_t,
      insert_valve_time_s=ins_t,
      gas_fraction_override=eff_gas,
    )
    _MOC_SIM_CACHE[cache_key] = run_hotswap_simulation(
      pex,
      ops,
      scenario_id=f"moc-c{eff_conc}-d{int(bool(dripless_uqd))}-p{int(private_mode)}",
      scenario_name="1D MOC Hotswap Signoff",
    )

  res = _MOC_SIM_CACHE[cache_key]
  checks = res["checks"]
  pmax = float(checks["water_hammer_pressure"]["value"])
  pmin = float(checks["min_return_pressure_cavitation"]["value"])
  pre_pen = max(0.0, abs(float(tank_precharge_kpa) - 185.0) - 10.0) * 1.35
  pmax = round(pmax + pre_pen, 2)
  pmin = round(pmin - 0.55 * pre_pen, 2)
  failures = [k for k, v in checks.items() if not v.get("pass")]
  if pmax > 450.0 and not any("uqd-surge-over-450kPa" in f for f in failures):
    failures.append(f"OCP-LC-HYD-002:uqd-surge-over-450kPa:{pmax:.1f}kPa>450kPa")
  if pmin < 95.0 and not any("MOC-cavitation-underpressure" in f for f in failures):
    failures.append(f"MOC-cavitation-underpressure:{pmin:.1f}kPa<95kPa")
  return {
    "passed": len(failures) == 0 and res.get("status") == "pass",
    "max_pressure_kpa": pmax,
    "min_pressure_kpa": pmin,
    "wave_speed_m_s": res["wave_speed_m_s"],
    "dt_moc_ms": res["dt_moc_ms"],
    "whip_length_m": res["whip_length_m"],
    "extract_valve_time_s": ext_t,
    "insert_valve_time_s": ins_t,
    "nominal_supply_pressure_kpa_g": DEFAULT_RACK_GEOMETRY["cdu"]["nominal_supply_pressure_kpa_g"],
    "precharge_penalty_kpa": pre_pen,
    "scope": "calibrated-tray-reference-only",
    "failures": failures,
  }
