"""Seismic, 3g Transport Shock, Vibration/Acoustic NVH, and NGSolve 3D Solid Elasticity L3 FEM.

First-principles structural dynamics, transport shock, NVH acoustic/isolation checks,
and 3D quadratic solid elasticity FEM on an ISO 1161 corner casting powered by NGSolve.
"""

from __future__ import annotations

import hashlib
import json
import math
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from texsys.providers import make_provider_namespace

G_STD = 9.80665

# GB 50011-2010 Table 5.1.4-1 horizontal seismic influence coefficient alpha_max
GB50011_ALPHA_MAX: dict[float, dict[str, float]] = {
  6.0: {"frequent": 0.04, "basic": 0.12, "rare": 0.28},
  7.0: {"frequent": 0.08, "basic": 0.23, "rare": 0.50},
  7.5: {"frequent": 0.12, "basic": 0.34, "rare": 0.72},
  8.0: {"frequent": 0.16, "basic": 0.45, "rare": 0.90},
  8.5: {"frequent": 0.24, "basic": 0.68, "rare": 1.20},
  9.0: {"frequent": 0.32, "basic": 0.90, "rare": 1.40},
}

# GB 12348-2008 emission standard for industrial enterprises at boundary [dB(A)]
GB12348_LIMITS_DBA: dict[int, dict[str, float]] = {
  1: {"day": 55.0, "night": 45.0},
  2: {"day": 60.0, "night": 50.0},
  3: {"day": 65.0, "night": 55.0},
  4: {"day": 70.0, "night": 55.0},
}


def solver_available() -> bool:
  """Return True when NGSolve + Netgen OCC backend is importable."""
  try:
    import netgen.occ  # noqa: F401
    import ngsolve  # noqa: F401

    return True
  except Exception:
    return False


def solver_version() -> str | None:
  """Return installed NGSolve version string if available."""
  try:
    import ngsolve

    return str(getattr(ngsolve, "__version__", "unknown"))
  except Exception:
    return None


def _canonical_digest(payload: Any) -> str:
  """Deterministic SHA-256 hex digest over canonical JSON serialization."""
  encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
  return hashlib.sha256(encoded).hexdigest()


def _is_finite_number(value: Any) -> bool:
  return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _require_positive(
  params: dict[str, Any],
  key: str,
  diagnostics: list[dict[str, str]],
  *,
  default: float | None = None,
) -> float | None:
  val = params.get(key, default)
  if val is None:
    diagnostics.append({"code": "MISSING_INPUT", "field": key, "message": f"Required parameter '{key}' is missing."})
    return None
  if not _is_finite_number(val) or float(val) <= 0.0:
    diagnostics.append(
      {"code": "OUT_OF_BOUNDS", "field": key, "message": f"Parameter '{key}' must be finite and > 0 (got {val!r})."}
    )
    return None
  return float(val)


def _require_non_negative(
  params: dict[str, Any],
  key: str,
  diagnostics: list[dict[str, str]],
  *,
  default: float | None = None,
) -> float | None:
  val = params.get(key, default)
  if val is None:
    diagnostics.append({"code": "MISSING_INPUT", "field": key, "message": f"Required parameter '{key}' is missing."})
    return None
  if not _is_finite_number(val) or float(val) < 0.0:
    diagnostics.append(
      {"code": "OUT_OF_BOUNDS", "field": key, "message": f"Parameter '{key}' must be finite and >= 0 (got {val!r})."}
    )
    return None
  return float(val)


def _indeterminate_result(
  *,
  domain: str,
  standards: list[str],
  input_digest: str,
  diagnostics: list[dict[str, str]],
) -> dict[str, Any]:
  return {
    "status": "indeterminate",
    "domain": domain,
    "standards": standards,
    "input_digest": input_digest,
    "metrics": {},
    "rules": [],
    "violations": [],
    "diagnostics": diagnostics,
  }


def _make_rule(
  rule_id: str,
  domain: str,
  passed: bool,
  *,
  demand: float,
  capacity: float,
  unit: str,
  message: str,
) -> dict[str, Any]:
  return {
    "rule": rule_id,
    "domain": domain,
    "status": "pass" if passed else "fail",
    "demand": round(demand, 6) if math.isfinite(demand) else None,
    "capacity": round(capacity, 6) if math.isfinite(capacity) else None,
    "unit": unit,
    "message": message,
  }


def check_transport_shock_3g(params: dict[str, Any]) -> dict[str, Any]:
  """3g Transport Shock & Inertial Load Check (ISO 1496 / CSC / IEC 60721-3-2).

  Evaluates longitudinal/transverse/vertical inertial loads, overturning stability,
  tie-down bolt combined von Mises utilization, and ISO 1496 end-frame racking.
  """
  domain = "TRANSPORT-SHOCK-3G"
  standards = ["ISO 1496-1", "CSC", "IEC 60721-3-2"]
  digest = _canonical_digest({"solver": "transport_shock_3g", "params": params})

  if not isinstance(params, dict):
    return _indeterminate_result(
      domain=domain,
      standards=standards,
      input_digest=digest,
      diagnostics=[{"code": "INVALID_INPUT", "field": "params", "message": "Parameters must be a dict."}],
    )

  diagnostics: list[dict[str, str]] = []
  mass_kg = _require_positive(params, "gross_mass_kg", diagnostics)
  cg_height_m = _require_positive(params, "cg_height_m", diagnostics)
  length_m = _require_positive(params, "length_m", diagnostics)
  width_m = _require_positive(params, "width_m", diagnostics)
  ax_g = _require_non_negative(params, "ax_g", diagnostics, default=2.0)
  ay_g = _require_non_negative(params, "ay_g", diagnostics, default=1.0)
  az_g = _require_non_negative(params, "az_g", diagnostics, default=3.0)
  az_uplift_g = _require_non_negative(params, "az_uplift_g", diagnostics, default=0.0)
  bolt_area_mm2 = _require_positive(params, "bolt_stress_area_mm2", diagnostics)
  bolt_fy_mpa = _require_positive(params, "bolt_yield_mpa", diagnostics)
  mu = _require_non_negative(params, "friction_coeff", diagnostics, default=0.25)
  racking_cap_kn = _require_positive(params, "racking_capacity_kn", diagnostics, default=150.0)
  bolt_util_limit = _require_positive(params, "bolt_util_limit", diagnostics, default=0.85)
  overturn_sf_min = _require_positive(params, "overturn_sf_min", diagnostics, default=1.5)

  bolt_count_raw = params.get("bolt_count")
  bolt_count: int | None = None
  if bolt_count_raw is None:
    diagnostics.append(
      {"code": "MISSING_INPUT", "field": "bolt_count", "message": "Required parameter 'bolt_count' is missing."}
    )
  elif isinstance(bolt_count_raw, bool) or not isinstance(bolt_count_raw, int) or bolt_count_raw < 2:
    diagnostics.append(
      {
        "code": "OUT_OF_BOUNDS",
        "field": "bolt_count",
        "message": f"Parameter 'bolt_count' must be an integer >= 2 (got {bolt_count_raw!r}).",
      }
    )
  else:
    bolt_count = bolt_count_raw

  end_frames_raw = params.get("end_frames", 2)
  end_frames: int | None = None
  if isinstance(end_frames_raw, bool) or not isinstance(end_frames_raw, int) or end_frames_raw < 1:
    diagnostics.append(
      {
        "code": "OUT_OF_BOUNDS",
        "field": "end_frames",
        "message": f"Parameter 'end_frames' must be an integer >= 1 (got {end_frames_raw!r}).",
      }
    )
  else:
    end_frames = end_frames_raw

  if bolt_util_limit is not None and bolt_util_limit > 1.0:
    diagnostics.append(
      {
        "code": "OUT_OF_BOUNDS",
        "field": "bolt_util_limit",
        "message": f"Parameter 'bolt_util_limit' must be <= 1.0 (got {bolt_util_limit}).",
      }
    )

  if diagnostics:
    return _indeterminate_result(domain=domain, standards=standards, input_digest=digest, diagnostics=diagnostics)

  assert mass_kg is not None and cg_height_m is not None and length_m is not None and width_m is not None
  assert ax_g is not None and ay_g is not None and az_g is not None and az_uplift_g is not None
  assert bolt_count is not None and bolt_area_mm2 is not None and bolt_fy_mpa is not None
  assert mu is not None and racking_cap_kn is not None and end_frames is not None
  assert bolt_util_limit is not None and overturn_sf_min is not None

  weight_n = mass_kg * G_STD
  fx_n = mass_kg * ax_g * G_STD
  fy_n = mass_kg * ay_g * G_STD
  fz_n = mass_kg * az_g * G_STD
  fh_n = math.hypot(fx_n, fy_n)

  # Overturning moments and anchored/unanchored stability
  mot_x_nm = fx_n * cg_height_m
  mot_y_nm = fy_n * cg_height_m
  mres_grav_x_nm = weight_n * (length_m / 2.0)
  mres_grav_y_nm = weight_n * (width_m / 2.0)

  n_tension_bolts = bolt_count / 2.0
  bolt_yield_force_n = bolt_fy_mpa * bolt_area_mm2  # MPa * mm^2 = N
  mres_anch_x_nm = mres_grav_x_nm + n_tension_bolts * bolt_yield_force_n * length_m
  mres_anch_y_nm = mres_grav_y_nm + n_tension_bolts * bolt_yield_force_n * width_m

  sf_ot_x = (mres_anch_x_nm / mot_x_nm) if mot_x_nm > 0.0 else math.inf
  sf_ot_y = (mres_anch_y_nm / mot_y_nm) if mot_y_nm > 0.0 else math.inf
  sf_ot_min = min(sf_ot_x, sf_ot_y)

  grav_sf_x = (mres_grav_x_nm / mot_x_nm) if mot_x_nm > 0.0 else math.inf
  grav_sf_y = (mres_grav_y_nm / mot_y_nm) if mot_y_nm > 0.0 else math.inf

  # Net uplift tension per tension-side bolt
  tb_x_n = max(0.0, (mot_x_nm - mres_grav_x_nm) / (n_tension_bolts * length_m))
  tb_y_n = max(0.0, (mot_y_nm - mres_grav_y_nm) / (n_tension_bolts * width_m))
  tb_z_n = max(0.0, (az_uplift_g - 1.0) * weight_n / bolt_count)
  bolt_tension_n = max(tb_x_n, tb_y_n) + tb_z_n

  # Net shear per bolt after friction under normal load
  normal_eff_n = weight_n * max(0.0, 1.0 - az_uplift_g)
  friction_n = mu * normal_eff_n
  net_shear_n = max(0.0, fh_n - friction_n)
  bolt_shear_n = net_shear_n / bolt_count

  # Combined von Mises bolt stress and utilization
  sigma_t_mpa = bolt_tension_n / bolt_area_mm2
  tau_b_mpa = bolt_shear_n / bolt_area_mm2
  sigma_vm_mpa = math.hypot(sigma_t_mpa, math.sqrt(3.0) * tau_b_mpa)
  bolt_util = sigma_vm_mpa / bolt_fy_mpa

  # ISO 1496 transverse corner racking per end frame
  racking_force_kn = (fy_n / 1000.0) / end_frames
  racking_util = racking_force_kn / racking_cap_kn

  bolt_ok = bolt_util <= bolt_util_limit
  rack_ok = racking_util <= 1.0
  ot_ok = sf_ot_min >= overturn_sf_min

  rules = [
    _make_rule(
      "SHOCK-3G-BOLT-UTIL",
      domain,
      bolt_ok,
      demand=bolt_util,
      capacity=bolt_util_limit,
      unit="ratio",
      message=(
        f"Tie-down bolt von Mises utilization {bolt_util:.3f} "
        f"({'<=' if bolt_ok else '>'} limit {bolt_util_limit:.2f}); "
        f"sigma_vm={sigma_vm_mpa:.1f} MPa vs fy={bolt_fy_mpa:.1f} MPa."
      ),
    ),
    _make_rule(
      "SHOCK-3G-RACKING",
      domain,
      rack_ok,
      demand=racking_force_kn,
      capacity=racking_cap_kn,
      unit="kN",
      message=(
        f"Transverse racking force {racking_force_kn:.2f} kN/frame "
        f"({'<=' if rack_ok else '>'} ISO 1496 capacity {racking_cap_kn:.1f} kN)."
      ),
    ),
    _make_rule(
      "SHOCK-3G-OVERTURN",
      domain,
      ot_ok,
      demand=overturn_sf_min,
      capacity=sf_ot_min,
      unit="SF",
      message=(
        f"Anchored overturning safety factor {sf_ot_min:.2f} "
        f"({'>=' if ot_ok else '<'} min required {overturn_sf_min:.2f})."
      ),
    ),
  ]
  violations = [r for r in rules if r["status"] == "fail"]

  return {
    "status": "fail" if violations else "pass",
    "domain": domain,
    "standards": standards,
    "input_digest": digest,
    "metrics": {
      "fx_kn": round(fx_n / 1000.0, 3),
      "fy_kn": round(fy_n / 1000.0, 3),
      "fz_kn": round(fz_n / 1000.0, 3),
      "fh_kn": round(fh_n / 1000.0, 3),
      "overturn_moment_x_knm": round(mot_x_nm / 1000.0, 3),
      "overturn_moment_y_knm": round(mot_y_nm / 1000.0, 3),
      "gravity_overturn_sf_x": round(grav_sf_x, 3) if math.isfinite(grav_sf_x) else None,
      "gravity_overturn_sf_y": round(grav_sf_y, 3) if math.isfinite(grav_sf_y) else None,
      "anchored_overturn_sf_min": round(sf_ot_min, 3) if math.isfinite(sf_ot_min) else None,
      "bolt_tension_kn": round(bolt_tension_n / 1000.0, 3),
      "bolt_shear_kn": round(bolt_shear_n / 1000.0, 3),
      "bolt_tensile_stress_mpa": round(sigma_t_mpa, 2),
      "bolt_shear_stress_mpa": round(tau_b_mpa, 2),
      "bolt_von_mises_mpa": round(sigma_vm_mpa, 2),
      "bolt_utilization": round(bolt_util, 4),
      "racking_force_kn": round(racking_force_kn, 3),
      "racking_capacity_kn": round(racking_cap_kn, 3),
      "racking_utilization": round(racking_util, 4),
    },
    "rules": rules,
    "violations": violations,
    "diagnostics": [],
  }


def _gb50011_alpha(t_s: float, alpha_max: float, tg_s: float, zeta: float) -> tuple[float, dict[str, float]]:
  """Compute GB 50011-2010 Section 5.1.5 seismic influence coefficient alpha(T)."""
  gamma = 0.9 + (0.05 - zeta) / (0.3 + 6.0 * zeta)
  eta1 = max(0.0, 0.02 + (0.05 - zeta) / (4.0 + 32.0 * zeta))
  eta2 = max(0.55, 1.0 + (0.05 - zeta) / (0.08 + 1.6 * zeta))

  if t_s < 0.1:
    alpha = (0.45 + (eta2 - 0.45) * (t_s / 0.1)) * alpha_max
    branch = "linear_rise"
  elif t_s <= tg_s:
    alpha = eta2 * alpha_max
    branch = "plateau"
  elif t_s <= 5.0 * tg_s:
    alpha = ((tg_s / t_s) ** gamma) * eta2 * alpha_max
    branch = "power_decay"
  else:
    tail_val = (eta2 * (0.2 ** gamma) - eta1 * (t_s - 5.0 * tg_s)) * alpha_max
    alpha = max(0.2 * eta2 * alpha_max, tail_val)
    branch = "tail_decay"

  return alpha, {"gamma": gamma, "eta1": eta1, "eta2": eta2, "branch": branch}


def check_seismic_response_spectrum(params: dict[str, Any]) -> dict[str, Any]:
  """Seismic Response Spectrum Check (GB 50011-2010 / ASCE 7).

  Computes the 4-branch damped response spectrum alpha(T1), base shear F_Ek,
  overturning moment, elastic inter-story drift ratio, and anchorage utilization.
  """
  domain = "SEISMIC-SPECTRUM"
  standards = ["GB 50011-2010", "ASCE 7-22"]
  digest = _canonical_digest({"solver": "seismic_response_spectrum", "params": params})

  if not isinstance(params, dict):
    return _indeterminate_result(
      domain=domain,
      standards=standards,
      input_digest=digest,
      diagnostics=[{"code": "INVALID_INPUT", "field": "params", "message": "Parameters must be a dict."}],
    )

  diagnostics: list[dict[str, str]] = []
  design_level = str(params.get("design_level", "frequent")).strip().lower()
  if design_level not in {"frequent", "basic", "rare"}:
    diagnostics.append(
      {
        "code": "OUT_OF_BOUNDS",
        "field": "design_level",
        "message": f"Parameter 'design_level' must be 'frequent', 'basic', or 'rare' (got {design_level!r}).",
      }
    )

  alpha_max: float | None = None
  if params.get("alpha_max") is not None:
    alpha_max = _require_positive(params, "alpha_max", diagnostics)
  elif params.get("fortification_intensity") is not None:
    fi = params["fortification_intensity"]
    if not _is_finite_number(fi) or float(fi) not in GB50011_ALPHA_MAX:
      diagnostics.append(
        {
          "code": "OUT_OF_BOUNDS",
          "field": "fortification_intensity",
          "message": f"Unsupported fortification_intensity {fi!r}; expected one of {sorted(GB50011_ALPHA_MAX)}.",
        }
      )
    elif design_level in {"frequent", "basic", "rare"}:
      alpha_max = GB50011_ALPHA_MAX[float(fi)][design_level]
  elif params.get("pga_g") is not None:
    pga_g = _require_positive(params, "pga_g", diagnostics)
    if pga_g is not None and design_level in {"frequent", "basic", "rare"}:
      scale = {"frequent": 0.8, "basic": 2.25, "rare": 4.5}[design_level]
      alpha_max = pga_g * scale
  else:
    diagnostics.append(
      {
        "code": "MISSING_INPUT",
        "field": "alpha_max",
        "message": "Provide one of 'alpha_max', 'pga_g', or 'fortification_intensity'.",
      }
    )

  tg_s = _require_positive(params, "tg_s", diagnostics)
  zeta = _require_positive(params, "damping_ratio", diagnostics, default=0.04)
  if zeta is not None and zeta >= 1.0:
    diagnostics.append(
      {"code": "OUT_OF_BOUNDS", "field": "damping_ratio", "message": f"damping_ratio must be < 1.0 (got {zeta})."}
    )

  weight_kn = _require_positive(params, "seismic_weight_kn", diagnostics)
  height_m = _require_positive(params, "frame_height_m", diagnostics)
  stiffness_kn_m = _require_positive(params, "lateral_stiffness_kn_m", diagnostics)
  drift_limit = _require_positive(params, "drift_limit_ratio", diagnostics, default=1.0 / 250.0)
  anchor_cap_kn = _require_positive(params, "anchor_capacity_kn", diagnostics)
  eq_mass_factor = _require_positive(params, "eq_mass_factor", diagnostics, default=1.0)
  if eq_mass_factor is not None and eq_mass_factor > 1.0:
    diagnostics.append(
      {"code": "OUT_OF_BOUNDS", "field": "eq_mass_factor", "message": "eq_mass_factor must be <= 1.0."}
    )

  period_t1_s: float | None = None
  if params.get("period_t1_s") is not None:
    period_t1_s = _require_positive(params, "period_t1_s", diagnostics)
  elif weight_kn is not None and stiffness_kn_m is not None:
    # Single-DOF fundamental period T1 = 2*pi*sqrt(m / k) with m = W / g
    period_t1_s = 2.0 * math.pi * math.sqrt((weight_kn / G_STD) / stiffness_kn_m)

  base_shear_cap_kn = (
    _require_positive(params, "base_shear_capacity_kn", diagnostics)
    if params.get("base_shear_capacity_kn") is not None
    else anchor_cap_kn
  )
  cg_height_m = (
    _require_positive(params, "cg_height_m", diagnostics)
    if params.get("cg_height_m") is not None
    else (0.5 * height_m if height_m is not None else None)
  )
  anchor_span_m = (
    _require_positive(params, "anchor_span_m", diagnostics) if params.get("anchor_span_m") is not None else None
  )

  if diagnostics:
    return _indeterminate_result(domain=domain, standards=standards, input_digest=digest, diagnostics=diagnostics)

  assert alpha_max is not None and tg_s is not None and zeta is not None
  assert period_t1_s is not None and weight_kn is not None and height_m is not None
  assert stiffness_kn_m is not None and drift_limit is not None and anchor_cap_kn is not None
  assert base_shear_cap_kn is not None and eq_mass_factor is not None and cg_height_m is not None

  alpha_t1, spec_meta = _gb50011_alpha(period_t1_s, alpha_max, tg_s, zeta)
  g_eq_kn = eq_mass_factor * weight_kn
  base_shear_kn = alpha_t1 * g_eq_kn
  overturn_moment_knm = base_shear_kn * cg_height_m

  disp_m = base_shear_kn / stiffness_kn_m
  drift_ratio = disp_m / height_m

  if anchor_span_m is not None:
    anchor_uplift_kn = overturn_moment_knm / anchor_span_m
    anchor_demand_kn = math.hypot(base_shear_kn, anchor_uplift_kn)
  else:
    anchor_uplift_kn = 0.0
    anchor_demand_kn = base_shear_kn

  base_shear_util = base_shear_kn / base_shear_cap_kn
  drift_util = drift_ratio / drift_limit
  anchor_util = anchor_demand_kn / anchor_cap_kn

  shear_ok = base_shear_kn <= base_shear_cap_kn
  drift_ok = drift_ratio <= drift_limit
  anchor_ok = anchor_util <= 1.0

  rules = [
    _make_rule(
      "SEIS-BASE-SHEAR",
      domain,
      shear_ok,
      demand=base_shear_kn,
      capacity=base_shear_cap_kn,
      unit="kN",
      message=(
        f"Seismic base shear F_Ek={base_shear_kn:.2f} kN "
        f"({'<=' if shear_ok else '>'} capacity {base_shear_cap_kn:.2f} kN)."
      ),
    ),
    _make_rule(
      "SEIS-DRIFT-LIMIT",
      domain,
      drift_ok,
      demand=drift_ratio,
      capacity=drift_limit,
      unit="rad",
      message=(
        f"Elastic inter-story drift ratio {drift_ratio:.5f} (1/{int(round(1.0 / max(drift_ratio, 1e-9)))}) "
        f"({'<=' if drift_ok else '>'} limit {drift_limit:.5f})."
      ),
    ),
    _make_rule(
      "SEIS-ANCHOR-UTIL",
      domain,
      anchor_ok,
      demand=anchor_demand_kn,
      capacity=anchor_cap_kn,
      unit="kN",
      message=(
        f"Seismic anchorage utilization {anchor_util:.3f} "
        f"(demand {anchor_demand_kn:.2f} kN {'<=' if anchor_ok else '>'} capacity {anchor_cap_kn:.2f} kN)."
      ),
    ),
  ]
  violations = [r for r in rules if r["status"] == "fail"]

  return {
    "status": "fail" if violations else "pass",
    "domain": domain,
    "standards": standards,
    "input_digest": digest,
    "metrics": {
      "alpha_max": round(alpha_max, 4),
      "alpha_t1": round(alpha_t1, 5),
      "spectrum_branch": spec_meta["branch"],
      "gamma": round(float(spec_meta["gamma"]), 4),
      "eta1": round(float(spec_meta["eta1"]), 4),
      "eta2": round(float(spec_meta["eta2"]), 4),
      "period_t1_s": round(period_t1_s, 4),
      "tg_s": round(tg_s, 4),
      "damping_ratio": round(zeta, 4),
      "base_shear_kn": round(base_shear_kn, 3),
      "base_shear_utilization": round(base_shear_util, 4),
      "overturn_moment_knm": round(overturn_moment_knm, 3),
      "elastic_displacement_mm": round(disp_m * 1000.0, 3),
      "drift_ratio": round(drift_ratio, 6),
      "drift_limit_ratio": round(drift_limit, 6),
      "drift_utilization": round(drift_util, 4),
      "anchor_uplift_kn": round(anchor_uplift_kn, 3),
      "anchor_demand_kn": round(anchor_demand_kn, 3),
      "anchor_utilization": round(anchor_util, 4),
    },
    "rules": rules,
    "violations": violations,
    "diagnostics": [],
  }


def check_vibration_and_acoustic_nvh(params: dict[str, Any]) -> dict[str, Any]:
  """Vibration Isolation, Resonance Avoidance & Site-Boundary Acoustic NVH (ISO 10816 / GB 12348 / GB 3096)."""
  domain = "NVH-VIBRATION-ACOUSTIC"
  standards = ["ISO 10816", "GB 12348-2008", "GB 3096-2008"]
  digest = _canonical_digest({"solver": "vibration_acoustic_nvh", "params": params})

  if not isinstance(params, dict):
    return _indeterminate_result(
      domain=domain,
      standards=standards,
      input_digest=digest,
      diagnostics=[{"code": "INVALID_INPUT", "field": "params", "message": "Parameters must be a dict."}],
    )

  diagnostics: list[dict[str, str]] = []
  rpm = _require_positive(params, "operating_rpm", diagnostics)
  deflection_mm = _require_positive(params, "static_deflection_mm", diagnostics)
  zeta = _require_non_negative(params, "damping_ratio", diagnostics, default=0.05)
  if zeta is not None and zeta >= 1.0:
    diagnostics.append(
      {"code": "OUT_OF_BOUNDS", "field": "damping_ratio", "message": f"damping_ratio must be < 1.0 (got {zeta})."}
    )
  min_iso_eff = _require_positive(params, "min_isolation_efficiency", diagnostics, default=0.80)
  if min_iso_eff is not None and min_iso_eff >= 1.0:
    diagnostics.append(
      {
        "code": "OUT_OF_BOUNDS",
        "field": "min_isolation_efficiency",
        "message": f"min_isolation_efficiency must be in (0, 1) (got {min_iso_eff}).",
      }
    )

  boundary_dist_m = _require_positive(params, "boundary_distance_m", diagnostics)
  insertion_loss_db = _require_non_negative(params, "insertion_loss_db", diagnostics, default=0.0)
  atm_db_per_100m = _require_non_negative(params, "atm_attenuation_db_per_100m", diagnostics, default=0.5)

  raw_sources = params.get("sound_power_levels_dba")
  if raw_sources is None and params.get("sound_power_dba") is not None:
    raw_sources = [params["sound_power_dba"]]
  lw_list: list[float] = []
  if raw_sources is None:
    diagnostics.append(
      {
        "code": "MISSING_INPUT",
        "field": "sound_power_levels_dba",
        "message": "Provide 'sound_power_levels_dba' (list) or 'sound_power_dba' (float).",
      }
    )
  elif not isinstance(raw_sources, (list, tuple)) or len(raw_sources) == 0:
    diagnostics.append(
      {
        "code": "OUT_OF_BOUNDS",
        "field": "sound_power_levels_dba",
        "message": "sound_power_levels_dba must be a non-empty list of finite numbers.",
      }
    )
  else:
    for idx, val in enumerate(raw_sources):
      if not _is_finite_number(val) or float(val) <= 0.0:
        diagnostics.append(
          {
            "code": "OUT_OF_BOUNDS",
            "field": f"sound_power_levels_dba[{idx}]",
            "message": f"Sound power level must be finite and > 0 dB(A) (got {val!r}).",
          }
        )
      else:
        lw_list.append(float(val))

  spl_limit_dba: float | None = None
  if params.get("spl_limit_dba") is not None:
    spl_limit_dba = _require_positive(params, "spl_limit_dba", diagnostics)
  else:
    gb_class = params.get("gb12348_class", 2)
    period = str(params.get("period", "night")).strip().lower()
    if isinstance(gb_class, bool) or not isinstance(gb_class, int) or gb_class not in GB12348_LIMITS_DBA:
      diagnostics.append(
        {
          "code": "OUT_OF_BOUNDS",
          "field": "gb12348_class",
          "message": f"gb12348_class must be in {sorted(GB12348_LIMITS_DBA)} (got {gb_class!r}).",
        }
      )
    elif period not in {"day", "night"}:
      diagnostics.append(
        {"code": "OUT_OF_BOUNDS", "field": "period", "message": f"period must be 'day' or 'night' (got {period!r})."}
      )
    else:
      spl_limit_dba = GB12348_LIMITS_DBA[gb_class][period]

  if diagnostics:
    return _indeterminate_result(domain=domain, standards=standards, input_digest=digest, diagnostics=diagnostics)

  assert rpm is not None and deflection_mm is not None and zeta is not None and min_iso_eff is not None
  assert boundary_dist_m is not None and insertion_loss_db is not None and atm_db_per_100m is not None
  assert spl_limit_dba is not None

  f_exc_hz = rpm / 60.0
  delta_st_m = deflection_mm / 1000.0
  fn_hz = (1.0 / (2.0 * math.pi)) * math.sqrt(G_STD / delta_st_m)
  freq_ratio = f_exc_hz / fn_hz
  sqrt2 = math.sqrt(2.0)

  denom = math.hypot(1.0 - freq_ratio * freq_ratio, 2.0 * zeta * freq_ratio)
  numer = math.hypot(1.0, 2.0 * zeta * freq_ratio)
  transmissibility = numer / max(denom, 1e-12)
  isolation_eff = 1.0 - transmissibility

  resonance_ok = freq_ratio > sqrt2
  iso_eff_ok = isolation_eff >= min_iso_eff

  # Hemispherical free-field acoustic propagation & logarithmic sum
  geom_div_db = 10.0 * math.log10(2.0 * math.pi * boundary_dist_m * boundary_dist_m)
  atm_atten_db = atm_db_per_100m * (boundary_dist_m / 100.0)
  per_source_lp = [lw - geom_div_db - insertion_loss_db - atm_atten_db for lw in lw_list]
  lp_total_dba = 10.0 * math.log10(sum(10.0 ** (lp / 10.0) for lp in per_source_lp))
  spl_ok = lp_total_dba <= spl_limit_dba

  if freq_ratio <= sqrt2:
    if 0.707 <= freq_ratio <= sqrt2:
      res_detail = "inside critical resonance band [0.707, 1.414]"
    else:
      res_detail = "in sub-critical amplification zone (< 0.707)"
  else:
    res_detail = "safely in isolation region (> sqrt(2))"

  rules = [
    _make_rule(
      "NVH-RESONANCE-BAND",
      domain,
      resonance_ok,
      demand=sqrt2,
      capacity=freq_ratio,
      unit="ratio",
      message=f"Frequency ratio r=f/fn={freq_ratio:.3f} ({res_detail}; required r > {sqrt2:.3f}).",
    ),
    _make_rule(
      "NVH-ISOLATION-EFF",
      domain,
      iso_eff_ok,
      demand=min_iso_eff,
      capacity=isolation_eff,
      unit="ratio",
      message=(
        f"Vibration isolation efficiency {isolation_eff * 100.0:.1f}% "
        f"({'>=' if iso_eff_ok else '<'} target {min_iso_eff * 100.0:.1f}%, T={transmissibility:.4f})."
      ),
    ),
    _make_rule(
      "NVH-BOUNDARY-SPL",
      domain,
      spl_ok,
      demand=lp_total_dba,
      capacity=spl_limit_dba,
      unit="dB(A)",
      message=(
        f"Site-boundary SPL {lp_total_dba:.2f} dB(A) "
        f"({'<=' if spl_ok else '>'} GB 12348 limit {spl_limit_dba:.1f} dB(A))."
      ),
    ),
  ]
  violations = [r for r in rules if r["status"] == "fail"]

  return {
    "status": "fail" if violations else "pass",
    "domain": domain,
    "standards": standards,
    "input_digest": digest,
    "metrics": {
      "excitation_freq_hz": round(f_exc_hz, 3),
      "natural_freq_hz": round(fn_hz, 3),
      "frequency_ratio": round(freq_ratio, 4),
      "transmissibility": round(transmissibility, 4),
      "isolation_efficiency": round(isolation_eff, 4),
      "geom_divergence_db": round(geom_div_db, 2),
      "atm_attenuation_db": round(atm_atten_db, 3),
      "insertion_loss_db": round(insertion_loss_db, 2),
      "source_count": len(lw_list),
      "boundary_spl_dba": round(lp_total_dba, 2),
      "spl_limit_dba": round(spl_limit_dba, 2),
    },
    "rules": rules,
    "violations": violations,
    "diagnostics": [],
  }


def _verify_vtu_file(vtu_path: Path, expected_fields: tuple[str, ...]) -> tuple[bool, str]:
  """Verify exported NGSolve .vtu file is non-empty, valid XML header, and has raw AppendedData."""
  if not vtu_path.exists():
    return False, f"VTU file not created: {vtu_path}"
  raw = vtu_path.read_bytes()
  if len(raw) == 0:
    return False, f"VTU file is empty: {vtu_path}"
  marker = b'<AppendedData encoding="raw">'
  pos = raw.find(marker)
  if pos < 0:
    return False, "VTU missing '<AppendedData encoding=\"raw\">' marker."
  header_text = raw[:pos].decode("utf-8", errors="strict")
  try:
    ET.fromstring(header_text + "</VTKFile>")
  except ET.ParseError as exc:
    return False, f"Invalid VTU XML header: {exc}"
  for field in expected_fields:
    if f'Name="{field}"' not in header_text:
      return False, f"VTU header missing PointData field '{field}'."
  return True, "ok"


def run_corner_casting_l3_fem(
  params: dict[str, Any] | None = None,
  *,
  output_dir: Path | None = None,
) -> dict[str, Any]:
  """NGSolve 3D Solid Elasticity L3 FEM on ISO 1161 Corner Casting / Lifting Lug.

  Builds a 3D hollow ISO 1161 corner casting (178 x 162 x 118 mm with internal cavity,
  top twist-lock aperture, and side lifting hole) via Netgen-OCC, solves quadratic
  VectorH1 linear elasticity with bottom Dirichlet clamp and top lifting/3g traction,
  computes 3D von Mises stress & displacement fields, and exports VTU compatible
  with Blender `_parse_ngsolve_vtu`.
  """
  domain = "STRUCTURAL-L3-FEM"
  standards = ["ISO 1161", "EN 10025 S355J2", "JIS G 5102 SCW480"]
  cfg = dict(params or {})
  digest = _canonical_digest({"solver": "corner_casting_l3_fem", "params": cfg})

  if not solver_available():
    return _indeterminate_result(
      domain=domain,
      standards=standards,
      input_digest=digest,
      diagnostics=[
        {"code": "SOLVER_UNAVAILABLE", "field": "ngsolve", "message": "NGSolve / Netgen OCC is not available."}
      ],
    )

  diagnostics: list[dict[str, str]] = []
  lifting_load_kn = _require_positive(cfg, "lifting_load_kn", diagnostics)
  lateral_load_raw = cfg.get("lateral_load_kn")
  if lateral_load_raw is None:
    diagnostics.append({"code": "MISSING_INPUT", "field": "lateral_load_kn",
                        "message": "A lateral load is required. Explicit zero is allowed."})
    lateral_load_kn = None
  elif not _is_finite_number(lateral_load_raw):
    diagnostics.append(
      {
        "code": "OUT_OF_BOUNDS",
        "field": "lateral_load_kn",
        "message": f"lateral_load_kn must be finite (got {lateral_load_raw!r}).",
      }
    )
    lateral_load_kn = None
  else:
    lateral_load_kn = float(lateral_load_raw)

  youngs_gpa = _require_positive(cfg, "youngs_modulus_gpa", diagnostics)
  nu = _require_positive(cfg, "poissons_ratio", diagnostics)
  if nu is not None and nu >= 0.49:
    diagnostics.append(
      {"code": "OUT_OF_BOUNDS", "field": "poissons_ratio", "message": f"poissons_ratio must be < 0.49 (got {nu})."}
    )
  yield_mpa = _require_positive(cfg, "yield_strength_mpa", diagnostics)
  min_sf = _require_positive(cfg, "min_safety_factor", diagnostics)
  if min_sf is not None and min_sf < 1:
    diagnostics.append({"code": "OUT_OF_BOUNDS", "field": "min_safety_factor",
                        "message": "A factor below one would allow yielding."})
  maxh_m = _require_positive(cfg, "maxh_m", diagnostics)
  if maxh_m is not None and (maxh_m < 0.008 or maxh_m > 0.10):
    diagnostics.append(
      {"code": "OUT_OF_BOUNDS", "field": "maxh_m", "message": f"maxh_m must be in [0.008, 0.10] m (got {maxh_m})."}
    )

  length_m = _require_positive(cfg, "length_m", diagnostics, default=0.178)
  width_m = _require_positive(cfg, "width_m", diagnostics, default=0.162)
  height_m = _require_positive(cfg, "height_m", diagnostics, default=0.118)
  wall_m = _require_positive(cfg, "wall_thickness_m", diagnostics, default=0.028)
  if (
    length_m is not None
    and width_m is not None
    and height_m is not None
    and wall_m is not None
    and 2.0 * wall_m >= min(length_m, width_m, height_m)
  ):
    diagnostics.append(
      {
        "code": "OUT_OF_BOUNDS",
        "field": "wall_thickness_m",
        "message": "2 * wall_thickness_m must be strictly smaller than min(length_m, width_m, height_m).",
      }
    )

  if diagnostics:
    return _indeterminate_result(domain=domain, standards=standards, input_digest=digest, diagnostics=diagnostics)

  assert lifting_load_kn is not None and lateral_load_kn is not None
  assert youngs_gpa is not None and nu is not None and yield_mpa is not None
  assert min_sf is not None and maxh_m is not None
  assert length_m is not None and width_m is not None and height_m is not None and wall_m is not None

  import netgen.occ as occ
  import ngsolve as ngs

  t0 = time.perf_counter()
  ngs.SetNumThreads(4)

  # Build 3D solid ISO 1161 corner casting with internal cavity + top/side twist-lock cutouts
  outer = occ.Box(occ.Pnt(0.0, 0.0, 0.0), occ.Pnt(length_m, width_m, height_m))
  cavity = occ.Box(
    occ.Pnt(wall_m, wall_m, wall_m),
    occ.Pnt(length_m - wall_m, width_m - wall_m, height_m - wall_m),
  )
  top_hole_r = min(0.031, 0.22 * min(length_m, width_m))
  side_hole_r = min(0.025, 0.22 * min(length_m, height_m))
  top_hole = occ.Cylinder(
    occ.Pnt(length_m / 2.0, width_m / 2.0, height_m - wall_m - 0.005),
    occ.Z,
    r=top_hole_r,
    h=wall_m + 0.015,
  )
  side_hole = occ.Cylinder(
    occ.Pnt(length_m / 2.0, -0.005, height_m / 2.0),
    occ.Y,
    r=side_hole_r,
    h=wall_m + 0.015,
  )
  shape = outer - cavity - top_hole - side_hole

  for face in shape.faces:
    c = face.center
    if abs(c.z) < 1e-5:
      face.name = "bottom"
    elif abs(c.z - height_m) < 1e-5:
      face.name = "top_load"

  mesh = ngs.Mesh(occ.OCCGeometry(shape).GenerateMesh(maxh=maxh_m))

  e_pa = youngs_gpa * 1.0e9
  mu_lame = e_pa / (2.0 * (1.0 + nu))
  lam_lame = e_pa * nu / ((1.0 + nu) * (1.0 - 2.0 * nu))

  fes = ngs.VectorH1(mesh, order=2, dirichlet="bottom")
  u, v = fes.TnT()

  def _eps(w: Any) -> Any:
    return 0.5 * (ngs.grad(w) + ngs.grad(w).trans)

  def _sig(w: Any) -> Any:
    ew = _eps(w)
    return 2.0 * mu_lame * ew + lam_lame * ngs.Trace(ew) * ngs.Id(3)

  a_form = ngs.BilinearForm(fes)
  a_form += ngs.InnerProduct(_sig(u), _eps(v)) * ngs.dx
  a_form.Assemble()

  top_area_m2 = float(ngs.Integrate(1.0, mesh, ngs.BND, definedon=mesh.Boundaries("top_load")))
  if top_area_m2 <= 1e-9:
    return _indeterminate_result(
      domain=domain,
      standards=standards,
      input_digest=digest,
      diagnostics=[
        {"code": "GEOMETRY_ERROR", "field": "top_load", "message": "Top loaded boundary has zero area."}
      ],
    )

  traction = ngs.CoefficientFunction(
    (
      (lateral_load_kn * 1000.0) / top_area_m2,
      0.0,
      (lifting_load_kn * 1000.0) / top_area_m2,
    )
  )
  f_form = ngs.LinearForm(fes)
  f_form += traction * v * ngs.ds("top_load")
  f_form.Assemble()

  gfu = ngs.GridFunction(fes)
  gfu.vec.data = a_form.mat.Inverse(fes.FreeDofs(), inverse="sparsecholesky") * f_form.vec

  s = _sig(gfu)
  sxx, syy, szz = s[0, 0], s[1, 1], s[2, 2]
  sxy, syz, szx = s[0, 1], s[1, 2], s[2, 0]
  vm_cf = (
    ngs.sqrt(
      0.5 * ((sxx - syy) ** 2 + (syy - szz) ** 2 + (szz - sxx) ** 2)
      + 3.0 * (sxy ** 2 + syz ** 2 + szx ** 2)
      + 1.0
    )
    / 1.0e6
  )
  disp_cf = ngs.Norm(gfu) * 1000.0

  fes_scalar = ngs.H1(mesh, order=1)
  vm_gf = ngs.GridFunction(fes_scalar)
  vm_gf.Set(vm_cf)
  disp_gf = ngs.GridFunction(fes_scalar)
  disp_gf.Set(disp_cf)

  vm_vals = [float(x) for x in vm_gf.vec if math.isfinite(float(x))]
  disp_vals = [float(x) for x in disp_gf.vec if math.isfinite(float(x))]
  peak_vm_mpa = max(vm_vals) if vm_vals else 0.0
  peak_disp_mm = max(disp_vals) if disp_vals else 0.0
  vol_m3 = float(ngs.Integrate(1.0, mesh))
  mean_vm_mpa = float(ngs.Integrate(vm_cf, mesh)) / max(vol_m3, 1e-12)

  safety_factor = yield_mpa / max(peak_vm_mpa, 1e-9)
  vm_ok = safety_factor >= min_sf

  vtk_path: str | None = None
  vtu_verified = False
  vtu_note = "not_requested"
  if output_dir is not None:
    output_dir.mkdir(parents=True, exist_ok=True)
    vtk_stem = output_dir / "corner_casting_l3"
    ngs.VTKOutput(
      mesh,
      coefs=[vm_gf, disp_gf],
      names=["von_mises_mpa", "disp_mm"],
      filename=str(vtk_stem),
      subdivision=0,
    ).Do()
    vtu_file = output_dir / "corner_casting_l3.vtu"
    vtu_verified, vtu_note = _verify_vtu_file(vtu_file, ("von_mises_mpa", "disp_mm"))
    vtk_path = vtu_file.as_posix()

  runtime_s = time.perf_counter() - t0

  rules = [
    _make_rule(
      "FEM-CORNER-CASTING-VM",
      domain,
      vm_ok,
      demand=peak_vm_mpa,
      capacity=yield_mpa / min_sf,
      unit="MPa",
      message=(
        f"ISO 1161 corner casting peak von Mises stress {peak_vm_mpa:.2f} MPa "
        f"(SF={safety_factor:.2f} {'>=' if vm_ok else '<'} min {min_sf:.2f} against fy={yield_mpa:.1f} MPa)."
      ),
    )
  ]
  violations = [r for r in rules if r["status"] == "fail"]

  return {
    "status": "fail" if violations else "pass",
    "domain": domain,
    "standards": standards,
    "input_digest": digest,
    "solver": "NGSolve",
    "solver_version": solver_version(),
    "mesh_elements": int(mesh.ne),
    "model_scope": "reference 3D linear elastic solid; fixed base, uniform top load, single mesh",
    "geometry_m": {"length": length_m, "width": width_m, "height": height_m, "wall": wall_m},
    "reference_dimensions": [key for key in ("length_m", "width_m", "height_m", "wall_thickness_m") if key not in cfg],
    "dofs": int(fes.ndof),
    "runtime_s": round(runtime_s, 3),
    "metrics": {
      "lifting_load_kn": round(lifting_load_kn, 3),
      "lateral_load_kn": round(lateral_load_kn, 3),
      "top_loaded_area_cm2": round(top_area_m2 * 1.0e4, 2),
      "solid_volume_cm3": round(vol_m3 * 1.0e6, 2),
      "peak_von_mises_mpa": round(peak_vm_mpa, 2),
      "mean_von_mises_mpa": round(mean_vm_mpa, 2),
      "peak_disp_mm": round(peak_disp_mm, 4),
      "yield_strength_mpa": round(yield_mpa, 1),
      "safety_factor": round(safety_factor, 3),
      "min_safety_factor": round(min_sf, 3),
    },
    "vtk_field_file": vtk_path,
    "vtu_verified": vtu_verified,
    "vtu_verification_note": vtu_note,
    "rules": rules,
    "violations": violations,
    "diagnostics": [],
  }


def evaluate_seismic_nvh_suite(
  study: dict[str, Any],
  *,
  output_dir: Path | None = None,
  run_l3_fem: bool = True,
) -> dict[str, Any]:
  """Run integrated 3g transport shock, seismic spectrum, NVH, and L3 corner-casting FEM suite."""
  digest = _canonical_digest({"suite": "seismic_nvh_fem", "study": study, "run_l3_fem": run_l3_fem})
  if not isinstance(study, dict):
    return {
      "status": "indeterminate",
      "input_digest": digest,
      "sub_results": {},
      "rules": [],
      "violations": [],
      "diagnostics": [{"code": "INVALID_INPUT", "field": "study", "message": "Study payload must be a dict."}],
    }

  shock_res = check_transport_shock_3g(study.get("transport_shock_3g") or {})
  seis_res = check_seismic_response_spectrum(study.get("seismic_spectrum") or {})
  nvh_res = check_vibration_and_acoustic_nvh(study.get("vibration_acoustic_nvh") or {})

  if run_l3_fem:
    fem_res = run_corner_casting_l3_fem(study.get("corner_casting_l3_fem"), output_dir=output_dir)
  else:
    fem_res = {
      "status": "indeterminate",
      "domain": "STRUCTURAL-L3-FEM",
      "standards": ["ISO 1161"],
      "input_digest": _canonical_digest({"solver": "corner_casting_l3_fem", "skipped": True}),
      "metrics": {},
      "rules": [],
      "violations": [],
      "diagnostics": [{"code": "NOT_EXECUTED", "field": "corner_casting_l3_fem",
                       "message": "No corner casting FEM result is available."}],
    }

  sub_results = {
    "transport_shock_3g": shock_res,
    "seismic_spectrum": seis_res,
    "vibration_acoustic_nvh": nvh_res,
    "corner_casting_l3_fem": fem_res,
  }

  statuses = {res.get("status") for res in sub_results.values()}
  if "error" in statuses:
    overall_status = "error"
  elif "fail" in statuses:
    overall_status = "fail"
  elif "indeterminate" in statuses:
    overall_status = "indeterminate"
  else:
    overall_status = "pass"

  all_rules: list[dict[str, Any]] = []
  all_violations: list[dict[str, Any]] = []
  all_diagnostics: list[dict[str, str]] = []
  for res in sub_results.values():
    all_rules.extend(res.get("rules") or [])
    all_violations.extend(res.get("violations") or [])
    all_diagnostics.extend(res.get("diagnostics") or [])

  return {
    "status": overall_status,
    "input_digest": digest,
    "sub_results": sub_results,
    "rules": all_rules,
    "violations": all_violations,
    "diagnostics": all_diagnostics,
  }


def get_seismic_nvh_provider() -> Any:
  """Return the Seismic, 3g Shock, NVH, and L3 Corner-Casting FEM provider for kernel SPI."""
  return make_provider_namespace(
    check_transport_shock_3g=check_transport_shock_3g,
    check_seismic_response_spectrum=check_seismic_response_spectrum,
    check_vibration_and_acoustic_nvh=check_vibration_and_acoustic_nvh,
    run_corner_casting_l3_fem=run_corner_casting_l3_fem,
    evaluate_seismic_nvh_suite=evaluate_seismic_nvh_suite,
    solver_available=solver_available,
    solver_version=solver_version,
  )
