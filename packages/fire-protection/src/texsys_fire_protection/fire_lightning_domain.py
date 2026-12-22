"""Fire Suppression, Lightning SPD Coordination, and Grounding Grid domain solver.

Implements first-principles deterministic physics checks for AIDC facilities:
  1. Gas Fire Suppression (NFPA 2001 / GB 50370): HFC-227ea & FK-5-1-12
     design concentration, NOAEL/LOAEL toxicology, minimum agent mass with
     altitude correction, discharge time, and orifice pressure-relief vent area.
  2. Lightning Surge Protection (GB 50057 / IEC 62305-4): multi-stage T1/T2/T3
     SPD surge current ratings by LPL, inter-stage inductive decoupling, and
     effective voltage protection level U_p,eff vs equipment withstand U_w.
  3. Equipotential Grounding Grid (IEEE Std 80 / GB/T 50065): Sverak grid
     resistance, GPR, surface layer derating C_s, allowable & calculated mesh
     (touch) and step voltages.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import math
from pathlib import Path
from typing import Any

from texsys.evidence import canonical_digest
from texsys.providers import make_provider_namespace

SOLVER_VERSION = "1.0.0"

# Clean agent physical & toxicological constants (NFPA 2001 / GB 50370 / ISO 14520)
GAS_AGENT_PROPERTIES: dict[str, dict[str, float | str]] = {
  "HFC-227ea": {
    "common_name": "七氟丙烷 (Heptafluoropropane)",
    "molar_mass_g_mol": 170.03,
    "k1_m3_kg": 0.1269,
    "k2_m3_kg_c": 0.000513,
    "noael_pct": 9.0,
    "loael_pct": 10.5,
    "default_extinguishing_conc_pct": 6.25,
    "default_safety_factor": 1.2,
  },
  "FK-5-1-12": {
    "common_name": "全氟己酮 (Dodecafluoro-2-methylpentan-3-one)",
    "molar_mass_g_mol": 316.04,
    "k1_m3_kg": 0.0664,
    "k2_m3_kg_c": 0.0002741,
    "noael_pct": 10.0,
    "loael_pct": 12.0,
    "default_extinguishing_conc_pct": 3.5,
    "default_safety_factor": 1.2,
  },
}

# Minimum per-pole SPD surge current ratings by Lightning Protection Level (IEC 62305-4 / GB 50057)
LPL_SPD_MINIMUMS: dict[str, dict[str, dict[str, float]]] = {
  "I": {
    "T1": {"min_i_imp_ka": 25.0},
    "T2": {"min_i_max_ka": 40.0, "min_i_n_ka": 20.0},
    "T3": {"min_i_max_ka": 10.0, "min_i_n_ka": 5.0},
  },
  "II": {
    "T1": {"min_i_imp_ka": 18.75},
    "T2": {"min_i_max_ka": 40.0, "min_i_n_ka": 20.0},
    "T3": {"min_i_max_ka": 10.0, "min_i_n_ka": 5.0},
  },
  "III": {
    "T1": {"min_i_imp_ka": 12.5},
    "T2": {"min_i_max_ka": 20.0, "min_i_n_ka": 10.0},
    "T3": {"min_i_max_ka": 5.0, "min_i_n_ka": 3.0},
  },
}

# Minimum inter-stage inductive decoupling (cable length m @ 1.0 uH/m)
INTERSTAGE_MIN_DECOUPLE_M: dict[tuple[str, str], float] = {
  ("T1", "T2"): 10.0,
  ("T2", "T3"): 5.0,
  ("T1", "T3"): 15.0,
}

# IEEE Std 80 body energy constant k_body (Dalziel equation)
BODY_WEIGHT_K: dict[int, float] = {
  50: 0.116,
  70: 0.157,
}


@dataclass(frozen=True)
class GasSuppressionSpec:
  """Inputs for NFPA 2001 / GB 50370 clean-agent gas fire suppression check."""

  agent: str
  net_volume_m3: float
  ambient_temp_c: float
  design_conc_pct: float
  installed_agent_mass_kg: float
  discharge_time_s: float
  provided_vent_area_m2: float
  occupied: bool = True
  extinguishing_conc_pct: float | None = None
  safety_factor: float | None = None
  altitude_m: float = 0.0
  altitude_correction_factor: float | None = None
  loss_factor: float = 1.0
  max_discharge_time_s: float = 10.0
  allowable_overpressure_pa: float = 1200.0
  vent_discharge_coeff: float = 0.65
  peak_flow_factor: float = 1.25
  peak_mass_flow_kg_s: float | None = None
  air_density_kg_m3: float | None = None
  zone_id: str = "protected-zone"


@dataclass(frozen=True)
class SpdStageSpec:
  """Single SPD stage specification in a multi-stage protection cascade."""

  stage_id: str
  spd_type: str  # "T1", "T2", or "T3"
  location: str
  up_kv: float
  equipment_uw_kv: float
  i_imp_ka: float | None = None
  i_max_ka: float | None = None
  i_n_ka: float | None = None
  lead_length_m: float = 0.5
  delta_u_lead_kv: float | None = None
  lead_drop_kv_per_m: float = 1.0
  cable_to_next_m: float | None = None
  decoupling_inductor_uh: float = 0.0


@dataclass(frozen=True)
class SpdCoordinationSpec:
  """Inputs for GB 50057 / IEC 62305-4 multi-stage SPD energy coordination."""

  lpl: str  # "I", "II", or "III"
  stages: tuple[SpdStageSpec, ...] = field(default_factory=tuple)
  up_margin_factor: float = 0.8
  cable_inductance_uh_per_m: float = 1.0


@dataclass(frozen=True)
class GroundingGridSpec:
  """Inputs for IEEE Std 80 / GB/T 50065 equipotential grounding grid check."""

  soil_resistivity_ohm_m: float
  surface_resistivity_ohm_m: float
  surface_layer_thickness_m: float
  grid_length_x_m: float
  grid_length_y_m: float
  mesh_spacing_m: float
  grid_depth_m: float
  conductor_diameter_m: float
  grid_fault_current_a: float
  fault_duration_s: float
  num_ground_rods: int = 0
  ground_rod_length_m: float = 0.0
  total_conductor_length_m: float | None = None
  body_weight_kg: int = 50
  max_grid_resistance_ohm: float = 1.0
  grid_id: str = "main-grounding-grid"


def _is_finite_num(value: Any) -> bool:
  return type(value) in (int, float) and math.isfinite(float(value))


def _req_num(
  data: dict[str, Any],
  key: str,
  target: str,
  unresolved: list[dict[str, Any]],
  *,
  positive: bool = False,
  nonneg: bool = False,
  min_val: float | None = None,
  max_val: float | None = None,
  default: float | None = None,
) -> float | None:
  val = data.get(key)
  if val is None and default is not None:
    val = default
  if not _is_finite_num(val):
    unresolved.append(
      {
        "reason": "missing-or-nonfinite",
        "target": f"{target}.{key}",
        "message": f"{target}.{key} must be a finite number.",
      }
    )
    return None
  num = float(val)
  if positive and num <= 0.0:
    unresolved.append(
      {
        "reason": "out-of-bounds",
        "target": f"{target}.{key}",
        "message": f"{target}.{key} must be > 0 (got {num}).",
      }
    )
    return None
  if nonneg and num < 0.0:
    unresolved.append(
      {
        "reason": "out-of-bounds",
        "target": f"{target}.{key}",
        "message": f"{target}.{key} must be >= 0 (got {num}).",
      }
    )
    return None
  if min_val is not None and num < min_val:
    unresolved.append(
      {
        "reason": "out-of-bounds",
        "target": f"{target}.{key}",
        "message": f"{target}.{key} must be >= {min_val} (got {num}).",
      }
    )
    return None
  if max_val is not None and num > max_val:
    unresolved.append(
      {
        "reason": "out-of-bounds",
        "target": f"{target}.{key}",
        "message": f"{target}.{key} must be <= {max_val} (got {num}).",
      }
    )
    return None
  return num


def _add_violation(
  violations: list[dict[str, Any]],
  rule: str,
  domain: str,
  target: str,
  message: str,
) -> None:
  violations.append(
    {
      "rule": rule,
      "domain": domain,
      "severity": "error",
      "target": target,
      "message": message,
    }
  )


def _altitude_correction_factor(altitude_m: float) -> float:
  """Standard barometric altitude correction factor K_a = P(h) / P_0 (NFPA 2001 / GB 50370)."""
  return (1.0 - 2.25577e-5 * altitude_m) ** 5.25588


def _to_mapping(spec: Any) -> dict[str, Any] | None:
  if isinstance(spec, dict):
    return spec
  if hasattr(spec, "__dataclass_fields__"):
    return asdict(spec)
  return None


def evaluate_gas_suppression(spec: GasSuppressionSpec | dict[str, Any]) -> dict[str, Any]:
  """Evaluate clean-agent gas fire suppression per NFPA 2001 / GB 50370."""
  data = _to_mapping(spec)
  if data is None:
    return {
      "status": "indeterminate",
      "input_digest": canonical_digest({"gas_suppression": None}),
      "violations": [],
      "unresolved": [
        {
          "reason": "missing-spec",
          "target": "gas_suppression",
          "message": "gas_suppression specification must be a dict or GasSuppressionSpec.",
        }
      ],
      "metrics": {},
      "provenance": {
        "solver": "texsys_fire_protection.fire_lightning_domain.evaluate_gas_suppression",
        "version": SOLVER_VERSION,
        "standards": ["NFPA 2001", "GB 50370"],
      },
    }

  input_digest = canonical_digest(data)
  violations: list[dict[str, Any]] = []
  unresolved: list[dict[str, Any]] = []
  zone_id = str(data.get("zone_id") or "protected-zone")
  target = f"gas_suppression[{zone_id}]"

  agent = data.get("agent")
  if not isinstance(agent, str) or agent not in GAS_AGENT_PROPERTIES:
    unresolved.append(
      {
        "reason": "unsupported-agent",
        "target": f"{target}.agent",
        "message": f"agent must be one of {sorted(GAS_AGENT_PROPERTIES)} (got {agent!r}).",
      }
    )
    agent_props = None
  else:
    agent_props = GAS_AGENT_PROPERTIES[agent]

  occupied = data.get("occupied", True)
  if not isinstance(occupied, bool):
    unresolved.append(
      {
        "reason": "invalid-type",
        "target": f"{target}.occupied",
        "message": f"{target}.occupied must be a boolean.",
      }
    )

  volume_m3 = _req_num(data, "net_volume_m3", target, unresolved, positive=True)
  temp_c = _req_num(data, "ambient_temp_c", target, unresolved, min_val=-40.0, max_val=70.0)
  design_conc_pct = _req_num(data, "design_conc_pct", target, unresolved, positive=True, max_val=99.0)
  installed_mass_kg = _req_num(data, "installed_agent_mass_kg", target, unresolved, positive=True)
  discharge_time_s = _req_num(data, "discharge_time_s", target, unresolved, positive=True)
  provided_vent_m2 = _req_num(data, "provided_vent_area_m2", target, unresolved, nonneg=True)
  altitude_m = _req_num(data, "altitude_m", target, unresolved, min_val=-500.0, max_val=5500.0, default=0.0)
  loss_factor = _req_num(data, "loss_factor", target, unresolved, min_val=1.0, max_val=2.0, default=1.0)
  max_discharge_s = _req_num(data, "max_discharge_time_s", target, unresolved, positive=True, default=10.0)
  delta_p_max = _req_num(data, "allowable_overpressure_pa", target, unresolved, positive=True, default=1200.0)
  vent_cd = _req_num(data, "vent_discharge_coeff", target, unresolved, positive=True, max_val=1.0, default=0.65)
  peak_flow_factor = _req_num(data, "peak_flow_factor", target, unresolved, min_val=1.0, max_val=5.0, default=1.25)

  ext_default = float(agent_props["default_extinguishing_conc_pct"]) if agent_props else None
  sf_default = float(agent_props["default_safety_factor"]) if agent_props else None
  ext_conc_pct = _req_num(data, "extinguishing_conc_pct", target, unresolved, positive=True, max_val=50.0, default=ext_default)
  safety_factor = _req_num(data, "safety_factor", target, unresolved, min_val=1.0, max_val=3.0, default=sf_default)

  ka_explicit = data.get("altitude_correction_factor")
  ka: float | None = None
  if ka_explicit is not None:
    ka = _req_num(data, "altitude_correction_factor", target, unresolved, positive=True, max_val=1.5)
  elif altitude_m is not None:
    ka = _altitude_correction_factor(altitude_m)

  peak_mass_flow = None
  if data.get("peak_mass_flow_kg_s") is not None:
    peak_mass_flow = _req_num(data, "peak_mass_flow_kg_s", target, unresolved, positive=True)

  air_density = None
  if data.get("air_density_kg_m3") is not None:
    air_density = _req_num(data, "air_density_kg_m3", target, unresolved, positive=True)

  provenance = {
    "solver": "texsys_fire_protection.fire_lightning_domain.evaluate_gas_suppression",
    "version": SOLVER_VERSION,
    "standards": ["NFPA 2001", "GB 50370"],
    "input_digest": input_digest,
  }

  if unresolved or agent_props is None:
    return {
      "status": "indeterminate",
      "input_digest": input_digest,
      "violations": violations,
      "unresolved": unresolved,
      "metrics": {},
      "provenance": provenance,
    }

  assert volume_m3 is not None
  assert temp_c is not None
  assert design_conc_pct is not None
  assert installed_mass_kg is not None
  assert discharge_time_s is not None
  assert provided_vent_m2 is not None
  assert ka is not None
  assert loss_factor is not None
  assert max_discharge_s is not None
  assert delta_p_max is not None
  assert vent_cd is not None
  assert peak_flow_factor is not None
  assert ext_conc_pct is not None
  assert safety_factor is not None

  k1 = float(agent_props["k1_m3_kg"])
  k2 = float(agent_props["k2_m3_kg_c"])
  molar_mass = float(agent_props["molar_mass_g_mol"])
  noael_pct = float(agent_props["noael_pct"])
  loael_pct = float(agent_props["loael_pct"])

  # Specific vapor volume s = k1 + k2 * T (m^3/kg)
  specific_volume_s = k1 + k2 * temp_c
  if specific_volume_s <= 0.0:
    unresolved.append(
      {
        "reason": "non-physical-state",
        "target": f"{target}.ambient_temp_c",
        "message": f"Computed specific vapor volume s={specific_volume_s:.6f} m^3/kg <= 0.",
      }
    )
    return {
      "status": "indeterminate",
      "input_digest": input_digest,
      "violations": violations,
      "unresolved": unresolved,
      "metrics": {},
      "provenance": provenance,
    }

  # 1. Design concentration check: C_d >= C_ext * SF
  required_design_conc_pct = ext_conc_pct * safety_factor
  if design_conc_pct + 1e-9 < required_design_conc_pct:
    _add_violation(
      violations,
      "FIRE-GAS-CONC",
      "FIRE",
      target,
      f"Design concentration {design_conc_pct:.2f}% is below required C_ext*SF = {required_design_conc_pct:.2f}% "
      f"(C_ext={ext_conc_pct:.2f}%, SF={safety_factor:.2f}).",
    )

  # 2. Toxicology check: occupied <= NOAEL, unoccupied <= LOAEL
  tox_limit_pct = noael_pct if occupied else loael_pct
  tox_label = "NOAEL" if occupied else "LOAEL"
  if design_conc_pct - 1e-9 > tox_limit_pct:
    _add_violation(
      violations,
      "FIRE-GAS-NOAEL",
      "FIRE",
      target,
      f"Design concentration {design_conc_pct:.2f}% exceeds {tox_label} ({tox_limit_pct:.2f}%) for "
      f"{'occupied' if occupied else 'unoccupied'} space using {agent}.",
    )

  # 3. Minimum agent mass W = (V / s) * (C / (100 - C)) * K_a * loss_factor
  base_agent_mass_kg = (volume_m3 / specific_volume_s) * (design_conc_pct / (100.0 - design_conc_pct)) * ka
  min_agent_mass_kg = base_agent_mass_kg * loss_factor
  if installed_mass_kg + 1e-9 < min_agent_mass_kg:
    _add_violation(
      violations,
      "FIRE-GAS-MASS",
      "FIRE",
      target,
      f"Installed agent mass {installed_mass_kg:.2f} kg is below required minimum {min_agent_mass_kg:.2f} kg "
      f"(V={volume_m3:.1f} m^3, s={specific_volume_s:.5f} m^3/kg, K_a={ka:.4f}, loss_factor={loss_factor:.2f}).",
    )

  # 4. Discharge time check <= max_discharge_time_s (10 s)
  if discharge_time_s - 1e-9 > max_discharge_s:
    _add_violation(
      violations,
      "FIRE-GAS-DISCHARGE",
      "FIRE",
      target,
      f"Discharge time {discharge_time_s:.2f} s exceeds maximum allowable {max_discharge_s:.2f} s.",
    )

  # 5. Pressure-relief vent area: A_vent = Q_v / (C_d * sqrt(2 * delta_P_max / rho))
  if peak_mass_flow is None:
    peak_mass_flow = (installed_mass_kg / discharge_time_s) * peak_flow_factor
  if air_density is None:
    air_density = 1.204 * ka * (293.15 / (temp_c + 273.15))

  peak_volumetric_flow_m3_s = peak_mass_flow * specific_volume_s
  orifice_velocity_m_s = math.sqrt((2.0 * delta_p_max) / air_density)
  required_vent_area_m2 = peak_volumetric_flow_m3_s / (vent_cd * orifice_velocity_m_s)

  if provided_vent_m2 + 1e-9 < required_vent_area_m2:
    _add_violation(
      violations,
      "FIRE-GAS-VENT",
      "FIRE",
      target,
      f"Provided pressure-relief vent area {provided_vent_m2:.4f} m^2 is below required {required_vent_area_m2:.4f} m^2 "
      f"(Q_v={peak_volumetric_flow_m3_s:.3f} m^3/s, dP_max={delta_p_max:.0f} Pa, C_d={vent_cd:.2f}).",
    )

  status = "fail" if violations else "pass"
  return {
    "status": status,
    "input_digest": input_digest,
    "violations": violations,
    "unresolved": unresolved,
    "metrics": {
      "agent": agent,
      "molar_mass_g_mol": molar_mass,
      "specific_vapor_volume_m3_kg": round(specific_volume_s, 6),
      "altitude_correction_factor": round(ka, 5),
      "required_design_conc_pct": round(required_design_conc_pct, 4),
      "design_conc_pct": round(design_conc_pct, 4),
      "noael_pct": noael_pct,
      "loael_pct": loael_pct,
      "toxicology_limit_pct": tox_limit_pct,
      "base_agent_mass_kg": round(base_agent_mass_kg, 3),
      "min_agent_mass_kg": round(min_agent_mass_kg, 3),
      "installed_agent_mass_kg": round(installed_mass_kg, 3),
      "agent_mass_margin_pct": round(((installed_mass_kg - min_agent_mass_kg) / min_agent_mass_kg) * 100.0, 2),
      "discharge_time_s": round(discharge_time_s, 3),
      "max_discharge_time_s": round(max_discharge_s, 3),
      "peak_mass_flow_kg_s": round(peak_mass_flow, 3),
      "peak_volumetric_flow_m3_s": round(peak_volumetric_flow_m3_s, 4),
      "air_density_kg_m3": round(air_density, 4),
      "required_vent_area_m2": round(required_vent_area_m2, 5),
      "provided_vent_area_m2": round(provided_vent_m2, 5),
    },
    "provenance": provenance,
  }


def evaluate_spd_coordination(spec: SpdCoordinationSpec | dict[str, Any]) -> dict[str, Any]:
  """Evaluate multi-stage SPD surge rating, inductive decoupling, and U_p margin (GB 50057 / IEC 62305-4)."""
  data = _to_mapping(spec)
  if data is None:
    return {
      "status": "indeterminate",
      "input_digest": canonical_digest({"spd_coordination": None}),
      "violations": [],
      "unresolved": [
        {
          "reason": "missing-spec",
          "target": "spd_coordination",
          "message": "spd_coordination specification must be a dict or SpdCoordinationSpec.",
        }
      ],
      "metrics": {},
      "provenance": {
        "solver": "texsys_fire_protection.fire_lightning_domain.evaluate_spd_coordination",
        "version": SOLVER_VERSION,
        "standards": ["GB 50057", "IEC 62305-4"],
      },
    }

  input_digest = canonical_digest(data)
  violations: list[dict[str, Any]] = []
  unresolved: list[dict[str, Any]] = []
  provenance = {
    "solver": "texsys_fire_protection.fire_lightning_domain.evaluate_spd_coordination",
    "version": SOLVER_VERSION,
    "standards": ["GB 50057", "IEC 62305-4"],
    "input_digest": input_digest,
  }

  lpl_raw = data.get("lpl")
  lpl = str(lpl_raw).strip().upper() if isinstance(lpl_raw, str) else ""
  if lpl not in LPL_SPD_MINIMUMS:
    unresolved.append(
      {
        "reason": "unsupported-lpl",
        "target": "spd_coordination.lpl",
        "message": f"lpl must be one of {sorted(LPL_SPD_MINIMUMS)} (got {lpl_raw!r}).",
      }
    )

  up_margin_factor = _req_num(
    data,
    "up_margin_factor",
    "spd_coordination",
    unresolved,
    positive=True,
    max_val=1.0,
    default=0.8,
  )
  cable_inductance = _req_num(
    data,
    "cable_inductance_uh_per_m",
    "spd_coordination",
    unresolved,
    positive=True,
    default=1.0,
  )

  raw_stages = data.get("stages")
  if not isinstance(raw_stages, (list, tuple)) or len(raw_stages) == 0:
    unresolved.append(
      {
        "reason": "missing-stages",
        "target": "spd_coordination.stages",
        "message": "spd_coordination.stages must be a non-empty list of SPD stages.",
      }
    )
    return {
      "status": "indeterminate",
      "input_digest": input_digest,
      "violations": violations,
      "unresolved": unresolved,
      "metrics": {},
      "provenance": provenance,
    }

  parsed_stages: list[dict[str, Any]] = []
  for idx, row in enumerate(raw_stages):
    sdict = _to_mapping(row)
    if sdict is None:
      unresolved.append(
        {
          "reason": "invalid-stage",
          "target": f"spd_coordination.stages[{idx}]",
          "message": "Each SPD stage must be a dict or SpdStageSpec.",
        }
      )
      continue
    stage_id = str(sdict.get("stage_id") or f"stage-{idx + 1}")
    starget = f"spd_coordination.stages[{stage_id}]"
    spd_type = str(sdict.get("spd_type") or "").strip().upper()
    if spd_type not in {"T1", "T2", "T3"}:
      unresolved.append(
        {
          "reason": "unsupported-spd-type",
          "target": f"{starget}.spd_type",
          "message": f"spd_type must be 'T1', 'T2', or 'T3' (got {sdict.get('spd_type')!r}).",
        }
      )
      continue

    up_kv = _req_num(sdict, "up_kv", starget, unresolved, positive=True)
    uw_kv = _req_num(sdict, "equipment_uw_kv", starget, unresolved, positive=True)
    lead_length_m = _req_num(sdict, "lead_length_m", starget, unresolved, nonneg=True, default=0.5)
    lead_drop_kv_per_m = _req_num(sdict, "lead_drop_kv_per_m", starget, unresolved, nonneg=True, default=1.0)
    delta_u_lead_kv = None
    if sdict.get("delta_u_lead_kv") is not None:
      delta_u_lead_kv = _req_num(sdict, "delta_u_lead_kv", starget, unresolved, nonneg=True)
    decouple_uh = _req_num(sdict, "decoupling_inductor_uh", starget, unresolved, nonneg=True, default=0.0)

    i_imp_ka = None
    i_max_ka = None
    i_n_ka = None
    if spd_type == "T1":
      i_imp_ka = _req_num(sdict, "i_imp_ka", starget, unresolved, positive=True)
    else:
      i_max_ka = _req_num(sdict, "i_max_ka", starget, unresolved, positive=True)
      if sdict.get("i_n_ka") is not None:
        i_n_ka = _req_num(sdict, "i_n_ka", starget, unresolved, positive=True)

    cable_to_next_m = None
    if idx < len(raw_stages) - 1:
      cable_to_next_m = _req_num(sdict, "cable_to_next_m", starget, unresolved, nonneg=True)

    parsed_stages.append(
      {
        "stage_id": stage_id,
        "spd_type": spd_type,
        "location": str(sdict.get("location") or stage_id),
        "up_kv": up_kv,
        "equipment_uw_kv": uw_kv,
        "lead_length_m": lead_length_m,
        "lead_drop_kv_per_m": lead_drop_kv_per_m,
        "delta_u_lead_kv": delta_u_lead_kv,
        "i_imp_ka": i_imp_ka,
        "i_max_ka": i_max_ka,
        "i_n_ka": i_n_ka,
        "cable_to_next_m": cable_to_next_m,
        "decoupling_inductor_uh": decouple_uh,
      }
    )

  if unresolved:
    return {
      "status": "indeterminate",
      "input_digest": input_digest,
      "violations": violations,
      "unresolved": unresolved,
      "metrics": {},
      "provenance": provenance,
    }

  assert up_margin_factor is not None
  assert cable_inductance is not None
  lpl_reqs = LPL_SPD_MINIMUMS[lpl]

  stage_reports: list[dict[str, Any]] = []
  link_reports: list[dict[str, Any]] = []

  for st in parsed_stages:
    sid = st["stage_id"]
    stype = st["spd_type"]
    starget = f"spd[{sid}]"
    reqs = lpl_reqs[stype]

    # 1. Surge current rating check
    if stype == "T1":
      min_i_imp = reqs["min_i_imp_ka"]
      if st["i_imp_ka"] + 1e-9 < min_i_imp:
        _add_violation(
          violations,
          "LGT-SPD-RATING",
          "LIGHTNING",
          starget,
          f"Stage {sid} (T1) I_imp={st['i_imp_ka']:.2f} kA (10/350 us) is below LPL {lpl} minimum {min_i_imp:.2f} kA.",
        )
    else:
      min_i_max = reqs["min_i_max_ka"]
      min_i_n = reqs["min_i_n_ka"]
      if st["i_max_ka"] + 1e-9 < min_i_max:
        _add_violation(
          violations,
          "LGT-SPD-RATING",
          "LIGHTNING",
          starget,
          f"Stage {sid} ({stype}) I_max={st['i_max_ka']:.2f} kA (8/20 us) is below LPL {lpl} minimum {min_i_max:.2f} kA.",
        )
      if st["i_n_ka"] is not None and st["i_n_ka"] + 1e-9 < min_i_n:
        _add_violation(
          violations,
          "LGT-SPD-RATING",
          "LIGHTNING",
          starget,
          f"Stage {sid} ({stype}) I_n={st['i_n_ka']:.2f} kA (8/20 us) is below LPL {lpl} minimum {min_i_n:.2f} kA.",
        )

    # 2. Effective voltage protection level U_p,eff = U_p + delta_U_lead <= 0.8 * U_w
    delta_u = st["delta_u_lead_kv"]
    if delta_u is None:
      delta_u = st["lead_length_m"] * st["lead_drop_kv_per_m"]
    up_eff_kv = st["up_kv"] + delta_u
    allowable_up_kv = up_margin_factor * st["equipment_uw_kv"]
    if up_eff_kv - 1e-9 > allowable_up_kv:
      _add_violation(
        violations,
        "LGT-SPD-UP-MARGIN",
        "LIGHTNING",
        starget,
        f"Stage {sid} ({stype}) U_p,eff={up_eff_kv:.3f} kV (U_p={st['up_kv']:.3f} + dU_lead={delta_u:.3f}) "
        f"exceeds {up_margin_factor:.2f}*U_w={allowable_up_kv:.3f} kV (U_w={st['equipment_uw_kv']:.3f} kV).",
      )

    stage_reports.append(
      {
        "stage_id": sid,
        "spd_type": stype,
        "location": st["location"],
        "i_imp_ka": st["i_imp_ka"],
        "i_max_ka": st["i_max_ka"],
        "i_n_ka": st["i_n_ka"],
        "up_kv": round(st["up_kv"], 4),
        "delta_u_lead_kv": round(delta_u, 4),
        "up_eff_kv": round(up_eff_kv, 4),
        "equipment_uw_kv": round(st["equipment_uw_kv"], 4),
        "allowable_up_kv": round(allowable_up_kv, 4),
      }
    )

  # 3. Inter-stage inductive decoupling check
  for idx in range(len(parsed_stages) - 1):
    upstream = parsed_stages[idx]
    downstream = parsed_stages[idx + 1]
    pair_types = (upstream["spd_type"], downstream["spd_type"])
    min_cable_m = INTERSTAGE_MIN_DECOUPLE_M.get(pair_types, 5.0)
    min_inductance_uh = min_cable_m * cable_inductance
    cable_m = float(upstream["cable_to_next_m"])
    decouple_uh = float(upstream["decoupling_inductor_uh"])
    eff_inductance_uh = cable_m * cable_inductance + decouple_uh
    link_id = f"{upstream['stage_id']}->{downstream['stage_id']}"

    if eff_inductance_uh + 1e-9 < min_inductance_uh:
      _add_violation(
        violations,
        "LGT-SPD-DECOUPLE",
        "LIGHTNING",
        f"spd_link[{link_id}]",
        f"Inter-stage decoupling {link_id} ({pair_types[0]}->{pair_types[1]}) effective inductance "
        f"{eff_inductance_uh:.2f} uH (cable={cable_m:.2f} m, inductor={decouple_uh:.2f} uH) "
        f"is below required minimum {min_inductance_uh:.2f} uH ({min_cable_m:.1f} m equivalent).",
      )

    link_reports.append(
      {
        "link": link_id,
        "pair_types": f"{pair_types[0]}->{pair_types[1]}",
        "cable_length_m": round(cable_m, 3),
        "decoupling_inductor_uh": round(decouple_uh, 3),
        "effective_inductance_uh": round(eff_inductance_uh, 3),
        "required_min_inductance_uh": round(min_inductance_uh, 3),
      }
    )

  status = "fail" if violations else "pass"
  return {
    "status": status,
    "input_digest": input_digest,
    "violations": violations,
    "unresolved": unresolved,
    "metrics": {
      "lpl": lpl,
      "stage_count": len(stage_reports),
      "stages": stage_reports,
      "interstage_links": link_reports,
    },
    "provenance": provenance,
  }


def evaluate_grounding_grid(spec: GroundingGridSpec | dict[str, Any]) -> dict[str, Any]:
  """Evaluate equipotential grounding grid R_g, GPR, touch & step voltage per IEEE Std 80 / GB/T 50065."""
  data = _to_mapping(spec)
  if data is None:
    return {
      "status": "indeterminate",
      "input_digest": canonical_digest({"grounding_grid": None}),
      "violations": [],
      "unresolved": [
        {
          "reason": "missing-spec",
          "target": "grounding_grid",
          "message": "grounding_grid specification must be a dict or GroundingGridSpec.",
        }
      ],
      "metrics": {},
      "provenance": {
        "solver": "texsys_fire_protection.fire_lightning_domain.evaluate_grounding_grid",
        "version": SOLVER_VERSION,
        "standards": ["IEEE Std 80", "GB/T 50065"],
      },
    }

  input_digest = canonical_digest(data)
  violations: list[dict[str, Any]] = []
  unresolved: list[dict[str, Any]] = []
  grid_id = str(data.get("grid_id") or "main-grounding-grid")
  target = f"grounding_grid[{grid_id}]"
  provenance = {
    "solver": "texsys_fire_protection.fire_lightning_domain.evaluate_grounding_grid",
    "version": SOLVER_VERSION,
    "standards": ["IEEE Std 80", "GB/T 50065"],
    "input_digest": input_digest,
  }

  rho = _req_num(data, "soil_resistivity_ohm_m", target, unresolved, positive=True)
  rho_s = _req_num(data, "surface_resistivity_ohm_m", target, unresolved, positive=True)
  h_s = _req_num(data, "surface_layer_thickness_m", target, unresolved, nonneg=True)
  lx = _req_num(data, "grid_length_x_m", target, unresolved, positive=True)
  ly = _req_num(data, "grid_length_y_m", target, unresolved, positive=True)
  spacing_d = _req_num(data, "mesh_spacing_m", target, unresolved, positive=True)
  depth_h = _req_num(data, "grid_depth_m", target, unresolved, positive=True, min_val=0.25, max_val=2.5)
  diam_d = _req_num(data, "conductor_diameter_m", target, unresolved, positive=True, max_val=0.25)
  fault_i_g = _req_num(data, "grid_fault_current_a", target, unresolved, positive=True)
  fault_t_f = _req_num(data, "fault_duration_s", target, unresolved, positive=True)
  max_rg = _req_num(data, "max_grid_resistance_ohm", target, unresolved, positive=True, default=1.0)

  num_rods_raw = data.get("num_ground_rods", 0)
  if type(num_rods_raw) is not int or num_rods_raw < 0:
    unresolved.append(
      {
        "reason": "out-of-bounds",
        "target": f"{target}.num_ground_rods",
        "message": f"{target}.num_ground_rods must be a non-negative integer (got {num_rods_raw!r}).",
      }
    )
    num_rods = 0
  else:
    num_rods = num_rods_raw

  rod_len = _req_num(data, "ground_rod_length_m", target, unresolved, nonneg=True, default=0.0)
  if num_rods > 0 and rod_len is not None and rod_len <= 0.0:
    unresolved.append(
      {
        "reason": "out-of-bounds",
        "target": f"{target}.ground_rod_length_m",
        "message": f"{target}.ground_rod_length_m must be > 0 when num_ground_rods > 0.",
      }
    )

  body_weight_raw = data.get("body_weight_kg", 50)
  if type(body_weight_raw) is not int or body_weight_raw not in BODY_WEIGHT_K:
    unresolved.append(
      {
        "reason": "unsupported-body-weight",
        "target": f"{target}.body_weight_kg",
        "message": f"{target}.body_weight_kg must be 50 or 70 (got {body_weight_raw!r}).",
      }
    )
    k_body = 0.116
  else:
    k_body = BODY_WEIGHT_K[body_weight_raw]

  explicit_lc = None
  if data.get("total_conductor_length_m") is not None:
    explicit_lc = _req_num(data, "total_conductor_length_m", target, unresolved, positive=True)

  if unresolved:
    return {
      "status": "indeterminate",
      "input_digest": input_digest,
      "violations": violations,
      "unresolved": unresolved,
      "metrics": {},
      "provenance": provenance,
    }

  assert rho is not None
  assert rho_s is not None
  assert h_s is not None
  assert lx is not None
  assert ly is not None
  assert spacing_d is not None
  assert depth_h is not None
  assert diam_d is not None
  assert fault_i_g is not None
  assert fault_t_f is not None
  assert max_rg is not None
  assert rod_len is not None

  if spacing_d > max(lx, ly):
    unresolved.append(
      {
        "reason": "out-of-bounds",
        "target": f"{target}.mesh_spacing_m",
        "message": f"mesh_spacing_m ({spacing_d}) cannot exceed max grid dimension ({max(lx, ly)}).",
      }
    )
    return {
      "status": "indeterminate",
      "input_digest": input_digest,
      "violations": violations,
      "unresolved": unresolved,
      "metrics": {},
      "provenance": provenance,
    }

  area = lx * ly
  perimeter = 2.0 * (lx + ly)
  n_x = max(2, round(lx / spacing_d) + 1)
  n_y = max(2, round(ly / spacing_d) + 1)
  l_c = explicit_lc if explicit_lc is not None else (n_x * ly + n_y * lx)
  l_r_total = float(num_rods) * rod_len
  l_t = l_c + l_r_total

  # 1. Sverak formula for grid resistance R_g (IEEE Std 80 Eq. 57)
  r_g = rho * (
    (1.0 / l_t)
    + (1.0 / math.sqrt(20.0 * area)) * (1.0 + 1.0 / (1.0 + depth_h * math.sqrt(20.0 / area)))
  )
  gpr_v = fault_i_g * r_g

  if r_g - 1e-9 > max_rg:
    _add_violation(
      violations,
      "GND-GRID-RG",
      "GROUNDING",
      target,
      f"Grid resistance R_g={r_g:.4f} ohm exceeds maximum allowable {max_rg:.4f} ohm "
      f"(rho={rho:.1f} ohm*m, A={area:.1f} m^2, L_T={l_t:.1f} m).",
    )

  # 2. Surface layer derating factor C_s (IEEE Std 80 Eq. 27)
  if h_s == 0.0:
    c_s = 1.0
    eff_rho_s = rho
  else:
    c_s = 1.0 - (0.09 * (1.0 - rho / rho_s)) / (2.0 * h_s + 0.09)
    eff_rho_s = rho_s

  # 3. Allowable touch & step voltages (IEEE Std 80 Eq. 29-34)
  sqrt_tf = math.sqrt(fault_t_f)
  e_touch_allow_v = (1000.0 + 1.5 * c_s * eff_rho_s) * (k_body / sqrt_tf)
  e_step_allow_v = (1000.0 + 6.0 * c_s * eff_rho_s) * (k_body / sqrt_tf)

  # 4. IEEE Std 80 geometric factors K_m, K_s, K_i, L_M, L_S
  n_a = (2.0 * l_c) / perimeter
  n_b = math.sqrt(perimeter / (4.0 * math.sqrt(area)))
  n_eq = max(2.0, n_a * n_b)

  k_h = math.sqrt(1.0 + depth_h)  # h_0 = 1.0 m
  k_ii = 1.0 if l_r_total > 0.0 else (1.0 / ((2.0 * n_eq) ** (2.0 / n_eq)))

  km_inner = (spacing_d**2) / (16.0 * depth_h * diam_d) + ((spacing_d + 2.0 * depth_h) ** 2) / (8.0 * spacing_d * diam_d) - (depth_h / (4.0 * diam_d))
  if km_inner <= 0.0:
    unresolved.append(
      {
        "reason": "non-physical-geometry",
        "target": target,
        "message": f"IEEE 80 K_m logarithm argument is non-positive ({km_inner:.6f}).",
      }
    )
    return {
      "status": "indeterminate",
      "input_digest": input_digest,
      "violations": violations,
      "unresolved": unresolved,
      "metrics": {},
      "provenance": provenance,
    }

  k_m = (1.0 / (2.0 * math.pi)) * (
    math.log(km_inner) + (k_ii / k_h) * math.log(8.0 / (math.pi * (2.0 * n_eq - 1.0)))
  )
  k_s = (1.0 / math.pi) * (
    (1.0 / (2.0 * depth_h))
    + (1.0 / (spacing_d + depth_h))
    + (1.0 / spacing_d) * (1.0 - (0.5 ** (n_eq - 2.0)))
  )
  k_i = 0.644 + 0.148 * n_eq

  if l_r_total > 0.0:
    l_m = l_c + (1.55 + 1.22 * (rod_len / math.hypot(lx, ly))) * l_r_total
  else:
    l_m = l_c
  l_s = 0.75 * l_c + 0.85 * l_r_total

  e_m_v = (rho * k_m * k_i * fault_i_g) / l_m
  e_s_v = (rho * k_s * k_i * fault_i_g) / l_s

  if e_m_v - 1e-9 > e_touch_allow_v:
    _add_violation(
      violations,
      "GND-TOUCH-VOLTAGE",
      "GROUNDING",
      target,
      f"Calculated mesh (touch) voltage E_m={e_m_v:.2f} V exceeds allowable E_touch={e_touch_allow_v:.2f} V "
      f"(body={body_weight_raw} kg, t_f={fault_t_f:.2f} s).",
    )

  if e_s_v - 1e-9 > e_step_allow_v:
    _add_violation(
      violations,
      "GND-STEP-VOLTAGE",
      "GROUNDING",
      target,
      f"Calculated step voltage E_s={e_s_v:.2f} V exceeds allowable E_step={e_step_allow_v:.2f} V "
      f"(body={body_weight_raw} kg, t_f={fault_t_f:.2f} s).",
    )

  status = "fail" if violations else "pass"
  return {
    "status": status,
    "input_digest": input_digest,
    "violations": violations,
    "unresolved": unresolved,
    "metrics": {
      "grid_area_m2": round(area, 2),
      "grid_perimeter_m": round(perimeter, 2),
      "horizontal_conductor_length_m": round(l_c, 2),
      "total_rod_length_m": round(l_r_total, 2),
      "total_buried_length_m": round(l_t, 2),
      "grid_resistance_ohm": round(r_g, 5),
      "max_grid_resistance_ohm": round(max_rg, 5),
      "gpr_v": round(gpr_v, 2),
      "surface_derating_cs": round(c_s, 5),
      "n_equivalent": round(n_eq, 4),
      "k_m": round(k_m, 5),
      "k_s": round(k_s, 5),
      "k_i": round(k_i, 5),
      "l_m_m": round(l_m, 2),
      "l_s_m": round(l_s, 2),
      "allowable_touch_voltage_v": round(e_touch_allow_v, 2),
      "calculated_mesh_voltage_v": round(e_m_v, 2),
      "allowable_step_voltage_v": round(e_step_allow_v, 2),
      "calculated_step_voltage_v": round(e_s_v, 2),
      "body_weight_kg": body_weight_raw,
    },
    "provenance": provenance,
  }


def evaluate_fire_lightning_study(
  study: dict[str, Any],
  *,
  project_name: str | None = None,
) -> dict[str, Any]:
  """Evaluate integrated fire suppression, lightning SPD coordination, and grounding grid study."""
  if not isinstance(study, dict):
    return {
      "schema_version": 1,
      "domain": "fire-lightning",
      "project_name": project_name or "unnamed",
      "status": "indeterminate",
      "engineering_gate_status": "indeterminate",
      "input_digest": canonical_digest({"study": None}),
      "violations": [],
      "unresolved": [
        {
          "reason": "invalid-study",
          "target": "study",
          "message": "Fire-lightning study must be a JSON object.",
        }
      ],
      "checks": {},
      "summary": {"violation_count": 0, "unresolved_count": 1},
    }

  input_digest = canonical_digest(study)
  resolved_name = project_name or str(study.get("project_name") or "unnamed")

  gas_res = evaluate_gas_suppression(study.get("gas_suppression"))
  spd_res = evaluate_spd_coordination(study.get("spd_coordination"))
  gnd_res = evaluate_grounding_grid(study.get("grounding_grid"))

  checks = {
    "gas_suppression": gas_res,
    "spd_coordination": spd_res,
    "grounding_grid": gnd_res,
  }

  violations: list[dict[str, Any]] = []
  unresolved: list[dict[str, Any]] = []
  for res in checks.values():
    violations.extend(res.get("violations", []))
    unresolved.extend(res.get("unresolved", []))

  sub_statuses = [res["status"] for res in checks.values()]
  if any(s == "indeterminate" for s in sub_statuses) or unresolved:
    overall = "indeterminate"
  elif any(s == "fail" for s in sub_statuses) or violations:
    overall = "fail"
  else:
    overall = "pass"

  return {
    "schema_version": 1,
    "domain": "fire-lightning",
    "project_name": resolved_name,
    "status": overall,
    "engineering_gate_status": overall,
    "input_digest": input_digest,
    "violations": violations,
    "unresolved": unresolved,
    "checks": checks,
    "summary": {
      "gas_suppression_status": gas_res["status"],
      "spd_coordination_status": spd_res["status"],
      "grounding_grid_status": gnd_res["status"],
      "violation_count": len(violations),
      "unresolved_count": len(unresolved),
    },
    "provenance": {
      "solver": "texsys_fire_protection.fire_lightning_domain",
      "version": SOLVER_VERSION,
      "standards": ["NFPA 2001", "GB 50370", "GB 50057", "IEC 62305-4", "IEEE Std 80", "GB/T 50065"],
      "input_digest": input_digest,
    },
  }


def evaluate_fire_lightning_project(
  project_dir: Path | str,
  *,
  study_file: str | None = None,
) -> dict[str, Any]:
  """Load fire_lightning.json (or src/fire_lightning.json) from a project directory and evaluate it."""
  root = Path(project_dir).expanduser().resolve()

  candidate_paths: list[Path]
  if study_file is not None:
    candidate_paths = [root / study_file]
  else:
    candidate_paths = [root / "src" / "fire_lightning.json", root / "fire_lightning.json"]

  study_path = next((p for p in candidate_paths if p.is_file()), None)
  if study_path is None:
    searched = [p.relative_to(root).as_posix() for p in candidate_paths]
    return {
      "schema_version": 1,
      "domain": "fire-lightning",
      "project_name": root.name,
      "study_file": study_file or "src/fire_lightning.json",
      "status": "indeterminate",
      "engineering_gate_status": "indeterminate",
      "input_digest": canonical_digest({"missing": searched}),
      "violations": [],
      "unresolved": [
        {
          "reason": "missing-study-file",
          "target": searched[0],
          "message": f"Fire-lightning study file not found (searched: {', '.join(searched)}).",
        }
      ],
      "checks": {},
      "summary": {"violation_count": 0, "unresolved_count": 1},
      "provenance": {
        "solver": "texsys_fire_protection.fire_lightning_domain",
        "version": SOLVER_VERSION,
      },
    }

  try:
    study = json.loads(study_path.read_text(encoding="utf-8"))
  except (OSError, json.JSONDecodeError) as exc:
    rel = study_path.relative_to(root).as_posix()
    return {
      "schema_version": 1,
      "domain": "fire-lightning",
      "project_name": root.name,
      "study_file": rel,
      "status": "indeterminate",
      "engineering_gate_status": "indeterminate",
      "input_digest": canonical_digest({"error": str(exc)}),
      "violations": [],
      "unresolved": [
        {
          "reason": "invalid-json",
          "target": rel,
          "message": f"Failed to parse {rel}: {exc}",
        }
      ],
      "checks": {},
      "summary": {"violation_count": 0, "unresolved_count": 1},
      "provenance": {
        "solver": "texsys_fire_protection.fire_lightning_domain",
        "version": SOLVER_VERSION,
      },
    }

  report = evaluate_fire_lightning_study(study, project_name=str(study.get("project_name") or root.name))
  report["study_file"] = study_path.relative_to(root).as_posix()
  return report


def get_fire_lightning_provider() -> Any:
  """Return the Fire Suppression, Lightning SPD & Grounding Grid domain capability provider."""
  return make_provider_namespace(
    evaluate_gas_suppression=evaluate_gas_suppression,
    evaluate_spd_coordination=evaluate_spd_coordination,
    evaluate_grounding_grid=evaluate_grounding_grid,
    evaluate_fire_lightning_study=evaluate_fire_lightning_study,
    evaluate_fire_lightning_project=evaluate_fire_lightning_project,
  )
