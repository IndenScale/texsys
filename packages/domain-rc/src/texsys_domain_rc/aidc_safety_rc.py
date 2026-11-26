"""Deterministic multi-domain AIDC safety rules addressing red-team blind spots."""

from __future__ import annotations

import math
from typing import Any

from texsys.evidence import canonical_digest

from .netlist import _text

G_M_S2 = 9.80665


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


def _add_violation(
  violations: list[dict[str, Any]],
  rule: str,
  domain: str,
  target: str,
  message: str,
  **extra: Any,
) -> None:
  violations.append({"rule": rule, "domain": domain, "target": target, "message": message, **extra})


def _add_unresolved(
  unresolved: list[dict[str, Any]],
  reason: str,
  target: str,
  message: str,
  **extra: Any,
) -> None:
  unresolved.append({"reason": reason, "target": target, "message": message, **extra})


def _check_liquid_containment(
  zones: list[dict[str, Any]],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  reports: dict[str, Any] = {}
  for z in zones:
    zid = _text(z.get("id"))
    rate_lpm = _number(z.get("leak_rate_lpm"), f"{zid}.leak_rate_lpm")
    delay_min = _number(z.get("shutoff_delay_min"), f"{zid}.shutoff_delay_min")
    uqd_res = _number(z.get("uqd_disconnect_residual_l"), f"{zid}.uqd_disconnect_residual_l")
    tray_cap = _number(z.get("drip_tray_usable_l"), f"{zid}.drip_tray_usable_l")
    surveyed = z.get("wet_over_dry_surveyed")
    over_elec = z.get("over_electrical_equipment")
    shield = z.get("continuous_drip_shield_with_drain")

    spill_l: float | None = None
    if None in (rate_lpm, delay_min, uqd_res, tray_cap):
      _add_unresolved(unresolved, "missing-leak-containment-data", zid, f"{zid}: missing spill or tray capacity.")
    else:
      spill_l = round(rate_lpm * delay_min + uqd_res, 4)
      if spill_l > tray_cap + 1e-9:
        _add_violation(
          violations, "FRC-LEAK-001", "FRC", zid,
          f"{zid}: expected spill {spill_l:.2f}L > drip tray usable {tray_cap:.2f}L.",
          spill_liters=spill_l, drip_tray_usable_l=tray_cap,
        )

    if surveyed is not True:
      _add_unresolved(unresolved, "wet-over-dry-unsurveyed", zid, f"{zid}: wet-over-dry spatial projection unsurveyed.")
    elif bool(over_elec) and shield is not True:
      _add_violation(
        violations, "FRC-LEAK-001", "FRC/GRC", zid,
        f"{zid}: wet piping routes above electrical equipment without continuous drip shield and drain.",
      )
    reports[zid] = {"spill_liters": spill_l, "drip_tray_usable_l": tray_cap}
  return reports


def _check_thermal_expansion(
  segments: list[dict[str, Any]],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  reports: dict[str, Any] = {}
  for seg in segments:
    sid = _text(seg.get("id"))
    weakest = _number(seg.get("weakest_component_max_kpa_g"), f"{sid}.weakest_component_max_kpa_g", positive=True)
    has_relief = bool(seg.get("has_relief_or_expansion", False))
    peak_kpa: float | None = None

    if weakest is None:
      _add_unresolved(unresolved, "missing-component-pressure-rating", sid, f"{sid}: missing weakest_component_max_kpa_g.")
    elif has_relief:
      relief_p = _number(seg.get("relief_set_pressure_kpa_g"), f"{sid}.relief_set_pressure_kpa_g", positive=True)
      if relief_p is None:
        _add_unresolved(unresolved, "missing-relief-setpoint", sid, f"{sid}: relief declared without setpoint.")
      else:
        peak_kpa = relief_p
    else:
      p0 = _number(seg.get("initial_pressure_kpa_g"), f"{sid}.initial_pressure_kpa_g")
      beta = _number(seg.get("beta_1_k"), f"{sid}.beta_1_k", positive=True)
      dt = _number(seg.get("delta_t_k"), f"{sid}.delta_t_k")
      comp = _number(seg.get("effective_compressibility_1_kpa"), f"{sid}.effective_compressibility_1_kpa", positive=True)
      if None in (p0, beta, dt, comp):
        _add_unresolved(unresolved, "missing-thermal-expansion-params", sid, f"{sid}: missing beta/delta_t/compressibility.")
      else:
        peak_kpa = round(p0 + (beta * dt) / comp, 3)

    if peak_kpa is not None and weakest is not None and peak_kpa > weakest + 1e-9:
      _add_violation(
        violations, "FRC-THERMEXP-002", "FRC", sid,
        f"{sid}: trapped liquid peak pressure {peak_kpa:.1f}kPa(g) > weakest component limit {weakest:.1f}kPa(g).",
        peak_kpa_g=peak_kpa, weakest_component_max_kpa_g=weakest,
      )
    reports[sid] = {"peak_kpa_g": peak_kpa, "weakest_component_max_kpa_g": weakest}
  return reports


def _check_electrical_arc_and_dc(
  nodes: list[dict[str, Any]],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  reports: dict[str, Any] = {}
  for node in nodes:
    nid = _text(node.get("id"))
    ie = _number(node.get("incident_energy_cal_cm2"), f"{nid}.incident_energy_cal_cm2")
    ppe = _number(node.get("ppe_rating_cal_cm2"), f"{nid}.ppe_rating_cal_cm2", positive=True)
    if ie is None or ppe is None:
      _add_unresolved(unresolved, "missing-arc-flash-basis", nid, f"{nid}: missing incident_energy_cal_cm2 or ppe_rating.")
    elif ie > ppe + 1e-9:
      _add_violation(
        violations, "EEO-ARC-001", "EEO-RC", nid,
        f"{nid}: arc-flash incident energy {ie:.2f} cal/cm2 > PPE rating {ppe:.2f} cal/cm2.",
        incident_energy_cal_cm2=ie, ppe_rating_cal_cm2=ppe,
      )

    if node.get("current_kind") == "dc":
      isc = _number(node.get("prospective_isc_ka"), f"{nid}.prospective_isc_ka", positive=True)
      dc_int = _number(node.get("dc_interrupt_ka"), f"{nid}.dc_interrupt_ka", positive=True)
      ind_mh = _number(node.get("inductance_mh"), f"{nid}.inductance_mh")
      res_mohm = _number(node.get("resistance_mohm"), f"{nid}.resistance_mohm", positive=True)
      rated_tau = _number(node.get("rated_tau_ms"), f"{nid}.rated_tau_ms", positive=True)
      if None in (isc, dc_int, ind_mh, res_mohm, rated_tau):
        _add_unresolved(
          unresolved, "missing-dc-interrupt-rating", nid,
          f"{nid}: DC node missing dc_interrupt_ka or L/R time-constant rating (AC ratings are invalid).",
        )
      else:
        tau_ms = round(ind_mh / res_mohm, 4)
        if isc > dc_int + 1e-9:
          _add_violation(
            violations, "EEO-DCINT-002", "EEO-RC", nid,
            f"{nid}: DC fault current {isc:.2f}kA > DC breaker rating {dc_int:.2f}kA.",
            prospective_isc_ka=isc, dc_interrupt_ka=dc_int,
          )
        if tau_ms > rated_tau + 1e-9:
          _add_violation(
            violations, "EEO-DCINT-002", "EEO-RC", nid,
            f"{nid}: DC circuit time constant {tau_ms:.2f}ms > breaker rated {rated_tau:.2f}ms.",
            tau_ms=tau_ms, rated_tau_ms=rated_tau,
          )

    up_t = _number(node.get("upstream_min_time_s"), f"{nid}.upstream_min_time_s")
    dn_t = _number(node.get("downstream_max_clear_s"), f"{nid}.downstream_max_clear_s")
    margin = _number(node.get("min_selectivity_margin_s"), f"{nid}.min_selectivity_margin_s")
    if up_t is not None and dn_t is not None and margin is not None:
      if (up_t - dn_t) < margin - 1e-9:
        _add_violation(
          violations, "EEO-DCINT-002", "EEO-RC", nid,
          f"{nid}: TCC selectivity margin {up_t - dn_t:.3f}s < required {margin:.3f}s.",
          selectivity_margin_s=round(up_t - dn_t, 4), min_selectivity_margin_s=margin,
        )
    reports[nid] = {"incident_energy_cal_cm2": ie, "current_kind": node.get("current_kind")}
  return reports


def _check_battery_and_gas_fire(
  bat_zones: list[dict[str, Any]],
  gas_zones: list[dict[str, Any]],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  bat_rep: dict[str, Any] = {}
  for bz in bat_zones:
    bid = _text(bz.get("id"))
    ref = bz.get("ul9540a_test_ref")
    offgas = _number(bz.get("offgas_rate_m3_h"), f"{bid}.offgas_rate_m3_h")
    exhaust = _number(bz.get("exhaust_flow_m3_h"), f"{bid}.exhaust_flow_m3_h", positive=True)
    lel = _number(bz.get("lel_fraction"), f"{bid}.lel_fraction", positive=True)
    if not isinstance(ref, str) or not ref.strip():
      _add_unresolved(unresolved, "missing-ul9540a-evidence", bid, f"{bid}: missing UL 9540A thermal-runaway test ref.")
    if None in (offgas, exhaust, lel):
      _add_unresolved(unresolved, "missing-battery-vent-data", bid, f"{bid}: missing offgas/exhaust/LEL data.")
    else:
      conc = offgas / exhaust
      limit = 0.25 * lel
      if conc >= limit - 1e-9:
        _add_violation(
          violations, "FIRE-BAT-001", "FRC/SignOff", bid,
          f"{bid}: runaway gas concentration {conc:.5f} >= 25% LEL limit {limit:.5f}.",
          concentration=round(conc, 6), limit=round(limit, 6),
        )
    bat_rep[bid] = {"ul9540a_test_ref": ref}

  gas_rep: dict[str, Any] = {}
  for gz in gas_zones:
    gid = _text(gz.get("id"))
    q = _number(gz.get("peak_discharge_m3_s"), f"{gid}.peak_discharge_m3_s", positive=True)
    cd = _number(gz.get("orifice_cd"), f"{gid}.orifice_cd", positive=True)
    rho = _number(gz.get("gas_density_kg_m3"), f"{gid}.gas_density_kg_m3", positive=True)
    dp_max = _number(gz.get("max_enclosure_overpressure_pa"), f"{gid}.max_enclosure_overpressure_pa", positive=True)
    vent = _number(gz.get("installed_vent_area_m2"), f"{gid}.installed_vent_area_m2")
    req_vent: float | None = None
    if None in (q, cd, rho, dp_max, vent):
      _add_unresolved(unresolved, "missing-pressure-vent-data", gid, f"{gid}: missing gas discharge or vent parameters.")
    else:
      req_vent = round(q / (cd * math.sqrt(2.0 * dp_max / rho)), 4)
      if vent < req_vent - 1e-9:
        _add_violation(
          violations, "FIRE-ROOM-002", "FRC/SRC", gid,
          f"{gid}: installed relief vent {vent:.3f}m2 < required {req_vent:.3f}m2.",
          installed_vent_area_m2=vent, required_vent_area_m2=req_vent,
        )
    if bool(gz.get("contains_spinning_hdd", False)):
      spl = _number(gz.get("nozzle_spl_db"), f"{gid}.nozzle_spl_db")
      hdd_lim = _number(gz.get("hdd_max_spl_db"), f"{gid}.hdd_max_spl_db")
      if spl is None or hdd_lim is None:
        _add_unresolved(unresolved, "missing-nozzle-acoustic-data", gid, f"{gid}: HDD zone missing nozzle SPL data.")
      elif spl > hdd_lim + 1e-9:
        _add_violation(
          violations, "FIRE-ROOM-002", "EEO-RC/SignOff", gid,
          f"{gid}: suppression nozzle SPL {spl:.1f}dB > HDD limit {hdd_lim:.1f}dB (silent nozzle required).",
          nozzle_spl_db=spl, hdd_max_spl_db=hdd_lim,
        )
    gas_rep[gid] = {"required_vent_area_m2": req_vent, "installed_vent_area_m2": vent}

  return {"battery_zones": bat_rep, "gas_suppression_zones": gas_rep}


def _check_heavy_transit_and_wheel_loads(
  transits: list[dict[str, Any]],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  reports: dict[str, Any] = {}
  for tr in transits:
    tid = _text(tr.get("id"))
    dims = ("packaged_width_m", "packaged_depth_m", "packaged_height_m",
            "min_clear_width_m", "min_clear_depth_m", "min_clear_height_m",
            "wet_mass_kg", "elevator_rated_kg", "max_ramp_deg", "allowed_tilt_deg",
            "wheel_count", "dynamic_factor", "uneven_sharing_factor",
            "raised_floor_point_limit_kn", "slab_punching_limit_kn")
    vals = {k: _number(tr.get(k), f"{tid}.{k}", positive=True) for k in dims}
    wheel_kn: float | None = None
    if any(v is None for v in vals.values()):
      _add_unresolved(unresolved, "missing-heavy-transit-data", tid, f"{tid}: incomplete geometry or wheel-load data.")
    else:
      if (vals["packaged_width_m"] > vals["min_clear_width_m"] + 1e-9
          or vals["packaged_depth_m"] > vals["min_clear_depth_m"] + 1e-9
          or vals["packaged_height_m"] > vals["min_clear_height_m"] + 1e-9
          or vals["wet_mass_kg"] > vals["elevator_rated_kg"] + 1e-9
          or vals["max_ramp_deg"] > vals["allowed_tilt_deg"] + 1e-9):
        _add_violation(
          violations, "GRC-TRANSIT-001", "GRC", tid,
          f"{tid}: packaged rack envelope, wet mass or ramp tilt exceeds elevator/corridor route limits.",
        )
      wheel_kn = round(
        (vals["wet_mass_kg"] * G_M_S2 / 1000.0) * vals["dynamic_factor"] * vals["uneven_sharing_factor"] / vals["wheel_count"],
        4,
      )
      if wheel_kn > vals["raised_floor_point_limit_kn"] + 1e-9:
        _add_violation(
          violations, "SRC-WHEEL-002", "SRC", tid,
          f"{tid}: wheel point load {wheel_kn:.2f}kN > raised floor limit {vals['raised_floor_point_limit_kn']:.2f}kN.",
          wheel_load_kn=wheel_kn, limit_kn=vals["raised_floor_point_limit_kn"],
        )
      if wheel_kn > vals["slab_punching_limit_kn"] + 1e-9:
        _add_violation(
          violations, "SRC-WHEEL-002", "SRC", tid,
          f"{tid}: wheel load {wheel_kn:.2f}kN > slab/opening punching limit {vals['slab_punching_limit_kn']:.2f}kN.",
          wheel_load_kn=wheel_kn, limit_kn=vals["slab_punching_limit_kn"],
        )
    reports[tid] = {"wheel_load_kn": wheel_kn}
  return reports


def aidc_safety_study(study: dict[str, Any]) -> dict[str, Any]:
  """Run deterministic multi-domain AIDC red-team safety checks."""
  if not isinstance(study, dict) or study.get("schema_version") != 1 or study.get("kind") != "aidc-safety-input":
    raise ValueError("Expected schema_version=1 kind='aidc-safety-input'.")
  if study.get("domain") != "multi":
    raise ValueError("aidc-safety-input requires domain='multi'.")
  frame = _text(study.get("frame"))
  baseline = _text(study.get("baseline"))
  scope = _text(study.get("scope"))
  if type(study.get("complete")) is not bool:
    raise ValueError("aidc-safety-input requires boolean 'complete'.")

  violations: list[dict[str, Any]] = []
  unresolved: list[dict[str, Any]] = []

  checks = {
    "liquid_containment": _check_liquid_containment(study.get("liquid_zones") or [], violations, unresolved),
    "thermal_expansion": _check_thermal_expansion(study.get("isolated_liquid_segments") or [], violations, unresolved),
    "electrical_arc_dc": _check_electrical_arc_and_dc(study.get("electrical_nodes") or [], violations, unresolved),
    "fire_battery_gas": _check_battery_and_gas_fire(
      study.get("battery_zones") or [],
      study.get("gas_suppression_zones") or [],
      violations,
      unresolved,
    ),
    "heavy_transit_wheel": _check_heavy_transit_and_wheel_loads(
      study.get("heavy_rack_transits") or [], violations, unresolved,
    ),
  }

  if not study["complete"]:
    _add_unresolved(unresolved, "incomplete-safety-inventory", scope, "Safety study inventory marked complete=false.")

  status = "fail" if violations else ("indeterminate" if unresolved else "pass")
  return {
    "schema_version": 1,
    "kind": "aidc-safety-study",
    "domain": "multi",
    "scope": scope,
    "baseline": baseline,
    "frame": frame,
    "status": status,
    "input_digest": canonical_digest(study),
    "checks": checks,
    "violations": violations,
    "unresolved": unresolved,
  }
