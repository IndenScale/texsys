"""Size a synthetic fixed-resistance circuit. All duty points are design targets, not equipment data."""

import math

from .frc_liquid_cooling import _water_vapor_pressure_kpa
from .network_solvers import G_M_S2, _pipe_resistance_coeff


def reserve_flow_lpm(heat_kw: float) -> float:
  """12 K design rise, 20% load growth and 2% hydraulic sizing reserve."""
  if not math.isfinite(heat_kw) or heat_kw <= 0:
    raise ValueError("Positive liquid duty required")
  return heat_kw * 60 / (3.92 * 1.015 * 12) * 1.2 * 1.02


def size_reference_circuit(design: dict) -> None:
  """Keep both common pipes. Insert parallel drops and close the circuit through an aggregate pump."""
  network = design["hydraulic_network"]
  supply, header, suction = network["nodes"]
  trunk, common = network["pipes"]
  fluid = network["fluid"]
  rho, mu = fluid["density_kg_m3"], fluid["viscosity_pa_s"]
  if (rho, mu, fluid["kind"]) != (1015, 0.00115, "pg25_water") or network["pumps"]:
    raise ValueError("Unsupported reference fluid or existing pump")
  racks = design["racks"]
  stations = {item["id"]: item for item in design["placements"] if item["category"] == "rack"}
  if not racks or len({r["id"] for r in racks}) != len(racks) or set(stations) != {r["id"] for r in racks}:
    raise ValueError("Unique rack-to-placement map required")
  targets = {r["id"]: reserve_flow_lpm(r["power_kw"] * r["liquid_cooling_fraction"]) / 60000 for r in racks}
  total = sum(targets.values())
  site = design["site_conditions"]
  height = header["elevation_m"]
  suction_temp = site["tcs_supply_c"] + 12
  fluid.update(
    cp_kj_kg_k=3.92, atm_pressure_kpa=101.325 * (1 - 2.25577e-5 * site["elevation_m"])**5.25588,
    vapor_pressure_kpa=_water_vapor_pressure_kpa(suction_temp), boiling_elevation_k=0.0,
    ph=8.9, chloride_ppm=8, conductivity_us_cm=950, pg_vol_pct=26.5, reserve_alkalinity_ratio=0.92,
  )
  site.update(filter_rating_um=25, filter_rating_kind="absolute", filter_beta_ratio=500, microchannel_width_um=120)
  # The two original reservoir pressures specify a duty point, not two independent sources of work.
  dp_pa = (supply.pop("pressure_kpa") - suction["pressure_kpa"]) * 1000
  supply["kind"] = "junction"
  duty_head = dp_pa / (rho * G_M_S2)
  network["pumps"].append({
    "id": "P-HALL-REF", "from_node": suction["id"], "to_node": supply["id"],
    "shutoff_head_m": duty_head * 1.2, "curve_c_m_per_m3s2": duty_head * 0.2 / total**2,
    "npsh_required_m": 4.2, "npsh_margin_m": 0.5, "suction_temp_c": suction_temp,
    "basis": "synthetic aggregate pump design envelope, no manufacturer pump claim",
  })
  common["from_node"] = "HALL-COLLECTOR"
  network["nodes"].append({"id": common["from_node"], "kind": "junction", "elevation_m": height})
  network["basis"] = {
    "kind": "synthetic-sizing-v1", "equipment_qualification": "indeterminate",
    "scope": "fixed terminal resistance and aggregate pump procurement targets only",
    "fluid": "PG25 reference case, pure water saturation proxy at the maximum design return temperature",
    "chemistry": "specified test mixture and filter targets, no field assay or product certification",
    "pump_duty_dp_pa": dp_pa, "pump_duty_m3_s": total, "pump_shutoff_ratio": 1.2,
    "design_rise_k": 12, "load_factor": 1.2, "reserve_factor": 1.02,
    "connector": "identical reference BMQC mating halves, no interchangeability claim",
  }

  def drop(pipe, q):
    pipe["roughness_mm"] = 0.045
    return _pipe_resistance_coeff(length_m=pipe["length_m"], diameter_m=pipe["diameter_mm"] / 1000,
                                  roughness_m=pipe["roughness_mm"] / 1000, k_minor=pipe["k_minor"],
                                  flow_m3_s=q, rho_kg_m3=rho, mu_pa_s=mu)[:2]

  available = dp_pa - sum(drop(seg, total)[0] for seg in (trunk, common))
  for rack in racks:
    rid = rack["id"]
    placement = stations[rid]
    centre_y = placement["origin_m"][1] + 0.5 * placement["size_m"][1]
    length = 2 * (height + abs(centre_y - design["pipe_segments_3d"][0]["p0_m"][1]))
    terminal = {
      "id": "DROP-" + rid, "terminal_rack_id": rid, "from_node": header["id"], "to_node": common["from_node"],
      "length_m": length, "diameter_mm": 50, "k_minor": 0.0,
    }
    friction, speed = drop(terminal, targets[rid])
    if friction >= available:
      raise ValueError(f"{rid}: insufficient head for terminal pipe before balancing")
    terminal["k_minor"] = (available - friction) / (0.5 * rho * speed**2)
    network["pipes"].append(terminal)
    rack.update(hydraulic_pipe_id=terminal["id"], placement_id=rid, design_delta_t_k=12,
                mate_qualified=True, required_subcooling_k=15)
