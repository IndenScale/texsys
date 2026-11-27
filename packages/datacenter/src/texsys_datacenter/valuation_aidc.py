"""5-Dimensional AIDC Valuation Engine: 8760h PUE/WUE, AI Goodput, Blast Radius, Robustness/Upgrade, Schedule NPV."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from texsys.evidence import write_json
from texsys.formal import _load_json
from texsys.project import inspect_project
from texsys.targets import Artifact, TargetResult
from texsys.valuation import (
  ValuationDimension,
  compute_margin_and_sensitivity,
  evaluate_multi_objective,
  extract_unsat_core,
)

AIDC_WEIGHT_PROFILES: dict[str, dict[str, float]] = {
  "balanced-ai-factory": {
    "annual_energy_water": 0.25,
    "ai_goodput": 0.25,
    "reliability_blast_radius": 0.20,
    "robustness_upgradeability": 0.15,
    "constructability_schedule": 0.15,
  },
  "time-to-token-first": {
    "annual_energy_water": 0.12,
    "ai_goodput": 0.30,
    "reliability_blast_radius": 0.18,
    "robustness_upgradeability": 0.10,
    "constructability_schedule": 0.30,
  },
  "arid-wue-constrained": {
    "annual_energy_water": 0.40,
    "ai_goodput": 0.20,
    "reliability_blast_radius": 0.15,
    "robustness_upgradeability": 0.15,
    "constructability_schedule": 0.10,
  },
  "ultra-high-density": {
    "annual_energy_water": 0.18,
    "ai_goodput": 0.32,
    "reliability_blast_radius": 0.20,
    "robustness_upgradeability": 0.20,
    "constructability_schedule": 0.10,
  },
}

DEFAULT_AIDC_COST_QUOTA: dict[str, Any] = {
  "schema_version": 1,
  "kind": "aidc-cost-quota-profile",
  "currency": "CNY",
  "discount_rate": 0.08,
  "project_horizon_years": 10,
  "electricity_price_per_kwh": 0.65,
  "water_price_per_m3": 6.5,
  "installation_factor": 1.18,
  "civil_mep_overhead_rate": 0.12,
  "monthly_compute_revenue_per_kw": 3200.0,
  "unit_prices": {
    "liquid_rack_base": 420000.0,
    "air_rack_base": 140000.0,
    "cdu_per_kw": 950.0,
    "chiller_per_kw": 1350.0,
    "cooling_tower_per_kw": 480.0,
    "ups_per_kw": 1150.0,
    "genset_per_kw": 1500.0,
    "busway_per_m": 4200.0,
    "pipe_dn200_per_m": 2600.0,
    "buffer_tank_per_m3": 14000.0,
    "copper_link": 1300.0,
    "aoc_link": 3800.0,
    "optical_link": 10500.0,
  },
}


def _wet_bulb_stull(t_dry_c: float, rh_pct: float) -> float:
  """Stull (2011) empirical wet-bulb temperature formula (valid 5-99% RH, -20..50 C)."""
  rh = max(5.0, min(99.0, rh_pct))
  return (
    t_dry_c * math.atan(0.151977 * math.sqrt(rh + 8.313659))
    + math.atan(t_dry_c + rh)
    - math.atan(rh - 1.676331)
    + 0.00391838 * (rh ** 1.5) * math.atan(0.023101 * rh)
    - 4.686035
  )


def generate_synthetic_tmy_8760(profile: str = "temperate") -> list[tuple[float, float, float]]:
  """Generate deterministic 8760-hour (dry_bulb_c, wet_bulb_c, rh_pct) open-source TMY climate series."""
  presets = {
    "cold-dry": {"mean_t": 4.5, "amp_y": 14.0, "amp_d": 6.5, "rh_base": 45.0},
    "temperate": {"mean_t": 15.0, "amp_y": 10.5, "amp_d": 5.0, "rh_base": 62.0},
    "hot-humid": {"mean_t": 25.5, "amp_y": 6.5, "amp_d": 4.0, "rh_base": 78.0},
    "high-altitude": {"mean_t": 8.0, "amp_y": 9.0, "amp_d": 8.0, "rh_base": 40.0},
  }
  cfg = presets.get(profile, presets["temperate"])
  series: list[tuple[float, float, float]] = []
  for h in range(8760):
    day = h // 24
    hod = h % 24
    t_season = -cfg["amp_y"] * math.cos(2.0 * math.pi * (day - 15) / 365.0)
    t_diurnal = -cfg["amp_d"] * math.cos(2.0 * math.pi * (hod - 4) / 24.0)
    t_dry = cfg["mean_t"] + t_season + t_diurnal
    rh = max(15.0, min(96.0, cfg["rh_base"] - 0.8 * t_diurnal))
    t_wb = _wet_bulb_stull(t_dry, rh)
    series.append((round(t_dry, 2), round(t_wb, 2), round(rh, 1)))
  return series


def parse_epw_weather(epw_path: Path | str) -> list[tuple[float, float, float]]:
  """Parse standard EnergyPlus Weather (.epw) file into 8760 (dry_bulb_c, wet_bulb_c, rh_pct) tuples."""
  path = Path(epw_path)
  if not path.is_file():
    raise FileNotFoundError(f"EPW weather file not found: {path}")
  rows: list[tuple[float, float, float]] = []
  for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
    parts = line.split(",")
    if len(parts) < 9:
      continue
    try:
      int(parts[0])
      int(parts[1])
      t_dry = float(parts[6])
      rh = float(parts[8])
    except ValueError:
      continue
    if t_dry >= 99.0 or rh > 100.0:
      continue
    t_wb = _wet_bulb_stull(t_dry, rh)
    rows.append((t_dry, t_wb, max(5.0, min(100.0, rh))))
  if len(rows) < 24:
    raise ValueError(f"EPW file {path} contains insufficient hourly weather rows ({len(rows)}).")
  # Tile/trim cleanly to 8760 hours if leap/partial
  while len(rows) < 8760:
    rows.extend(rows[: 8760 - len(rows)])
  return rows[:8760]


def evaluate_8760_energy_and_water(
  design: dict[str, Any],
  *,
  weather_series: list[tuple[float, float, float]] | None = None,
  climate_profile: str = "temperate",
  cost_quota: dict[str, Any] | None = None,
) -> ValuationDimension:
  """Dimension 1: 8760-hour hourly dynamic PUE, WUE (L/kWh), free-cooling hours, and 10y OPEX NPV."""
  quota = cost_quota or DEFAULT_AIDC_COST_QUOTA
  series = weather_series or generate_synthetic_tmy_8760(climate_profile)
  it_kw = max(1.0, float(design.get("it_power_kw", 4000.0)))
  liq_frac = float(design.get("liquid_cooling_fraction", 0.85))
  fws_supply_c = float(design.get("fws_supply_c", 22.0))
  tcs_supply_c = float(design.get("tcs_supply_c", 32.0))
  chiller_base_cop = float(design.get("chiller_cop", 7.5))
  cdu_pump_kw = float(design.get("cdu_pump_kw", it_kw * 0.012))
  ups_eff = float(design.get("ups_efficiency", 0.975))
  evap_tower = bool(design.get("evaporative_cooling_tower", True))
  free_cool_approach_k = float(design.get("free_cooling_approach_k", 3.5))
  util_factor = float(design.get("annual_utilization", 0.92))

  total_it_kwh = 0.0
  total_facility_kwh = 0.0
  total_water_liters = 0.0
  free_cooling_hours = 0

  # Effective cooling return target allows higher free-cooling threshold for liquid loop
  free_cool_wb_cutoff = (0.7 * tcs_supply_c + 0.3 * fws_supply_c) - free_cool_approach_k

  for _t_dry, t_wb, _rh in series:
    p_it = it_kw * util_factor
    ups_loss = p_it * (1.0 / max(0.85, ups_eff) - 1.0)
    q_heat = p_it + ups_loss
    if t_wb <= free_cool_wb_cutoff:
      free_cooling_hours += 1
      # Dry/waterside economizer mode: chiller off, only tower/drycooler fans + pumps
      chiller_kw = 0.0
      tower_fan_kw = q_heat * (0.018 if t_wb < 12.0 else 0.028)
      evap_l_h = (q_heat * 0.65) if (evap_tower and t_wb > 5.0) else 0.0
    else:
      # Mechanical chiller active; COP degrades with wet-bulb lift above 20C and improves at higher FWS
      lift_penalty = max(0.55, 1.0 - 0.025 * max(0.0, t_wb - 18.0) + 0.018 * (fws_supply_c - 18.0))
      eff_cop = max(3.2, chiller_base_cop * lift_penalty)
      chiller_kw = (q_heat * (0.3 + 0.7 * (1.0 - 0.25 * liq_frac))) / eff_cop
      tower_fan_kw = q_heat * 0.025
      evap_l_h = (q_heat * 1.45) if evap_tower else 0.0

    facility_kw = p_it + ups_loss + chiller_kw + tower_fan_kw + cdu_pump_kw * (0.8 + 0.2 * util_factor)
    total_it_kwh += p_it
    total_facility_kwh += facility_kw
    total_water_liters += evap_l_h

  annual_pue = total_facility_kwh / max(1.0, total_it_kwh)
  annual_wue = total_water_liters / max(1.0, total_it_kwh)
  elec_price = float(quota.get("electricity_price_per_kwh", 0.65))
  water_price = float(quota.get("water_price_per_m3", 6.5))
  r_disc = float(quota.get("discount_rate", 0.08))
  horizon = int(quota.get("project_horizon_years", 10))
  pv_factor = sum(1.0 / ((1.0 + r_disc) ** yr) for yr in range(1, horizon + 1))

  annual_opex = total_facility_kwh * elec_price + (total_water_liters / 1000.0) * water_price
  opex_npv = annual_opex * pv_factor

  # Score: PUE 1.08 -> 100, PUE 1.45 -> 20; penalized if WUE > 1.2 L/kWh
  pue_score = max(0.0, min(100.0, 100.0 - (annual_pue - 1.08) * 215.0))
  wue_penalty = max(0.0, (annual_wue - 0.8) * 18.0)
  score = max(0.0, min(100.0, pue_score - wue_penalty))

  return ValuationDimension(
    name="annual_energy_water",
    score_100=score,
    raw_metrics={
      "climate_profile": climate_profile,
      "annual_pue": round(annual_pue, 4),
      "annual_wue_l_per_kwh": round(annual_wue, 4),
      "free_cooling_hours": free_cooling_hours,
      "annual_facility_mwh": round(total_facility_kwh / 1000.0, 2),
      "annual_water_m3": round(total_water_liters / 1000.0, 2),
      "opex_npv": round(opex_npv, 2),
      "currency": quota.get("currency", "CNY"),
    },
    summary=f"8760h PUE={annual_pue:.3f}, WUE={annual_wue:.3f} L/kWh, 自然冷却={free_cooling_hours}h/年",
  )


def evaluate_ai_goodput(design: dict[str, Any]) -> ValuationDimension:
  """Dimension 2: AI cluster Effective Training Time Ratio (ETTR / Goodput) & Token-per-MW."""
  copper_links = int(design.get("copper_links", 1000))
  aoc_links = int(design.get("aoc_links", 0))
  optical_links = int(design.get("optical_links", 0))
  total_links = max(1, copper_links + aoc_links + optical_links)
  copper_ratio = copper_links / total_links
  optical_ratio = optical_links / total_links

  # Open-source reliability figures (FIT = failures per 10^9 hours):
  # passive copper ~ 5 FIT, AOC ~ 45 FIT, optical transceiver ~ 180 FIT
  total_fit = copper_links * 5.0 + aoc_links * 45.0 + optical_links * 180.0
  annual_link_flaps = (total_fit / 1e9) * 8760.0
  # Each fabric flap triggers synchronous checkpoint-restart (~18 min lost on large cluster)
  restart_hours_per_flap = float(design.get("checkpoint_restart_hours", 0.30))
  lost_hours_per_year = min(2000.0, annual_link_flaps * restart_hours_per_flap)
  ettr = max(0.50, 1.0 - lost_hours_per_year / 8760.0)

  # Hop-count / serialization latency penalty when forced off passive copper into optical fabric
  extra_hops = float(design.get("fabric_extra_hops", optical_ratio * 1.5))
  comm_efficiency = max(0.75, 1.0 - 0.035 * optical_ratio - 0.02 * extra_hops)
  goodput_ratio = ettr * comm_efficiency

  it_mw = max(0.01, float(design.get("it_power_kw", 4000.0)) / 1000.0)
  pue = float(design.get("nominal_pue", 1.20))
  token_per_mw_index = (goodput_ratio / max(1.0, pue)) * 100.0

  score = max(0.0, min(100.0, goodput_ratio * 100.0 - 15.0 * optical_ratio))
  return ValuationDimension(
    name="ai_goodput",
    score_100=score,
    raw_metrics={
      "copper_ratio": round(copper_ratio, 4),
      "optical_links": optical_links,
      "expected_annual_link_flaps": round(annual_link_flaps, 3),
      "ettr": round(ettr, 5),
      "goodput_ratio": round(goodput_ratio, 5),
      "effective_token_per_mw_index": round(token_per_mw_index, 3),
      "cluster_it_mw": round(it_mw, 3),
    },
    summary=f"铜缆直连={copper_ratio*100:.1f}%, ETTR={ettr*100:.2f}%, Goodput={goodput_ratio*100:.2f}%",
  )


def evaluate_reliability_and_blast_radius(
  design: dict[str, Any],
  *,
  cost_quota: dict[str, Any] | None = None,
) -> ValuationDimension:
  """Dimension 3: Quantitative availability (RBD/cut-set), blast radius, and expected downtime loss."""
  quota = cost_quota or DEFAULT_AIDC_COST_QUOTA
  total_racks = max(1, int(design.get("total_racks", 64)))
  it_kw = max(1.0, float(design.get("it_power_kw", 4000.0)))
  power_redundancy = str(design.get("power_redundancy", "2N")).upper()  # "2N" | "N+1" | "N"
  cdu_redundancy = str(design.get("cdu_redundancy", "N+1")).upper()
  blast_racks = int(design.get("max_single_fault_blast_racks", max(1, min(total_racks, int(design.get("pod_size_racks", 8))))))
  blast_ratio = min(1.0, blast_racks / total_racks)

  # Component availability from MTBF / MTTR
  ups_mtbf = float(design.get("ups_mtbf_h", 120000.0))
  ups_mttr = float(design.get("ups_mttr_h", 4.0))
  q_ups = ups_mttr / (ups_mtbf + ups_mttr)
  if power_redundancy == "2N":
    q_power = q_ups * q_ups
  elif power_redundancy == "N+1":
    n_u = max(2, int(design.get("ups_modules_n", 4)))
    q_power = 0.5 * n_u * (n_u + 1) * (q_ups ** 2)
  else:
    q_power = q_ups

  cdu_mtbf = float(design.get("cdu_mtbf_h", 85000.0))
  cdu_mttr = float(design.get("cdu_mttr_h", 6.0))
  q_cdu = cdu_mttr / (cdu_mtbf + cdu_mttr)
  if cdu_redundancy in {"N+1", "2N"}:
    n_c = max(2, int(design.get("cdu_active_count", 4)))
    q_cool = 0.5 * n_c * (n_c + 1) * (q_cdu ** 2) if cdu_redundancy == "N+1" else q_cdu ** 2
  else:
    q_cool = q_cdu

  total_unavail = min(0.05, q_power + q_cool)
  availability = 1.0 - total_unavail
  nines = -math.log10(max(1e-9, total_unavail))
  expected_downtime_hours_yr = total_unavail * 8760.0
  rev_per_kw_hr = float(quota.get("monthly_compute_revenue_per_kw", 3200.0)) / 730.0
  expected_annual_downtime_cost = expected_downtime_hours_yr * it_kw * blast_ratio * rev_per_kw_hr * 3.0

  # Score rewards >= 4 nines and low blast radius (< 15% racks per fault domain)
  avail_score = max(0.0, min(70.0, (nines - 2.0) * 22.0))
  blast_score = max(0.0, min(30.0, 30.0 * (1.0 - blast_ratio)))
  score = max(0.0, min(100.0, avail_score + blast_score))

  return ValuationDimension(
    name="reliability_blast_radius",
    score_100=score,
    raw_metrics={
      "availability": round(availability, 7),
      "nines": round(nines, 2),
      "expected_downtime_hours_yr": round(expected_downtime_hours_yr, 4),
      "blast_radius_racks": blast_racks,
      "blast_radius_pct": round(blast_ratio * 100.0, 2),
      "expected_annual_downtime_cost": round(expected_annual_downtime_cost, 2),
    },
    summary=f"可用性={nines:.2f}个9, 单点爆炸半径={blast_racks}柜 ({blast_ratio*100:.1f}%)",
  )


def evaluate_robustness_and_upgradeability(design: dict[str, Any]) -> ValuationDimension:
  """Dimension 4: Corner perturbation robustness + 1.5x/2.0x rack power density upgradeability."""
  base_vars = {
    "tcs_supply_c": float(design.get("tcs_supply_c", 32.0)),
    "tcs_dp_kpa": float(design.get("tcs_dp_kpa", 110.0)),
    "busway_vdrop_pct": float(design.get("busway_vdrop_pct", 1.2)),
    "floor_load_kpa": float(design.get("floor_load_kpa", 12.0)),
  }
  limits = {
    "max_tcs_supply_c": float(design.get("max_tcs_supply_c", 40.0)),
    "max_tcs_dp_kpa": float(design.get("max_tcs_dp_kpa", 180.0)),
    "max_busway_vdrop_pct": float(design.get("max_busway_vdrop_pct", 2.5)),
    "max_floor_load_kpa": float(design.get("max_floor_load_kpa", 16.0)),
  }

  def _eval_corner(v: dict[str, float]) -> dict[str, Any]:
    margins = [
      {"constraint_id": "TRC-SUPPLY-TEMP", "domain": "TRC", "observed": v["tcs_supply_c"], "limit": limits["max_tcs_supply_c"], "kind": "upper", "unit": "degC"},
      {"constraint_id": "FRC-TCS-DP", "domain": "FRC", "observed": v["tcs_dp_kpa"], "limit": limits["max_tcs_dp_kpa"], "kind": "upper", "unit": "kPa"},
      {"constraint_id": "EEO-BUSWAY-VDROP", "domain": "EEO", "observed": v["busway_vdrop_pct"], "limit": limits["max_busway_vdrop_pct"], "kind": "upper", "unit": "%"},
      {"constraint_id": "SRC-FLOOR-LOAD", "domain": "SRC", "observed": v["floor_load_kpa"], "limit": limits["max_floor_load_kpa"], "kind": "upper", "unit": "kPa"},
    ]
    passed = (
      v["tcs_supply_c"] <= limits["max_tcs_supply_c"]
      and v["tcs_dp_kpa"] <= limits["max_tcs_dp_kpa"]
      and v["busway_vdrop_pct"] <= limits["max_busway_vdrop_pct"]
      and v["floor_load_kpa"] <= limits["max_floor_load_kpa"]
    )
    score = 100.0 if passed else 0.0
    return {"passed": passed, "score": score, "margins": margins}

  # Perturbations simulating fouling +15%, ambient +2 C, load +10% (dp scales ~1.21x)
  pert_specs = {
    "tcs_supply_c": (-0.5, 2.5),
    "tcs_dp_kpa": (-5.0, base_vars["tcs_dp_kpa"] * 0.22),
    "busway_vdrop_pct": (-0.1, base_vars["busway_vdrop_pct"] * 0.15),
    "floor_load_kpa": (-0.5, 1.0),
  }
  sens = compute_margin_and_sensitivity(base_vars, _eval_corner, pert_specs, n_robust_samples=24)

  # Evaluate 1.5x and 2.0x density upgradeability
  upgrade_1_5x_ok = (
    base_vars["tcs_dp_kpa"] * (1.5 ** 1.8) <= limits["max_tcs_dp_kpa"] * 1.15
    and base_vars["busway_vdrop_pct"] * 1.5 <= limits["max_busway_vdrop_pct"] * 1.1
    and base_vars["floor_load_kpa"] * 1.15 <= limits["max_floor_load_kpa"]
  )
  upgrade_2_0x_ok = (
    base_vars["tcs_dp_kpa"] * (2.0 ** 1.8) <= limits["max_tcs_dp_kpa"] * 1.25
    and base_vars["busway_vdrop_pct"] * 2.0 <= limits["max_busway_vdrop_pct"] * 1.2
    and base_vars["floor_load_kpa"] * 1.25 <= limits["max_floor_load_kpa"]
  )
  upgrade_bonus = (20.0 if upgrade_1_5x_ok else 0.0) + (10.0 if upgrade_2_0x_ok else 0.0)
  margin_score = max(0.0, min(30.0, max(0.0, sens["worst_corner_margin_pct"]) * 1.5))
  robust_score = sens["robust_pass_rate"] * 40.0
  score = max(0.0, min(100.0, robust_score + margin_score + upgrade_bonus))

  return ValuationDimension(
    name="robustness_upgradeability",
    score_100=score,
    raw_metrics={
      "robust_pass_rate": sens["robust_pass_rate"],
      "worst_corner_margin_pct": sens["worst_corner_margin_pct"],
      "upgrade_1_5x_ready": upgrade_1_5x_ok,
      "upgrade_2_0x_ready": upgrade_2_0x_ok,
      "top_bottlenecks": list(sens["top_bottlenecks"]),
      "sensitivity_hints": list(sens["sensitivity_hints"]),
    },
    summary=f"扰动鲁棒通过率={sens['robust_pass_rate']*100:.1f}%, 1.5x升级兼容={upgrade_1_5x_ok}",
  )


def evaluate_constructability_and_schedule(
  design: dict[str, Any],
  *,
  cost_quota: dict[str, Any] | None = None,
) -> ValuationDimension:
  """Dimension 5: Prefabrication ratio, second-source supply chain lead-time, and Time-to-Token NPV."""
  quota = cost_quota or DEFAULT_AIDC_COST_QUOTA
  it_kw = max(1.0, float(design.get("it_power_kw", 4000.0)))
  prefab_ratio = max(0.0, min(1.0, float(design.get("prefabrication_ratio", 0.45))))
  second_source_coverage = max(0.0, min(1.0, float(design.get("second_source_coverage", 0.75))))
  base_months = float(design.get("baseline_delivery_months", 12.0))
  # Prefabrication saves up to 35% site schedule; weak second-source adds lead-time risk
  actual_months = max(3.0, base_months * (1.0 - 0.35 * prefab_ratio) + (1.0 - second_source_coverage) * 3.5)

  monthly_rev = float(quota.get("monthly_compute_revenue_per_kw", 3200.0)) * it_kw
  r_disc_m = float(quota.get("discount_rate", 0.08)) / 12.0
  # Time-to-Token opportunity delta relative to baseline 12-month delivery
  months_saved = base_months - actual_months
  time_to_token_npv_delta = months_saved * monthly_rev / ((1.0 + r_disc_m) ** max(1.0, actual_months))

  # CAPEX estimation from cost quota
  prices = quota.get("unit_prices") or DEFAULT_AIDC_COST_QUOTA["unit_prices"]
  install_f = float(quota.get("installation_factor", 1.18))
  civil_f = 1.0 + float(quota.get("civil_mep_overhead_rate", 0.12))
  liq_racks = int(design.get("liquid_racks", 32))
  air_racks = int(design.get("air_racks", 8))
  capex_equip = (
    liq_racks * float(prices.get("liquid_rack_base", 420000.0))
    + air_racks * float(prices.get("air_rack_base", 140000.0))
    + it_kw * (
      float(prices.get("cdu_per_kw", 950.0))
      + float(prices.get("chiller_per_kw", 1350.0))
      + float(prices.get("ups_per_kw", 1150.0))
      + float(prices.get("genset_per_kw", 1500.0))
    )
    + int(design.get("copper_links", 1000)) * float(prices.get("copper_link", 1300.0))
    + int(design.get("optical_links", 0)) * float(prices.get("optical_link", 10500.0))
  )
  total_capex = capex_equip * install_f * civil_f

  sched_score = max(0.0, min(60.0, 60.0 - (actual_months - 5.0) * 5.0))
  supply_score = second_source_coverage * 25.0 + prefab_ratio * 15.0
  score = max(0.0, min(100.0, sched_score + supply_score))

  return ValuationDimension(
    name="constructability_schedule",
    score_100=score,
    raw_metrics={
      "estimated_delivery_months": round(actual_months, 2),
      "months_saved_vs_baseline": round(months_saved, 2),
      "prefabrication_ratio": round(prefab_ratio, 3),
      "second_source_coverage": round(second_source_coverage, 3),
      "time_to_token_npv_delta": round(time_to_token_npv_delta, 2),
      "estimated_capex": round(total_capex, 2),
      "currency": quota.get("currency", "CNY"),
    },
    summary=f"预计交付={actual_months:.1f}个月, 预制率={prefab_ratio*100:.0f}%, 二供覆盖={second_source_coverage*100:.0f}%",
  )


def evaluate_aidc_5d_valuation(
  design: dict[str, Any],
  *,
  hard_gate: bool = True,
  violations: list[dict[str, Any]] | None = None,
  weather_series: list[tuple[float, float, float]] | None = None,
  climate_profile: str = "temperate",
  cost_quota: dict[str, Any] | None = None,
  objective_weights: dict[str, float] | None = None,
) -> dict[str, Any]:
  """Run complete 5-dimensional AIDC valuation and diagnostic gradient reporting."""
  weights = objective_weights or AIDC_WEIGHT_PROFILES["balanced-ai-factory"]
  d1 = evaluate_8760_energy_and_water(
    design,
    weather_series=weather_series,
    climate_profile=climate_profile,
    cost_quota=cost_quota,
  )
  d2 = evaluate_ai_goodput({**design, "nominal_pue": d1.raw_metrics["annual_pue"]})
  d3 = evaluate_reliability_and_blast_radius(design, cost_quota=cost_quota)
  d4 = evaluate_robustness_and_upgradeability(design)
  d5 = evaluate_constructability_and_schedule(design, cost_quota=cost_quota)

  var_dep_map = {
    "TRC": ("tcs_supply_c", "fws_supply_c", "it_inlet_air_c"),
    "FRC": ("tcs_header_dn_mm", "cdu_count", "tcs_supply_c"),
    "EEO": ("busway_ampacity_a", "copper_max_reach_m", "ups_redundancy"),
    "GRC": ("aisle_width_m", "row_count", "rack_pitch_m"),
    "SRC": ("floor_load_kpa", "isolator_natural_freq_hz"),
    "TSRC": ("buffer_tank_volume_m3", "genset_sync_s"),
  }
  unsat = extract_unsat_core(list(violations or []), var_dep_map)
  report = evaluate_multi_objective(
    (d1, d2, d3, d4, d5),
    weights,
    hard_gate=hard_gate,
    top_bottlenecks=tuple(d4.raw_metrics.get("top_bottlenecks") or ()),
    sensitivity_hints=tuple(d4.raw_metrics.get("sensitivity_hints") or ()),
    unsat_core=unsat,
  )
  return {
    "schema_version": 1,
    "kind": "aidc-5d-valuation",
    **report.as_dict(),
  }


def build_aidc_valuation_target(context: Any) -> TargetResult:
  """Texsys build target handler for `datacenter:aidc-valuation`."""
  project = inspect_project(context.root)
  intent_path = context.root / project.source / "aidc.intent.json"
  if not intent_path.is_file():
    return TargetResult(
      "indeterminate",
      diagnostics=({"rule": "datacenter:aidc-valuation", "message": "Missing src/aidc.intent.json"},),
    )
  intent = _load_json(intent_path.read_text(encoding="utf-8"))
  design = {
    "it_power_kw": float(intent.get("liquid_rack_count", 32)) * float(intent.get("rack_power_kw", 120.0)),
    "liquid_cooling_fraction": float(intent.get("liquid_cooling_fraction", 0.90)),
    "total_racks": int(intent.get("liquid_rack_count", 32)) + int(intent.get("air_rack_count", 0)),
    "liquid_racks": int(intent.get("liquid_rack_count", 32)),
    "air_racks": int(intent.get("air_rack_count", 0)),
  }
  res = evaluate_aidc_5d_valuation(design, hard_gate=True)
  out = context.build_path / (context.output or "reports/aidc-5d-valuation.json")
  write_json(out, res)
  return TargetResult("pass", artifacts=(Artifact("aidc-5d-valuation", str(out)),))
