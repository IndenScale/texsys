"""Tight-coupled AIDC fast-loop synthesis, Pareto P&R, and fast/slow dual-loop sign-off pipeline.

Fast Loop (seconds for hundreds/thousands of candidates):
  RTL Intent -> Parametric 3D Floorplan -> High-Speed Interconnect Timing (Copper vs Optical cliff)
  + TCS Hydraulic PEX + Busway Electrical PEX + Calibrated PDK Liberty (.lib) PPA -> DRC Gate
  -> Exact Multi-Objective Pareto Frontier (CAPEX, PUE, Area).

Slow Loop (Top-K Pareto candidates):
  Auto-materializes each Pareto candidate with its PEX holdup volume & hydraulic impedance into
  ``AidcPlantConfig`` and runs the multi-grey-box dynamic co-simulation sign-off matrix
  (GPU step load, 10 s utility outage ride-through, single-CDU trip & parallel PID hunting audit).
"""

from __future__ import annotations

from dataclasses import dataclass
import itertools
import math
from pathlib import Path
from typing import Any

from texsys.evidence import canonical_digest, write_json
from texsys.pdk import LibertyTable
from texsys_controls.pid import PidTuning, StagingConfig

from .cosim import (
  AidcPlantConfig,
  CduGreyBoxSpec,
  DynamicScenario,
  PG25_CP_KJ_KG_K,
  WATER_RHO_KG_M3,
  default_slow_loop_scenarios,
  load_official_pdk_liberties,
  run_slow_loop_matrix,
)
from .pnr import (
  PnrSolution,
  SiteObstacle,
  parse_obstacles,
  place_and_route_hall,
  render_pnr_solution_usda,
)


@dataclass(frozen=True)
class AidcSynthesisIntent:
  project_name: str
  liquid_rack_count: int
  rack_power_kw: float
  liquid_cooling_fraction: float = 0.80
  air_rack_count: int = 0
  air_rack_power_kw: float = 15.0
  # Site physical boundaries
  max_length_m: float = 50.0
  max_width_m: float = 35.0
  max_floor_load_kpa: float = 16.0
  wet_bulb_c: float = 24.0
  # Rack & pod geometry
  rack_width_m: float = 0.6
  rack_depth_m: float = 1.2
  rack_mass_kg: float = 1450.0
  pod_size_racks: int = 8
  # High-speed interconnect Timing constraint (DAC copper reach cliff -> optical transceivers)
  links_per_rack_to_spine: int = 16
  copper_max_reach_m: float = 5.0
  copper_link_cost_usd: float = 180.0
  copper_link_power_w: float = 1.5
  optical_link_cost_usd: float = 1450.0
  optical_link_power_w: float = 18.0
  tray_vertical_drop_m: float = 1.4
  # Electrical & hydraulic limits
  voltage_v: float = 400.0
  power_factor: float = 0.95
  max_pue: float = 1.25
  max_tcs_dp_kpa: float = 180.0
  max_busway_vdrop_pct: float = 2.5
  # Thermal targets
  tcs_supply_setpoint_c: float = 32.0
  max_tcs_supply_c: float = 40.0
  max_rack_c: float = 65.0
  cdu_rated_kw: float = 800.0
  chiller_unit_kw: float = 1800.0
  # Design space sweep knobs
  row_counts: tuple[int, ...] = (2, 4, 6)
  aisle_widths_m: tuple[float, ...] = (1.4, 1.8, 2.2)
  cdu_topologies: tuple[str, ...] = ("end-of-row", "in-row-distributed")
  tcs_header_dn_mm: tuple[int, ...] = (150, 200, 250)
  buffer_tank_volumes_m3: tuple[float, ...] = (8.0, 35.0, 65.0)
  fws_supply_temps_c: tuple[float, ...] = (18.0, 22.0, 26.0)
  pid_profiles: tuple[str, ...] = ("balanced",)
  # Optional vendor/custom PDK module path overrides (role -> module directory)
  pdk_overrides: tuple[tuple[str, str], ...] = ()
  # Optional structural columns / shafts / keep-out obstacles for obstacle-aware P&R
  obstacles: tuple[SiteObstacle, ...] = ()

  @property
  def total_it_kw(self) -> float:
    return self.liquid_rack_count * self.rack_power_kw + self.air_rack_count * self.air_rack_power_kw

  @property
  def total_liquid_kw(self) -> float:
    return self.liquid_rack_count * self.rack_power_kw * self.liquid_cooling_fraction

  @property
  def total_air_kw(self) -> float:
    return self.total_it_kw - self.total_liquid_kw


def parse_synthesis_intent(payload: dict[str, Any]) -> AidcSynthesisIntent:
  """Parse a JSON ``aidc.intent.json`` document into an ``AidcSynthesisIntent``."""
  if not isinstance(payload, dict) or payload.get("schema_version") != 1:
    raise ValueError("Synthesis intent requires schema_version = 1.")
  site = payload.get("site", {})
  rack = payload.get("rack", {})
  ic = payload.get("interconnect", {})
  limits = payload.get("limits", {})
  thermal = payload.get("thermal", {})
  space = payload.get("design_space", {})
  pdk = payload.get("pdk", {})
  pdk_overrides = tuple(
    sorted((str(k), str(v)) for k, v in pdk.items() if isinstance(v, str) and v.strip())
  ) if isinstance(pdk, dict) else ()
  raw_obstacles = site.get("obstacles") if isinstance(site, dict) and "obstacles" in site else payload.get("obstacles")
  obstacles = parse_obstacles(raw_obstacles)
  return AidcSynthesisIntent(
    project_name=str(payload["project_name"]),
    liquid_rack_count=int(payload["liquid_rack_count"]),
    rack_power_kw=float(payload["rack_power_kw"]),
    liquid_cooling_fraction=float(payload.get("liquid_cooling_fraction", 0.80)),
    air_rack_count=int(payload.get("air_rack_count", 0)),
    air_rack_power_kw=float(payload.get("air_rack_power_kw", 15.0)),
    max_length_m=float(site.get("max_length_m", 50.0)),
    max_width_m=float(site.get("max_width_m", 35.0)),
    max_floor_load_kpa=float(site.get("max_floor_load_kpa", 16.0)),
    wet_bulb_c=float(site.get("wet_bulb_c", 24.0)),
    rack_width_m=float(rack.get("width_m", 0.6)),
    rack_depth_m=float(rack.get("depth_m", 1.2)),
    rack_mass_kg=float(rack.get("mass_kg", 1450.0)),
    pod_size_racks=int(ic.get("pod_size_racks", 8)),
    links_per_rack_to_spine=int(ic.get("links_per_rack_to_spine", 16)),
    copper_max_reach_m=float(ic.get("copper_max_reach_m", 5.0)),
    copper_link_cost_usd=float(ic.get("copper_link_cost_usd", 180.0)),
    copper_link_power_w=float(ic.get("copper_link_power_w", 1.5)),
    optical_link_cost_usd=float(ic.get("optical_link_cost_usd", 1450.0)),
    optical_link_power_w=float(ic.get("optical_link_power_w", 18.0)),
    max_pue=float(limits.get("max_pue", 1.25)),
    max_tcs_dp_kpa=float(limits.get("max_tcs_dp_kpa", 180.0)),
    max_busway_vdrop_pct=float(limits.get("max_busway_vdrop_pct", 2.5)),
    tcs_supply_setpoint_c=float(thermal.get("tcs_supply_setpoint_c", 32.0)),
    max_tcs_supply_c=float(thermal.get("max_tcs_supply_c", 40.0)),
    max_rack_c=float(thermal.get("max_rack_c", 65.0)),
    cdu_rated_kw=float(thermal.get("cdu_rated_kw", 800.0)),
    chiller_unit_kw=float(thermal.get("chiller_unit_kw", 1800.0)),
    row_counts=tuple(int(x) for x in space.get("row_counts", (2, 4, 6))),
    aisle_widths_m=tuple(float(x) for x in space.get("aisle_widths_m", (1.4, 1.8, 2.2))),
    cdu_topologies=tuple(str(x) for x in space.get("cdu_topologies", ("end-of-row", "in-row-distributed"))),
    tcs_header_dn_mm=tuple(int(x) for x in space.get("tcs_header_dn_mm", (150, 200, 250))),
    buffer_tank_volumes_m3=tuple(float(x) for x in space.get("buffer_tank_volumes_m3", (8.0, 35.0, 65.0))),
    fws_supply_temps_c=tuple(float(x) for x in space.get("fws_supply_temps_c", (18.0, 22.0, 26.0))),
    pid_profiles=tuple(str(x) for x in space.get("pid_profiles", ("balanced",))),
    pdk_overrides=pdk_overrides,
    obstacles=obstacles,
  )


def _darcy_pressure_drop_kpa(flow_kg_s: float, length_m: float, dn_mm: int, bend_count: int) -> tuple[float, float]:
  """Return (pressure_drop_kpa, holdup_volume_m3) for single-phase PG25/water pipe run."""
  d_m = dn_mm / 1000.0
  area = math.pi * (d_m * 0.5) ** 2
  vol_m3 = area * length_m
  if flow_kg_s <= 1e-9 or length_m <= 0.0:
    return 0.0, vol_m3
  velocity = (flow_kg_s / WATER_RHO_KG_M3) / area
  # Smooth stainless pipe Darcy friction factor approximation + 90 deg elbows (K=0.45) + tees
  f_darcy = 0.019
  dp_pa = (f_darcy * (length_m / d_m) + 0.45 * bend_count) * 0.5 * WATER_RHO_KG_M3 * velocity * velocity
  return dp_pa / 1000.0, vol_m3


def _pid_for_profile(profile: str) -> PidTuning:
  if profile == "aggressive":
    return PidTuning(
      kp=1.6,
      ki=0.32,
      kd=0.0,
      output_min=0.20,
      output_max=1.0,
      deadband=0.0,
      max_rate_per_s=0.80,
      dead_time_s=7.0,
    )
  return PidTuning(
    kp=0.14,
    ki=0.012,
    kd=0.15,
    output_min=0.25,
    output_max=1.0,
    deadband=0.15,
    max_rate_per_s=0.12,
    dead_time_s=2.0,
  )


def evaluate_fast_loop_candidate(
  intent: AidcSynthesisIntent,
  *,
  candidate_id: str,
  row_count: int,
  aisle_width_m: float,
  cdu_topology: str,
  tcs_header_dn_mm: int,
  buffer_tank_m3: float,
  fws_supply_c: float,
  pid_profile: str,
  liberties: dict[str, LibertyTable],
  pnr_cache: dict[tuple[int, float, str, int], PnrSolution] | None = None,
) -> dict[str, Any]:
  """Run fast-loop coupled floorplan + interconnect timing + PEX + Liberty PPA evaluation."""
  total_racks = intent.liquid_rack_count + intent.air_rack_count
  racks_per_row = math.ceil(total_racks / row_count)

  # N+1 CDU sizing based on total liquid cooling load
  cdu_active = max(2, math.ceil(intent.total_liquid_kw / (0.85 * intent.cdu_rated_kw)))
  cdu_total = cdu_active + 1  # N+1 redundancy
  cdu_width_m = 0.9 if cdu_topology == "in-row-distributed" else 1.2

  pnr_sol: PnrSolution | None = None
  pnr_drc_violations: list[str] = []
  row_pitch_m = intent.rack_depth_m + aisle_width_m

  if intent.obstacles:
    cache_key = (row_count, aisle_width_m, cdu_topology, tcs_header_dn_mm)
    if pnr_cache is not None and cache_key in pnr_cache:
      pnr_sol = pnr_cache[cache_key]
    else:
      pnr_sol = place_and_route_hall(
        hall_length_m=intent.max_length_m,
        hall_width_m=intent.max_width_m,
        liquid_rack_count=intent.liquid_rack_count,
        air_rack_count=intent.air_rack_count,
        rack_width_m=intent.rack_width_m,
        rack_depth_m=intent.rack_depth_m,
        row_count=row_count,
        aisle_width_m=aisle_width_m,
        cdu_total=cdu_total,
        cdu_topology=cdu_topology,
        cdu_width_m=cdu_width_m,
        tcs_header_dn_mm=tcs_header_dn_mm,
        obstacles=intent.obstacles,
        enable_astar_routing=True,
      )
      if pnr_cache is not None:
        pnr_cache[cache_key] = pnr_sol
    hall_length_m = pnr_sol.used_length_m
    hall_width_m = pnr_sol.used_width_m
    row_len_m = max(1.0, hall_length_m - 2.8)
    cdu_zone_len_m = 3.0 if cdu_topology == "end-of-row" else 0.0
    pnr_drc_violations = list(pnr_sol.drc_violations)
    rack_coords = [
      (u.row_index, idx, u.cx, u.cy)
      for idx, u in enumerate(pnr_sol.liquid_racks)
    ]
  else:
    # 1. Floorplan & Area + Structural Load (open rectangular hall)
    if cdu_topology == "in-row-distributed":
      cdus_per_row = math.ceil(cdu_total / row_count)
      row_len_m = racks_per_row * intent.rack_width_m + cdus_per_row * (cdu_width_m + 0.3)
      cdu_zone_len_m = 0.0
    else:
      cdus_per_row = 0
      row_len_m = racks_per_row * intent.rack_width_m
      cdu_zone_len_m = 3.2  # Dedicated mechanical end-of-row CDU gallery

    hall_length_m = round(row_len_m + cdu_zone_len_m + 3.6, 3)  # End maintenance corridors
    hall_width_m = round(row_count * row_pitch_m + 3.0, 3)
    racks_placed = 0
    rack_coords = []
    cdu_slot_stride = max(1, racks_per_row // max(1, cdus_per_row)) if cdus_per_row > 0 else racks_per_row + 1

    for r_idx in range(row_count):
      y_m = 1.5 + r_idx * row_pitch_m + 0.5 * intent.rack_depth_m
      x_cursor = 1.8
      for c_idx in range(racks_per_row):
        if racks_placed >= intent.liquid_rack_count:
          break
        if cdus_per_row > 0 and c_idx > 0 and c_idx % cdu_slot_stride == 0:
          x_cursor += cdu_width_m + 0.3  # In-row CDU splits the rack row -> stretches copper cables!
        rack_coords.append((r_idx, c_idx, x_cursor + 0.5 * intent.rack_width_m, y_m))
        x_cursor += intent.rack_width_m
        racks_placed += 1

  # Add buffer tank mechanical alcove footprint
  tank_footprint_m2 = round(max(4.0, buffer_tank_m3 * 0.42), 3)
  footprint_m2 = round(hall_length_m * hall_width_m + tank_footprint_m2, 2)

  # Distributed floor load (racks + CDUs + piping/water over structural bay area)
  total_mass_kg = (
    intent.liquid_rack_count * intent.rack_mass_kg
    + intent.air_rack_count * 750.0
    + cdu_total * 950.0
  )
  bay_area_m2 = max(1.0, row_len_m * (row_count * row_pitch_m))
  floor_load_kpa = round((total_mass_kg * 9.80665 / 1000.0) / bay_area_m2 + 1.8, 3)  # +1.8 kPa raised floor & MEP

  # 2. High-Speed Interconnect Timing & Copper->Optical Cliff (P&R Manhattan distances)
  # Place one pod spine switch centered above each superpod of `pod_size_racks` racks.
  copper_links = 0
  optical_links = 0
  max_link_m = 0.0
  total_link_m = 0.0

  for pod_start in range(0, len(rack_coords), intent.pod_size_racks):
    pod = rack_coords[pod_start : pod_start + intent.pod_size_racks]
    cx = sum(p[2] for p in pod) / len(pod)
    cy = sum(p[3] for p in pod) / len(pod)
    for _, _, rx, ry in pod:
      # Overhead 3D Manhattan route: rack vertical drop + |dx| + |dy| + spine vertical drop
      run_m = abs(rx - cx) + abs(ry - cy) + intent.tray_vertical_drop_m
      max_link_m = max(max_link_m, run_m)
      total_link_m += run_m * intent.links_per_rack_to_spine
      if run_m <= intent.copper_max_reach_m + 1e-6:
        copper_links += intent.links_per_rack_to_spine
      else:
        optical_links += intent.links_per_rack_to_spine

  total_links = max(1, copper_links + optical_links)
  copper_ratio = copper_links / total_links
  interconnect_capex_usd = copper_links * intent.copper_link_cost_usd + optical_links * intent.optical_link_cost_usd
  interconnect_power_kw = (copper_links * intent.copper_link_power_w + optical_links * intent.optical_link_power_w) / 1000.0

  # 3. TCS Liquid Cooling Pipe PEX Extraction (length, bends, hydraulic dp, holdup volume)
  # Supply + Return ring/headers across all rows (exact A* routed when obstacle-aware P&R is active)
  if pnr_sol is not None and pnr_sol.tcs_total_length_m > 0.0:
    tcs_header_len_m = pnr_sol.tcs_total_length_m
    bend_count = pnr_sol.tcs_total_bends
  elif cdu_topology == "end-of-row":
    tcs_header_len_m = 2.0 * (hall_width_m + row_count * (row_len_m + cdu_zone_len_m))
    bend_count = 6 + 4 * row_count
  else:
    # Distributed CDUs cut header trunk travel ~42%
    tcs_header_len_m = 2.0 * (0.55 * hall_width_m + row_count * (row_len_m * 0.62))
    bend_count = 4 + 2 * row_count

  if "rack" in liberties:
    rack_ev = liberties["rack"].evaluate({
      "load_fraction": 1.0,
      "tcs_supply_c": intent.tcs_supply_setpoint_c,
    })
    if rack_ev.status == "indeterminate":
      return {
        "candidate_id": candidate_id,
        "status": "indeterminate",
        "reason": f"rack-liberty:{rack_ev.reason}",
      }
    total_tcs_flow_kg_s = (
      rack_ev.value("required_flow_lpm") * intent.liquid_rack_count / 60.0
    ) * (WATER_RHO_KG_M3 / 1000.0)
    rack_coldplate_dp_kpa = rack_ev.value("rack_dp_kpa")
  else:
    total_tcs_flow_kg_s = intent.total_liquid_kw / (PG25_CP_KJ_KG_K * 10.0)  # 10 K nominal delta-T
    rack_coldplate_dp_kpa = 68.0  # Cold plate + quick-disconnect manifold drop

  per_branch_flow_kg_s = total_tcs_flow_kg_s / max(1, row_count)
  header_dp_kpa, tcs_holdup_m3 = _darcy_pressure_drop_kpa(
    per_branch_flow_kg_s, tcs_header_len_m / max(1, row_count), tcs_header_dn_mm, bend_count,
  )
  # Scale holdup to full hall A/B headers + branches
  _, full_tcs_holdup_m3 = _darcy_pressure_drop_kpa(per_branch_flow_kg_s, tcs_header_len_m, tcs_header_dn_mm, 0)

  # Evaluate CDU Liberty table (.lib)
  cdu_load_frac = min(1.0, max(0.2, intent.total_liquid_kw / (cdu_active * intent.cdu_rated_kw)))
  cdu_ev = liberties["cdu"].evaluate({"load_fraction": cdu_load_frac, "fws_supply_c": fws_supply_c})
  if cdu_ev.status == "indeterminate":
    return {
      "candidate_id": candidate_id,
      "status": "indeterminate",
      "reason": f"cdu-liberty:{cdu_ev.reason}",
    }
  cdu_internal_dp_kpa = cdu_ev.value("internal_dp_kpa")
  cdu_base_pump_kw = cdu_ev.value("pump_power_kw") * cdu_active
  cdu_approach_k = cdu_ev.value("approach_k")

  tcs_total_dp_kpa = round(header_dp_kpa + rack_coldplate_dp_kpa + cdu_internal_dp_kpa, 2)
  # Extra pumping work from PEX pipe header friction
  extra_pump_kw = (total_tcs_flow_kg_s / WATER_RHO_KG_M3) * header_dp_kpa / 0.72
  total_cdu_pump_kw = cdu_base_pump_kw + extra_pump_kw
  pex_extra_r = header_dp_kpa / max(1.0, total_tcs_flow_kg_s * total_tcs_flow_kg_s)

  # 4. Electrical Busway PEX Extraction (voltage drop & I2R loss)
  busway_len_m = (
    pnr_sol.busway_total_length_m
    if (pnr_sol is not None and pnr_sol.busway_total_length_m > 0.0)
    else round(row_count * (row_len_m + 4.5), 2)
  )
  row_kw = intent.total_it_kw / row_count
  row_current_a = (row_kw * 1000.0) / (math.sqrt(3.0) * intent.voltage_v * intent.power_factor)
  # 2000A aluminum/copper busway impedance ~0.022 mOhm/m per phase
  busway_r_ohm = 0.000022 * (row_len_m + 4.5)
  busway_vdrop_v = math.sqrt(3.0) * row_current_a * busway_r_ohm * 0.55  # distributed tap factor
  busway_vdrop_pct = round(100.0 * busway_vdrop_v / intent.voltage_v, 3)
  busway_loss_kw = round(row_count * 3.0 * (row_current_a ** 2) * busway_r_ohm * 0.40 / 1000.0, 2)

  # 5. Chiller + UPS PDK Liberty (.lib) Evaluation & PUE
  # Effective IT power includes interconnect transceiver power
  effective_it_kw = intent.total_it_kw + interconnect_power_kw
  ups_load_frac = min(1.0, max(0.1, 0.78))  # 2N/N+1 modular UPS operating near peak efficiency band
  ups_ev = liberties["ups"].evaluate({"load_fraction": ups_load_frac})
  if ups_ev.status == "indeterminate":
    return {"candidate_id": candidate_id, "status": "indeterminate", "reason": f"ups-liberty:{ups_ev.reason}"}
  ups_eff = ups_ev.value("efficiency")
  ups_loss_kw = effective_it_kw * (1.0 / ups_eff - 1.0)

  total_heat_kw = effective_it_kw + ups_loss_kw + busway_loss_kw + total_cdu_pump_kw
  chiller_active = max(2, math.ceil(total_heat_kw / (0.85 * intent.chiller_unit_kw)))
  chiller_total = chiller_active + 1  # N+1 chillers
  chiller_plr = min(1.0, max(0.25, total_heat_kw / (chiller_active * intent.chiller_unit_kw)))
  # Clamp chiller CHW query to 18 C if warm-water free-cooling hybrid uses 22-26 C dry/cooling tower assist
  ch_chw_query = min(fws_supply_c, liberties["chiller"].axes[2].maximum)
  ch_ev = liberties["chiller"].evaluate({
    "load_fraction": chiller_plr,
    "wet_bulb_c": intent.wet_bulb_c,
    "chw_supply_c": ch_chw_query,
  })
  if ch_ev.status == "indeterminate":
    return {"candidate_id": candidate_id, "status": "indeterminate", "reason": f"chiller-liberty:{ch_ev.reason}"}
  # Warm-water liquid cooling bonus above 18 C FWS (higher free-cooling fraction / reduced compressor lift)
  warm_water_cop_bonus = 1.0 + 0.045 * max(0.0, fws_supply_c - 18.0)
  chiller_cop = round(ch_ev.value("cop") * warm_water_cop_bonus, 3)
  chiller_power_kw = total_heat_kw / chiller_cop
  # Air-side CRAC/CRAH fans + cooling tower fans
  air_fan_kw = intent.total_air_kw * 0.095
  tower_pump_aux_kw = total_heat_kw * 0.032

  total_facility_kw = (
    effective_it_kw + ups_loss_kw + busway_loss_kw + total_cdu_pump_kw
    + chiller_power_kw + air_fan_kw + tower_pump_aux_kw
  )
  pue = round(total_facility_kw / effective_it_kw, 4)

  # 5b. Fast-loop ROM thermal ride-through inertia (seconds of adiabatic cooling headroom)
  tcs_base_m3 = max(2.5, intent.liquid_rack_count * 0.045)
  total_water_kj_k = WATER_RHO_KG_M3 * 4.18 * (buffer_tank_m3 + full_tcs_holdup_m3 * 1.65 + tcs_base_m3)
  avail_dt_k = max(0.0, intent.max_tcs_supply_c - (fws_supply_c + cdu_approach_k))
  rom_ride_through_s = round((total_water_kj_k * avail_dt_k) / max(1.0, intent.total_liquid_kw), 2)

  # 6. CAPEX Model (MUSD) — Equipment + Interconnect + Piping + Busway + Buffer Tank + Shell
  pipe_cost_per_m = {150: 320.0, 200: 470.0, 250: 680.0}.get(tcs_header_dn_mm, 500.0)
  capex_usd = (
    cdu_total * 145_000.0
    + chiller_total * 420_000.0
    + buffer_tank_m3 * 4_800.0
    + tcs_header_len_m * pipe_cost_per_m
    + busway_len_m * 1_150.0
    + interconnect_capex_usd
    + footprint_m2 * 2_800.0
  )
  capex_musd = round(capex_usd / 1_000_000.0, 4)
  annual_elec_musd = round((total_facility_kw * 8760.0 * 0.085) / 1_000_000.0, 4)

  # 7. Hard Static DRC Gate
  drc_violations: list[str] = list(pnr_drc_violations)
  if hall_length_m > intent.max_length_m + 1e-6:
    drc_violations.append(f"hall-length:{hall_length_m}m>{intent.max_length_m}m")
  if hall_width_m > intent.max_width_m + 1e-6:
    drc_violations.append(f"hall-width:{hall_width_m}m>{intent.max_width_m}m")
  if floor_load_kpa > intent.max_floor_load_kpa + 1e-6:
    drc_violations.append(f"floor-load:{floor_load_kpa}kPa>{intent.max_floor_load_kpa}kPa")
  if tcs_total_dp_kpa > intent.max_tcs_dp_kpa + 1e-6:
    drc_violations.append(f"tcs-dp:{tcs_total_dp_kpa}kPa>{intent.max_tcs_dp_kpa}kPa")
  if busway_vdrop_pct > intent.max_busway_vdrop_pct + 1e-6:
    drc_violations.append(f"busway-vdrop:{busway_vdrop_pct}%>{intent.max_busway_vdrop_pct}%")
  if pue > intent.max_pue + 1e-6:
    drc_violations.append(f"pue:{pue}>{intent.max_pue}")
  if fws_supply_c + cdu_approach_k >= intent.tcs_supply_setpoint_c - 0.5:
    drc_violations.append(
      f"hx-pinch-margin:{fws_supply_c}+{cdu_approach_k:.2f}C>={intent.tcs_supply_setpoint_c - 0.5}C"
    )

  return {
    "candidate_id": candidate_id,
    "status": "fail" if drc_violations else "pass",
    "drc_violations": drc_violations,
    "params": {
      "row_count": row_count,
      "racks_per_row": racks_per_row,
      "aisle_width_m": aisle_width_m,
      "cdu_topology": cdu_topology,
      "tcs_header_dn_mm": tcs_header_dn_mm,
      "buffer_tank_m3": buffer_tank_m3,
      "fws_supply_c": fws_supply_c,
      "pid_profile": pid_profile,
      "cdu_total": cdu_total,
      "chiller_total": chiller_total,
    },
    "ppa": {
      "capex_musd": capex_musd,
      "pue": pue,
      "footprint_m2": footprint_m2,
      "rom_ride_through_s": rom_ride_through_s,
      "annual_elec_musd": annual_elec_musd,
      "total_facility_kw": round(total_facility_kw, 2),
      "effective_it_kw": round(effective_it_kw, 2),
      "chiller_cop": chiller_cop,
    },
    "geometry": {
      "hall_length_m": hall_length_m,
      "hall_width_m": hall_width_m,
      "floor_load_kpa": floor_load_kpa,
      "rack_count_placed": len(rack_coords),
      "obstacle_count": len(intent.obstacles),
      "obstacle_collisions": pnr_sol.obstacle_collision_count if pnr_sol is not None else 0,
      "unit_collisions": pnr_sol.unit_collision_count if pnr_sol is not None else 0,
    },
    "interconnect": {
      "copper_links": copper_links,
      "optical_links": optical_links,
      "copper_ratio": round(copper_ratio, 4),
      "max_link_m": round(max_link_m, 3),
      "interconnect_capex_musd": round(interconnect_capex_usd / 1_000_000.0, 4),
      "interconnect_power_kw": round(interconnect_power_kw, 2),
    },
    "pex": {
      "tcs_header_len_m": round(tcs_header_len_m, 2),
      "tcs_bend_count": bend_count,
      "tcs_header_dp_kpa": round(header_dp_kpa, 2),
      "tcs_total_dp_kpa": tcs_total_dp_kpa,
      "pex_tcs_holdup_volume_m3": round(full_tcs_holdup_m3, 3),
      "pex_fws_holdup_volume_m3": round(full_tcs_holdup_m3 * 0.65, 3),
      "pex_manifold_extra_resistance": round(pex_extra_r, 6),
      "busway_len_m": busway_len_m,
      "busway_vdrop_pct": busway_vdrop_pct,
      "busway_loss_kw": busway_loss_kw,
    },
  }


def extract_pareto_frontier(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
  """Return the exact non-dominated 4D Pareto frontier:
  minimize (capex_musd, pue, footprint_m2) and maximize rom_ride_through_s.
  """
  feasible = [c for c in candidates if c["status"] == "pass"]
  frontier: list[dict[str, Any]] = []
  for a in feasible:
    pa = a["ppa"]
    dominated = False
    for b in feasible:
      if a["candidate_id"] == b["candidate_id"]:
        continue
      pb = b["ppa"]
      if (
        pb["capex_musd"] <= pa["capex_musd"] + 1e-9
        and pb["pue"] <= pa["pue"] + 1e-9
        and pb["footprint_m2"] <= pa["footprint_m2"] + 1e-9
        and pb["rom_ride_through_s"] >= pa["rom_ride_through_s"] - 1e-9
        and (
          pb["capex_musd"] < pa["capex_musd"] - 1e-9
          or pb["pue"] < pa["pue"] - 1e-9
          or pb["footprint_m2"] < pa["footprint_m2"] - 1e-9
          or pb["rom_ride_through_s"] > pa["rom_ride_through_s"] + 1e-9
        )
      ):
        dominated = True
        break
    if not dominated:
      frontier.append(a)
  return sorted(frontier, key=lambda item: (item["ppa"]["pue"], item["ppa"]["capex_musd"], -item["ppa"]["rom_ride_through_s"]))


def _select_top_k_diverse(frontier: list[dict[str, Any]], top_k: int) -> list[dict[str, Any]]:
  if len(frontier) <= top_k:
    return list(frontier)
  chosen_ids: list[str] = []
  by_id = {c["candidate_id"]: c for c in frontier}

  # Anchor extreme corners first: min CAPEX, min PUE, min Footprint, max ROM Ride-Through.
  for key, maximize in (("capex_musd", False), ("pue", False), ("footprint_m2", False), ("rom_ride_through_s", True)):
    best = (max if maximize else min)(frontier, key=lambda c: c["ppa"][key])
    if best["candidate_id"] not in chosen_ids:
      chosen_ids.append(best["candidate_id"])

  # Fill remaining slots by normalized 4D Utopia distance (ensuring balanced resilient candidates are covered).
  mins = {k: min(c["ppa"][k] for c in frontier) for k in ("capex_musd", "pue", "footprint_m2", "rom_ride_through_s")}
  maxs = {k: max(c["ppa"][k] for c in frontier) for k in ("capex_musd", "pue", "footprint_m2", "rom_ride_through_s")}
  spans = {k: max(1e-9, maxs[k] - mins[k]) for k in mins}

  def _utopia_dist(c: dict[str, Any]) -> float:
    return math.sqrt(
      ((c["ppa"]["capex_musd"] - mins["capex_musd"]) / spans["capex_musd"]) ** 2
      + ((c["ppa"]["pue"] - mins["pue"]) / spans["pue"]) ** 2
      + ((c["ppa"]["footprint_m2"] - mins["footprint_m2"]) / spans["footprint_m2"]) ** 2
      + ((maxs["rom_ride_through_s"] - c["ppa"]["rom_ride_through_s"]) / spans["rom_ride_through_s"]) ** 2
    )

  for c in sorted(frontier, key=_utopia_dist):
    if len(chosen_ids) >= top_k:
      break
    if c["candidate_id"] not in chosen_ids:
      chosen_ids.append(c["candidate_id"])

  return [by_id[cid] for cid in chosen_ids]


def candidate_to_plant_config(
  intent: AidcSynthesisIntent,
  candidate: dict[str, Any],
  liberties: dict[str, LibertyTable],
  *,
  fmu_path: Path | None = None,
) -> AidcPlantConfig:
  """Materialize a fast-loop Pareto candidate into a PEX-annotated slow-loop dynamic plant."""
  params = candidate["params"]
  pex = candidate["pex"]
  pid = _pid_for_profile(params["pid_profile"])
  cdu_count = int(params["cdu_total"])
  cdus = tuple(
    CduGreyBoxSpec(
      cdu_id=f"CDU-{i + 1}",
      rated_kw=intent.cdu_rated_kw,
      rated_flow_kg_s=intent.cdu_rated_kw / (PG25_CP_KJ_KG_K * 10.0),
      pid=pid,
      setpoint_offset_c=(-0.35 if (params["pid_profile"] == "aggressive" and i % 2 == 0) else (0.35 if params["pid_profile"] == "aggressive" else 0.0)),
      fmu_path=(fmu_path if i == 0 else None),
    )
    for i in range(cdu_count)
  )
  ch_total = int(params["chiller_total"])
  return AidcPlantConfig(
    name=f"{intent.project_name}/{candidate['candidate_id']}",
    design_it_liquid_kw=intent.total_liquid_kw,
    tcs_supply_setpoint_c=intent.tcs_supply_setpoint_c,
    fws_supply_setpoint_c=float(params["fws_supply_c"]),
    max_tcs_supply_c=intent.max_tcs_supply_c,
    max_rack_c=intent.max_rack_c,
    rack_thermal_capacity_kj_k=max(10000.0, intent.liquid_rack_count * 260.0),
    tcs_base_volume_m3=max(2.5, intent.liquid_rack_count * 0.045),
    pex_tcs_holdup_volume_m3=float(pex["pex_tcs_holdup_volume_m3"]),
    buffer_tank_volume_m3=float(params["buffer_tank_m3"]),
    pex_fws_holdup_volume_m3=float(pex["pex_fws_holdup_volume_m3"]),
    manifold_resistance_kpa_per_kg2_s2=0.014,
    pex_manifold_extra_resistance_kpa_per_kg2_s2=float(pex["pex_manifold_extra_resistance"]),
    chiller_unit_kw=intent.chiller_unit_kw,
    chiller_count=ch_total,
    chiller_staging=StagingConfig(total_units=ch_total, min_active=1),
    cdus=cdus,
    wet_bulb_c=intent.wet_bulb_c,
    chiller_liberty=liberties["chiller"],
    cdu_liberty=liberties["cdu"],
  )


def run_dual_loop_synthesis(
  intent: AidcSynthesisIntent,
  *,
  repo_root: Path,
  top_k: int = 8,
  scenarios: tuple[DynamicScenario, ...] | None = None,
  fmu_path: Path | None = None,
) -> dict[str, Any]:
  """Execute full Fast-Loop Synthesis + Pareto P&R -> Slow-Loop Grey-Box Dynamic Sign-Off."""
  liberties = load_official_pdk_liberties(
    repo_root,
    overrides=dict(intent.pdk_overrides) if intent.pdk_overrides else None,
  )
  all_candidates: list[dict[str, Any]] = []
  pnr_cache: dict[tuple[int, float, str, int], PnrSolution] = {}
  grid = itertools.product(
    intent.row_counts,
    intent.aisle_widths_m,
    intent.cdu_topologies,
    intent.tcs_header_dn_mm,
    intent.buffer_tank_volumes_m3,
    intent.fws_supply_temps_c,
    intent.pid_profiles,
  )
  for idx, (rows, aisle, topo, dn, buf, fws_c, pid_prof) in enumerate(grid, 1):
    cand = evaluate_fast_loop_candidate(
      intent,
      candidate_id=f"CAND-{idx:04d}",
      row_count=rows,
      aisle_width_m=aisle,
      cdu_topology=topo,
      tcs_header_dn_mm=dn,
      buffer_tank_m3=buf,
      fws_supply_c=fws_c,
      pid_profile=pid_prof,
      liberties=liberties,
      pnr_cache=pnr_cache,
    )
    all_candidates.append(cand)

  feasible = [c for c in all_candidates if c["status"] == "pass"]
  indeterminate = [c for c in all_candidates if c["status"] == "indeterminate"]
  frontier = extract_pareto_frontier(all_candidates)
  shortlist = _select_top_k_diverse(frontier, top_k=top_k)

  slow_results: list[dict[str, Any]] = []
  signed_off: list[dict[str, Any]] = []
  rejected_by_slow: list[dict[str, Any]] = []

  for cand in shortlist:
    plant = candidate_to_plant_config(intent, cand, liberties, fmu_path=fmu_path)
    matrix = run_slow_loop_matrix(plant, scenarios=scenarios or default_slow_loop_scenarios())
    entry = {
      "candidate_id": cand["candidate_id"],
      "params": cand["params"],
      "ppa": cand["ppa"],
      "interconnect": cand["interconnect"],
      "pex": cand["pex"],
      "slow_loop_status": matrix["status"],
      "slow_loop_passed": matrix["passed_count"],
      "slow_loop_total": matrix["total_count"],
      "slow_loop_failures": [
        f"{sc['scenario']}: {'; '.join(sc['failures'])}"
        for sc in matrix["scenarios"]
        if sc["status"] != "pass"
      ],
      "slow_loop_matrix": matrix,
    }
    slow_results.append(entry)
    if matrix["status"] == "pass":
      signed_off.append(entry)
    else:
      rejected_by_slow.append(entry)

  # Select recommended winner among fully signed-off Pareto solutions (balanced CAPEX + PUE).
  recommended: dict[str, Any] | None = None
  if signed_off:
    min_cap = min(c["ppa"]["capex_musd"] for c in signed_off)
    span_cap = max(1e-9, max(c["ppa"]["capex_musd"] for c in signed_off) - min_cap)
    min_pue = min(c["ppa"]["pue"] for c in signed_off)
    span_pue = max(1e-9, max(c["ppa"]["pue"] for c in signed_off) - min_pue)
    recommended = min(
      signed_off,
      key=lambda c: ((c["ppa"]["capex_musd"] - min_cap) / span_cap) ** 2 + ((c["ppa"]["pue"] - min_pue) / span_pue) ** 2,
    )

  overall_status = "pass" if recommended is not None else ("indeterminate" if indeterminate and not feasible else "fail")
  report: dict[str, Any] = {
    "schema_version": 1,
    "project_name": intent.project_name,
    "status": overall_status,
    "pdk_models": {role: {"model": tbl.model, "state": tbl.state, "source": tbl.source} for role, tbl in sorted(liberties.items())},
    "intent_summary": {
      "liquid_rack_count": intent.liquid_rack_count,
      "rack_power_kw": intent.rack_power_kw,
      "total_it_kw": round(intent.total_it_kw, 2),
      "total_liquid_kw": round(intent.total_liquid_kw, 2),
      "copper_max_reach_m": intent.copper_max_reach_m,
      "max_pue": intent.max_pue,
    },
    "fast_loop": {
      "evaluated_count": len(all_candidates),
      "feasible_count": len(feasible),
      "drc_rejected_count": sum(1 for c in all_candidates if c["status"] == "fail"),
      "indeterminate_count": len(indeterminate),
      "pareto_count": len(frontier),
      "shortlist_count": len(shortlist),
      "feasible_points": [
        {
          "candidate_id": c["candidate_id"],
          "capex_musd": c["ppa"]["capex_musd"],
          "pue": c["ppa"]["pue"],
          "footprint_m2": c["ppa"]["footprint_m2"],
          "copper_ratio": c["interconnect"]["copper_ratio"],
          "buffer_tank_m3": c["params"]["buffer_tank_m3"],
          "cdu_topology": c["params"]["cdu_topology"],
          "is_pareto": any(p["candidate_id"] == c["candidate_id"] for p in frontier),
        }
        for c in feasible
      ],
      "pareto_frontier": frontier,
    },
    "slow_loop": {
      "evaluated_count": len(slow_results),
      "signed_off_count": len(signed_off),
      "rejected_by_slow_loop_count": len(rejected_by_slow),
      "results": slow_results,
    },
    "recommended": (
      {
        "candidate_id": recommended["candidate_id"],
        "params": recommended["params"],
        "ppa": recommended["ppa"],
        "interconnect": recommended["interconnect"],
        "pex": recommended["pex"],
      }
      if recommended
      else None
    ),
  }
  report["digest"] = canonical_digest({
    "project_name": intent.project_name,
    "status": overall_status,
    "fast_counts": (len(all_candidates), len(feasible), len(frontier)),
    "recommended": report["recommended"],
  })
  return report


def render_pareto_signoff_svg(report: dict[str, Any], output_path: Path) -> Path:
  """Render a clean vector SVG plot of CAPEX vs PUE with Pareto frontier & slow-loop verdicts."""
  pts = report["fast_loop"]["feasible_points"]
  slow_map = {r["candidate_id"]: r["slow_loop_status"] for r in report["slow_loop"]["results"]}
  rec_id = report["recommended"]["candidate_id"] if report["recommended"] else None

  width, height = 860, 500
  ml, mr, mt, mb = 78, 40, 56, 66
  pw, ph = width - ml - mr, height - mt - mb

  if not pts:
    svg = (
      f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}">'
      '<rect width="100%" height="100%" fill="#0f172a"/>'
      '<text x="430" y="250" text-anchor="middle" fill="#e2e8f0" font-family="sans-serif" font-size="16">'
      'No feasible candidates passed static DRC gate.</text></svg>'
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(svg, encoding="utf-8")
    return output_path

  xs = [p["capex_musd"] for p in pts]
  ys = [p["pue"] for p in pts]
  x_min, x_max = min(xs), max(xs)
  y_min, y_max = min(ys), max(ys)
  dx = max(0.05, (x_max - x_min) * 0.12)
  dy = max(0.005, (y_max - y_min) * 0.15)
  x0, x1 = x_min - dx, x_max + dx
  y0, y1 = y_min - dy, y_max + dy

  def sx(v: float) -> float:
    return ml + (v - x0) / max(1e-9, x1 - x0) * pw

  def sy(v: float) -> float:
    return mt + ph - (v - y0) / max(1e-9, y1 - y0) * ph

  lines: list[str] = [
    f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}">',
    '<rect width="100%" height="100%" fill="#0b1220"/>',
    f'<text x="{ml}" y="28" fill="#f8fafc" font-family="sans-serif" font-size="15" font-weight="500">'
    f'SysDA Dual-Loop Pareto Synthesis: {report["project_name"]} (CAPEX vs PUE)</text>',
    f'<text x="{ml}" y="45" fill="#94a3b8" font-family="sans-serif" font-size="11">'
    f'Evaluated={report["fast_loop"]["evaluated_count"]} | Feasible={report["fast_loop"]["feasible_count"]} | '
    f'Pareto={report["fast_loop"]["pareto_count"]} | Slow-Loop Signed-Off={report["slow_loop"]["signed_off_count"]} | '
    f'Rejected by Slow-Loop={report["slow_loop"]["rejected_by_slow_loop_count"]}</text>',
  ]

  # Grid lines
  for i in range(5):
    gx = ml + i * pw / 4.0
    vx = x0 + i * (x1 - x0) / 4.0
    lines.append(f'<line x1="{gx:.1f}" y1="{mt}" x2="{gx:.1f}" y2="{mt + ph}" stroke="#1e293b" stroke-width="1"/>')
    lines.append(f'<text x="{gx:.1f}" y="{mt + ph + 18}" text-anchor="middle" fill="#94a3b8" font-family="monospace" font-size="10">{vx:.2f} M$</text>')
    gy = mt + i * ph / 4.0
    vy = y1 - i * (y1 - y0) / 4.0
    lines.append(f'<line x1="{ml}" y1="{gy:.1f}" x2="{ml + pw}" y2="{gy:.1f}" stroke="#1e293b" stroke-width="1"/>')
    lines.append(f'<text x="{ml - 8}" y="{gy + 3:.1f}" text-anchor="end" fill="#94a3b8" font-family="monospace" font-size="10">{vy:.3f}</text>')

  lines.append(f'<rect x="{ml}" y="{mt}" width="{pw}" height="{ph}" fill="none" stroke="#334155" stroke-width="1.2"/>')
  lines.append(f'<text x="{ml + pw / 2:.1f}" y="{height - 16}" text-anchor="middle" fill="#cbd5e1" font-family="sans-serif" font-size="12">Total CAPEX (Million USD)</text>')
  lines.append(f'<text x="20" y="{mt + ph / 2:.1f}" text-anchor="middle" fill="#cbd5e1" font-family="sans-serif" font-size="12" transform="rotate(-90 20 {mt + ph / 2:.1f})">Design PUE (Calibrated .lib)</text>')

  # Plot dominated feasible candidates
  for p in pts:
    if not p["is_pareto"]:
      lines.append(f'<circle cx="{sx(p["capex_musd"]):.1f}" cy="{sy(p["pue"]):.1f}" r="3.2" fill="#475569" opacity="0.55"/>')

  # Pareto polyline sorted by CAPEX
  pareto_pts = sorted((p for p in pts if p["is_pareto"]), key=lambda p: p["capex_musd"])
  if len(pareto_pts) >= 2:
    poly = " ".join(f"{sx(p['capex_musd']):.1f},{sy(p['pue']):.1f}" for p in pareto_pts)
    lines.append(f'<polyline points="{poly}" fill="none" stroke="#38bdf8" stroke-width="1.5" stroke-dasharray="4 3"/>')

  # Plot Pareto & slow-loop outcomes
  for p in pareto_pts:
    cid = p["candidate_id"]
    cx, cy = sx(p["capex_musd"]), sy(p["pue"])
    verdict = slow_map.get(cid)
    if cid == rec_id:
      lines.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="7.5" fill="#22c55e" stroke="#f8fafc" stroke-width="2"/>')
      lines.append(f'<text x="{cx + 10:.1f}" y="{cy - 6:.1f}" fill="#4ade80" font-family="monospace" font-size="10">{cid} WINNER</text>')
    elif verdict == "pass":
      lines.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="5.5" fill="#10b981" stroke="#0b1220" stroke-width="1.2"/>')
    elif verdict == "fail":
      lines.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="5.5" fill="#ef4444" stroke="#f8fafc" stroke-width="1.2"/>')
      lines.append(f'<text x="{cx + 8:.1f}" y="{cy + 4:.1f}" fill="#fca5a5" font-family="monospace" font-size="9">{cid} slow-fail</text>')
    else:
      lines.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="4.5" fill="#38bdf8"/>')

  # Legend
  ly = mt + 14
  lx = ml + pw - 210
  lines.extend([
    f'<rect x="{lx - 10}" y="{ly - 12}" width="212" height="74" rx="4" fill="#0f172a" stroke="#334155"/>',
    f'<circle cx="{lx}" cy="{ly}" r="5" fill="#22c55e" stroke="#f8fafc" stroke-width="1.5"/>'
    f'<text x="{lx + 12}" y="{ly + 3}" fill="#e2e8f0" font-family="sans-serif" font-size="10">Signed-Off Champion (Fast+Slow)</text>',
    f'<circle cx="{lx}" cy="{ly + 16}" r="4.5" fill="#10b981"/>'
    f'<text x="{lx + 12}" y="{ly + 19}" fill="#e2e8f0" font-family="sans-serif" font-size="10">Pareto Pass (Slow-Loop OK)</text>',
    f'<circle cx="{lx}" cy="{ly + 32}" r="4.5" fill="#ef4444"/>'
    f'<text x="{lx + 12}" y="{ly + 35}" fill="#e2e8f0" font-family="sans-serif" font-size="10">Pareto Rejected by Slow-Loop</text>',
    f'<circle cx="{lx}" cy="{ly + 48}" r="3.5" fill="#475569"/>'
    f'<text x="{lx + 12}" y="{ly + 51}" fill="#94a3b8" font-family="sans-serif" font-size="10">Dominated Feasible Candidates</text>',
    "</svg>",
  ])
  output_path.parent.mkdir(parents=True, exist_ok=True)
  output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
  return output_path


def render_winner_scene_usda(
  intent: AidcSynthesisIntent,
  report: dict[str, Any],
  output_path: Path,
  *,
  routing_output_path: Path | None = None,
) -> Path | None:
  """Generate a deterministic OpenUSD (.usda) 3D scene for the signed-off Pareto champion."""
  rec = report.get("recommended")
  if rec is None:
    return None
  p = rec["params"]
  rows = int(p["row_count"])
  racks_per_row = int(p["racks_per_row"])
  aisle = float(p["aisle_width_m"])
  topo = str(p["cdu_topology"])
  cdu_total = int(p["cdu_total"])

  if intent.obstacles:
    sol = place_and_route_hall(
      hall_length_m=intent.max_length_m,
      hall_width_m=intent.max_width_m,
      liquid_rack_count=intent.liquid_rack_count,
      air_rack_count=intent.air_rack_count,
      rack_width_m=intent.rack_width_m,
      rack_depth_m=intent.rack_depth_m,
      row_count=rows,
      aisle_width_m=aisle,
      cdu_total=cdu_total,
      cdu_topology=topo,
      cdu_width_m=(0.9 if topo == "in-row-distributed" else 1.2),
      tcs_header_dn_mm=int(p["tcs_header_dn_mm"]),
      obstacles=intent.obstacles,
      enable_astar_routing=True,
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
      render_pnr_solution_usda(intent.project_name, rec["candidate_id"], sol, float(p["buffer_tank_m3"])),
      encoding="utf-8",
    )
    if routing_output_path is not None:
      write_json(routing_output_path, sol.to_pex_routing_payload(intent.project_name))
    return output_path

  row_pitch = intent.rack_depth_m + aisle
  hall_w = rows * row_pitch + 3.0
  hall_l = racks_per_row * intent.rack_width_m + (3.2 if topo == "end-of-row" else 2.4) + 3.6

  lines = [
    '#usda 1.0',
    '(',
    '  upAxis = "Z"',
    '  metersPerUnit = 1.0',
    f'  doc = "Texsys SysDA Dual-Loop Synthesized Champion: {intent.project_name} ({rec["candidate_id"]})"',
    ')',
    '',
    'def Xform "AidcHall" {',
    '  def Cube "FloorSlab" {',
    '    double size = 1',
    f'    double3 xformOp:translate = ({hall_l / 2:.3f}, {hall_w / 2:.3f}, -0.15)',
    f'    float3 xformOp:scale = ({hall_l:.3f}, {hall_w:.3f}, 0.30)',
    '    uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]',
    '    color3f[] primvars:displayColor = [(0.18, 0.22, 0.28)]',
    '  }',
    '  def Xform "Racks" {',
  ]
  placed = 0
  for r in range(rows):
    y = 1.5 + r * row_pitch + 0.5 * intent.rack_depth_m
    for c in range(racks_per_row):
      if placed >= intent.liquid_rack_count:
        break
      x = 1.8 + c * intent.rack_width_m + 0.5 * intent.rack_width_m
      placed += 1
      lines.extend([
        f'    def Cube "Rack_{placed:03d}" {{',
        '      double size = 1',
        f'      double3 xformOp:translate = ({x:.3f}, {y:.3f}, 1.10)',
        f'      float3 xformOp:scale = ({intent.rack_width_m * 0.94:.3f}, {intent.rack_depth_m:.3f}, 2.20)',
        '      uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]',
        '      color3f[] primvars:displayColor = [(0.14, 0.52, 0.78)]',
        '    }',
      ])
  lines.append('  }')
  lines.append('  def Xform "CDUs" {')
  for i in range(cdu_total):
    cx = hall_l - 2.2 if topo == "end-of-row" else (1.8 + (i % max(1, racks_per_row)) * 2.4)
    cy = 1.8 + (i + 0.5) * (hall_w - 3.6) / max(1, cdu_total)
    lines.extend([
      f'    def Cube "CDU_{i + 1:02d}" {{',
      '      double size = 1',
      f'      double3 xformOp:translate = ({cx:.3f}, {cy:.3f}, 1.00)',
      '      float3 xformOp:scale = (1.10, 0.85, 2.00)',
      '      uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]',
      '      color3f[] primvars:displayColor = [(0.12, 0.72, 0.52)]',
      '    }',
    ])
  lines.append('  }')
  # Buffer tank cylinder
  tank_r = max(0.8, math.sqrt(float(p["buffer_tank_m3"]) / (math.pi * 4.0)))
  lines.extend([
    '  def Cylinder "ThermalBufferTank" {',
    f'    double radius = {tank_r:.3f}',
    '    double height = 4.0',
    f'    double3 xformOp:translate = ({hall_l + tank_r + 1.5:.3f}, {hall_w / 2:.3f}, 2.0)',
    '    uniform token[] xformOpOrder = ["xformOp:translate"]',
    '    color3f[] primvars:displayColor = [(0.88, 0.58, 0.16)]',
    '  }',
    '}',
  ])
  output_path.parent.mkdir(parents=True, exist_ok=True)
  output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
  return output_path


def write_dual_loop_deliverables(
  intent: AidcSynthesisIntent,
  report: dict[str, Any],
  output_dir: Path,
) -> dict[str, Path]:
  """Persist JSON report, Markdown brief, Pareto SVG, and OpenUSD 3D scene."""
  out = output_dir.expanduser().resolve()
  out.mkdir(parents=True, exist_ok=True)
  json_path = out / "dual-loop-report.json"
  write_json(json_path, report)
  svg_path = render_pareto_signoff_svg(report, out / "pareto-and-signoff.svg")
  routing_path = (out / "recommended-routing.json") if intent.obstacles else None
  usda_path = render_winner_scene_usda(
    intent, report, out / "recommended-layout.usda", routing_output_path=routing_path,
  )

  md_lines = [
    f"# SysDA 双循环综合与签核报告：{intent.project_name}",
    "",
    f"- 总体签核状态：**{report['status']}**",
    f"- 顶层意图：{intent.liquid_rack_count} 台 {intent.rack_power_kw:.1f} kW 液冷柜（总 IT {intent.total_it_kw:.1f} kW / 液冷 {intent.total_liquid_kw:.1f} kW），铜缆直连红线 {intent.copper_max_reach_m:.1f} m，目标 PUE <= {intent.max_pue:.2f}",
    f"- 快循环筛选：评估 **{report['fast_loop']['evaluated_count']}** 组候选 -> 静态 DRC 可行 **{report['fast_loop']['feasible_count']}** 组 -> 帕累托前沿 **{report['fast_loop']['pareto_count']}** 组 -> 进入慢循环 Top **{report['fast_loop']['shortlist_count']}** 组",
    f"- 慢循环灰盒动态签核：通过 **{report['slow_loop']['signed_off_count']}** 组，被慢循环淘汰 **{report['slow_loop']['rejected_by_slow_loop_count']}** 组",
    "",
    "## Top-K 帕累托候选慢循环签核对照",
    "",
    "| 候选编号 | 布置 (行/通道/CDU) | 铜缆占比 | 蓄冷罐 (m³) | FWS (°C) | CAPEX (M$) | PUE | 慢循环结论 | 失败归因 |",
    "| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |",
  ]
  for r in report["slow_loop"]["results"]:
    p = r["params"]
    ppa = r["ppa"]
    ic = r["interconnect"]
    fail_str = "; ".join(r["slow_loop_failures"]) if r["slow_loop_failures"] else "-"
    md_lines.append(
      f"| `{r['candidate_id']}` | {p['row_count']}行 / {p['aisle_width_m']}m / {p['cdu_topology']} | "
      f"{ic['copper_ratio'] * 100:.1f}% | {p['buffer_tank_m3']} | {p['fws_supply_c']} | "
      f"{ppa['capex_musd']:.3f} | {ppa['pue']:.4f} | **{r['slow_loop_status']}** | {fail_str} |"
    )
  if report["recommended"]:
    rec = report["recommended"]
    md_lines.extend([
      "",
      f"## 最终签核推荐方案：`{rec['candidate_id']}`",
      "",
      f"- CAPEX：**{rec['ppa']['capex_musd']:.3f} M$**，设计 PUE：**{rec['ppa']['pue']:.4f}**（冷机 COP {rec['ppa']['chiller_cop']}），占地：**{rec['ppa']['footprint_m2']:.1f} m²**",
      f"- 互连 Timing：铜缆直连 **{rec['interconnect']['copper_ratio'] * 100:.1f}%**（最大路由 {rec['interconnect']['max_link_m']:.2f} m，铜缆 {rec['interconnect']['copper_links']} 条 / 光模块 {rec['interconnect']['optical_links']} 条）",
      f"- PEX 寄生反注：TCS 管网总长 {rec['pex']['tcs_header_len_m']:.1f} m，压降 {rec['pex']['tcs_total_dp_kpa']:.1f} kPa，提取储水热容 {rec['pex']['pex_tcs_holdup_volume_m3']:.2f} m³，母排压降 {rec['pex']['busway_vdrop_pct']:.2f}%",
    ])
  md_path = out / "dual-loop-report.md"
  md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

  artifacts: dict[str, Path] = {"json": json_path, "markdown": md_path, "svg": svg_path}
  if usda_path is not None:
    artifacts["usda"] = usda_path
  if routing_path is not None and routing_path.is_file():
    artifacts["routing_json"] = routing_path
  return artifacts
