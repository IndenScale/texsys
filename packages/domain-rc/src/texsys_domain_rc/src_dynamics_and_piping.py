"""Deterministic SRC (structural vibration isolation, ASCE 7-22 seismic/anchors, ASME B31.3 pipe thrust, FSI surge)."""

from __future__ import annotations

import math
from typing import Any

from texsys.derivation import audit_self_reported_fields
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


def _add_violation(violations: list[dict[str, Any]], rule: str, target: str, message: str, **extra: Any) -> None:
  violations.append({"rule": rule, "domain": "SRC", "target": target, "message": message, **extra})


def _add_unresolved(unresolved: list[dict[str, Any]], reason: str, target: str, message: str, **extra: Any) -> None:
  unresolved.append({"reason": reason, "target": target, "message": message, **extra})


def _sdof_transmissibility(r: float, zeta: float) -> float:
  num = 1.0 + (2.0 * zeta * r) ** 2
  den = (1.0 - r * r) ** 2 + (2.0 * zeta * r) ** 2
  if den <= 1e-18:
    return math.inf
  return math.sqrt(num / den)


def _check_vibration_isolators(
  units: list[dict[str, Any]],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  reports: dict[str, Any] = {}
  for idx, unit in enumerate(units):
    if not isinstance(unit, dict):
      raise ValueError(f"rotating_equipment[{idx}] must be an object, got {type(unit).__name__}.")
    uid = _text(unit.get("id"))
    f_drive = _number(unit.get("operating_freq_hz"), f"{uid}.operating_freq_hz", positive=True)
    f_nat = _number(unit.get("isolator_natural_freq_hz"), f"{uid}.isolator_natural_freq_hz", positive=True)
    zeta = _number(unit.get("damping_ratio"), f"{uid}.damping_ratio")
    max_t = _number(unit.get("max_transmissibility"), f"{uid}.max_transmissibility", positive=True)
    f_slab = _number(unit.get("floor_slab_freq_hz"), f"{uid}.floor_slab_freq_hz", positive=True)

    if None in (f_drive, f_nat, zeta, max_t):
      _add_unresolved(unresolved, "missing-vibration-params", uid, f"{uid}: missing operating/natural freq, damping, or max_transmissibility.")
      reports[uid] = {"transmissibility": None}
      continue

    r = f_drive / f_nat
    trans = _sdof_transmissibility(r, zeta)
    if not math.isfinite(trans) or trans > max_t + 1e-9:
      _add_violation(
        violations, "SRC-VIB-ISO-001", uid,
        f"{uid}: SDOF transmissibility {trans:.3f} (r={r:.2f}, zeta={zeta:.3f}) > limit {max_t:.3f}.",
        transmissibility=round(trans, 4) if math.isfinite(trans) else None, max_transmissibility=max_t,
      )
    if f_slab is not None:
      slab_ratio = f_slab / f_drive
      if 0.8 <= slab_ratio <= 1.25:
        _add_violation(
          violations, "SRC-VIB-ISO-001", uid,
          f"{uid}: floor slab modal ratio f_slab/f_drive={slab_ratio:.3f} falls inside resonance exclusion band [0.80, 1.25].",
          slab_freq_ratio=round(slab_ratio, 4),
        )
    sweep_freqs = unit.get("startup_sweep_freqs_hz") or []
    sweep_max_t = _number(unit.get("max_sweep_transmissibility"), f"{uid}.max_sweep_transmissibility", positive=True)
    if sweep_freqs and sweep_max_t is not None:
      peak_sweep = max(_sdof_transmissibility(float(sf) / f_nat, zeta) for sf in sweep_freqs)
      if peak_sweep > sweep_max_t + 1e-9:
        _add_violation(
          violations, "SRC-VIB-ISO-001", uid,
          f"{uid}: startup sweep transmissibility {peak_sweep:.2f} > limit {sweep_max_t:.2f}.",
          peak_sweep_transmissibility=round(peak_sweep, 3),
        )
    reports[uid] = {"transmissibility": round(trans, 4) if math.isfinite(trans) else None, "freq_ratio_r": round(r, 4)}
  return reports


def _check_seismic_and_anchors(
  items: list[dict[str, Any]],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  reports: dict[str, Any] = {}
  for idx, item in enumerate(items):
    if not isinstance(item, dict):
      raise ValueError(f"seismic_anchors[{idx}] must be an object, got {type(item).__name__}.")
    sid = _text(item.get("id"))
    sds = _number(item.get("sds_g"), f"{sid}.sds_g")
    wp_kn = _number(item.get("operating_weight_kn"), f"{sid}.operating_weight_kn", positive=True)
    ip = _number(item.get("ip"), f"{sid}.ip", positive=True)
    edition = str(item.get("seismic_edition", "asce7-22")).lower()
    has_722_factors = any(k in item for k in ("hf", "r_mu", "c_ar", "r_po"))

    fp_kn: float | None = None
    used_edition: str | None = None
    if None in (sds, wp_kn, ip):
      _add_unresolved(unresolved, "missing-seismic-params", sid, f"{sid}: missing sds_g, operating_weight_kn, or ip.")
    elif has_722_factors:
      hf = _number(item.get("hf"), f"{sid}.hf", positive=True)
      r_mu = _number(item.get("r_mu"), f"{sid}.r_mu", positive=True)
      c_ar = _number(item.get("c_ar"), f"{sid}.c_ar", positive=True)
      r_po = _number(item.get("r_po"), f"{sid}.r_po", positive=True)
      if None in (hf, r_mu, c_ar, r_po):
        _add_unresolved(unresolved, "missing-asce7-22-factors", sid, f"{sid}: ASCE 7-22 §13.3.1 requires hf, r_mu, c_ar, and r_po.")
      else:
        fp_raw = 0.4 * sds * ip * wp_kn * (hf / r_mu) * (c_ar / r_po)
        fp_min = 0.3 * sds * ip * wp_kn
        fp_max = 1.6 * sds * ip * wp_kn
        fp_kn = round(min(fp_max, max(fp_min, fp_raw)), 4)
        used_edition = "asce7-22"
    elif edition == "asce7-16":
      ap = _number(item.get("ap"), f"{sid}.ap", positive=True)
      rp = _number(item.get("rp"), f"{sid}.rp", positive=True)
      z_h = _number(item.get("z_over_h"), f"{sid}.z_over_h")
      if None in (ap, rp, z_h):
        _add_unresolved(unresolved, "missing-seismic-params", sid, f"{sid}: ASCE 7-16 requires ap, rp, and z_over_h.")
      else:
        fp_raw = (0.4 * ap * sds * wp_kn / (rp / ip)) * (1.0 + 2.0 * z_h)
        fp_min = 0.3 * sds * ip * wp_kn
        fp_max = 1.6 * sds * ip * wp_kn
        fp_kn = round(min(fp_max, max(fp_min, fp_raw)), 4)
        used_edition = "asce7-16"
    else:
      _add_unresolved(
        unresolved, "missing-asce7-22-factors", sid,
        f"{sid}: ASCE 7-22 §13.3.1 requires hf, r_mu, c_ar, r_po (or explicit seismic_edition='asce7-16').",
      )

    if fp_kn is not None:
      n_ua = _number(item.get("anchor_tension_demand_kn"), f"{sid}.anchor_tension_demand_kn")
      v_ua = _number(item.get("anchor_shear_demand_kn"), f"{sid}.anchor_shear_demand_kn")
      phi_nn = _number(item.get("anchor_tension_capacity_kn"), f"{sid}.anchor_tension_capacity_kn", positive=True)
      phi_vn = _number(item.get("anchor_shear_capacity_kn"), f"{sid}.anchor_shear_capacity_kn", positive=True)
      raw_omega0 = _number(item.get("overstrength_omega0"), f"{sid}.overstrength_omega0", positive=True)
      omega_0 = 1.0 if raw_omega0 is None else raw_omega0
      raw_frac = _number(item.get("shear_load_fraction"), f"{sid}.shear_load_fraction", positive=True)
      shear_frac = 1.0 if raw_frac is None else raw_frac

      if item.get("seismic_prequalified") is False:
        _add_violation(
          violations, "SRC-SEISMIC-ANCHOR-001", sid,
          f"{sid}: concrete anchors lack ACI 355.2/355.4 seismic prequalification.",
        )
      elif item.get("seismic_prequalified") is None and None not in (n_ua, v_ua, phi_nn, phi_vn):
        _add_unresolved(
          unresolved, "missing-anchor-seismic-prequalification", sid,
          f"{sid}: missing seismic_prequalified flag for anchor check.",
        )

      if None in (n_ua, v_ua, phi_nn, phi_vn):
        _add_unresolved(unresolved, "missing-anchor-capacity", sid, f"{sid}: missing anchor tension/shear demand or capacity.")
      else:
        if v_ua + 1e-6 < fp_kn * shear_frac and item.get("reaction_basis_verified") is not True:
          _add_unresolved(
            unresolved, "untraced-seismic-anchor-demand", sid,
            f"{sid}: anchor_shear_demand_kn ({v_ua:.2f} kN) < Fp*frac ({fp_kn * shear_frac:.2f} kN) without reaction_basis_verified=true.",
          )
        n_eff = n_ua * omega_0
        v_eff = v_ua * omega_0
        interaction = (n_eff / phi_nn) ** (5.0 / 3.0) + (v_eff / phi_vn) ** (5.0 / 3.0)
        if interaction > 1.0 + 1e-9:
          _add_violation(
            violations, "SRC-SEISMIC-ANCHOR-001", sid,
            f"{sid}: ACI 318 anchor tension-shear interaction {interaction:.3f} > 1.0 (omega0={omega_0}, Fp={fp_kn:.2f} kN).",
            interaction_ratio=round(interaction, 4), fp_kn=fp_kn,
          )
    reports[sid] = {"fp_kn": fp_kn, "seismic_edition": used_edition}
  return reports


def _check_pipe_thermal_expansion(
  pipes: list[dict[str, Any]],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  reports: dict[str, Any] = {}
  for idx, pipe in enumerate(pipes):
    if not isinstance(pipe, dict):
      raise ValueError(f"pipe_thermal_runs[{idx}] must be an object, got {type(pipe).__name__}.")
    pid = _text(pipe.get("id"))
    length_m = _number(pipe.get("length_m"), f"{pid}.length_m", positive=True)
    alpha = _number(pipe.get("alpha_1_per_k"), f"{pid}.alpha_1_per_k", positive=True)
    dt_k = _number(pipe.get("delta_t_k"), f"{pid}.delta_t_k")
    e_mpa = _number(pipe.get("elastic_modulus_mpa"), f"{pid}.elastic_modulus_mpa", positive=True)
    steel_area_mm2 = _number(pipe.get("wall_area_mm2"), f"{pid}.wall_area_mm2", positive=True)
    p_kpa = _number(pipe.get("pressure_kpa_g"), f"{pid}.pressure_kpa_g")
    flow_area_mm2 = _number(pipe.get("internal_area_mm2"), f"{pid}.internal_area_mm2")
    anchor_cap_kn = _number(pipe.get("anchor_capacity_kn"), f"{pid}.anchor_capacity_kn", positive=True)
    flex_factor = _number(pipe.get("restraint_factor"), f"{pid}.restraint_factor")

    if None in (length_m, alpha, dt_k, e_mpa, steel_area_mm2, p_kpa, flow_area_mm2, anchor_cap_kn, flex_factor):
      _add_unresolved(unresolved, "missing-pipe-thermexp-params", pid, f"{pid}: missing axial thermal/pressure thrust or restraint_factor parameters.")
      reports[pid] = {"check_scope": "axial-thrust-screen", "free_growth_mm": None, "total_thrust_kn": None}
      continue

    free_growth_exact = alpha * length_m * dt_k * 1000.0
    free_growth_mm = round(free_growth_exact, 4)
    thermal_thrust_kn = (e_mpa * steel_area_mm2 * alpha * dt_k * flex_factor) / 1000.0
    pressure_thrust_kn = p_kpa * (flow_area_mm2 * 1e-6)
    total_thrust_exact = thermal_thrust_kn + pressure_thrust_kn
    total_thrust_kn = round(total_thrust_exact, 3)

    if total_thrust_exact > anchor_cap_kn + 1e-9:
      _add_violation(
        violations, "SRC-THERMEXP-003", pid,
        f"{pid}: pipe thermal+pressure thrust {total_thrust_kn:.2f} kN (dL={free_growth_mm:.2f} mm) > anchor capacity {anchor_cap_kn:.2f} kN.",
        free_growth_mm=free_growth_mm, thermal_thrust_kn=round(thermal_thrust_kn, 3),
        pressure_thrust_kn=round(pressure_thrust_kn, 3), total_thrust_kn=total_thrust_kn, anchor_capacity_kn=anchor_cap_kn,
      )
    max_growth_mm = _number(pipe.get("allowed_growth_mm"), f"{pid}.allowed_growth_mm", positive=True)
    if max_growth_mm is not None and free_growth_exact > max_growth_mm + 1e-9:
      _add_violation(
        violations, "SRC-THERMEXP-003", pid,
        f"{pid}: free axial thermal growth {free_growth_mm:.2f} mm > loop/guide allowance {max_growth_mm:.2f} mm.",
        free_growth_mm=free_growth_mm, allowed_growth_mm=max_growth_mm,
      )
    reports[pid] = {"check_scope": "axial-thrust-screen", "free_growth_mm": free_growth_mm, "total_thrust_kn": total_thrust_kn}
  return reports


def _check_fsi_water_hammer(
  events: list[dict[str, Any]],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  reports: dict[str, Any] = {}
  for idx, ev in enumerate(events):
    if not isinstance(ev, dict):
      raise ValueError(f"water_hammer_events[{idx}] must be an object, got {type(ev).__name__}.")
    eid = _text(ev.get("id"))
    rho = _number(ev.get("fluid_density_kg_m3"), f"{eid}.fluid_density_kg_m3", positive=True)
    wave_a = _number(ev.get("wave_speed_m_s"), f"{eid}.wave_speed_m_s", positive=True)
    dv = _number(ev.get("delta_v_m_s"), f"{eid}.delta_v_m_s")
    area_m2 = _number(ev.get("pipe_cross_area_m2"), f"{eid}.pipe_cross_area_m2", positive=True)
    cap_kn = _number(ev.get("support_dynamic_rating_kn"), f"{eid}.support_dynamic_rating_kn", positive=True)
    moc_peak_kpa = _number(ev.get("moc_peak_surge_kpa"), f"{eid}.moc_peak_surge_kpa")
    elbow_raw = _number(ev.get("elbow_factor"), f"{eid}.elbow_factor", positive=True)
    elbow = 1.414 if elbow_raw is None else elbow_raw

    if moc_peak_kpa is not None and area_m2 is not None and cap_kn is not None:
      surge_exact = moc_peak_kpa
      fsi_exact = surge_exact * area_m2 * elbow
    elif None not in (rho, wave_a, dv, area_m2, cap_kn):
      surge_exact = (rho * wave_a * dv) / 1000.0
      fsi_exact = surge_exact * area_m2 * elbow
    else:
      _add_unresolved(unresolved, "missing-fsi-hammer-params", eid, f"{eid}: missing Joukowsky/MOC surge or support dynamic rating.")
      reports[eid] = {"surge_kpa": None, "fsi_thrust_kn": None}
      continue

    surge_kpa = round(surge_exact, 3)
    fsi_kn = round(fsi_exact, 3)
    if fsi_exact > cap_kn + 1e-9:
      _add_violation(
        violations, "SRC-FSI-HAMMER-001", eid,
        f"{eid}: transient water-hammer FSI thrust {fsi_kn:.2f} kN (dp={surge_kpa:.1f} kPa) > support dynamic rating {cap_kn:.2f} kN.",
        surge_kpa=surge_kpa, fsi_thrust_kn=fsi_kn, support_dynamic_rating_kn=cap_kn,
      )
    reports[eid] = {"surge_kpa": surge_kpa, "fsi_thrust_kn": fsi_kn}
  return reports


_SRC_PROTECTED_FIELDS = (
  "moc_peak_surge_kpa",
  "anchor_shear_demand_kn",
  "delta_t_k",
)


def src_dynamics_and_piping_study(
  study: dict[str, Any],
  *,
  derivation_manifest: dict[str, Any] | None = None,
  strict_derived: bool = False,
) -> dict[str, Any]:
  """Run deterministic SRC vibration isolation, ASCE 7-22 seismic/anchor, ASME B31.3 thermal thrust, and FSI hammer checks."""
  if not isinstance(study, dict) or study.get("schema_version") != 1 or study.get("kind") != "src-dynamics-piping-input":
    raise ValueError("Expected schema_version=1 kind='src-dynamics-piping-input'.")
  if study.get("domain") != "src":
    raise ValueError("src-dynamics-piping-input requires domain='src'.")
  frame = _text(study.get("frame"))
  baseline = _text(study.get("baseline"))
  scope = _text(study.get("scope"))
  if type(study.get("complete")) is not bool:
    raise ValueError("src-dynamics-piping-input requires boolean 'complete'.")

  violations: list[dict[str, Any]] = []
  unresolved: list[dict[str, Any]] = []

  trust_audit = audit_self_reported_fields(
    study,
    _SRC_PROTECTED_FIELDS,
    derivation_manifest,
    strict=strict_derived,
  )
  violations.extend(trust_audit["violations"])
  unresolved.extend(trust_audit["unresolved"])

  vib = study.get("rotating_equipment") or []
  seismic = study.get("seismic_anchors") or []
  pipes = study.get("pipe_thermal_runs") or []
  fsi = study.get("water_hammer_events") or []

  checks = {
    "vibration_isolation": _check_vibration_isolators(vib, violations, unresolved),
    "seismic_anchors": _check_seismic_and_anchors(seismic, violations, unresolved),
    "pipe_thermal_expansion": _check_pipe_thermal_expansion(pipes, violations, unresolved),
    "fsi_water_hammer": _check_fsi_water_hammer(fsi, violations, unresolved),
  }

  if not study["complete"]:
    _add_unresolved(unresolved, "incomplete-src-inventory", scope, "SRC dynamics/piping inventory marked complete=false.")
  if not any([vib, seismic, pipes, fsi]):
    _add_unresolved(unresolved, "empty-src-inventory", scope, "SRC study contains no equipment, anchors, pipes, or FSI events.")

  status = "fail" if violations else ("indeterminate" if unresolved else "pass")
  return {
    "schema_version": 1,
    "kind": "src-dynamics-piping-study",
    "domain": "src",
    "scope": scope,
    "baseline": baseline,
    "frame": frame,
    "status": status,
    "input_digest": canonical_digest(study),
    "checks": checks,
    "violations": violations,
    "unresolved": unresolved,
  }
