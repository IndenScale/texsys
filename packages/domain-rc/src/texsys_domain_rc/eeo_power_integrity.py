"""Deterministic EEO-RC Power Integrity (PI), 800V Mt. Diablo HVDC, HPR V2 ripple, and EOL bonding verifier."""

from __future__ import annotations

import math
from typing import Any

from texsys.derivation import audit_self_reported_fields
from texsys.evidence import canonical_digest

from .netlist import _text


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
  violations.append({"rule": rule, "domain": "EEO-RC", "target": target, "message": message, **extra})


def _add_unresolved(unresolved: list[dict[str, Any]], reason: str, target: str, message: str, **extra: Any) -> None:
  unresolved.append({"reason": reason, "target": target, "message": message, **extra})


def _check_pi_droop_and_holdup(
  nodes: list[dict[str, Any]],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  reports: dict[str, Any] = {}
  for idx, node in enumerate(nodes):
    if not isinstance(node, dict):
      raise ValueError(f"pi_buses[{idx}] must be an object, got {type(node).__name__}.")
    nid = _text(node.get("id"))
    v_nom = _number(node.get("v_nominal_v"), f"{nid}.v_nominal_v", positive=True)
    v_min = _number(node.get("v_min_allowed_v"), f"{nid}.v_min_allowed_v", positive=True)
    r_ohm = _number(node.get("branch_resistance_ohm"), f"{nid}.branch_resistance_ohm")
    l_h = _number(node.get("branch_inductance_h"), f"{nid}.branch_inductance_h")
    i_step = _number(node.get("step_current_a"), f"{nid}.step_current_a")
    di_dt = _number(node.get("di_dt_a_per_s"), f"{nid}.di_dt_a_per_s")

    v_bus_min: float | None = None
    if None in (v_nom, v_min, r_ohm, l_h, i_step, di_dt):
      _add_unresolved(unresolved, "missing-pi-droop-params", nid, f"{nid}: missing busbar R/L or step dI/dt parameters.")
    else:
      dv = r_ohm * i_step + l_h * di_dt
      v_bus_min_exact = v_nom - dv
      v_bus_min = round(v_bus_min_exact, 4)
      if v_bus_min_exact < v_min - 1e-9:
        _add_violation(
          violations, "EEO-PI-DROOP-001", nid,
          f"{nid}: transient bus voltage {v_bus_min:.2f}V < allowed minimum {v_min:.2f}V (dV={dv:.2f}V).",
          v_bus_min_v=v_bus_min, v_min_allowed_v=v_min, droop_v=round(dv, 4),
        )

    c_req_mf: float | None = None
    c_eff_mf: float | None = None
    if node.get("pulse_deficit_w") is not None:
      p_def = _number(node.get("pulse_deficit_w"), f"{nid}.pulse_deficit_w", positive=True)
      dt_s = _number(node.get("pulse_duration_s"), f"{nid}.pulse_duration_s", positive=True)
      v_hi = _number(node.get("cap_v_hi_v"), f"{nid}.cap_v_hi_v", positive=True)
      v_lo = _number(node.get("cap_v_lo_v"), f"{nid}.cap_v_lo_v", positive=True)
      eta_raw = _number(node.get("discharge_efficiency"), f"{nid}.discharge_efficiency", positive=True)
      eta = 1.0 if eta_raw is None else eta_raw
      c_inst_mf = _number(node.get("installed_capacitance_mf"), f"{nid}.installed_capacitance_mf", positive=True)
      aging_raw = _number(node.get("aging_derating_pct"), f"{nid}.aging_derating_pct")
      aging_pct = 0.0 if aging_raw is None else aging_raw
      esr_raw = _number(node.get("esr_ohm"), f"{nid}.esr_ohm")
      esr_ohm = 0.0 if esr_raw is None else esr_raw

      if None in (p_def, dt_s, v_hi, v_lo, c_inst_mf):
        _add_unresolved(unresolved, "missing-cap-holdup-params", nid, f"{nid}: missing capacitor hold-up parameters.")
      else:
        i_peak_approx = p_def / max(1.0, v_lo)
        v_lo_eff = v_lo + i_peak_approx * esr_ohm
        if v_hi <= v_lo_eff:
          _add_violation(
            violations, "EEO-PI-DROOP-001", nid,
            f"{nid}: effective capacitor lower voltage {v_lo_eff:.2f}V (including ESR drop) >= V_hi {v_hi:.2f}V.",
          )
        else:
          c_req_mf_exact = ((2.0 * p_def * dt_s) / (eta * (v_hi ** 2 - v_lo_eff ** 2))) * 1000.0
          c_eff_mf_exact = c_inst_mf * (1.0 - aging_pct / 100.0)
          c_req_mf = round(c_req_mf_exact, 4)
          c_eff_mf = round(c_eff_mf_exact, 4)
          if c_eff_mf_exact < c_req_mf_exact - 1e-9:
            _add_violation(
              violations, "EEO-PI-DROOP-001", nid,
              f"{nid}: aged effective capacitance {c_eff_mf:.2f}mF < required {c_req_mf:.2f}mF for {p_def/1000:.1f}kW x {dt_s*1000:.1f}ms pulse.",
              c_effective_mf=c_eff_mf, c_required_mf=c_req_mf,
            )

    reports[nid] = {"v_bus_min_v": v_bus_min, "c_required_mf": c_req_mf, "c_effective_mf": c_eff_mf}
  return reports


def _check_hvdc_800v(
  racks: list[dict[str, Any]],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  reports: dict[str, Any] = {}
  for idx, rk in enumerate(racks):
    if not isinstance(rk, dict):
      raise ValueError(f"hvdc_800v_racks[{idx}] must be an object, got {type(rk).__name__}.")
    rid = _text(rk.get("id"))
    nl_pos = _number(rk.get("no_load_pos_to_com_v"), f"{rid}.no_load_pos_to_com_v")
    nl_neg = _number(rk.get("no_load_neg_to_com_v"), f"{rid}.no_load_neg_to_com_v", signed=True)
    fl_pos = _number(rk.get("full_load_pos_to_com_v"), f"{rid}.full_load_pos_to_com_v")
    fl_neg = _number(rk.get("full_load_neg_to_com_v"), f"{rid}.full_load_neg_to_com_v", signed=True)
    settling_ms = _number(rk.get("settling_time_ms"), f"{rid}.settling_time_ms")
    src_gnd = rk.get("source_grounding_scheme")
    dst_gnd = rk.get("load_grounding_scheme")

    if None in (nl_pos, nl_neg, fl_pos, fl_neg, settling_ms) or not src_gnd or not dst_gnd:
      _add_unresolved(unresolved, "missing-hvdc-800v-basis", rid, f"{rid}: missing Mt. Diablo bipolar voltages, settling_time_ms, or grounding scheme.")
      reports[rid] = {"status": "indeterminate"}
      continue

    if src_gnd != dst_gnd:
      _add_violation(
        violations, "EEO-HVDC-800V-001", rid,
        f"{rid}: grounding mismatch between source ({src_gnd}) and rack ({dst_gnd}).",
      )
    # OCP Mt. Diablo v1.0.0 Table 4 steady-state tolerance is +/-0.5%
    nl_diff = nl_pos - nl_neg
    fl_diff = fl_pos - fl_neg
    nl_tol = 410.0 * 0.005
    fl_tol = 400.0 * 0.005
    if not (
      (410.0 - nl_tol - 1e-9 <= nl_pos <= 410.0 + nl_tol + 1e-9)
      and (-410.0 - nl_tol - 1e-9 <= nl_neg <= -410.0 + nl_tol + 1e-9)
      and (820.0 - 2 * nl_tol - 1e-9 <= nl_diff <= 820.0 + 2 * nl_tol + 1e-9)
    ):
      _add_violation(
        violations, "EEO-HVDC-800V-001", rid,
        f"{rid}: Mt. Diablo no-load rails (+{nl_pos}/{nl_neg}V, diff={nl_diff}V) outside Table 4 (+/-410V / 820V +/-0.5%: 815.9..824.1V).",
      )
    if not (
      (400.0 - fl_tol - 1e-9 <= fl_pos <= 400.0 + fl_tol + 1e-9)
      and (-400.0 - fl_tol - 1e-9 <= fl_neg <= -400.0 + fl_tol + 1e-9)
      and (800.0 - 2 * fl_tol - 1e-9 <= fl_diff <= 800.0 + 2 * fl_tol + 1e-9)
    ):
      _add_violation(
        violations, "EEO-HVDC-800V-001", rid,
        f"{rid}: Mt. Diablo full-load rails (+{fl_pos}/{fl_neg}V, diff={fl_diff}V) outside Table 4 (+/-400V / 800V +/-0.5%: 796.0..804.0V).",
      )
    if settling_ms > 3.0 + 1e-9:
      _add_violation(
        violations, "EEO-HVDC-800V-001", rid,
        f"{rid}: transient settling time {settling_ms:.2f}ms > Mt. Diablo §7.3.3 3.0ms limit.",
        settling_time_ms=settling_ms,
      )
    reports[rid] = {"no_load_diff_v": round(nl_diff, 3), "full_load_diff_v": round(fl_diff, 3), "settling_time_ms": settling_ms}
  return reports


def _check_hprv2_ripple(
  shelves: list[dict[str, Any]],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  reports: dict[str, Any] = {}
  for idx, sh in enumerate(shelves):
    if not isinstance(sh, dict):
      raise ValueError(f"hprv2_shelves[{idx}] must be an object, got {type(sh).__name__}.")
    sid = _text(sh.get("id"))
    ripple = _number(sh.get("measured_ripple_mvpp"), f"{sid}.measured_ripple_mvpp")
    bw = _number(sh.get("measurement_bandwidth_mhz"), f"{sid}.measurement_bandwidth_mhz", positive=True)
    res_load = sh.get("steady_resistive_load")
    diff_probe = sh.get("differential_probe")
    if ripple is None or bw is None or res_load is not True or bw < 20.0 - 1e-9 or diff_probe is False:
      _add_unresolved(
        unresolved, "invalid-ripple-measurement-bw", sid,
        f"{sid}: HPR V2 §5.2 requires measured_ripple_mvpp at >= 20 MHz bandwidth under steady resistive load (differential measurement).",
      )
    elif ripple >= 500.0 - 1e-9:
      _add_violation(
        violations, "EEO-HPRV2-RIPPLE-001", sid,
        f"{sid}: ORv3 HPR V2 output ripple {ripple:.1f} mVpp violates strict < 500 mVpp.",
        measured_ripple_mvpp=ripple,
      )
    reports[sid] = {"measured_ripple_mvpp": ripple, "measurement_bandwidth_mhz": bw}
  return reports


def _check_bonding_eol(
  bonds: list[dict[str, Any]],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  reports: dict[str, Any] = {}
  for idx, bd in enumerate(bonds):
    if not isinstance(bd, dict):
      raise ValueError(f"bonding_paths[{idx}] must be an object, got {type(bd).__name__}.")
    bid = _text(bd.get("id"))
    i_fault = _number(bd.get("fault_current_a"), f"{bid}.fault_current_a", positive=True)
    u_max = _number(bd.get("max_touch_voltage_v"), f"{bid}.max_touch_voltage_v", positive=True)
    z_eol_exact = _number(bd.get("z_eol_ohm"), f"{bid}.z_eol_ohm")
    if z_eol_exact is None:
      z_bol = _number(bd.get("z_bol_ohm"), f"{bid}.z_bol_ohm")
      alpha = _number(bd.get("corrosion_growth_per_year"), f"{bid}.corrosion_growth_per_year")
      years = _number(bd.get("design_life_years"), f"{bid}.design_life_years")
      if None not in (z_bol, alpha, years):
        z_eol_exact = z_bol * (1.0 + alpha * years)

    u_touch: float | None = None
    z_eol: float | None = round(z_eol_exact, 6) if z_eol_exact is not None else None
    if None in (i_fault, u_max, z_eol_exact):
      _add_unresolved(unresolved, "missing-bonding-eol-params", bid, f"{bid}: missing fault_current_a, max_touch_voltage_v, or EOL impedance.")
    else:
      u_touch_exact = i_fault * z_eol_exact
      u_touch = round(u_touch_exact, 4)
      if u_touch_exact > u_max + 1e-9:
        _add_violation(
          violations, "EEO-BONDAGE-002", bid,
          f"{bid}: EOL touch voltage {u_touch:.2f}V (I={i_fault:.0f}A x Z_eol={z_eol:.4f}Ohm) > limit {u_max:.2f}V.",
          u_touch_v=u_touch, max_touch_voltage_v=u_max, z_eol_ohm=z_eol,
        )
    reports[bid] = {"z_eol_ohm": z_eol, "u_touch_v": u_touch}
  return reports


_EEO_PI_PROTECTED_FIELDS = (
  "v_nominal_v",
  "branch_resistance_ohm",
  "branch_inductance_h",
  "z_eol_ohm",
)


def eeo_power_integrity_study(
  study: dict[str, Any],
  *,
  derivation_manifest: dict[str, Any] | None = None,
  strict_derived: bool = False,
) -> dict[str, Any]:
  """Run deterministic EEO-RC Power Integrity, 800V Mt. Diablo, HPR V2 ripple, and EOL bonding checks."""
  if not isinstance(study, dict) or study.get("schema_version") != 1 or study.get("kind") != "eeo-power-integrity-input":
    raise ValueError("Expected schema_version=1 kind='eeo-power-integrity-input'.")
  if study.get("domain") != "eeo":
    raise ValueError("eeo-power-integrity-input requires domain='eeo'.")
  frame = _text(study.get("frame"))
  baseline = _text(study.get("baseline"))
  scope = _text(study.get("scope"))
  if type(study.get("complete")) is not bool:
    raise ValueError("eeo-power-integrity-input requires boolean 'complete'.")

  violations: list[dict[str, Any]] = []
  unresolved: list[dict[str, Any]] = []

  trust_audit = audit_self_reported_fields(
    study,
    _EEO_PI_PROTECTED_FIELDS,
    derivation_manifest,
    strict=strict_derived,
  )
  violations.extend(trust_audit["violations"])
  unresolved.extend(trust_audit["unresolved"])

  pi_nodes = study.get("pi_buses") or []
  hvdc_racks = study.get("hvdc_800v_racks") or []
  hprv2_shelves = study.get("hprv2_shelves") or []
  bonding_paths = study.get("bonding_paths") or []

  checks = {
    "pi_droop_holdup": _check_pi_droop_and_holdup(pi_nodes, violations, unresolved),
    "hvdc_800v": _check_hvdc_800v(hvdc_racks, violations, unresolved),
    "hprv2_ripple": _check_hprv2_ripple(hprv2_shelves, violations, unresolved),
    "bonding_eol": _check_bonding_eol(bonding_paths, violations, unresolved),
  }

  if not study["complete"]:
    _add_unresolved(unresolved, "incomplete-eeo-pi-inventory", scope, "EEO power integrity inventory marked complete=false.")
  if not any([pi_nodes, hvdc_racks, hprv2_shelves, bonding_paths]):
    _add_unresolved(unresolved, "empty-eeo-pi-inventory", scope, "EEO power integrity study contains no buses, racks, shelves, or bonds.")

  status = "fail" if violations else ("indeterminate" if unresolved else "pass")
  return {
    "schema_version": 1,
    "kind": "eeo-power-integrity-study",
    "domain": "eeo",
    "scope": scope,
    "baseline": baseline,
    "frame": frame,
    "status": status,
    "input_digest": canonical_digest(study),
    "checks": checks,
    "violations": violations,
    "unresolved": unresolved,
  }
