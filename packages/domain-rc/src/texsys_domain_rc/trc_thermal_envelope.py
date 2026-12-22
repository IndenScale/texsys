"""Deterministic TRC verifier: JEDEC hotspot chains, two-phase CHF, ASHRAE TC 9.9 altitude/plume derating, ROM & energy balance."""

from __future__ import annotations

import math
from typing import Any

from texsys.derivation import audit_self_reported_fields
from texsys.evidence import canonical_digest

from .netlist import _text

ASHRAE_AIR_CLASSES = {
  "H1": {"rec_min_c": 18.0, "rec_max_c": 22.0, "allow_min_c": 15.0, "allow_max_c": 25.0, "derate_start_m": 900.0, "m_per_c": 500.0},
  "A1": {"rec_min_c": 18.0, "rec_max_c": 27.0, "allow_min_c": 15.0, "allow_max_c": 32.0, "derate_start_m": 900.0, "m_per_c": 300.0},
  "A2": {"rec_min_c": 18.0, "rec_max_c": 27.0, "allow_min_c": 10.0, "allow_max_c": 35.0, "derate_start_m": 900.0, "m_per_c": 300.0},
  "A3": {"rec_min_c": 18.0, "rec_max_c": 27.0, "allow_min_c": 5.0, "allow_max_c": 40.0, "derate_start_m": 900.0, "m_per_c": 175.0},
  "A4": {"rec_min_c": 18.0, "rec_max_c": 27.0, "allow_min_c": 5.0, "allow_max_c": 45.0, "derate_start_m": 900.0, "m_per_c": 125.0},
}
ASHRAE_W_CLASSES = {
  "W17": (2.0, 17.0),
  "W27": (2.0, 27.0),
  "W32": (2.0, 32.0),
  "W40": (2.0, 40.0),
  "W45": (2.0, 45.0),
}
SUPPORTED_THERMAL_METRICS = {"r_theta_jc", "r_theta_jb"}


def _number(value: Any, name: str, *, positive: bool = False, signed: bool = False) -> float | None:
  if value is None:
    return None
  if type(value) not in (int, float) or not math.isfinite(value):
    raise ValueError(f"Invalid numeric field {name}: {value!r}.")
  if positive and value <= 0:
    raise ValueError(f"{name} must be positive.")
  if not signed and value < 0:
    raise ValueError(f"{name} must be non-negative.")
  return float(value)


def _add_violation(violations: list[dict[str, Any]], rule: str, target: str, message: str, **extra: Any) -> None:
  violations.append({"rule": rule, "domain": "TRC", "target": target, "message": message, **extra})


def _add_unresolved(unresolved: list[dict[str, Any]], reason: str, target: str, message: str, **extra: Any) -> None:
  unresolved.append({"reason": reason, "target": target, "message": message, **extra})


def _isa_air_density_kg_m3(elevation_m: float, temp_c: float = 20.0) -> float:
  # International Standard Atmosphere pressure at altitude -> ideal gas air density at temp_c
  p_pa = 101325.0 * ((1.0 - 2.25577e-5 * max(0.0, elevation_m)) ** 5.25588)
  return p_pa / (287.058 * (temp_c + 273.15))


def _check_hotspots(
  devices: list[dict[str, Any]],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  reports: dict[str, Any] = {}
  for idx, dev in enumerate(devices):
    if not isinstance(dev, dict):
      raise ValueError(f"hotspot_devices[{idx}] must be an object, got {type(dev).__name__}.")
    did = _text(dev.get("id"))
    kind = str(dev.get("kind", "silicon")).lower()
    if kind == "transceiver":
      t_case = _number(dev.get("case_temp_c"), f"{did}.case_temp_c", signed=True)
      max_case = _number(dev.get("max_case_temp_c"), f"{did}.max_case_temp_c")
      if t_case is None or max_case is None:
        _add_unresolved(unresolved, "missing-transceiver-thermal-spec", did, f"{did}: missing case_temp_c or max_case_temp_c.")
      elif t_case > max_case + 1e-9:
        _add_violation(
          violations, "TRC-HOTSPOT-001", did,
          f"{did}: optical transceiver Tcase {t_case:.1f}C > rating {max_case:.1f}C.",
          case_temp_c=t_case, max_case_temp_c=max_case,
        )
      reports[did] = {"kind": "transceiver", "case_temp_c": t_case, "max_case_temp_c": max_case}
      continue

    metric_kind = str(dev.get("metric_kind", "")).lower().strip()
    if metric_kind in {"psi_jt", "psi_jb"}:
      _add_violation(
        violations, "TRC-HOTSPOT-001", did,
        f"{did}: JEDEC characterization metric {metric_kind!r} cannot be inserted as a series physical resistance.",
      )
      reports[did] = {"tj_c": None, "metric_kind": metric_kind}
      continue
    if metric_kind not in SUPPORTED_THERMAL_METRICS:
      _add_unresolved(
        unresolved, "unsupported-thermal-metric", did,
        f"{did}: unsupported thermal metric_kind {metric_kind!r}; expected one of {sorted(SUPPORTED_THERMAL_METRICS)}.",
      )
      reports[did] = {"tj_c": None, "metric_kind": metric_kind}
      continue

    q_w = _number(dev.get("heat_load_w"), f"{did}.heat_load_w")
    t_ref = _number(dev.get("local_fluid_temp_c"), f"{did}.local_fluid_temp_c", signed=True)
    r_jc = _number(dev.get("r_jc_k_w"), f"{did}.r_jc_k_w")
    r_tim = _number(dev.get("r_tim_k_w"), f"{did}.r_tim_k_w")
    r_plate = _number(dev.get("r_plate_k_w"), f"{did}.r_plate_k_w")
    tj_max = _number(dev.get("tj_max_c"), f"{did}.tj_max_c")
    if None in (q_w, t_ref, r_jc, r_tim, r_plate, tj_max):
      _add_unresolved(unresolved, "missing-hotspot-resistance-chain", did, f"{did}: incomplete JEDEC thermal resistance chain.")
      reports[did] = {"tj_c": None}
      continue

    tj_exact = t_ref + q_w * (r_jc + r_tim + r_plate)
    tj_c = round(tj_exact, 3)
    if tj_exact > tj_max + 1e-9:
      _add_violation(
        violations, "TRC-HOTSPOT-001", did,
        f"{did}: estimated junction Tj {tj_c:.2f}C > limit {tj_max:.2f}C (R_total={r_jc+r_tim+r_plate:.4f} K/W).",
        tj_c=tj_c, tj_max_c=tj_max, total_r_k_w=round(r_jc + r_tim + r_plate, 6),
      )
    reports[did] = {"tj_c": tj_c, "tj_max_c": tj_max}
  return reports


def _check_twophase_chf(
  plates: list[dict[str, Any]],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  reports: dict[str, Any] = {}
  for idx, pl in enumerate(plates):
    if not isinstance(pl, dict):
      raise ValueError(f"two_phase_plates[{idx}] must be an object, got {type(pl).__name__}.")
    pid = _text(pl.get("id"))
    if pl.get("chf_map_covered") is not True:
      _add_unresolved(unresolved, "missing-twophase-chf-map", pid, f"{pid}: missing qualified two-phase CHF/dryout map coverage.")
      reports[pid] = {"quality": None}
      continue
    q_flux = _number(pl.get("heat_flux_w_cm2"), f"{pid}.heat_flux_w_cm2", positive=True)
    chf_lim = _number(pl.get("qualified_chf_w_cm2"), f"{pid}.qualified_chf_w_cm2", positive=True)
    res_raw = _number(pl.get("required_reserve_fraction"), f"{pid}.required_reserve_fraction")
    res_frac = 0.2 if res_raw is None else res_raw
    h = _number(pl.get("enthalpy_kj_kg"), f"{pid}.enthalpy_kj_kg")
    hf = _number(pl.get("sat_liquid_enthalpy_kj_kg"), f"{pid}.sat_liquid_enthalpy_kj_kg")
    hfg = _number(pl.get("latent_heat_kj_kg"), f"{pid}.latent_heat_kj_kg", positive=True)

    quality_exact = (h - hf) / hfg if None not in (h, hf, hfg) else None
    quality = round(quality_exact, 4) if quality_exact is not None else None
    if quality_exact is not None:
      max_x_raw = _number(pl.get("max_exit_quality"), f"{pid}.max_exit_quality")
      max_x = 0.8 if max_x_raw is None else max_x_raw
      if quality_exact > max_x + 1e-9:
        _add_violation(
          violations, "TRC-TWOPHASE-CHF-001", pid,
          f"{pid}: equilibrium vapor quality x={quality:.3f} > dryout limit {max_x:.3f}.",
          quality=quality, max_exit_quality=max_x,
        )
    if None in (q_flux, chf_lim):
      _add_unresolved(unresolved, "missing-chf-flux-bounds", pid, f"{pid}: missing heat_flux_w_cm2 or qualified_chf_w_cm2.")
    else:
      ceiling_exact = chf_lim * (1.0 - res_frac)
      ceiling = round(ceiling_exact, 4)
      if q_flux > ceiling_exact + 1e-9:
        _add_violation(
          violations, "TRC-TWOPHASE-CHF-001", pid,
          f"{pid}: heat flux {q_flux:.2f} W/cm2 > CHF ceiling {ceiling:.2f} W/cm2 (reserve={res_frac*100:.0f}%).",
          heat_flux_w_cm2=q_flux, ceiling_w_cm2=ceiling,
        )
    reports[pid] = {"quality": quality, "heat_flux_w_cm2": q_flux, "qualified_chf_w_cm2": chf_lim}
  return reports


def _check_altitude_and_ashrae(
  sites: list[dict[str, Any]],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  reports: dict[str, Any] = {}
  for idx, st in enumerate(sites):
    if not isinstance(st, dict):
      raise ValueError(f"thermal_zones[{idx}] must be an object, got {type(st).__name__}.")
    sid = _text(st.get("id"))
    air_cls = str(st.get("ashrae_air_class", "H1")).upper()
    w_cls = str(st.get("ashrae_w_class", "W32")).upper()
    elev_raw = _number(st.get("elevation_m"), f"{sid}.elevation_m")
    elev_m = 0.0 if elev_raw is None else elev_raw
    inlet_c = _number(st.get("it_inlet_air_c"), f"{sid}.it_inlet_air_c", signed=True)
    plume_raw = _number(st.get("plume_recirculation_rise_c"), f"{sid}.plume_recirculation_rise_c")
    plume_rise_c = 0.0 if plume_raw is None else plume_raw
    fws_in_c = _number(st.get("fws_supply_c"), f"{sid}.fws_supply_c", signed=True)

    if air_cls not in ASHRAE_AIR_CLASSES:
      _add_unresolved(unresolved, "unknown-ashrae-air-class", sid, f"{sid}: unknown ASHRAE air class {air_cls!r}.")
      continue
    if "ashrae_w_class" in st and w_cls not in ASHRAE_W_CLASSES:
      _add_unresolved(unresolved, "unknown-ashrae-w-class", sid, f"{sid}: unknown ASHRAE W class {w_cls!r}.")
      continue
    cls_lim = ASHRAE_AIR_CLASSES[air_cls]
    derate_c = max(0.0, (elev_m - cls_lim["derate_start_m"]) / cls_lim["m_per_c"])
    eff_allow_max_exact = cls_lim["allow_max_c"] - derate_c
    eff_allow_max = round(eff_allow_max_exact, 3)
    rho_0 = _isa_air_density_kg_m3(0.0)
    rho_z = _isa_air_density_kg_m3(elev_m)
    airflow_mult = round(rho_0 / rho_z, 4)

    if inlet_c is None:
      _add_unresolved(unresolved, "missing-inlet-air-temp", sid, f"{sid}: missing it_inlet_air_c for ASHRAE thermal envelope verification.")
    else:
      eff_inlet_exact = inlet_c + plume_rise_c
      eff_inlet_c = round(eff_inlet_exact, 3)
      if eff_inlet_exact > eff_allow_max_exact + 1e-9 or eff_inlet_exact < cls_lim["allow_min_c"] - 1e-9:
        _add_violation(
          violations, "TRC-DERATE-002", sid,
          f"{sid}: effective IT inlet {eff_inlet_c:.2f}C (plume +{plume_rise_c:.1f}C) outside {air_cls} altitude-derated [{cls_lim['allow_min_c']}, {eff_allow_max}]C.",
          effective_inlet_c=eff_inlet_c, max_allowed_c=eff_allow_max, airflow_multiplier=airflow_mult,
        )

    if fws_in_c is not None and w_cls in ASHRAE_W_CLASSES:
      w_lo, w_hi = ASHRAE_W_CLASSES[w_cls]
      if not (w_lo - 1e-9 <= fws_in_c <= w_hi + 1e-9):
        _add_violation(
          violations, "TRC-DERATE-002", sid,
          f"{sid}: FWS supply {fws_in_c:.1f}C outside ASHRAE {w_cls} [{w_lo}, {w_hi}]C.",
        )

    shi = _number(st.get("shi"), f"{sid}.shi")
    rhi = _number(st.get("rhi"), f"{sid}.rhi")
    max_shi = _number(st.get("max_shi"), f"{sid}.max_shi")
    unc_raw = _number(st.get("inlet_uncertainty_c"), f"{sid}.inlet_uncertainty_c")
    inlet_unc_c = 0.0 if unc_raw is None else unc_raw
    if shi is None or max_shi is None:
      _add_unresolved(unresolved, "missing-recirculation-basis", sid,
                      f"{sid}: SHI and its limit are both required to assess rack air recirculation.",
                      fields=[key for key in ("shi", "max_shi") if st.get(key) is None])
    elif max_shi > 1:
      _add_unresolved(unresolved, "invalid-shi-limit", sid, f"{sid}: max_shi must be a fraction in [0,1].")
    elif shi > max_shi + 1e-9:
      _add_violation(violations, "TRC-RECIRC-ROM-001", sid, f"{sid}: rack SHI {shi:.3f} > limit {max_shi:.3f}.")
    # A flag or a solver name carries no field, convergence, or project binding.
    if inlet_c is not None and cls_lim["allow_min_c"] <= inlet_c + plume_rise_c <= eff_allow_max_exact:
      margin = min(eff_allow_max_exact - inlet_c - plume_rise_c, inlet_c + plume_rise_c - cls_lim["allow_min_c"])
      if unc_raw is None:
        _add_unresolved(unresolved, "missing-inlet-uncertainty", sid, f"{sid}: no inlet error band.")
      elif margin <= inlet_unc_c:
        _add_unresolved(
          unresolved, "cfd-evidence-required-on-margin-boundary", sid,
          f"{sid}: inlet error band +/-{inlet_unc_c:.1f}C touches a limit. Verify a project-bound CFD field.",
        )

    reports[sid] = {
      "elevation_m": elev_m,
      "air_density_kg_m3": round(rho_z, 4),
      "airflow_multiplier": airflow_mult,
      "derated_air_ceiling_c": eff_allow_max,
      "shi": shi,
      "rhi": rhi,
    }
  return reports


def _check_energy_balance(
  boundaries: list[dict[str, Any]],
  frc_study: dict[str, Any] | None,
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  reports: dict[str, Any] = {}
  frc_deficits = (
    (frc_study.get("cross_domain_exports") or {}).get("trc_branch_heat_deficits", {})
    if isinstance(frc_study, dict)
    else {}
  )
  for idx, bnd in enumerate(boundaries):
    if not isinstance(bnd, dict):
      raise ValueError(f"energy_boundaries[{idx}] must be an object, got {type(bnd).__name__}.")
    bid = _text(bnd.get("id"))
    p_elec = _number(bnd.get("electrical_input_kw"), f"{bid}.electrical_input_kw")
    q_liq = _number(bnd.get("liquid_heat_kw"), f"{bid}.liquid_heat_kw")
    q_air = _number(bnd.get("air_heat_kw"), f"{bid}.air_heat_kw")
    q_ext_raw = _number(bnd.get("exported_heat_kw"), f"{bid}.exported_heat_kw")
    q_ext = 0.0 if q_ext_raw is None else q_ext_raw
    d_stor_raw = _number(bnd.get("storage_rate_kw"), f"{bid}.storage_rate_kw", signed=True)
    d_stor = 0.0 if d_stor_raw is None else d_stor_raw
    optics_raw = _number(bnd.get("added_internal_optics_kw"), f"{bid}.added_internal_optics_kw")
    optics_extra = 0.0 if optics_raw is None else optics_raw
    tol_raw = _number(bnd.get("tolerance_kw"), f"{bid}.tolerance_kw")
    tol_kw = 0.5 if tol_raw is None else tol_raw

    mf_id = bnd.get("frc_manifold_id")
    if isinstance(mf_id, str) and mf_id.strip():
      exp_entry = frc_deficits.get(mf_id)
      if not isinstance(exp_entry, dict) or exp_entry.get("deliverable_liquid_heat_kw") is None:
        _add_unresolved(
          unresolved, "missing-frc-heat-export", bid,
          f"{bid}: boundary references frc_manifold_id={mf_id!r} without deliverable_liquid_heat_kw export.",
        )
        reports[bid] = {"electrical_input_kw": p_elec, "total_accounted_kw": None, "residual_kw": None}
        continue
      if q_liq is not None:
        q_liq = min(q_liq, float(exp_entry["deliverable_liquid_heat_kw"]))

    if optics_extra > 1e-9:
      _add_violation(
        violations, "TRC-ENERGY-BALANCE-001", bid,
        f"{bid}: internal optics heat ({optics_extra:.2f} kW) already enters electrical_input_kw and cannot be added to boundary outputs.",
        added_internal_optics_kw=optics_extra,
      )

    if None in (p_elec, q_liq, q_air):
      _add_unresolved(unresolved, "missing-energy-balance-terms", bid, f"{bid}: missing electrical_input_kw, liquid_heat_kw, or air_heat_kw.")
      continue
    total_removed_exact = q_liq + q_air + q_ext + d_stor
    residual_exact = p_elec - total_removed_exact
    residual_kw = round(residual_exact, 4)
    if abs(residual_exact) > tol_kw + 1e-9:
      _add_violation(
        violations, "TRC-ENERGY-BALANCE-001", bid,
        f"{bid}: energy balance discrepancy {residual_kw:+.3f} kW (Pin={p_elec:.2f}, accounted={total_removed_exact:.2f}) exceeds tol +/-{tol_kw:.2f} kW.",
        electrical_input_kw=p_elec, total_accounted_kw=round(total_removed_exact, 4), residual_kw=residual_kw,
      )
    reports[bid] = {"electrical_input_kw": p_elec, "total_accounted_kw": round(total_removed_exact, 4), "residual_kw": residual_kw}
  return reports


_TRC_PROTECTED_FIELDS = (
  "case_temp_c",
  "local_fluid_temp_c",
  "r_jc_k_w",
  "r_tim_k_w",
  "r_plate_k_w",
  "it_inlet_air_c",
  "shi",
  "rhi",
)


def trc_thermal_envelope_study(
  study: dict[str, Any],
  frc_study: dict[str, Any] | None = None,
  *,
  derivation_manifest: dict[str, Any] | None = None,
  strict_derived: bool = False,
) -> dict[str, Any]:
  """Run deterministic TRC hotspot, two-phase CHF, ASHRAE altitude/plume, ROM, and energy balance checks."""
  if not isinstance(study, dict) or study.get("schema_version") != 1 or study.get("kind") != "trc-thermal-envelope-input":
    raise ValueError("Expected schema_version=1 kind='trc-thermal-envelope-input'.")
  if study.get("domain") != "trc":
    raise ValueError("trc-thermal-envelope-input requires domain='trc'.")
  frame = _text(study.get("frame"))
  baseline = _text(study.get("baseline"))
  scope = _text(study.get("scope"))
  if type(study.get("complete")) is not bool:
    raise ValueError("trc-thermal-envelope-input requires boolean 'complete'.")

  violations: list[dict[str, Any]] = []
  unresolved: list[dict[str, Any]] = []

  trust_audit = audit_self_reported_fields(
    study,
    _TRC_PROTECTED_FIELDS,
    derivation_manifest,
    strict=strict_derived,
  )
  violations.extend(trust_audit["violations"])
  unresolved.extend(trust_audit["unresolved"])

  devs = study.get("hotspot_devices") or []
  plates = study.get("two_phase_plates") or []
  sites = study.get("thermal_zones") or []
  balances = study.get("energy_boundaries") or []

  checks = {
    "hotspots": _check_hotspots(devs, violations, unresolved),
    "two_phase_chf": _check_twophase_chf(plates, violations, unresolved),
    "altitude_and_ashrae": _check_altitude_and_ashrae(sites, violations, unresolved),
    "energy_balance": _check_energy_balance(balances, frc_study, violations, unresolved),
  }

  if not study["complete"]:
    _add_unresolved(unresolved, "incomplete-trc-inventory", scope, "TRC thermal envelope inventory marked complete=false.")
  if not any([devs, plates, sites, balances]):
    _add_unresolved(unresolved, "empty-trc-inventory", scope, "TRC study contains no devices, plates, zones, or energy boundaries.")

  status = "fail" if violations else ("indeterminate" if unresolved else "pass")
  return {
    "schema_version": 1,
    "kind": "trc-thermal-envelope-study",
    "domain": "trc",
    "scope": scope,
    "baseline": baseline,
    "frame": frame,
    "status": status,
    "input_digest": canonical_digest(study),
    "checks": checks,
    "violations": violations,
    "unresolved": unresolved,
  }
