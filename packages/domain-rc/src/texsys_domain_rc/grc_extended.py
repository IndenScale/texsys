"""Deterministic extended GRC (routing curvature, tray fill, service envelopes, live expansion, rotated transit)."""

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


def _add_violation(
  violations: list[dict[str, Any]],
  rule: str,
  target: str,
  message: str,
  **extra: Any,
) -> None:
  violations.append({"rule": rule, "domain": "GRC", "target": target, "message": message, **extra})


def _add_unresolved(
  unresolved: list[dict[str, Any]],
  reason: str,
  target: str,
  message: str,
  **extra: Any,
) -> None:
  unresolved.append({"reason": reason, "target": target, "message": message, **extra})


def _dist3(a: list[float], b: list[float]) -> float:
  return math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)


def _menger_radius(p0: list[float], p1: list[float], p2: list[float]) -> float | None:
  a = _dist3(p0, p1)
  b = _dist3(p1, p2)
  c = _dist3(p2, p0)
  if a <= 1e-12 or b <= 1e-12 or c <= 1e-12:
    return None
  u = [p1[i] - p0[i] for i in range(3)]
  v = [p2[i] - p0[i] for i in range(3)]
  cross = [
    u[1] * v[2] - u[2] * v[1],
    u[2] * v[0] - u[0] * v[2],
    u[0] * v[1] - u[1] * v[0],
  ]
  twice_area = math.sqrt(sum(val * val for val in cross))
  if twice_area <= 1e-12:
    return math.inf
  return (a * b * c) / (2.0 * twice_area)


def _aabb_overlap(box_a: dict[str, Any], box_b: dict[str, Any], tol: float = 0.0) -> bool:
  a_min = box_a["min_m"]
  a_max = box_a["max_m"]
  b_min = box_b["min_m"]
  b_max = box_b["max_m"]
  for i in range(3):
    if (a_max[i] + tol) <= b_min[i] + 1e-9 or (b_max[i] + tol) <= a_min[i] + 1e-9:
      return False
  return True


def _check_cable_routing(
  routes: list[dict[str, Any]],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  reports: dict[str, Any] = {}
  for rt in routes:
    rid = _text(rt.get("id"))
    waypoints = rt.get("waypoints_m")
    min_inst = _number(rt.get("min_bend_radius_installed_m"), f"{rid}.min_bend_radius_installed_m", positive=True)
    min_pull = _number(rt.get("min_bend_radius_pulling_m"), f"{rid}.min_bend_radius_pulling_m", positive=True)
    state = str(rt.get("state", "installed"))
    req_r = min_pull if state == "pulling" and min_pull is not None else min_inst

    if req_r is None:
      _add_unresolved(unresolved, "missing-bend-radius-limit", rid, f"{rid}: missing min_bend_radius_installed_m.")
      reports[rid] = {"min_observed_radius_m": None}
      continue

    observed_radii: list[float] = []
    for vr in rt.get("vertex_bend_radii_m") or []:
      val = _number(vr, f"{rid}.vertex_bend_radii_m", positive=True)
      if val is not None:
        observed_radii.append(val)

    if isinstance(waypoints, list) and len(waypoints) >= 3:
      for idx in range(1, len(waypoints) - 1):
        r_m = _menger_radius(waypoints[idx - 1], waypoints[idx], waypoints[idx + 1])
        if r_m is not None and math.isfinite(r_m):
          observed_radii.append(round(r_m, 6))
    elif not observed_radii and (not isinstance(waypoints, list) or len(waypoints) < 2):
      _add_unresolved(unresolved, "missing-route-geometry", rid, f"{rid}: missing waypoints_m or vertex_bend_radii_m.")
      reports[rid] = {"min_observed_radius_m": None}
      continue

    loop_r = _number(rt.get("service_loop_radius_m"), f"{rid}.service_loop_radius_m", positive=True)
    if loop_r is not None:
      observed_radii.append(loop_r)

    min_obs = min(observed_radii) if observed_radii else math.inf
    if math.isfinite(min_obs) and min_obs < req_r - 1e-9:
      _add_violation(
        violations, "GRC-CABLE-BEND-001", rid,
        f"{rid}: minimum bend radius {min_obs * 1000.0:.1f} mm < required {req_r * 1000.0:.1f} mm ({state}).",
        min_observed_radius_m=min_obs, required_min_radius_m=req_r, state=state,
      )
    reports[rid] = {"min_observed_radius_m": min_obs if math.isfinite(min_obs) else None, "required_min_radius_m": req_r}
  return reports


def _check_tray_fill(
  trays: list[dict[str, Any]],
  eeo_bundles: dict[str, Any],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  reports: dict[str, Any] = {}
  for idx, tray in enumerate(trays):
    if not isinstance(tray, dict):
      raise ValueError(f"pathway_trays[{idx}] must be an object, got {type(tray).__name__}.")
    tid = _text(tray.get("id"))
    usable_mm2 = _number(tray.get("usable_area_mm2"), f"{tid}.usable_area_mm2", positive=True)
    max_fill = _number(tray.get("max_fill_ratio"), f"{tid}.max_fill_ratio", positive=True)
    if usable_mm2 is None or max_fill is None:
      _add_unresolved(unresolved, "missing-tray-capacity", tid, f"{tid}: missing usable_area_mm2 or max_fill_ratio.")
      reports[tid] = {"fill_ratio": None}
      continue

    total_area_mm2 = 0.0
    missing_od = False
    for c_idx, item in enumerate(tray.get("cables") or []):
      if not isinstance(item, dict):
        raise ValueError(f"{tid}.cables[{c_idx}] must be an object.")
      cnt = item.get("count", 1)
      if type(cnt) is not int or cnt <= 0:
        raise ValueError(f"{tid}.cables[{c_idx}].count must be a positive integer, got {cnt!r}.")
      od = _number(item.get("outer_diameter_mm"), f"{tid}.cable.outer_diameter_mm", positive=True)
      if od is None:
        missing_od = True
        _add_unresolved(unresolved, "missing-cable-od", tid, f"{tid}.cables[{c_idx}]: missing outer_diameter_mm.")
      else:
        total_area_mm2 += cnt * math.pi * (0.5 * od) ** 2

    bundle = eeo_bundles.get(tid)
    if isinstance(bundle, dict):
      b_area = _number(bundle.get("total_area_mm2"), f"{tid}.bundle.total_area_mm2")
      if b_area is not None:
        total_area_mm2 += b_area
      b_bend = _number(bundle.get("min_bend_radius_m"), f"{tid}.bundle.min_bend_radius_m")
      t_bend = _number(tray.get("min_bend_radius_m"), f"{tid}.min_bend_radius_m")
      if b_bend is not None and t_bend is not None and t_bend < b_bend - 1e-9:
        _add_violation(
          violations, "GRC-CABLE-BEND-001", tid,
          f"{tid}: tray bend radius {t_bend * 1000.0:.1f} mm < bundled cable min bend {b_bend * 1000.0:.1f} mm.",
          tray_bend_m=t_bend, required_bend_m=b_bend,
        )

    fill_ratio_exact = total_area_mm2 / usable_mm2
    fill_ratio = round(fill_ratio_exact, 6)
    if fill_ratio_exact > max_fill + 1e-9:
      _add_violation(
        violations, "GRC-TRAY-FILL-001", tid,
        f"{tid}: tray cross-sectional fill ratio {fill_ratio:.3f} > limit {max_fill:.3f}.",
        fill_ratio=fill_ratio, max_fill_ratio=max_fill, total_area_mm2=round(total_area_mm2, 2),
      )
    reports[tid] = {
      "total_area_mm2": None if missing_od else round(total_area_mm2, 2),
      "fill_ratio": None if missing_od else fill_ratio,
      "max_fill_ratio": max_fill,
    }
  return reports


def _check_service_envelopes(
  envelopes: list[dict[str, Any]],
  obstacles: list[dict[str, Any]],
  obstacles_complete: Any,
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  reports: dict[str, Any] = {}
  if envelopes and obstacles_complete is not True:
    _add_unresolved(
      unresolved, "incomplete-obstacle-inventory", "service_envelopes",
      "Service envelope check requires explicit obstacles_complete=true.",
    )
  for idx, env in enumerate(envelopes):
    if not isinstance(env, dict):
      raise ValueError(f"service_envelopes[{idx}] must be an object, got {type(env).__name__}.")
    eid = _text(env.get("id"))
    s_tol = _number(env.get("survey_tolerance_m"), f"{eid}.survey_tolerance_m")
    p_tol = _number(env.get("placement_tolerance_m"), f"{eid}.placement_tolerance_m")
    tol = (0.0 if s_tol is None else s_tol) + (0.0 if p_tol is None else p_tol)
    hits = [obs["id"] for obs in obstacles if _aabb_overlap(env, obs, tol=tol)]
    if hits:
      _add_violation(
        violations, "GRC-SERVICE-ENV-001", eid,
        f"{eid}: swept service envelope ({env.get('kind', 'service')}) collides with obstacles {hits} (tol={tol:.3f}m).",
        colliding_obstacles=hits, tolerance_m=tol,
      )
    reports[eid] = {"kind": env.get("kind", "service"), "colliding_obstacles": hits}
  return reports


def _check_live_expansion(
  zones: list[dict[str, Any]],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  reports: dict[str, Any] = {}
  for idx, lz in enumerate(zones):
    if not isinstance(lz, dict):
      raise ValueError(f"live_expansion_zones[{idx}] must be an object, got {type(lz).__name__}.")
    lid = _text(lz.get("id"))
    barrier_ok = lz.get("dust_barrier_verified")
    sealed_ok = lz.get("airtight_partition_sealed")
    rigging_overlap = lz.get("rigging_overlaps_energized_zone")
    if barrier_ok is None or sealed_ok is None or rigging_overlap is None:
      _add_unresolved(unresolved, "missing-live-expansion-survey", lid, f"{lid}: missing live-expansion barrier or rigging survey.")
    else:
      if not bool(barrier_ok) or not bool(sealed_ok) or bool(rigging_overlap):
        _add_violation(
          violations, "GRC-LIVEEXP-003", lid,
          f"{lid}: live expansion isolation failed (barrier={barrier_ok}, sealed={sealed_ok}, rigging_overlap={rigging_overlap}).",
        )
    reports[lid] = {"dust_barrier_verified": barrier_ok, "rigging_overlaps_energized_zone": rigging_overlap}
  return reports


def _check_rotated_transits(
  transits: list[dict[str, Any]],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  reports: dict[str, Any] = {}
  for idx, tr in enumerate(transits):
    if not isinstance(tr, dict):
      raise ValueError(f"rotated_transits[{idx}] must be an object, got {type(tr).__name__}.")
    tid = _text(tr.get("id"))
    w = _number(tr.get("width_m"), f"{tid}.width_m", positive=True)
    d = _number(tr.get("depth_m"), f"{tid}.depth_m", positive=True)
    clear_w = _number(tr.get("opening_clear_width_m"), f"{tid}.opening_clear_width_m", positive=True)
    if None in (w, d, clear_w):
      _add_unresolved(unresolved, "missing-rotated-transit-dims", tid, f"{tid}: missing width_m, depth_m, or opening_clear_width_m.")
      reports[tid] = {"max_projected_width_m": None}
      continue

    angles_deg = list(tr.get("rotation_angles_deg") or [])
    max_cont = _number(tr.get("continuous_sweep_max_deg"), f"{tid}.continuous_sweep_max_deg")
    if not angles_deg and max_cont is None:
      _add_unresolved(unresolved, "missing-rotation-angles", tid, f"{tid}: specify rotation_angles_deg or continuous_sweep_max_deg.")
      continue

    worst_w_exact = 0.0
    worst_deg = 0.0
    for ang in angles_deg:
      rad = math.radians(float(ang))
      proj = abs(w * math.cos(rad)) + abs(d * math.sin(rad))
      if proj > worst_w_exact:
        worst_w_exact = proj
        worst_deg = float(ang)

    if max_cont is not None:
      theta_star = math.degrees(math.atan2(d, w))
      for cand in (0.0, min(max_cont, theta_star), max_cont):
        rad = math.radians(cand)
        proj = abs(w * math.cos(rad)) + abs(d * math.sin(rad))
        if proj > worst_w_exact:
          worst_w_exact = proj
          worst_deg = cand

    worst_w = round(worst_w_exact, 6)
    if worst_w_exact > clear_w + 1e-9:
      _add_violation(
        violations, "GRC-TRANSIT-ROT-002", tid,
        f"{tid}: rotated projection {worst_w:.3f}m at {worst_deg:.1f}deg > opening clear width {clear_w:.3f}m.",
        max_projected_width_m=worst_w, critical_angle_deg=round(worst_deg, 2), opening_clear_width_m=clear_w,
      )
    reports[tid] = {"max_projected_width_m": worst_w, "critical_angle_deg": round(worst_deg, 2), "opening_clear_width_m": clear_w}
  return reports


_GRC_PROTECTED_FIELDS = (
  "min_bend_radius_m",
  "pathway_fill_ratio",
  "actual_clearance_m",
)


def grc_routing_and_service_study(
  study: dict[str, Any],
  *,
  derivation_manifest: dict[str, Any] | None = None,
  strict_derived: bool = False,
) -> dict[str, Any]:
  """Run deterministic extended GRC checks for routing, tray fill, service envelopes, live expansion, and rotation."""
  if not isinstance(study, dict) or study.get("schema_version") != 1 or study.get("kind") != "grc-routing-and-service-input":
    raise ValueError("Expected schema_version=1 kind='grc-routing-and-service-input'.")
  if study.get("domain") != "grc":
    raise ValueError("grc-routing-and-service-input requires domain='grc'.")
  frame = _text(study.get("frame"))
  baseline = _text(study.get("baseline"))
  scope = _text(study.get("scope"))
  if type(study.get("complete")) is not bool:
    raise ValueError("grc-routing-and-service-input requires boolean 'complete'.")

  violations: list[dict[str, Any]] = []
  unresolved: list[dict[str, Any]] = []

  trust_audit = audit_self_reported_fields(
    study,
    _GRC_PROTECTED_FIELDS,
    derivation_manifest,
    strict=strict_derived,
  )
  violations.extend(trust_audit["violations"])
  unresolved.extend(trust_audit["unresolved"])

  cable_routes = study.get("cable_routes") or []
  trays = study.get("pathway_trays") or []
  eeo_bundles = study.get("eeo_pathway_bundles") or {}
  envelopes = study.get("service_envelopes") or []
  obstacles = study.get("obstacles") or []
  obstacles_complete = study.get("obstacles_complete")
  live_exp = study.get("live_expansion_zones") or []
  rot_transits = study.get("rotated_transits") or []

  checks = {
    "cable_routing": _check_cable_routing(cable_routes, violations, unresolved),
    "tray_fill": _check_tray_fill(trays, eeo_bundles, violations, unresolved),
    "service_envelopes": _check_service_envelopes(envelopes, obstacles, obstacles_complete, violations, unresolved),
    "live_expansion": _check_live_expansion(live_exp, violations, unresolved),
    "rotated_transits": _check_rotated_transits(rot_transits, violations, unresolved),
  }

  if not study["complete"]:
    _add_unresolved(unresolved, "incomplete-grc-inventory", scope, "GRC routing/service inventory marked complete=false.")
  if not any([cable_routes, trays, envelopes, live_exp, rot_transits]):
    _add_unresolved(unresolved, "empty-grc-inventory", scope, "GRC study contains no routes, trays, envelopes, or transits.")

  status = "fail" if violations else ("indeterminate" if unresolved else "pass")
  return {
    "schema_version": 1,
    "kind": "grc-routing-and-service-study",
    "domain": "grc",
    "scope": scope,
    "baseline": baseline,
    "frame": frame,
    "status": status,
    "input_digest": canonical_digest(study),
    "checks": checks,
    "violations": violations,
    "unresolved": unresolved,
  }
