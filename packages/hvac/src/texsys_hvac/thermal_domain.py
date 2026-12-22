"""Thermal (Air & Liquid Cooling) Domain solver: CoolProp + pandapipes + MOC + OCCT IFC4X3 + NGSolve + OpenFOAM."""

from __future__ import annotations

import math
import warnings
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5

import CoolProp.CoolProp as CP
import CoolProp.HumidAirProp as HA
import pandapipes as pp

from texsys.asset_tiers import inspect_three_tier_module, record_tolerance_assessment
from texsys.evidence import canonical_digest, file_digest, write_json
from texsys.locked_assets import locked_catalog
from texsys.project import ProjectError
from texsys.status import combine_statuses
from texsys.formal import _load_json
from texsys.geometry import native_geometry_issue, validate_engineering_provenance
from texsys.providers import make_provider_namespace
from texsys.simready_adapter import export_simready_scene_bundle
from texsys_hvac.airflow_cfd_openfoam import openfoam_available, run_qualified_airflow_cfd
from texsys_hvac.coldplate_fem_ngsolve import (
  run_l3_coldplate_fem,
  solver_available as ngsolve_available,
)


THERMAL_CATEGORY_TO_IFC: dict[str, tuple[str, str, str]] = {
  "coldplate": ("IfcHeatExchanger", "USERDEFINED", "Texsys_Thermal"),
  "quick-disconnect": ("IfcBuildingElementProxy", "USERDEFINED", "Texsys_Thermal"),
  "rack-manifold": ("IfcPipeSegment", "RIGIDSEGMENT", "Texsys_Thermal"),
  "micron-filter": ("IfcFilter", "WATERFILTER", "Texsys_Thermal"),
  "cdu": ("IfcHeatExchanger", "PLATE", "Texsys_Thermal"),
  "dry-cooler": ("IfcHeatExchanger", "USERDEFINED", "Texsys_Thermal"),
  "cooling-tower": ("IfcCoolingTower", "MECHANICALINDUCEDDRAFT", "Texsys_Thermal"),
  "chiller": ("IfcChiller", "WATERCOOLED", "Texsys_Thermal"),
  "crah": ("IfcUnitaryEquipment", "AIRHANDLER", "Texsys_Thermal"),
  "insulated-pipe": ("IfcPipeSegment", "RIGIDSEGMENT", "Texsys_Thermal"),
  "flexible-hose": ("IfcPipeSegment", "FLEXIBLESEGMENT", "Texsys_Thermal"),
  "buffer-tank": ("IfcTank", "EXPANSION", "Texsys_Thermal"),
}


def _add_violation(violations: list[dict[str, Any]], rule: str, target: str, message: str) -> None:
  violations.append({"rule": rule, "domain": "THERMAL", "target": target, "message": message})


def _guid(seed: str) -> str:
  import ifcopenshell.guid

  return ifcopenshell.guid.compress(uuid5(NAMESPACE_URL, f"texsys-thermal:{seed}").hex)


def _load_module_bundle(mod_dir: Path) -> dict[str, Any]:
  assets = mod_dir / "assets"
  return {
    "slug": mod_dir.name,
    "module_dir": str(mod_dir),
    "tier_audit": inspect_three_tier_module(mod_dir),
    "specification": _load_json((assets / "specification.json").read_text(encoding="utf-8")) if (assets / "specification.json").is_file() else {},
    "behavior": _load_json((assets / "behavior.json").read_text(encoding="utf-8")) if (assets / "behavior.json").is_file() else {},
    "geometry_engineering": _load_json((assets / "geometry_engineering.json").read_text(encoding="utf-8")) if (assets / "geometry_engineering.json").is_file() else {},
    "simulation": _load_json((assets / "simulation.json").read_text(encoding="utf-8")) if (assets / "simulation.json").is_file() else {},
    "liberty": _load_json((assets / "liberty.json").read_text(encoding="utf-8")) if (assets / "liberty.json").is_file() else None,
  }


def _collect_referenced_slugs(study: dict[str, Any]) -> list[str]:
  slugs: set[str] = set()
  for key in ("coldplate_slug", "uqd_slug", "manifold_slug", "filter_slug", "cdu_slug", "dry_cooler_slug", "tower_slug", "chiller_slug", "crah_slug", "fws_pipe_slug", "tcs_hose_slug", "buffer_tank_slug"):
    val = (study.get("equipment_refs") or {}).get(key)
    if val:
      slugs.add(str(val))
  for ent in (study.get("geometry_layout") or {}).get("entities", []) or []:
    if isinstance(ent, dict) and ent.get("module_slug"):
      slugs.add(str(ent["module_slug"]))
  return sorted(slugs)


_WETTED_ROLES = ("coldplate", "uqd", "manifold", "filter", "cdu", "tcs_hose")


def _thermal_boundary_gaps(study: dict[str, Any], pdk: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
  """Check field evidence before invoking property calls or substituting operating conditions."""
  gaps = []

  def missing(rule: str, target: str, field: str) -> None:
    gaps.append({"rule": rule, "target": target, "field": field, "reason": "missing-evidence",
                 "message": f"{target} needs valid evidence for {field}."})

  env = study.get("environment") or {}
  loops = study.get("coolant_loops") or {}
  for source, fields, rule, target in (
    (study.get("it_load") or {}, ("liquid_cooling_fraction",), "THM-AIR-BALANCE-001", "room_air_crah"),
    (env, ("room_temp_c", "room_rh_pct", "atm_pressure_pa"), "THM-DEWPOINT-001", "tcs_loop"),
    (loops, ("tcs_supply_c", "dewpoint_margin_k"), "THM-DEWPOINT-001", "tcs_loop"),
    (env, ("outdoor_winter_min_c",), "THM-FREEZE-001", "fws_loop"),
    (loops, ("fws_glycol_mass_frac", "fws_supply_c"), "THM-FREEZE-001", "fws_loop"),
    (env, ("outdoor_summer_db_c", "outdoor_summer_rh_pct"), "THM-JUNCTION-001", "gpu_junction_chain"),
    (loops, ("actual_hose_bend_radius_mm", "max_pipe_velocity_m_s"), "THM-HYDRAULIC-001", "tcs_hydraulics"),
    (loops, ("min_manifold_flow_ratio",), "THM-MALDIST-001", "rack_manifold_18u"),
    (loops, ("tcs_static_precharge_bar",), "THM-NPSH-001", "cdu_pump"),
  ):
    for field in fields:
      value = source.get(field)
      if (type(value) not in (int, float) or not math.isfinite(value)
          or field.endswith("_rh_pct") and not 0 < value <= 100
          or field in ("atm_pressure_pa", "dewpoint_margin_k", "max_pipe_velocity_m_s") and value <= 0
          or field == "liquid_cooling_fraction" and not 0 < value < 1
          or field == "min_manifold_flow_ratio" and not 0 < value <= 1):
        missing(rule, target, field)

  fluid = loops.get("fws_fluid")
  if not isinstance(fluid, str) or not fluid.strip():
    missing("THM-FREEZE-001", "fws_loop", "fws_fluid")
  elif type(loops.get("fws_glycol_mass_frac")) in (float, int):
    try:
      _coolprop_fluid_name(fluid, loops["fws_glycol_mass_frac"])
    except _MissingEvidence:
      missing("THM-FREEZE-001", "fws_loop", "fws_fluid/fws_glycol_mass_frac")

  refs = study.get("equipment_refs") or {}
  for role in _WETTED_ROLES:
    slug = refs.get(f"{role}_slug")
    props = pdk.get(slug, {}).get("specification", {}).get("properties", {})
    material = props.get("wetted_material")
    if not isinstance(material, str) or not material.strip():
      missing("THM-GALVANIC-001", "tcs_wetted_materials", f"{slug}.wetted_material" if slug else f"{role}_slug")
  supplemental = study.get("tcs_wetted_materials")
  if "tcs_wetted_materials" in study and (
    not isinstance(supplemental, list) or not supplemental or any(not isinstance(v, str) or not v.strip() for v in supplemental)
  ):
    missing("THM-GALVANIC-001", "tcs_wetted_materials", "tcs_wetted_materials")
  return gaps


def _coolprop_fluid_name(fluid_spec: str, glycol_mass_frac: float) -> str:
  low = fluid_spec.lower()
  if low in ("pg", "mpg", "propylene-glycol") or (low.startswith("pg") and low[2:].isdigit()):
    if low[2:].isdigit() and not math.isclose(int(low[2:]) / 100.0, glycol_mass_frac):
      raise _MissingEvidence("fws-glycol-label-conflict")
    if not 0.05 <= glycol_mass_frac <= 0.6:
      raise _MissingEvidence("fws-glycol-out-of-range")
    return f"INCOMP::MPG[{glycol_mass_frac}]"
  if low == "water" and glycol_mass_frac == 0:
    return "Water"
  raise _MissingEvidence("unknown-fws-fluid")


def _evaluate_coolprop_and_psychrometrics(
  study: dict[str, Any],
  violations: list[dict[str, Any]],
) -> dict[str, Any]:
  """Compute exact CoolProp fluid properties, glycol freeze safety, and room humid-air dew point."""
  env = study.get("environment") or {}
  fluid_cfg = study.get("coolant_loops") or {}

  room_t_c = env["room_temp_c"]
  room_rh = env["room_rh_pct"] / 100.0
  atm_pa = env["atm_pressure_pa"]
  out_db_c = env["outdoor_summer_db_c"]
  out_rh = env["outdoor_summer_rh_pct"] / 100.0
  out_winter_c = env["outdoor_winter_min_c"]

  room_dp_c = float(HA.HAPropsSI("D", "T", room_t_c + 273.15, "R", room_rh, "P", atm_pa)) - 273.15
  out_wb_c = float(HA.HAPropsSI("B", "T", out_db_c + 273.15, "R", out_rh, "P", atm_pa)) - 273.15

  tcs_supply_c = fluid_cfg["tcs_supply_c"]
  dewpoint_margin_req_k = fluid_cfg["dewpoint_margin_k"]
  dewpoint_margin_actual_k = tcs_supply_c - room_dp_c
  if dewpoint_margin_actual_k < dewpoint_margin_req_k:
    _add_violation(
      violations,
      "THM-DEWPOINT-001",
      "tcs_loop",
      f"TCS supply {tcs_supply_c:.2f} C vs room dewpoint {room_dp_c:.2f} C gives margin {dewpoint_margin_actual_k:.2f} K < required {dewpoint_margin_req_k:.1f} K (condensation risk).",
    )

  # FWS glycol freeze-point & cold-start viscosity check
  fws_fluid_type = fluid_cfg["fws_fluid"]
  fws_glycol_frac = fluid_cfg["fws_glycol_mass_frac"]
  fws_cp_name = _coolprop_fluid_name(fws_fluid_type, fws_glycol_frac)
  if fws_cp_name == "Water":
    fws_freeze_c = 0.0
  else:
    fws_freeze_c = float(CP.PropsSI("T_freeze", fws_cp_name)) - 273.15
  freeze_margin_k = out_winter_c - fws_freeze_c
  if freeze_margin_k < 3.0:
    _add_violation(
      violations,
      "THM-FREEZE-001",
      "fws_loop",
      f"Outdoor winter min {out_winter_c:.1f} C vs {fws_fluid_type} freeze point {fws_freeze_c:.1f} C (< 3.0 K safety margin).",
    )

  t_tcs_k = tcs_supply_c + 273.15
  tcs_rho = float(CP.PropsSI("D", "T", t_tcs_k, "P", 3.0e5, "Water"))
  tcs_cp = float(CP.PropsSI("C", "T", t_tcs_k, "P", 3.0e5, "Water"))
  tcs_mu = float(CP.PropsSI("V", "T", t_tcs_k, "P", 3.0e5, "Water"))
  tcs_psat_bar = float(CP.PropsSI("P", "T", t_tcs_k, "Q", 0, "Water")) / 1.0e5

  fws_t_c = fluid_cfg["fws_supply_c"]
  fws_rho = float(CP.PropsSI("D", "T", fws_t_c + 273.15, "P", 3.5e5, fws_cp_name))
  fws_cp = float(CP.PropsSI("C", "T", fws_t_c + 273.15, "P", 3.5e5, fws_cp_name))
  fws_mu = float(CP.PropsSI("V", "T", fws_t_c + 273.15, "P", 3.5e5, fws_cp_name))
  fws_mu_cold = float(CP.PropsSI("V", "T", max(fws_freeze_c + 2.0, out_winter_c) + 273.15, "P", 3.5e5, fws_cp_name))

  return {
    "room_temp_c": room_t_c,
    "room_rh_pct": round(room_rh * 100.0, 1),
    "room_dewpoint_c": round(room_dp_c, 2),
    "dewpoint_margin_k": dewpoint_margin_actual_k,
    "outdoor_summer_db_c": out_db_c,
    "outdoor_summer_wb_c": round(out_wb_c, 2),
    "outdoor_winter_min_c": out_winter_c,
    "fws_fluid": fws_cp_name,
    "fws_freeze_point_c": fws_freeze_c,
    "fws_freeze_margin_k": freeze_margin_k,
    "tcs_rho_kg_m3": round(tcs_rho, 2),
    "tcs_cp_j_kgk": round(tcs_cp, 1),
    "tcs_mu_pa_s": round(tcs_mu, 6),
    "tcs_psat_bar": round(tcs_psat_bar, 5),
    "fws_rho_kg_m3": round(fws_rho, 2),
    "fws_cp_j_kgk": round(fws_cp, 1),
    "fws_mu_pa_s": round(fws_mu, 6),
    "fws_mu_cold_start_pa_s": round(fws_mu_cold, 6),
  }


def _evaluate_pandapipes_and_hydraulics(
  study: dict[str, Any],
  props: dict[str, Any],
  pdk: dict[str, dict[str, Any]],
  violations: list[dict[str, Any]],
) -> dict[str, Any]:
  """Solve TCS + FWS 1D hydraulic-thermal network in pandapipes, check NPSH, bend radius, and 18-tray maldistribution."""
  loops = study.get("coolant_loops") or {}
  it_cfg = study.get("it_load") or {}
  q_total_kw = float(it_cfg.get("total_it_kw", 1600.0))
  liquid_frac = float(it_cfg.get("liquid_cooling_fraction", 0.85))
  q_liquid_kw = q_total_kw * liquid_frac

  tcs_supply_c = float(loops.get("tcs_supply_c", 32.0))
  tcs_mdot_kg_s = float(loops.get("tcs_mass_flow_kg_s", 34.0))
  tcs_pipe_dn_m = float(loops.get("tcs_header_dn_mm", 125.0)) / 1000.0
  tcs_pipe_len_km = float(loops.get("tcs_one_way_length_m", 35.0)) / 1000.0
  tcs_pump_head_bar = float(loops.get("tcs_pump_head_bar", 3.2))
  tcs_static_bar = float(loops.get("tcs_static_precharge_bar", 2.2))

  with warnings.catch_warnings():
    warnings.filterwarnings("ignore")
    net = pp.create_empty_network(fluid="water")
    j_pump_out = pp.create_junction(net, pn_bar=tcs_static_bar + tcs_pump_head_bar, tfluid_k=tcs_supply_c + 273.15, name="cdu_tcs_out")
    j_rack_in = pp.create_junction(net, pn_bar=tcs_static_bar + tcs_pump_head_bar - 0.5, tfluid_k=tcs_supply_c + 273.15, name="rack_in")
    j_rack_out = pp.create_junction(net, pn_bar=tcs_static_bar + 0.5, tfluid_k=tcs_supply_c + 283.15, name="rack_out")
    j_pump_in = pp.create_junction(net, pn_bar=tcs_static_bar, tfluid_k=tcs_supply_c + 283.15, name="cdu_tcs_in")

    pp.create_circ_pump_const_mass_flow(
      net,
      return_junction=j_pump_in,
      flow_junction=j_pump_out,
      p_flow_bar=tcs_static_bar + tcs_pump_head_bar,
      mdot_flow_kg_per_s=tcs_mdot_kg_s,
      t_flow_k=tcs_supply_c + 273.15,
    )
    pp.create_pipe_from_parameters(net, from_junction=j_pump_out, to_junction=j_rack_in, length_km=tcs_pipe_len_km, diameter_m=tcs_pipe_dn_m, k_mm=0.045)
    pp.create_heat_exchanger(net, from_junction=j_rack_in, to_junction=j_rack_out, inner_diameter_mm=tcs_pipe_dn_m * 1000.0, qext_w=-q_liquid_kw * 1000.0)
    pp.create_pipe_from_parameters(net, from_junction=j_rack_out, to_junction=j_pump_in, length_km=tcs_pipe_len_km, diameter_m=tcs_pipe_dn_m, k_mm=0.045)
    pp.pipeflow(net, mode="sequential")

  v_header = round(float(net.res_pipe["v_mean_m_per_s"].max()), 3)
  dp_pipe_bar = round(float(net.res_pipe["p_from_bar"].iloc[0] - net.res_pipe["p_to_bar"].iloc[0]) * 2.0, 4)
  tcs_return_c = round(float(net.res_heat_exchanger["t_to_k"].iloc[0]) - 273.15, 2)

  # Add UQD/BMQC + 25um micron filter + coldplate branch pressure drop
  filter_beh = pdk[study["equipment_refs"]["filter_slug"]]["behavior"]
  cp_beh = pdk[study["equipment_refs"]["coldplate_slug"]]["behavior"]
  uqd_beh = pdk[study["equipment_refs"]["uqd_slug"]]["behavior"]
  filter_dp_bar = float(loops.get("filter_dp_kpa", filter_beh["fouled_dp_kpa"])) / 100.0
  cp_dp_bar = float(loops.get("coldplate_dp_kpa", cp_beh["dp_kpa_at_nominal"])) / 100.0
  kv_uqd = float(uqd_beh["kv_m3h_bar"])
  n_racks = max(1, int(it_cfg.get("rack_count", 12)))
  n_trays = max(1, int(it_cfg.get("trays_per_rack", 18)))
  tray_q_m3h = (tcs_mdot_kg_s / props["tcs_rho_kg_m3"] * 3600.0) / (n_racks * n_trays)
  uqd_pair_dp_bar = 2.0 * ((tray_q_m3h / max(kv_uqd, 0.1)) ** 2)
  total_tcs_dp_bar = round(dp_pipe_bar + filter_dp_bar + cp_dp_bar + uqd_pair_dp_bar, 4)

  hose_beh = pdk[study["equipment_refs"]["tcs_hose_slug"]]["behavior"]
  hose_pn_bar = float(hose_beh["pn_bar"])
  hose_min_bend = float(hose_beh["min_bend_radius_mm"])
  actual_hose_bend = float(loops.get("actual_hose_bend_radius_mm", 220.0))
  max_vel = float(loops.get("max_pipe_velocity_m_s", 3.0))

  if total_tcs_dp_bar > tcs_pump_head_bar or v_header > max_vel or actual_hose_bend < hose_min_bend or (tcs_static_bar + tcs_pump_head_bar) > hose_pn_bar:
    _add_violation(
      violations,
      "THM-HYDRAULIC-001",
      "tcs_hydraulics",
      f"TCS hydraulics violated: dp={total_tcs_dp_bar:.3f} bar (head {tcs_pump_head_bar:.2f}), v={v_header:.2f} m/s (max {max_vel}), hose bend={actual_hose_bend:.0f} mm (min {hose_min_bend:.0f}).",
    )

  # Pump NPSH cavitation check at suction
  cdu_beh = pdk[study["equipment_refs"]["cdu_slug"]]["behavior"]
  npshr_m = float(loops.get("pump_npshr_m", cdu_beh["npshr_m"]))
  p_suction_abs_bar = tcs_static_bar + study["environment"]["atm_pressure_pa"] / 1e5 - filter_dp_bar * 0.5
  npsha_m = round(((p_suction_abs_bar - props["tcs_psat_bar"]) * 1.0e5) / (props["tcs_rho_kg_m3"] * 9.81), 2)
  if npsha_m < npshr_m + 0.5:
    _add_violation(
      violations,
      "THM-NPSH-001",
      "cdu_pump",
      f"CDU pump NPSHa={npsha_m:.2f} m < required NPSHr+0.5={npshr_m + 0.5:.2f} m (cavitation risk).",
    )

  # 18-branch parallel rack manifold flow maldistribution (Z-type header friction ratio)
  header_dn_mm = float(loops.get("manifold_header_dn_mm", 40.0))
  tray_branch_dp_kpa = max(5.0, (cp_dp_bar + uqd_pair_dp_bar) * 100.0)
  rack_flow_m3s = (tcs_mdot_kg_s / props["tcs_rho_kg_m3"]) / n_racks
  v_man = rack_flow_m3s / (math.pi * ((header_dn_mm / 2000.0) ** 2))
  header_dyn_kpa = 0.5 * props["tcs_rho_kg_m3"] * (v_man ** 2) / 1000.0
  # Maldistribution severity proportional to ratio of manifold dynamic/friction loss to branch resistance
  maldist_factor = min(0.45, (1.8 * header_dyn_kpa) / tray_branch_dp_kpa)
  min_flow_ratio = round(1.0 - maldist_factor, 4)
  min_req_ratio = float(loops.get("min_manifold_flow_ratio", 0.88))
  if min_flow_ratio < min_req_ratio:
    _add_violation(
      violations,
      "THM-MALDIST-001",
      "rack_manifold_18u",
      f"18-branch rack manifold worst-case flow ratio {min_flow_ratio:.3f} < required {min_req_ratio:.2f} (header v={v_man:.2f} m/s).",
    )

  return {
    "status": "evaluated",
    "q_liquid_kw": round(q_liquid_kw, 2),
    "tcs_mass_flow_kg_s": tcs_mdot_kg_s,
    "tcs_header_velocity_m_s": v_header,
    "tcs_supply_c": tcs_supply_c,
    "tcs_return_c": tcs_return_c,
    "tcs_total_dp_bar": total_tcs_dp_bar,
    "tcs_pump_head_bar": tcs_pump_head_bar,
    "pump_npsha_m": npsha_m,
    "pump_npshr_m": npshr_m,
    "manifold_min_flow_ratio": min_flow_ratio,
  }


def _evaluate_water_hammer_moc(
  study: dict[str, Any],
  hyd: dict[str, Any],
  props: dict[str, Any],
  pdk: dict[str, dict[str, Any]],
  violations: list[dict[str, Any]],
) -> dict[str, Any]:
  """Compare pressure extrema on three Courant-matched time steps."""
  runs = [_moc_grid(study, hyd, props, pdk, segments) for segments in (12, 24, 48)]
  fine = dict(runs[-1])
  delta = max(abs(runs[-1][key] - runs[-2][key]) for key in ("p_min_bar", "p_peak_bar"))
  margin = min(fine["pn_limit_bar"] - fine["p_peak_bar"], fine["p_min_bar"] - 0.2)
  if margin < 0:
    _add_violation(
      violations, "THM-WATERHAMMER-001", "water_hammer_moc",
      f"Pressure extrema {fine['p_min_bar']:.3f} to {fine['p_peak_bar']:.3f} bar outside [0.2, {fine['pn_limit_bar']}] bar.",
    )
  return {
    **fine, "time_step_study": runs, "last_delta_bar": delta,
    "status": "fail" if margin < 0 else "pass" if delta < min(0.05, margin) else "indeterminate",
  }


def _moc_grid(
  study: dict[str, Any], hyd: dict[str, Any], props: dict[str, Any], pdk: dict[str, dict[str, Any]], segments: int,
) -> dict[str, Any]:
  wh = study.get("water_hammer") or {}
  pipe_beh = pdk[study["equipment_refs"]["fws_pipe_slug"]]["behavior"]
  hose_beh = pdk[study["equipment_refs"]["tcs_hose_slug"]]["behavior"]

  length_m = float(wh.get("pipe_length_m", 45.0))
  d_m = float(pipe_beh["dn_mm"]) / 1000.0
  e_wall_m = float(pipe_beh["wall_mm"]) / 1000.0
  e_mod_pa = float(pipe_beh["youngs_modulus_gpa"]) * 1.0e9
  k_bulk_pa = 2.15e9
  rho = props["tcs_rho_kg_m3"]
  # Korteweg wave speed a = sqrt((K/rho) / (1 + (K*D)/(E*e)))
  a_pipe = math.sqrt((k_bulk_pa / rho) / (1.0 + (k_bulk_pa * d_m) / max(e_mod_pa * e_wall_m, 1.0)))
  a_eff = float(wh.get("wave_speed_m_s", min(a_pipe, float(hose_beh["wave_speed_m_s"]) * 1.6)))
  v0 = float(wh.get("initial_velocity_m_s", hyd["tcs_header_velocity_m_s"]))
  t_close_s = max(0.01, float(wh.get("valve_closure_s", 0.6)))
  p0_bar = float(wh.get("operating_pressure_bar", 4.0))
  pn_limit_bar = float(wh.get("max_allowable_surge_bar", hose_beh["pn_bar"]))

  # Courant number one. Refine space and time together.
  n_seg = segments
  dx = length_m / n_seg
  dt = dx / a_eff
  n_steps = max(25, int(math.ceil((2.5 * t_close_s + 4.0 * length_m / a_eff) / dt)))
  g = 9.81
  b_char = a_eff / g
  h0 = (p0_bar * 1.0e5) / (rho * g)
  h = [h0] * (n_seg + 1)
  v = [v0] * (n_seg + 1)
  h_max = h0
  h_min = h0

  for step in range(1, n_steps + 1):
    t = step * dt
    h_new = [0.0] * (n_seg + 1)
    v_new = [0.0] * (n_seg + 1)
    # Upstream constant-head reservoir / expansion tank boundary
    h_new[0] = h0
    v_new[0] = v[1] - (h[1] - h0) / b_char
    for i in range(1, n_seg):
      cp_val = h[i - 1] + b_char * v[i - 1]
      cm_val = h[i + 1] - b_char * v[i + 1]
      h_new[i] = 0.5 * (cp_val + cm_val)
      v_new[i] = (cp_val - cm_val) / (2.0 * b_char)
    # Downstream valve linear closure
    v_valve = v0 * max(0.0, 1.0 - t / t_close_s)
    v_new[n_seg] = v_valve
    h_new[n_seg] = h[n_seg - 1] + b_char * (v[n_seg - 1] - v_valve)
    h, v = h_new, v_new
    h_max = max(h_max, max(h))
    h_min = min(h_min, min(h))

  p_peak_bar = h_max * rho * g / 1e5
  p_min_bar = h_min * rho * g / 1e5
  return {
    "dt_s": dt,
    "segments": segments,
    "wave_speed_m_s": round(a_eff, 1),
    "valve_closure_s": t_close_s,
    "p_peak_bar": p_peak_bar,
    "p_min_bar": p_min_bar,
    "pn_limit_bar": pn_limit_bar,
  }


def _evaluate_junction_air_transient_galvanic(
  study: dict[str, Any],
  props: dict[str, Any],
  hyd: dict[str, Any],
  pdk: dict[str, dict[str, Any]],
  violations: list[dict[str, Any]],
) -> dict[str, Any]:
  """Evaluate end-to-end chip junction chain, PUE/WUE, air-side CRAH balance, transient ride-through, and galvanic compatibility."""
  it_cfg = study.get("it_load") or {}
  air_cfg = study.get("air_cooling") or {}
  rej_cfg = study.get("heat_rejection") or {}
  tr_cfg = study.get("transient_fault") or {}

  q_total_kw = float(it_cfg.get("total_it_kw", 1600.0))
  liquid_frac = float(it_cfg.get("liquid_cooling_fraction", 0.85))
  q_liq_kw = q_total_kw * liquid_frac
  q_air_kw = q_total_kw * (1.0 - liquid_frac)
  gpu_die_w = float(it_cfg.get("gpu_die_power_w", 1400.0))

  # End-to-end junction thermal chain (outdoor -> FWS -> CDU approach -> TCS -> maldistribution -> coldplate + TIM)
  cp_beh = pdk[study["equipment_refs"]["coldplate_slug"]]["behavior"]
  cdu_beh = pdk[study["equipment_refs"]["cdu_slug"]]["behavior"]
  dc_beh = pdk[study["equipment_refs"]["dry_cooler_slug"]]["behavior"]
  ch_beh = pdk[study["equipment_refs"]["chiller_slug"]]["behavior"]

  plume_rise_k = float(rej_cfg.get("outdoor_plume_recirculation_k", 2.0))
  eff_out_wb = props["outdoor_summer_wb_c"] + plume_rise_k
  approach_outdoor = float(rej_cfg.get("outdoor_approach_k", dc_beh["adiabatic_approach_k"]))
  cdu_approach = float(rej_cfg.get("cdu_approach_k", cdu_beh["approach_k"]))
  t_fws_achieved = eff_out_wb + approach_outdoor
  t_tcs_achieved = max(hyd["tcs_supply_c"], t_fws_achieved + cdu_approach)
  t_tcs_mean_starved = t_tcs_achieved + (hyd["tcs_return_c"] - hyd["tcs_supply_c"]) / max(hyd["manifold_min_flow_ratio"], 0.5) * 0.65

  cfg = study["l3_coldplate_fem"]
  slug = study["equipment_refs"]["coldplate_slug"]
  sim = pdk[slug]["simulation"]
  layers = [item for item in sim["ancillaries"] if item.get("role") == "thermal-interface"]
  if len(layers) != 1:
    raise _MissingEvidence(f"{slug}:thermal-interface")
  params = layers[0]["physical_params"]
  for key in ("thickness_mm", "k_w_mk"):
    if type(params.get(key)) not in (float, int) or not math.isfinite(params[key]) or params[key] <= 0:
      raise _MissingEvidence(f"{slug}:thermal-interface.{key}")
    if cfg.get(f"tim_{key}", params[key]) != params[key]:
      raise _MissingEvidence(f"TIM-PDK-CONFLICT:{key}")
  if cfg["coolant_pressure_basis"] != "gauge" or cfg["max_junction_c"] != it_cfg["max_junction_c"]:
    raise _MissingEvidence("INCONSISTENT-COLDPLATE-BOUNDARY")
  if cfg["chf_limit_w_cm2"] > cp_beh["chf_limit_w_cm2"]:
    raise _MissingEvidence("CHF-LIMIT-ABOVE-PDK")
  if cfg["die_width_mm"] <= 0 or cfg["die_depth_mm"] <= 0:
    raise _MissingEvidence("invalid-die-area")
  r_cp = float(cp_beh["r_th_k_per_kw"])
  area_mm2 = cfg["die_width_mm"] * cfg["die_depth_mm"]
  r_tim = params["thickness_mm"] * 1e6 / (params["k_w_mk"] * area_mm2)
  if gpu_die_w > cp_beh["rated_q_w"]:
    _add_violation(violations, "THM-COLDPLATE-RATING-001", slug, f"{gpu_die_w} W > {cp_beh['rated_q_w']} W reference rating")
  t_junction_c = round(t_tcs_mean_starved + (gpu_die_w / 1000.0) * (r_cp + r_tim), 2)
  max_tj_c = float(it_cfg.get("max_junction_c", 85.0))
  if t_junction_c > max_tj_c:
    _add_violation(
      violations,
      "THM-JUNCTION-001",
      "gpu_junction_chain",
      f"Worst-case GPU junction temp {t_junction_c:.2f} C exceeds limit {max_tj_c:.1f} C (TCS_eff={t_tcs_achieved:.1f} C, plume=+{plume_rise_k:.1f} K).",
    )

  # Cooling electrical power & WUE
  free_cooling_active = props["outdoor_summer_db_c"] <= float(ch_beh["free_cooling_switch_c"])
  fan_kw = float(dc_beh["fan_power_kw"]) * (q_total_kw / max(float(dc_beh["rated_kw"]), 1.0))
  pump_kw = (hyd["tcs_mass_flow_kg_s"] * hyd["tcs_total_dp_bar"] * 1.0e5) / (props["tcs_rho_kg_m3"] * 0.72 * 1000.0) * 1.6
  chiller_kw = 0.0 if (free_cooling_active or str(rej_cfg.get("mode", "adiabatic-dry-cooler")) == "adiabatic-dry-cooler") else (q_total_kw / float(ch_beh["nominal_cop"]))
  crah_beh = pdk[study["equipment_refs"]["crah_slug"]]["behavior"]
  crah_count = max(1, int(air_cfg.get("crah_count", 2)))
  crah_fan_kw = float(crah_beh["fan_power_kw"]) * crah_count * (q_air_kw / max(float(crah_beh["rated_sensible_kw"]) * crah_count, 1.0))
  cooling_power_kw = round(fan_kw + pump_kw + chiller_kw + crah_fan_kw, 2)
  pue_cooling = round(1.0 + cooling_power_kw / max(q_total_kw, 1.0), 4)
  wue_peak = round(float(dc_beh["wue_l_per_kwh_peak"]) * (q_liq_kw / max(q_total_kw, 1.0)), 3)

  # Air-side CRAH sensible capacity & airflow balance
  crah_cap_kw = float(crah_beh["rated_sensible_kw"]) * crah_count
  crah_airflow_m3s = float(crah_beh["airflow_m3_s"]) * crah_count
  air_dt_k = float(air_cfg.get("target_air_dt_k", 12.0))
  req_airflow_m3s = round((q_air_kw * 1000.0) / (1.18 * 1005.0 * max(air_dt_k, 1.0)), 2)
  if q_air_kw > crah_cap_kw or req_airflow_m3s > crah_airflow_m3s:
    _add_violation(
      violations,
      "THM-AIR-BALANCE-001",
      "room_air_crah",
      f"Air-side CRAH undersized: Q_air={q_air_kw:.1f} kW (cap {crah_cap_kw:.1f} kW), req flow={req_airflow_m3s:.1f} m3/s (cap {crah_airflow_m3s:.1f}).",
    )

  # Transient GPU pulse & N+1 outage ride-through using buffer tank thermal capacitance
  buf_beh = pdk[study["equipment_refs"]["buffer_tank_slug"]]["behavior"]
  buf_vol_m3 = float(tr_cfg.get("buffer_volume_m3", buf_beh["buffer_volume_m3"]))
  outage_s = float(tr_cfg.get("chiller_outage_ride_through_s", 20.0))
  pulse_mult = float(tr_cfg.get("gpu_pulse_multiplier", 1.25))
  c_th_j_k = buf_vol_m3 * props["tcs_rho_kg_m3"] * props["tcs_cp_j_kgk"]
  dt_ride_through_k = round((q_liq_kw * 1000.0 * pulse_mult * outage_s) / max(c_th_j_k, 1.0), 2)
  t_j_transient_c = round(t_junction_c + dt_ride_through_k, 2)
  max_tj_transient_c = float(tr_cfg.get("max_transient_junction_c", 95.0))
  if t_j_transient_c > max_tj_transient_c:
    _add_violation(
      violations,
      "THM-TRANSIENT-001",
      "buffer_ride_through",
      f"Transient outage/pulse Tj={t_j_transient_c:.2f} C (dT=+{dt_ride_through_k:.2f} K over {outage_s:.0f}s) exceeds {max_tj_transient_c:.1f} C.",
    )

  # Galvanic compatibility check across TCS wetted materials
  # Supplemental installed materials extend the locked equipment list and cannot suppress it.
  wetted = [
    pdk[study["equipment_refs"][f"{role}_slug"]]["specification"]["properties"]["wetted_material"]
    for role in _WETTED_ROLES
  ] + list(study.get("tcs_wetted_materials") or [])
  has_al = any("al" in m.lower() or "aluminum" in m.lower() for m in wetted)
  has_cu_ss = any(tok in m.lower() for m in wetted for tok in ("cu", "copper", "ss316", "ss304"))
  if has_al and has_cu_ss:
    _add_violation(
      violations,
      "THM-GALVANIC-001",
      "tcs_wetted_materials",
      f"Galvanic corrosion hazard: Aluminum mixed with Copper/Stainless in closed TCS loop ({sorted(set(wetted))}).",
    )

  n_racks = max(1, int(it_cfg.get("rack_count", 12)))
  bay_air_heat_w = (q_air_kw * 1000.0) / n_racks * 2.0  # 2-rack bay for OpenFOAM slice

  return {
    "gpu_die_power_w": gpu_die_w,
    "tcs_coldplate_mean_c": t_tcs_mean_starved,
    "coldplate_slug": study["equipment_refs"]["coldplate_slug"],
    "tim": {
      **params, "name": layers[0]["name"], "material": layers[0]["material"],
      "source": "simulation.json#/ancillaries", "simulation_digest": canonical_digest(sim),
      "r_tim_k_per_kw": r_tim, "area_mm2": area_mm2,
      "unused_behavior_r_tim_k_per_kw": cp_beh.get("r_tim_k_per_kw"),
      "scope": "full die coverage, through-thickness conduction, no additional interface resistance",
    },
    "coolant_pressure_abs_bar": study["coolant_loops"]["tcs_static_precharge_bar"] + study["environment"]["atm_pressure_pa"] / 1e5,
    "tcs_supply_bar": float((study.get("coolant_loops") or {}).get("tcs_static_precharge_bar", 2.2)),
    "t_junction_steady_c": t_junction_c,
    "t_junction_transient_c": t_j_transient_c,
    "ride_through_dt_k": dt_ride_through_k,
    "cooling_power_kw": cooling_power_kw,
    "pue_cooling_overhead": pue_cooling,
    "wue_peak_l_per_kwh": wue_peak,
    "q_air_kw": round(q_air_kw, 2),
    "crah_capacity_kw": round(crah_cap_kw, 2),
    "req_airflow_m3_s": req_airflow_m3s,
    "crah_airflow_m3_s": round(crah_airflow_m3s, 2),
    "crah_supply_temp_c": float(air_cfg.get("crah_supply_temp_c", 20.0)),
    "bay_air_heat_w": round(bay_air_heat_w, 1),
    "wetted_materials": sorted(set(wetted)),
  }


def _evaluate_tolerances_and_geometry(
  study: dict[str, Any],
  pdk: dict[str, dict[str, Any]],
  input_digest: str,
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> tuple[dict[str, Any], Any | None, dict[str, float]]:
  """Validate engineering B-rep, tolerance chains, IFC4X3 creation, and OCCT clash detection."""
  import ifcopenshell
  import ifcopenshell.api
  import ifcopenshell.geom
  import ifcopenshell.util.shape

  tol_reports: list[dict[str, Any]] = []

  def assess(chain, owner, origin):
    record_tolerance_assessment(chain, owner, origin, "THM-TOLERANCE-001", "THERMAL",
                                tol_reports, violations, unresolved)

  for slug, bundle in sorted(pdk.items()):
    chains = (bundle.get("geometry_engineering") or {}).get("tolerances", [])
    if isinstance(chains, list):
      for chain in chains:
        assess(chain, slug, "family")
    else:
      assess(None if chains is None else "invalid-list", slug, "family")

  layout = study.get("geometry_layout") or {}
  entities = layout.get("entities") or []
  if not entities:
    unresolved.append({"reason": "missing-geometry-layout", "target": "geometry_layout.entities", "message": "geometry_layout.entities is empty."})
    return {"status": "indeterminate", "tolerances": tol_reports, "collisions": []}, None, {}

  f = ifcopenshell.file(schema="IFC4X3")
  proj = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcProject", name=str(study.get("project_name", "AIDC-Thermal-Cooling")))
  proj.GlobalId = _guid("project")
  ifcopenshell.api.run("unit.assign_unit", f, length={"is_metric": True, "raw": "METRE"})
  ctx = ifcopenshell.api.run("context.add_context", f, context_type="Model")
  body = ifcopenshell.api.run("context.add_context", f, context_type="Model", context_identifier="Body", target_view="MODEL_VIEW", parent=ctx)
  site = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcSite", name="Thermal-Site")
  site.GlobalId = _guid("site")
  bldg = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcBuilding", name="AIDC-Cooling-Plant")
  bldg.GlobalId = _guid("building")
  storey = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcBuildingStorey", name="Cooling-L01")
  storey.GlobalId = _guid("storey")
  ifcopenshell.api.run("aggregate.assign_object", f, products=[site], relating_object=proj)
  ifcopenshell.api.run("aggregate.assign_object", f, products=[bldg], relating_object=site)
  ifcopenshell.api.run("aggregate.assign_object", f, products=[storey], relating_object=bldg)

  products_by_id: dict[str, Any] = {}
  guid_to_id: dict[str, str] = {}

  for idx, ent in enumerate(entities):
    eid = str(ent.get("id", f"thm_{idx}"))
    if "tolerance_chain" in ent:
      assess(ent["tolerance_chain"], eid, "instance")
    rep = ent.get("representation")
    prov_err = validate_engineering_provenance(rep, "thermal_geometry", "IfcOpenShell-OCCT")
    issue = native_geometry_issue(ent)
    status = issue["status"] if issue else prov_err.status if prov_err else "pass"
    if status == "indeterminate":
      unresolved.append({"reason": "missing-geometry-provenance", "target": eid,
                         "message": issue["message"] if issue else f"{eid}: {prov_err.diagnostics}"})
      continue
    if status != "pass":
      _add_violation(violations, "THM-GEO-BREP-001", eid, f"{eid}: inadmissible engineering geometry ({rep!r}).")
      continue

    ox, oy, oz = (float(v) for v in ent["origin_m"])
    dx, dy, dz = (float(v) for v in ent["size_m"])
    cat = str(ent.get("category", "thermal-equipment"))
    ifc_cls, predef, pset_name = THERMAL_CATEGORY_TO_IFC.get(cat, ("IfcBuildingElementProxy", "USERDEFINED", "Texsys_Thermal"))
    prod = ifcopenshell.api.run("root.create_entity", f, ifc_class=ifc_cls, name=eid, predefined_type=predef)
    guid = _guid(f"prod:{eid}")
    prod.GlobalId = guid
    if predef == "USERDEFINED":
      prod.ObjectType = cat.upper().replace("-", "_")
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
    pset = ifcopenshell.api.run("pset.add_pset", f, product=prod, name=pset_name)
    ifcopenshell.api.run("pset.edit_pset", f, pset=pset, properties={"TexsysModule": str(ent.get("module_slug", "")), "Category": cat, "InputDigest": input_digest[:16]})
    products_by_id[eid] = prod
    guid_to_id[guid] = eid

  allowed_pairs = {frozenset((str(p[0]), str(p[1]))) for p in (layout.get("allowed_contact_pairs") or []) if isinstance(p, list) and len(p) == 2}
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
      _add_violation(violations, "THM-OCCT-CLASH-001", f"{pair_key[0]}<->{pair_key[1]}", f"OCCT 3D clash between {pair_key[0]} and {pair_key[1]} (penetration={dist:.4f} m).")

  return {"status": "evaluated", "geometry_engine": "IfcOpenShell-OCCT", "tolerances": tol_reports, "collisions": collisions}, f, occt_volumes


def _evaluate_thermal_internal(project_root: Path, **kwargs: Any) -> tuple[dict[str, Any], Any | None, dict[str, float], dict[str, dict[str, Any]]]:
  try:
    return _solve_thermal_project(project_root, **kwargs)
  except Exception as exc:
    # Preserve a machine-readable error at the public API and CLI boundary.
    missing = isinstance(exc, (KeyError, _MissingEvidence))
    return {
      "schema_version": 1,
      "engineering_gate_status": "indeterminate" if missing else "error",
      "l3_fem_status": "indeterminate", "l3_cfd_status": "indeterminate",
      "violations": [],
      "unresolved": [{
        "reason": "missing-evidence" if missing else "dependency-invalid" if isinstance(exc, ProjectError) else "execution-error",
        "target": str(exc.args[0]) if missing else "thermal",
        "message": f"{type(exc).__name__}: {exc}",
      }],
    }, None, {}, {}


class _MissingEvidence(ValueError):
  """A required physical input is absent or outside the supported model."""


def _solve_thermal_project(
  project_root: Path,
  *,
  study_file: str = "src/thermal.study.json",
  run_l3_fem: bool = True,
  run_l3_cfd: bool = False,
  l3_output_dir: Path | None = None,
) -> tuple[dict[str, Any], Any | None, dict[str, float], dict[str, dict[str, Any]]]:
  root = project_root.expanduser().resolve()
  study_path = root / study_file
  if study_path.resolve() != study_path or not study_path.is_relative_to(root):
    raise ProjectError("Study must be a project-local file.")
  if not study_path.is_file():
    return {
      "schema_version": 1,
      "engineering_gate_status": "error",
      "l3_fem_status": "indeterminate",
      "l3_cfd_status": "indeterminate",
      "violations": [],
      "unresolved": [{"reason": "missing-study-file", "target": study_file, "message": f"Study file not found: {study_file}"}],
    }, None, {}, {}

  study = _load_json(study_path.read_text(encoding="utf-8"))
  referenced = _collect_referenced_slugs(study)
  if not (root / "texsys.lock").is_file():
    raise ProjectError("Missing texsys.lock")
  lock_digest = file_digest(root / "texsys.lock")
  catalog = locked_catalog(root, referenced, "hvac", __file__)
  violations: list[dict[str, Any]] = []
  unresolved: list[dict[str, Any]] = []
  pdk_bundles: dict[str, dict[str, Any]] = {}
  pdk_digest_payload: dict[str, Any] = {}

  for slug in referenced:
    if slug not in catalog:
      raise _MissingEvidence(f"missing-pdk-module:{slug}")
    bundle = _load_module_bundle(catalog[slug])
    pdk_bundles[slug] = bundle
    tier = bundle["tier_audit"]
    spec_state = bundle["specification"].get("state")
    if not spec_state or not bundle["simulation"]:
      raise _MissingEvidence(f"{slug}:specification-or-simulation")
    if not tier.get("three_tier_complete") or spec_state == "uncalibrated":
      _add_violation(violations, "THM-PDK-TIER-001", slug, f"PDK module '{slug}' failed three-tier/calibration gate.")
    pdk_digest_payload[slug] = {
      "spec": bundle["specification"],
      "simulation": bundle["simulation"],
      "module": file_digest(catalog[slug] / "module.toml"),
      "behavior": bundle["behavior"],
      "eng": bundle["geometry_engineering"],
      "liberty": bundle["liberty"],
    }

  sources = {
    "study": canonical_digest(study), "texsys.lock": lock_digest,
    "pdk": {slug: {k: canonical_digest(v) for k, v in assets.items()} for slug, assets in pdk_digest_payload.items()},
  }
  input_digest = canonical_digest(sources)
  missing_boundaries = _thermal_boundary_gaps(study, pdk_bundles)
  if missing_boundaries:
    return {
      "schema_version": 1, "project_name": study.get("project_name", root.name), "study_file": study_file,
      "source_digests": sources, "input_digest": input_digest, "referenced_modules": referenced,
      "engineering_gate_status": "fail" if violations else "indeterminate",
      "l3_fem_status": "indeterminate", "l3_cfd_status": "indeterminate",
      "unresolved": unresolved + missing_boundaries, "violations": violations, "checks": {},
    }, None, {}, pdk_bundles
  roles = {
    "coldplate": "coldplate", "uqd": "quick-disconnect", "manifold": "rack-manifold",
    "filter": "micron-filter", "cdu": "cdu", "tcs_hose": "flexible-hose", "fws_pipe": "insulated-pipe",
    "dry_cooler": "dry-cooler", "chiller": "chiller", "crah": "crah", "buffer_tank": "buffer-tank",
  }
  for role, category in roles.items():
    slug = study["equipment_refs"][f"{role}_slug"]
    bundle = pdk_bundles[slug]
    if bundle["behavior"].get("category") != category:
      raise _MissingEvidence(f"unexpected-equipment-role:{role}:{slug}")
  manifold = pdk_bundles[study["equipment_refs"]["manifold_slug"]]["behavior"]
  if manifold["branch_count"] != study["it_load"]["trays_per_rack"]:
    _add_violation(violations, "THM-MANIFOLD-PORTS-001", study["equipment_refs"]["manifold_slug"], "Tray and manifold branch counts differ.")
  for section, keys in {
    "coolant_loops": ("tcs_mass_flow_kg_s", "tcs_header_dn_mm", "tcs_one_way_length_m", "tcs_pump_head_bar", "manifold_header_dn_mm"),
    "it_load": ("rack_count", "trays_per_rack", "gpu_die_power_w", "total_it_kw"),
    "transient_fault": ("buffer_volume_m3", "chiller_outage_ride_through_s"),
    "water_hammer": ("pipe_length_m", "valve_closure_s"),
  }.items():
    for key in keys:
      value = study[section][key]
      if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise _MissingEvidence(f"{section}.{key}")
  props_res = _evaluate_coolprop_and_psychrometrics(study, violations)
  hyd_res = _evaluate_pandapipes_and_hydraulics(study, props_res, pdk_bundles, violations)
  wh_res = _evaluate_water_hammer_moc(study, hyd_res, props_res, pdk_bundles, violations)
  chain_res = _evaluate_junction_air_transient_galvanic(study, props_res, hyd_res, pdk_bundles, violations)
  geo_res, ifc_file, occt_volumes = _evaluate_tolerances_and_geometry(study, pdk_bundles, input_digest, violations, unresolved)

  if chain_res["gpu_die_power_w"] > pdk_bundles[chain_res["coldplate_slug"]]["behavior"]["rated_q_w"]:
    l3_fem_status = "indeterminate"
    l3_fem_res = {"status": "indeterminate", "reason": "above-rated-heat-load"}
  elif run_l3_fem and ngsolve_available():
    l3_fem_res = run_l3_coldplate_fem(study, chain_res, output_dir=l3_output_dir)
    l3_fem_status = str(l3_fem_res["status"])
    violations.extend(l3_fem_res.get("violations", []))
  else:
    l3_fem_status = "indeterminate"
    l3_fem_res = {"status": "indeterminate", "reason": "l3-coldplate-fem-not-executed"}

  if run_l3_cfd and openfoam_available():
    l3_cfd_res = run_qualified_airflow_cfd(study, chain_res, output_dir=l3_output_dir)
    l3_cfd_status = str(l3_cfd_res["status"])
    violations.extend(l3_cfd_res.get("violations", []))
  else:
    l3_cfd_status = "indeterminate"
    l3_cfd_res = {"status": "indeterminate", "reason": "l3-openfoam-cfd-not-executed"}

  cfd_required = study.get("l3_airflow_cfd", {}).get("required")
  if type(cfd_required) is not bool:
    unresolved.append({"target": "l3_airflow_cfd.required", "reason": "missing-required-scope"})
  required = {"coldplate_fem": l3_fem_res, "water_hammer_moc": wh_res}
  if cfd_required is not False or run_l3_cfd:
    required["airflow_cfd"] = l3_cfd_res
  for name, check in required.items():
    check["input_digest"] = input_digest
    if check["status"] in {"indeterminate", "error"}:
      unresolved.append({"target": name, "reason": check.get("reason") or "missing-convergence-evidence"})
  gate = combine_statuses([
    *(r["status"] for r in geo_res["tolerances"]),
    "fail" if violations else "indeterminate" if unresolved else "pass",
    *(check["status"] for check in required.values()),
  ])

  report = {
    "schema_version": 1,
    "project_name": str(study.get("project_name", root.name)),
    "study_file": study_file,
    "input_digest": input_digest,
    "source_digests": sources,
    "engineering_gate_status": gate,
    "l3_fem_status": l3_fem_status,
    "l3_cfd_status": l3_cfd_status,
    "referenced_modules": referenced,
    "violations": violations,
    "unresolved": unresolved,
    "checks": {
      "coolprop_psychrometrics": props_res,
      "pandapipes_hydraulics": hyd_res,
      "water_hammer_moc": wh_res,
      "thermal_chain_air_transient": chain_res,
      "geometry_and_tolerances": geo_res,
      "l3_coldplate_fem": l3_fem_res,
      "l3_airflow_cfd": l3_cfd_res,
    },
    "summary": {
      "t_junction_steady_c": chain_res["t_junction_steady_c"],
      "t_junction_transient_c": chain_res["t_junction_transient_c"],
      "pue_cooling_overhead": chain_res["pue_cooling_overhead"],
      "wue_peak_l_per_kwh": chain_res["wue_peak_l_per_kwh"],
      "violation_count": len(violations),
      "unresolved_count": len(unresolved),
      "occt_entity_count": len(occt_volumes),
    },
  }
  if (
    canonical_digest(_load_json(study_path.read_text(encoding="utf-8"))) != sources["study"]
    or file_digest(root / "texsys.lock") != lock_digest
    or locked_catalog(root, referenced, "hvac", __file__) != catalog
  ):
    raise ProjectError("Study or dependency inputs changed during execution.")
  return report, ifc_file, occt_volumes, pdk_bundles


def evaluate_thermal_project(
  project_root: Path,
  *,
  study_file: str = "src/thermal.study.json",
  run_l3_fem: bool = True,
  run_l3_cfd: bool = False,
) -> dict[str, Any]:
  """Evaluate an AIDC thermal (air + liquid cooling) study across CoolProp, pandapipes, MOC, OCCT, NGSolve, and OpenFOAM."""
  report, _, _, _ = _evaluate_thermal_internal(
    project_root, study_file=study_file, run_l3_fem=run_l3_fem, run_l3_cfd=run_l3_cfd
  )
  return report


def _build_thermal_bom(study: dict[str, Any], pdk: dict[str, dict[str, Any]]) -> dict[str, Any]:
  counts: dict[str, int] = {}
  for ent in (study.get("geometry_layout") or {}).get("entities", []) or []:
    slug = str(ent.get("module_slug", ""))
    if slug:
      counts[slug] = counts.get(slug, 0) + 1
  items: list[dict[str, Any]] = []
  total_mass_kg = 0.0
  for slug, qty in sorted(counts.items()):
    spec = (pdk.get(slug, {}) or {}).get("specification", {})
    unit_mass = float(spec.get("mass_kg", 0.0))
    line_mass = round(unit_mass * qty, 2)
    total_mass_kg += line_mass
    items.append(
      {
        "module_slug": slug,
        "vendor": str(spec.get("vendor", "")),
        "model_number": str(spec.get("model_number", "")),
        "quantity": qty,
        "unit_mass_kg": unit_mass,
        "total_mass_kg": line_mass,
      }
    )
  return {"schema_version": 1, "total_mass_kg": round(total_mass_kg, 2), "items": items}


def build_thermal_project(
  project_root: Path,
  *,
  study_file: str = "src/thermal.study.json",
  output_dir: str = "build/thermal",
  run_l3_fem: bool = True,
  run_l3_cfd: bool = True,
) -> dict[str, Any]:
  """Evaluate and build thermal deliverables (report, BOM, IFC4X3+OCCT, SimReady USD, NGSolve VTU, OpenFOAM CFD)."""
  import ifcopenshell.validate

  root = project_root.expanduser().resolve()
  out_path = root / output_dir
  report, ifc_file, occt_volumes, pdk_bundles = _evaluate_thermal_internal(
    root,
    study_file=study_file,
    run_l3_fem=run_l3_fem,
    run_l3_cfd=run_l3_cfd,
    l3_output_dir=out_path,
  )
  if report.get("engineering_gate_status") == "error" or ifc_file is None:
    return report

  study = _load_json((root / study_file).read_text(encoding="utf-8"))
  out_path.mkdir(parents=True, exist_ok=True)
  ifc_path = out_path / "thermal.ifc"
  ifc_file.write(str(ifc_path))

  logger = ifcopenshell.validate.json_logger()
  ifcopenshell.validate.validate(str(ifc_path), logger, express_rules=True)
  express_errors = [
    {k: (str(v) if k == "instance" else v) for k, v in stmt.items()} if isinstance(stmt, dict) else str(stmt)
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
    report["violations"].append({"rule": "THM-IFC-001", "domain": "THERMAL", "target": "thermal.ifc", "message": f"IFC4X3 EXPRESS validation errors: {express_errors}"})

  equipment_rows: list[dict[str, Any]] = []
  hanger_rows: list[dict[str, Any]] = []
  conn_points: list[dict[str, Any]] = []
  for ent in (study.get("geometry_layout") or {}).get("entities", []) or []:
    eid = str(ent["id"])
    cat = str(ent.get("category", "thermal"))
    slug = str(ent.get("module_slug", ""))
    spec = (pdk_bundles.get(slug, {}) or {}).get("specification", {})
    ox, oy, oz = (float(v) for v in ent["origin_m"])
    dx, dy, dz = (float(v) for v in ent["size_m"])
    row = {
      "id": eid,
      "origin_m": [ox, oy, oz],
      "size_m": [dx, dy, dz],
      "category": cat,
      "identity": f"{slug}/{eid}" if slug else eid,
      "manufacturer": str(spec.get("vendor", "TexSys-Thermal-PDK")),
      "model_number": str(spec.get("model_number", slug)),
      "mass_kg": float(spec.get("mass_kg", 0.0)),
    }
    if cat in {"insulated-pipe", "flexible-hose", "rack-manifold"}:
      hanger_rows.append(row)
    else:
      equipment_rows.append(row)
    conn_points.append(
      {
        "id": f"{eid}_datum",
        "position_m": [round(ox + dx / 2.0, 4), round(oy + dy / 2.0, 4), round(oz + dz / 2.0, 4)],
        "normal": [0.0, 0.0, 1.0],
        "connection_type": cat,
        "identity": row["identity"],
      }
    )

  simready_path = out_path / "thermal.simready.usda"
  export_simready_scene_bundle(
    {
      "project_name": report["project_name"],
      "project_id": report["project_name"],
      "source_digests": {"thermal_study_digest": report["input_digest"]},
      "equipment": equipment_rows,
      "hangers": hanger_rows,
      "connection_points": conn_points,
    },
    simready_path,
  )

  bom = _build_thermal_bom(study, pdk_bundles)
  vtk_file = report["checks"]["l3_coldplate_fem"].get("vtk_field_file")
  vtk_rel = Path(vtk_file).relative_to(root).as_posix() if vtk_file and Path(vtk_file).is_file() else None
  handoff = {
    "schema_version": 1,
    "l3_fem_status": report["l3_fem_status"],
    "l3_cfd_status": report["l3_cfd_status"],
    "input_digest": report["input_digest"],
    "ifc4x3_coordination": ifc_path.relative_to(root).as_posix(),
    "simready_scene": simready_path.relative_to(root).as_posix(),
    "coldplate_vtu": vtk_rel,
    "coldplate_fem": report["checks"]["l3_coldplate_fem"],
    "airflow_cfd": report["checks"]["l3_airflow_cfd"],
  }

  artifacts = {
    "report": (out_path / "thermal.report.json").relative_to(root).as_posix(),
    "bom": (out_path / "thermal.bom.json").relative_to(root).as_posix(),
    "ifc": ifc_path.relative_to(root).as_posix(),
    "simready_usd": simready_path.relative_to(root).as_posix(),
    "l3_handoff": (out_path / "thermal-l3-handoff.json").relative_to(root).as_posix(),
  }
  if vtk_rel is not None:
    artifacts["coldplate_vtu"] = vtk_rel
  report["ifc_validation"] = ifc_val
  report["artifacts"] = artifacts

  write_json(out_path / "thermal.report.json", report)
  write_json(out_path / "thermal.bom.json", bom)
  write_json(out_path / "thermal-l3-handoff.json", handoff)
  return report


def get_thermal_provider() -> Any:
  """Return the Thermal (Air & Liquid Cooling) evaluation & build provider for kernel SPI."""
  return make_provider_namespace(
    evaluate_thermal_project=evaluate_thermal_project,
    build_thermal_project=build_thermal_project,
  )
