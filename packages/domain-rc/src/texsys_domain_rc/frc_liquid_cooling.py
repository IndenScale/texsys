"""Deterministic FRC liquid-cooling verifier: chemistry/materials, filtration, flushing, subcooling, NPSH, couplers, dew margin."""

from __future__ import annotations

import math
from typing import Any

from texsys.derivation import audit_self_reported_fields
from texsys.evidence import canonical_digest

from .netlist import _text

G_M_S2 = 9.80665
COUPLER_LIMITS = {
  "uqd04-v2": {"rated_flow_lpm": 6.44, "max_flow_lpm": 6.44, "max_working_kpa_g": 689.0, "min_burst_kpa_g": 2068.0},
  "orv3-bmqc": {"rated_flow_lpm": 9.0, "max_flow_lpm": 9.0, "max_working_kpa_g": 344.7, "min_burst_kpa_g": None},
}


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
  violations.append({"rule": rule, "domain": "FRC", "target": target, "message": message, **extra})


def _add_unresolved(unresolved: list[dict[str, Any]], reason: str, target: str, message: str, **extra: Any) -> None:
  unresolved.append({"reason": reason, "target": target, "message": message, **extra})


def _water_vapor_pressure_kpa(temp_c: float) -> float:
  if temp_c < 0.0 or temp_c > 374.0:
    raise ValueError(f"Water temperature {temp_c} C outside Antoine correlation domain [0, 374] C.")
  if temp_c <= 100.0:
    a, b, c = 8.07131, 1730.63, 233.426
  else:
    a, b, c = 8.14019, 1810.94, 244.485
  p_mmhg = 10.0 ** (a - b / (c + temp_c))
  return p_mmhg * 0.133322368


def _water_boiling_point_c(abs_pressure_kpa: float) -> float:
  if abs_pressure_kpa < 0.611 or abs_pressure_kpa > 22000.0:
    raise ValueError(f"Water absolute pressure {abs_pressure_kpa} kPa outside Antoine domain [0.611, 22000] kPa.")
  p_mmhg = abs_pressure_kpa / 0.133322368
  if abs_pressure_kpa <= 101.325:
    a, b, c = 8.07131, 1730.63, 233.426
  else:
    a, b, c = 8.14019, 1810.94, 244.485
  return b / (a - math.log10(p_mmhg)) - c


def _magnus_dew_point_c(dry_bulb_c: float, rh_pct: float) -> float:
  if not (0.0 < rh_pct <= 100.0):
    raise ValueError(f"Relative humidity {rh_pct}% outside physical domain (0, 100].")
  rh = rh_pct / 100.0
  a, b = 17.625, 243.04
  gamma = math.log(rh) + (a * dry_bulb_c) / (b + dry_bulb_c)
  return (b * gamma) / (a - gamma)


def _check_materials_and_chemistry(
  loops: list[dict[str, Any]],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  reports: dict[str, Any] = {}
  for idx, lp in enumerate(loops):
    if not isinstance(lp, dict):
      raise ValueError(f"coolant_loops[{idx}] must be an object, got {type(lp).__name__}.")
    lid = _text(lp.get("id"))
    fluid = str(lp.get("fluid_kind", "")).lower()
    metals = {str(m).lower() for m in (lp.get("wetted_metals") or [])}
    elastomers = {str(e).lower() for e in (lp.get("elastomers") or [])}

    if not fluid or not metals or not elastomers:
      _add_unresolved(unresolved, "missing-material-compatibility-list", lid, f"{lid}: missing fluid_kind, wetted_metals, or elastomers.")
    else:
      is_aqueous = any(k in fluid for k in ("water", "pg25", "glycol"))
      if is_aqueous and "bare_aluminum" in metals and any(m in metals for m in ("copper", "brass", "stainless_steel")):
        _add_violation(
          violations, "FRC-MATCOMP-001", lid,
          f"{lid}: galvanic couple bare_aluminum + {sorted(metals & {'copper', 'brass', 'stainless_steel'})} in aqueous coolant.",
        )
      if is_aqueous and "epdm" not in elastomers and "fkm" not in elastomers and "ptfe" not in elastomers:
        _add_unresolved(unresolved, "unqualified-elastomer-for-aqueous", lid, f"{lid}: elastomer {sorted(elastomers)} unverified for aqueous coolant.")
      if any(k in fluid for k in ("oil", "hydrocarbon", "dielectric")) and "epdm" in elastomers:
        _add_violation(
          violations, "FRC-MATCOMP-001", lid,
          f"{lid}: EPDM elastomer is incompatible with dielectric/hydrocarbon fluid {fluid!r}.",
        )

    ph = _number(lp.get("ph"), f"{lid}.ph", positive=True)
    cl_ppm = _number(lp.get("chloride_ppm"), f"{lid}.chloride_ppm")
    cond = _number(lp.get("conductivity_us_cm"), f"{lid}.conductivity_us_cm")
    res_alk = _number(lp.get("reserve_alkalinity_ratio"), f"{lid}.reserve_alkalinity_ratio")
    pg_vol = _number(lp.get("pg_vol_pct"), f"{lid}.pg_vol_pct")

    if None in (ph, cl_ppm, cond) or ("pg25" in fluid and pg_vol is None):
      _add_unresolved(unresolved, "missing-coolant-chemistry", lid, f"{lid}: incomplete coolant chemistry parameters.")
    else:
      max_cond = 2500.0 if ("pg" in fluid or "glycol" in fluid) else 100.0
      if not (8.0 <= ph <= 10.5):
        _add_violation(violations, "FRC-MATCOMP-001", lid, f"{lid}: coolant pH {ph:.2f} outside [8.0, 10.5].")
      if cl_ppm >= 25.0:
        _add_violation(violations, "FRC-MATCOMP-001", lid, f"{lid}: coolant chloride {cl_ppm:.2f} ppm >= 25 ppm ceiling.")
      if cond > max_cond + 1e-9:
        _add_violation(violations, "FRC-MATCOMP-001", lid, f"{lid}: conductivity {cond:.1f} uS/cm > limit {max_cond:.1f} uS/cm.")
      if "pg25" in fluid and pg_vol is not None and not (24.5 <= pg_vol <= 29.5):
        _add_violation(violations, "FRC-MATCOMP-001", lid, f"{lid}: PG25 concentration {pg_vol:.1f} vol% outside [24.5, 29.5]%.")
      if res_alk is not None and res_alk < 0.7 - 1e-9:
        _add_violation(violations, "FRC-MATCOMP-001", lid, f"{lid}: reserve alkalinity ratio {res_alk:.2f} < 0.70 fresh fluid ratio.")

    reports[lid] = {"fluid_kind": fluid, "ph": ph, "chloride_ppm": cl_ppm, "conductivity_us_cm": cond}
  return reports


def _check_filtration_and_flushing(
  loops: list[dict[str, Any]],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  reports: dict[str, Any] = {}
  for lp in loops:
    lid = _text(lp.get("id"))
    micro_um = _number(lp.get("microchannel_width_um"), f"{lid}.microchannel_width_um", positive=True)
    filt_um = _number(lp.get("filter_rating_um"), f"{lid}.filter_rating_um", positive=True)
    rating_kind = str(lp.get("filter_rating_kind", "")).lower()
    beta_ratio = _number(lp.get("filter_beta_ratio"), f"{lid}.filter_beta_ratio", positive=True)
    fouled_dp = _number(lp.get("fouled_filter_dp_kpa"), f"{lid}.fouled_filter_dp_kpa")
    max_filt_dp = _number(lp.get("max_filter_dp_kpa"), f"{lid}.max_filter_dp_kpa", positive=True)

    if micro_um is not None:
      if filt_um is None or rating_kind != "absolute" or beta_ratio is None or beta_ratio < 200.0 - 1e-9:
        _add_unresolved(
          unresolved, "unqualified-microchannel-filtration", lid,
          f"{lid}: microchannel protection requires absolute filter rating with beta >= 200 (nominal labels insufficient).",
        )
      elif filt_um > 0.5 * micro_um + 1e-9:
        _add_violation(
          violations, "FRC-FILT-FOUL-001", lid,
          f"{lid}: filter rating {filt_um:.1f} um > 0.5 x microchannel width {micro_um:.1f} um.",
          filter_rating_um=filt_um, microchannel_width_um=micro_um,
        )
      if fouled_dp is not None and max_filt_dp is not None and fouled_dp > max_filt_dp + 1e-9:
        _add_violation(
          violations, "FRC-FILT-FOUL-001", lid,
          f"{lid}: fouled filter dP {fouled_dp:.1f} kPa > allowed budget {max_filt_dp:.1f} kPa.",
        )

    flush_vols = _number(lp.get("flush_circulation_volumes"), f"{lid}.flush_circulation_volumes")
    ntu = _number(lp.get("flush_turbidity_ntu"), f"{lid}.flush_turbidity_ntu")
    sample_ts = _number(lp.get("flush_sample_epoch_s"), f"{lid}.flush_sample_epoch_s")
    rework_ts = _number(lp.get("last_pipe_rework_epoch_s"), f"{lid}.last_pipe_rework_epoch_s")
    passivated = lp.get("passivation_verified")

    if flush_vols is not None or ntu is not None:
      if None in (flush_vols, ntu, sample_ts, rework_ts) or passivated is not True:
        _add_unresolved(
          unresolved, "incomplete-flush-record", lid,
          f"{lid}: pre-commissioning flush requires volumes, NTU, passivation_verified=true, and sample/rework timestamps.",
        )
      else:
        if sample_ts <= rework_ts:
          _add_unresolved(
            unresolved, "stale-flush-sample-after-rework", lid,
            f"{lid}: flush sample ({sample_ts}) precedes or equals last pipe rework ({rework_ts}); sample is stale.",
          )
        if flush_vols < 8.0 - 1e-9:
          _add_violation(violations, "FRC-CLEAN-001", lid, f"{lid}: flush circulation {flush_vols:.1f} volumes < 8.0 (OCP Table 8).")
        if ntu >= 5.0:
          _add_violation(violations, "FRC-CLEAN-001", lid, f"{lid}: flush turbidity {ntu:.2f} NTU >= 5.0 NTU (OCP §4.4.1).")

    reports[lid] = {"filter_rating_um": filt_um, "flush_circulation_volumes": flush_vols, "flush_turbidity_ntu": ntu}
  return reports


def _check_subcooling_and_npsh(
  pumps_and_plates: list[dict[str, Any]],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  reports: dict[str, Any] = {}
  for idx, item in enumerate(pumps_and_plates):
    if not isinstance(item, dict):
      raise ValueError(f"coldplates_and_pumps[{idx}] must be an object, got {type(item).__name__}.")
    iid = _text(item.get("id"))
    t_out = _number(item.get("plate_outlet_temp_c"), f"{iid}.plate_outlet_temp_c", signed=True)
    p_abs = _number(item.get("plate_abs_pressure_kpa"), f"{iid}.plate_abs_pressure_kpa", positive=True)
    min_sub = _number(item.get("min_subcooling_k"), f"{iid}.min_subcooling_k")
    pg_raw = _number(item.get("pg_boiling_elevation_k"), f"{iid}.pg_boiling_elevation_k")
    pg_elev = 0.0 if pg_raw is None else pg_raw
    subcooling_k: float | None = None
    has_sub_any = any(item.get(k) is not None for k in ("plate_outlet_temp_c", "plate_abs_pressure_kpa", "min_subcooling_k"))
    ran_sub = False
    if t_out is not None and p_abs is not None and min_sub is not None:
      ran_sub = True
      t_sat = _water_boiling_point_c(p_abs) + pg_elev
      sub_exact = t_sat - t_out
      subcooling_k = round(sub_exact, 3)
      if sub_exact < min_sub - 1e-9:
        _add_violation(
          violations, "FRC-BOIL-002", iid,
          f"{iid}: cold-plate subcooling {subcooling_k:.2f} K (Tsat={t_sat:.2f}C - Tout={t_out:.2f}C) < {min_sub:.2f} K.",
          subcooling_k=subcooling_k, min_subcooling_k=min_sub,
        )
      t_wall = _number(item.get("max_wall_temp_c"), f"{iid}.max_wall_temp_c", signed=True)
      onb_sup = _number(item.get("onb_superheat_limit_k"), f"{iid}.onb_superheat_limit_k")
      if t_wall is not None and onb_sup is not None and (t_wall - t_sat) > onb_sup + 1e-9:
        _add_violation(
          violations, "FRC-BOIL-002", iid,
          f"{iid}: local wall superheat {t_wall - t_sat:.2f} K > onset-of-nucleate-boiling limit {onb_sup:.2f} K.",
        )
    elif has_sub_any:
      _add_unresolved(unresolved, "incomplete-coldplate-subcooling-inputs", iid, f"{iid}: incomplete plate subcooling fields.")

    p_suc_abs = _number(item.get("pump_suction_abs_kpa"), f"{iid}.pump_suction_abs_kpa", positive=True)
    t_pump = _number(item.get("pump_fluid_temp_c"), f"{iid}.pump_fluid_temp_c", signed=True)
    rho_raw = _number(item.get("fluid_density_kg_m3"), f"{iid}.fluid_density_kg_m3", positive=True)
    rho = 1020.0 if rho_raw is None else rho_raw
    v_suc_raw = _number(item.get("suction_velocity_m_s"), f"{iid}.suction_velocity_m_s")
    v_suc = 0.0 if v_suc_raw is None else v_suc_raw
    npsh_r = _number(item.get("npsh_r_m"), f"{iid}.npsh_r_m")
    npsh_margin = _number(item.get("npsh_margin_m"), f"{iid}.npsh_margin_m")
    npsh_ratio = _number(item.get("npsh_margin_ratio"), f"{iid}.npsh_margin_ratio", positive=True)
    npsh_a: float | None = None
    has_pump_any = any(item.get(k) is not None for k in ("pump_suction_abs_kpa", "pump_fluid_temp_c", "npsh_r_m", "npsh_margin_m", "npsh_margin_ratio"))
    ran_npsh = False
    if p_suc_abs is not None and t_pump is not None and npsh_r is not None:
      if npsh_margin is None and npsh_ratio is None:
        _add_unresolved(unresolved, "missing-npsh-margin-basis", iid, f"{iid}: HI 9.6.1 requires explicit npsh_margin_m or npsh_margin_ratio.")
      else:
        ran_npsh = True
        pv_kpa = _number(item.get("vapor_pressure_kpa"), f"{iid}.vapor_pressure_kpa")
        if pv_kpa is None:
          pv_kpa = _water_vapor_pressure_kpa(t_pump)
        npsh_a_exact = ((p_suc_abs - pv_kpa) * 1000.0) / (rho * G_M_S2) + (v_suc * v_suc) / (2.0 * G_M_S2)
        npsh_a = round(npsh_a_exact, 3)
        req_npsh = (npsh_r + npsh_margin) if npsh_margin is not None else (npsh_r * float(npsh_ratio))
        if npsh_ratio is not None and npsh_margin is not None:
          req_npsh = max(npsh_r + npsh_margin, npsh_r * npsh_ratio)
        if npsh_a_exact < req_npsh - 1e-9:
          _add_violation(
            violations, "FRC-NPSH-001", iid,
            f"{iid}: pump NPSHa {npsh_a:.2f} m < required {req_npsh:.2f} m (HI 9.6.1).",
            npsh_a_m=npsh_a, required_npsh_m=round(req_npsh, 3),
          )
    elif has_pump_any:
      _add_unresolved(unresolved, "incomplete-pump-npsh-inputs", iid, f"{iid}: incomplete HI 9.6.1 NPSH inputs.")

    if not ran_sub and not ran_npsh and not has_sub_any and not has_pump_any:
      _add_unresolved(
        unresolved, "incomplete-coldplate-or-pump-inputs", iid,
        f"{iid}: coldplates_and_pumps entry has neither complete subcooling nor complete NPSH inputs.",
      )
    reports[iid] = {"subcooling_k": subcooling_k, "npsh_a_m": npsh_a}
  return reports


def _check_branch_couplers(
  manifolds: list[dict[str, Any]],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any]]:
  reports: dict[str, Any] = {}
  trc_exports: dict[str, Any] = {}
  for idx, mf in enumerate(manifolds):
    if not isinstance(mf, dict):
      raise ValueError(f"branch_manifolds[{idx}] must be an object, got {type(mf).__name__}.")
    mid = _text(mf.get("id"))
    fam = str(mf.get("coupler_family", "")).lower()
    if fam not in COUPLER_LIMITS:
      _add_unresolved(unresolved, "unknown-coupler-family", mid, f"{mid}: unknown coupler_family {fam!r}.")
      unresolved[-1]["rule"] = "FRC-COUPLER-BRANCH-001"
      continue
    if mf.get("mate_qualified") is not True:
      _add_unresolved(unresolved, "unqualified-coupler-mate", mid, f"{mid}: coupler mating pair not qualified (mate_qualified != true).")
      continue

    lim = COUPLER_LIMITS[fam]
    raw_total = mf.get("total_branches")
    raw_iso = mf.get("isolated_branches", 0)
    if type(raw_total) is not int or type(raw_iso) is not int or raw_total <= 0 or raw_iso < 0 or raw_iso >= raw_total:
      raise ValueError(f"{mid}: total_branches ({raw_total!r}) and isolated_branches ({raw_iso!r}) must be integers with 0 <= isolated < total.")
    n_total = raw_total
    n_isolated = raw_iso
    n_active = n_total - n_isolated

    q_liq_kw = _number(mf.get("liquid_heat_kw"), f"{mid}.liquid_heat_kw", positive=True)
    cp_kj = _number(mf.get("cp_kj_kg_k"), f"{mid}.cp_kj_kg_k", positive=True)
    rho_kg_l = _number(mf.get("rho_kg_l"), f"{mid}.rho_kg_l", positive=True)
    dt_k = _number(mf.get("delta_t_k"), f"{mid}.delta_t_k", positive=True)
    op_p = _number(mf.get("operating_pressure_kpa_g"), f"{mid}.operating_pressure_kpa_g")
    cap_to_limit = bool(mf.get("controller_caps_branch_flow", False))

    if None in (q_liq_kw, cp_kj, rho_kg_l, dt_k, op_p):
      _add_unresolved(unresolved, "missing-branch-thermal-flow", mid, f"{mid}: missing liquid_heat_kw/cp/rho/delta_t/pressure.")
      continue

    m_dot_req = q_liq_kw / (cp_kj * dt_k)
    total_flow_lpm_exact = (m_dot_req / rho_kg_l) * 60.0
    branch_flow_exact = total_flow_lpm_exact / n_active
    branch_flow_lpm = round(branch_flow_exact, 4)

    rated_flow = lim["rated_flow_lpm"]
    qual_max_flow = _number(mf.get("supplier_max_flow_lpm"), f"{mid}.supplier_max_flow_lpm", positive=True)
    max_flow = qual_max_flow if (fam == "uqd04-v2" and qual_max_flow is not None) else lim["max_flow_lpm"]
    comp_max_p = _number(mf.get("component_max_working_kpa_g"), f"{mid}.component_max_working_kpa_g", positive=True)
    eff_max_p = min(lim["max_working_kpa_g"], comp_max_p) if comp_max_p is not None else lim["max_working_kpa_g"]

    capped_kw = q_liq_kw
    deficit_kw = 0.0

    if op_p > eff_max_p + 1e-9:
      _add_violation(
        violations, "FRC-COUPLER-BRANCH-001", mid,
        f"{mid}: manifold operating pressure {op_p:.1f} kPa(g) > limit {eff_max_p:.1f} kPa(g).",
      )

    if fam == "uqd04-v2" and branch_flow_exact > rated_flow + 1e-9 and qual_max_flow is None:
      _add_unresolved(
        unresolved, "uqd04-exceeds-rated-without-supplier-limit", mid,
        f"{mid}: UQD04 flow {branch_flow_lpm:.3f} L/min > 6.44 L/min Table 6 rated flow without explicit supplier_max_flow_lpm qualification.",
      )

    if branch_flow_exact > max_flow + 1e-9:
      max_active_lpm = max_flow * n_active
      max_m_dot = (max_active_lpm / 60.0) * rho_kg_l
      capped_kw = round(max_m_dot * cp_kj * dt_k, 4)
      deficit_kw = round(q_liq_kw - capped_kw, 4)
      _add_violation(
        violations, "FRC-COUPLER-BRANCH-001", mid,
        (
          f"{mid}: {n_active}/{n_total} active branches require {branch_flow_lpm:.2f} L/min/branch > "
          f"{fam} limit {max_flow:.2f} L/min (capped heat={capped_kw:.2f} kW, deficit={deficit_kw:.2f} kW)."
        ),
        active_branches=n_active,
        total_branches=n_total,
        branch_flow_lpm=branch_flow_lpm,
        max_branch_flow_lpm=max_flow,
        capped_heat_kw=capped_kw,
        heat_deficit_kw=deficit_kw,
        cap_enforced=cap_to_limit,
      )

    if "available_lpm" in mf:
      available_kw = mf["available_lpm"] * rho_kg_l * cp_kj * dt_k / 60
      capped_kw = round(min(capped_kw, available_kw), 4)
      deficit_kw = round(q_liq_kw - capped_kw, 4)
    rep = {
      "coupler_family": fam,
      "active_branches": n_active,
      "total_branches": n_total,
      "required_total_flow_lpm": round(total_flow_lpm_exact, 4),
      "branch_flow_basis": "required-at-design-delta-t",
      "required_branch_flow_lpm": branch_flow_lpm,
      "branch_flow_lpm": branch_flow_lpm,
      "rated_flow_lpm": rated_flow,
      "max_branch_flow_lpm": max_flow,
      "capped_heat_kw": capped_kw,
      "heat_deficit_kw": deficit_kw,
    }
    reports[mid] = rep
    trc_exports[mid] = {
      "liquid_heat_demand_kw": q_liq_kw,
      "deliverable_liquid_heat_kw": capped_kw,
      "heat_deficit_kw": deficit_kw,
    }
  return reports, trc_exports


def _check_condensation_dew_margin(
  surfaces: list[dict[str, Any]],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  reports: dict[str, Any] = {}
  for idx, sf in enumerate(surfaces):
    if not isinstance(sf, dict):
      raise ValueError(f"exposed_surfaces[{idx}] must be an object, got {type(sf).__name__}.")
    sid = _text(sf.get("id"))
    t_surf = _number(sf.get("surface_temp_c"), f"{sid}.surface_temp_c", signed=True)
    t_air = _number(sf.get("room_air_temp_c"), f"{sid}.room_air_temp_c")
    rh = _number(sf.get("room_rh_pct"), f"{sid}.room_rh_pct", positive=True)
    req_margin = _number(sf.get("required_dew_margin_k"), f"{sid}.required_dew_margin_k")
    t_dew = _number(sf.get("room_dew_point_c"), f"{sid}.room_dew_point_c", signed=True)

    if t_surf is None or req_margin is None or (t_dew is None and (t_air is None or rh is None)):
      _add_unresolved(unresolved, "missing-condensation-params", sid, f"{sid}: missing surface temp, dew point, or required margin.")
      continue
    if t_dew is None:
      t_dew = round(_magnus_dew_point_c(t_air, rh), 3)
    margin_k = round(t_surf - t_dew, 3)
    if margin_k < req_margin - 1e-9:
      _add_violation(
        violations, "FRC-TRC-DEW-001", sid,
        f"{sid}: surface-to-dew margin {margin_k:.2f} K (Tsurf={t_surf:.1f}C, Tdew={t_dew:.1f}C) < {req_margin:.2f} K.",
        surface_temp_c=t_surf, dew_point_c=t_dew, margin_k=margin_k, required_dew_margin_k=req_margin,
      )
    reports[sid] = {"surface_temp_c": t_surf, "dew_point_c": t_dew, "margin_k": margin_k}
  return reports


_FRC_PROTECTED_FIELDS = (
  "wetted_metals",
  "elastomers",
  "branch_flow_lpm",
  "outlet_temp_c",
  "plate_outlet_temp_c",
  "pump_npsh_available_m",
  "pump_suction_abs_kpa",
)


def frc_liquid_cooling_study(
  study: dict[str, Any],
  *,
  derivation_manifest: dict[str, Any] | None = None,
  strict_derived: bool = False,
) -> dict[str, Any]:
  """Run deterministic FRC checks covering materials, filtration, flushing, boiling/NPSH, couplers, and dew margin."""
  if not isinstance(study, dict) or study.get("schema_version") != 1 or study.get("kind") != "frc-liquid-cooling-input":
    raise ValueError("Expected schema_version=1 kind='frc-liquid-cooling-input'.")
  if study.get("domain") != "frc":
    raise ValueError("frc-liquid-cooling-input requires domain='frc'.")
  frame = _text(study.get("frame"))
  baseline = _text(study.get("baseline"))
  scope = _text(study.get("scope"))
  if type(study.get("complete")) is not bool:
    raise ValueError("frc-liquid-cooling-input requires boolean 'complete'.")

  violations: list[dict[str, Any]] = []
  unresolved: list[dict[str, Any]] = []

  trust_audit = audit_self_reported_fields(
    study,
    _FRC_PROTECTED_FIELDS,
    derivation_manifest,
    strict=strict_derived,
  )
  violations.extend(trust_audit["violations"])
  unresolved.extend(trust_audit["unresolved"])

  loops = study.get("coolant_loops") or []
  thermo_hyd = study.get("coldplates_and_pumps") or []
  manifolds = study.get("branch_manifolds") or []
  surfaces = study.get("exposed_surfaces") or []

  branch_reports, trc_exports = _check_branch_couplers(manifolds, violations, unresolved)
  checks = {
    "materials_chemistry": _check_materials_and_chemistry(loops, violations, unresolved),
    "filtration_flushing": _check_filtration_and_flushing(loops, violations, unresolved),
    "subcooling_npsh": _check_subcooling_and_npsh(thermo_hyd, violations, unresolved),
    "branch_couplers": branch_reports,
    "condensation_dew": _check_condensation_dew_margin(surfaces, violations, unresolved),
  }

  if not study["complete"]:
    _add_unresolved(unresolved, "incomplete-frc-inventory", scope, "FRC liquid-cooling inventory marked complete=false.")
  if not any([loops, thermo_hyd, manifolds, surfaces]):
    _add_unresolved(unresolved, "empty-frc-inventory", scope, "FRC study contains no coolant loops, plates/pumps, manifolds, or surfaces.")

  status = "fail" if violations else ("indeterminate" if unresolved else "pass")
  return {
    "schema_version": 1,
    "kind": "frc-liquid-cooling-study",
    "domain": "frc",
    "scope": scope,
    "baseline": baseline,
    "frame": frame,
    "status": status,
    "input_digest": canonical_digest(study),
    "checks": checks,
    "cross_domain_exports": {"trc_branch_heat_deficits": trc_exports},
    "violations": violations,
    "unresolved": unresolved,
  }
