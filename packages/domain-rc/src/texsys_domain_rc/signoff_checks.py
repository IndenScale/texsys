"""Deterministic Sign-Off Readiness checks: VESDA dilution, room relief (+/-), IST coverage, Tier III/IV CCF reachability."""

from __future__ import annotations

from collections import deque
from typing import Any
import math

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
  violations.append({"rule": rule, "domain": "SIGNOFF-MULTI", "target": target, "message": message, **extra})


def _add_unresolved(unresolved: list[dict[str, Any]], reason: str, target: str, message: str, **extra: Any) -> None:
  unresolved.append({"reason": reason, "target": target, "message": message, **extra})


def _check_vesda_zones(
  zones: list[dict[str, Any]],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  reports: dict[str, Any] = {}
  for idx, z in enumerate(zones):
    if not isinstance(z, dict):
      raise ValueError(f"vesda_zones[{idx}] must be an object, got {type(z).__name__}.")
    zid = _text(z.get("id"))
    nom_obs = _number(z.get("nominal_sensitivity_obs_per_m"), f"{zid}.nominal_sensitivity_obs_per_m", positive=True)
    dil = _number(z.get("dilution_factor"), f"{zid}.dilution_factor", positive=True)
    if dil is None:
      s_flow = _number(z.get("sample_flow_lpm"), f"{zid}.sample_flow_lpm", positive=True)
      b_flow = _number(z.get("branch_flow_lpm"), f"{zid}.branch_flow_lpm", positive=True)
      if s_flow is not None and b_flow is not None:
        dil = (s_flow + b_flow) / s_flow
      elif z.get("air_changes_per_hour") is not None:
        ach = _number(z.get("air_changes_per_hour"), f"{zid}.air_changes_per_hour", positive=True) or 0.0
        dil = max(1.0, ach / 12.0)

    max_eff = _number(z.get("max_effective_obs_per_m"), f"{zid}.max_effective_obs_per_m", positive=True)
    t_trans = _number(z.get("transport_time_s"), f"{zid}.transport_time_s")
    raw_max_trans = _number(z.get("max_transport_time_s"), f"{zid}.max_transport_time_s", positive=True)
    max_trans = 60.0 if raw_max_trans is None else raw_max_trans
    witness = z.get("witnessed_smoke_test_passed")

    eff_obs: float | None = None
    if nom_obs is None or dil is None or max_eff is None or t_trans is None:
      _add_unresolved(unresolved, "missing-vesda-dilution-data", zid, f"{zid}: incomplete VESDA dilution or transport_time_s data.")
    else:
      eff_obs_exact = nom_obs * dil
      eff_obs = round(eff_obs_exact, 4)
      if eff_obs_exact > max_eff + 1e-9:
        _add_violation(
          violations, "FIRE-VESDA-003", zid,
          f"{zid}: NFPA 76 / EN 54-20 effective diluted sensitivity {eff_obs:.4f}%/m > limit {max_eff:.4f}%/m.",
          effective_obs_per_m=eff_obs, max_effective_obs_per_m=max_eff, dilution_factor=round(dil, 3),
        )
      if t_trans > max_trans + 1e-9:
        _add_violation(
          violations, "FIRE-VESDA-003", zid,
          f"{zid}: VESDA sample transport time {t_trans:.1f}s > limit {max_trans:.1f}s.",
          transport_time_s=t_trans, max_transport_time_s=max_trans,
        )

    if witness is None:
      _add_unresolved(unresolved, "missing-vesda-witness-test", zid, f"{zid}: witnessed_smoke_test_passed not recorded.")
    elif witness is False:
      _add_violation(violations, "FIRE-VESDA-003", zid, f"{zid}: witnessed smoke test failed.")
    elif witness is not True:
      raise ValueError(f"{zid}.witnessed_smoke_test_passed must be boolean or null.")

    reports[zid] = {
      "effective_obs_per_m": eff_obs,
      "dilution_factor": round(dil, 3) if dil is not None else None,
      "transport_time_s": t_trans,
    }
  return reports


def _check_clean_agent_enclosures(
  enclosures: list[dict[str, Any]],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  reports: dict[str, Any] = {}
  for idx, enc in enumerate(enclosures):
    if not isinstance(enc, dict):
      raise ValueError(f"clean_agent_enclosures[{idx}] must be an object, got {type(enc).__name__}.")
    eid = _text(enc.get("id"))
    hold_min = _number(enc.get("hold_time_min"), f"{eid}.hold_time_min")
    raw_min_hold = _number(enc.get("min_hold_time_min"), f"{eid}.min_hold_time_min", positive=True)
    min_hold = 10.0 if raw_min_hold is None else raw_min_hold
    pos_pa = _number(enc.get("peak_positive_pressure_pa"), f"{eid}.peak_positive_pressure_pa")
    max_pos = _number(enc.get("max_positive_pressure_pa"), f"{eid}.max_positive_pressure_pa", positive=True)
    neg_pa_raw = _number(enc.get("peak_negative_pressure_pa"), f"{eid}.peak_negative_pressure_pa", signed=True)
    max_neg_mag = _number(enc.get("max_negative_pressure_mag_pa"), f"{eid}.max_negative_pressure_mag_pa", positive=True)
    wall_rating = _number(enc.get("structural_enclosure_rating_pa"), f"{eid}.structural_enclosure_rating_pa", positive=True)

    if hold_min is None:
      _add_unresolved(unresolved, "missing-hold-time", eid, f"{eid}: missing clean-agent hold_time_min.")
    elif hold_min < min_hold - 1e-9:
      _add_violation(
        violations, "FIRE-ROOM-NEG-002", eid,
        f"{eid}: NFPA 2001 / ISO 14520-1 hold time {hold_min:.1f}min < minimum {min_hold:.1f}min.",
        hold_time_min=hold_min, min_hold_time_min=min_hold,
      )

    if pos_pa is None or max_pos is None:
      _add_unresolved(unresolved, "missing-positive-pressure-relief", eid, f"{eid}: missing peak_positive_pressure_pa or max_positive_pressure_pa.")
    elif pos_pa > max_pos + 1e-9:
      _add_violation(
        violations, "FIRE-ROOM-NEG-002", eid,
        f"{eid}: discharge peak positive pressure +{pos_pa:.1f}Pa > relief limit +{max_pos:.1f}Pa.",
      )

    if neg_pa_raw is None or max_neg_mag is None:
      _add_unresolved(
        unresolved, "missing-negative-pressure-relief", eid,
        f"{eid}: missing negative-pressure transient relief calculation (peak_negative_pressure_pa / max_negative_pressure_mag_pa).",
      )
    else:
      neg_mag = abs(neg_pa_raw)
      if neg_mag > max_neg_mag + 1e-9:
        _add_violation(
          violations, "FIRE-ROOM-NEG-002", eid,
          f"{eid}: discharge negative underpressure magnitude {neg_mag:.1f}Pa > vacuum relief limit {max_neg_mag:.1f}Pa.",
          negative_pressure_mag_pa=neg_mag, max_negative_pressure_mag_pa=max_neg_mag,
        )
      if wall_rating is not None and pos_pa is not None and max(pos_pa, neg_mag) > wall_rating + 1e-9:
        _add_violation(
          violations, "FIRE-ROOM-NEG-002", eid,
          f"{eid}: peak enclosure pressure {max(pos_pa, neg_mag):.1f}Pa > structural wall rating {wall_rating:.1f}Pa.",
        )

    reports[eid] = {
      "hold_time_min": hold_min,
      "peak_positive_pressure_pa": pos_pa,
      "peak_negative_pressure_pa": neg_pa_raw,
    }
  return reports


def _check_ist_coverage(
  matrices: list[dict[str, Any]],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  reports: dict[str, Any] = {}
  for idx, m in enumerate(matrices):
    if not isinstance(m, dict):
      raise ValueError(f"ist_matrices[{idx}] must be an object, got {type(m).__name__}.")
    mid = _text(m.get("id"))
    oprs = [_text(x) for x in (m.get("opr_ids") or [])]
    scenarios = [_text(x) for x in (m.get("scenario_ids") or [])]
    points = [_text(x) for x in (m.get("measurement_point_ids") or [])]
    if not oprs or not scenarios or not points:
      _add_unresolved(
        unresolved, "empty-ist-denominator", mid,
        f"{mid}: IST OPR x scenario x point matrix denominator is empty (ASHRAE Guideline 0 / Level 5).",
      )
      reports[mid] = {"coverage_pct": 0.0, "required_cells": 0, "executed_passed_cells": 0}
      continue

    mandatory_transient = [_text(s) for s in (m.get("mandatory_transient_scenarios") or [])]
    scenario_set = set(scenarios)
    missing_mand_scenarios = [ts for ts in mandatory_transient if ts not in scenario_set]
    if missing_mand_scenarios:
      _add_violation(
        violations, "IST-COVERAGE-002", mid,
        f"{mid}: mandatory transient scenario(s) {missing_mand_scenarios} missing from declared scenario_ids.",
        missing_mandatory_scenarios=missing_mand_scenarios,
      )

    waived = {tuple(w[:3]) for w in (m.get("waived_cells") or []) if len(w) >= 3}
    required = {(o, s, p) for o in oprs for s in scenarios for p in points if (o, s, p) not in waived}
    if not required:
      _add_unresolved(unresolved, "all-ist-cells-waived", mid, f"{mid}: all IST matrix cells waived; denominator empty.")
      continue

    executed: dict[tuple[str, str, str], dict[str, Any]] = {}
    for c_idx, cell in enumerate(m.get("executed_cells") or []):
      if not isinstance(cell, dict):
        raise ValueError(f"{mid}.executed_cells[{c_idx}] must be an object.")
      key = (_text(cell.get("opr_id")), _text(cell.get("scenario_id")), _text(cell.get("point_id")))
      if key in executed:
        raise ValueError(f"{mid}: duplicate executed_cells entry for {key}.")
      verdict = cell.get("passed")
      if verdict is not None and type(verdict) is not bool:
        raise ValueError(f"{mid}: cell {key} 'passed' must be boolean or null, got {verdict!r}.")
      executed[key] = cell

    passed_cells = {k for k in required if k in executed and executed[k].get("passed") is True}
    failed_cells = sorted(k for k in required if k in executed and executed[k].get("passed") is False)
    pending_cells = sorted(k for k in required if k in executed and executed[k].get("passed") is None)
    missing_cells = sorted(k for k in required if k not in executed)
    coverage_pct = round(100.0 * len(passed_cells) / len(required), 2)

    if failed_cells:
      _add_violation(
        violations, "IST-COVERAGE-002", mid,
        f"{mid}: {len(failed_cells)} IST matrix cells failed verification (first={failed_cells[0]}).",
        failed_cells=failed_cells[:10],
      )
    if pending_cells:
      _add_unresolved(
        unresolved, "pending-ist-cell-verdict", mid,
        f"{mid}: {len(pending_cells)} IST matrix cells have pending verdict passed=null (first={pending_cells[0]}).",
        pending_cells=pending_cells[:10],
      )
    if missing_cells:
      _add_violation(
        violations, "IST-COVERAGE-002", mid,
        f"{mid}: ASHRAE Guideline 0 Level 5 IST coverage {coverage_pct:.1f}% < 100% ({len(missing_cells)} unexecuted cells).",
        missing_cells_count=len(missing_cells), coverage_pct=coverage_pct,
      )

    for ts in mandatory_transient:
      ts_executed = [
        k for k in required
        if k[1] == ts and k in executed and executed[k].get("is_transient") is True and executed[k].get("passed") is True
      ]
      ts_expected = [k for k in required if k[1] == ts]
      if ts_expected and len(ts_executed) < len(ts_expected):
        _add_violation(
          violations, "IST-COVERAGE-002", mid,
          f"{mid}: mandatory transient scenario {ts!r} (e.g., EDPp/UPS transfer) lacks full transient Level 5 verification ({len(ts_executed)}/{len(ts_expected)}).",
          scenario_id=ts,
        )

    reports[mid] = {"coverage_pct": coverage_pct, "required_cells": len(required), "executed_passed_cells": len(passed_cells)}
  return reports


def _simultaneous_max_flow(
  sources: list[str],
  edges: list[dict[str, Any]],
  disabled_nodes: set[str],
  disabled_controls: set[str],
  loads: list[tuple[str, float]],
) -> float:
  """Edmonds-Karp simultaneous max-flow check against combined critical load demand."""
  super_src = "__SUPER_SRC__"
  super_sink = "__SUPER_SINK__"
  cap: dict[tuple[str, str], float] = {}
  adj: dict[str, set[str]] = {}

  def _add_arc(u: str, v: str, c: float) -> None:
    if c <= 0:
      return
    cap[(u, v)] = cap.get((u, v), 0.0) + c
    cap.setdefault((v, u), 0.0)
    adj.setdefault(u, set()).add(v)
    adj.setdefault(v, set()).add(u)

  for s in sources:
    if s not in disabled_nodes:
      _add_arc(super_src, s, 1e15)

  for e in edges:
    u, v = e["from"], e["to"]
    if u in disabled_nodes or v in disabled_nodes or e.get("node_id") in disabled_nodes:
      continue
    ctrl = e.get("control_power_source")
    if ctrl and ctrl in disabled_controls:
      continue
    _add_arc(u, v, float(e["capacity_kw"]))

  for lid, req_kw in loads:
    if lid not in disabled_nodes:
      _add_arc(lid, super_sink, req_kw)

  flow = 0.0
  while True:
    parent: dict[str, str] = {}
    q = deque([super_src])
    while q and super_sink not in parent:
      cur = q.popleft()
      for nxt in sorted(adj.get(cur, ())):
        if nxt != super_src and nxt not in parent and cap.get((cur, nxt), 0.0) > 1e-9:
          parent[nxt] = cur
          q.append(nxt)
    if super_sink not in parent:
      break
    bn = math.inf
    v = super_sink
    while v != super_src:
      u = parent[v]
      bn = min(bn, cap[(u, v)])
      v = u
    v = super_sink
    while v != super_src:
      u = parent[v]
      cap[(u, v)] -= bn
      cap[(v, u)] += bn
      v = u
    flow += bn
  return flow


def _check_topology_redundancy(
  topos: list[dict[str, Any]],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  reports: dict[str, Any] = {}
  for idx, topo in enumerate(topos):
    if not isinstance(topo, dict):
      raise ValueError(f"topology_redundancy[{idx}] must be an object, got {type(topo).__name__}.")
    tid = _text(topo.get("id"))
    tier = str(topo.get("target_tier", "III")).upper()
    sources = [_text(s) for s in (topo.get("sources") or [])]
    loads_raw = topo.get("critical_loads") or []
    edges_raw = topo.get("edges") or []
    single_fault_nodes = [_text(n) for n in (topo.get("single_fault_nodes") or [])]

    if not sources or not loads_raw or not edges_raw:
      _add_unresolved(unresolved, "incomplete-topology-graph", tid, f"{tid}: topology missing sources, critical_loads, or edges.")
      reports[tid] = {"target_tier": tier, "scenarios_checked": 0}
      continue

    loads: list[tuple[str, float]] = []
    missing_dem = False
    for l_idx, ld in enumerate(loads_raw):
      if not isinstance(ld, dict):
        raise ValueError(f"{tid}.critical_loads[{l_idx}] must be an object.")
      lid = _text(ld.get("id"))
      req_kw = _number(ld.get("required_kw"), f"{tid}.{lid}.required_kw", positive=True)
      if req_kw is None:
        missing_dem = True
        _add_unresolved(unresolved, "missing-load-demand", tid, f"{tid}: critical load {lid!r} missing required_kw.")
      else:
        loads.append((lid, req_kw))

    edges: list[dict[str, Any]] = []
    missing_cap = False
    for e_idx, e in enumerate(edges_raw):
      if not isinstance(e, dict):
        raise ValueError(f"{tid}.edges[{e_idx}] must be an object.")
      cap_kw = _number(e.get("capacity_kw"), f"{tid}.edges[{e_idx}].capacity_kw", positive=True)
      if cap_kw is None:
        missing_cap = True
        _add_unresolved(unresolved, "missing-edge-capacity", tid, f"{tid}: edge {e.get('from')}->{e.get('to')} missing finite capacity_kw.")
      else:
        edges.append({**e, "from": _text(e.get("from")), "to": _text(e.get("to")), "capacity_kw": cap_kw})

    if missing_dem or missing_cap:
      reports[tid] = {"target_tier": tier, "scenarios_checked": 0}
      continue

    total_req_kw = sum(req for _, req in loads)
    shared_ctrls = sorted({str(e.get("control_power_source")) for e in edges if e.get("control_power_source")})
    failures: list[str] = []
    scenarios_checked = 0

    scenarios_checked += 1
    if _simultaneous_max_flow(sources, edges, set(), set(), loads) + 1e-9 < total_req_kw:
      failures.append(f"baseline_simultaneous<{total_req_kw:.1f}kW")

    for fn in single_fault_nodes:
      scenarios_checked += 1
      if _simultaneous_max_flow(sources, edges, {fn}, set(), loads) + 1e-9 < total_req_kw:
        failures.append(f"node_loss:{fn}")

    for ctrl in shared_ctrls:
      scenarios_checked += 1
      if _simultaneous_max_flow(sources, edges, set(), {ctrl}, loads) + 1e-9 < total_req_kw:
        failures.append(f"shared_control_ccf:{ctrl}")

    if failures:
      _add_violation(
        violations, "TOPO-AVAIL-001", tid,
        f"{tid}: Uptime Tier {tier} / EN 50600-2-2 / TIA-942-C single-fault or simultaneous-capacity CCF failed: {failures[:5]}.",
        target_tier=tier, failures=failures[:10],
      )
    reports[tid] = {"target_tier": tier, "scenarios_checked": scenarios_checked, "failures": failures}
  return reports


_SIGNOFF_PROTECTED_FIELDS = (
  "dilution_factor",
  "transport_time_s",
  "peak_positive_pressure_pa",
  "peak_negative_pressure_pa",
  "hold_time_min",
)


def signoff_readiness_study(
  study: dict[str, Any],
  *,
  derivation_manifest: dict[str, Any] | None = None,
  strict_derived: bool = False,
) -> dict[str, Any]:
  """Run cross-cutting fire safety, IST coverage, and Tier III/IV topology CCF verification."""
  if not isinstance(study, dict) or study.get("schema_version") != 1 or study.get("kind") != "signoff-readiness-input":
    raise ValueError("Expected schema_version=1 kind='signoff-readiness-input'.")
  if study.get("domain") != "multi":
    raise ValueError("signoff-readiness-input requires domain='multi'.")
  frame = _text(study.get("frame"))
  baseline = _text(study.get("baseline"))
  scope = _text(study.get("scope"))
  if type(study.get("complete")) is not bool:
    raise ValueError("signoff-readiness-input requires boolean 'complete'.")

  violations: list[dict[str, Any]] = []
  unresolved: list[dict[str, Any]] = []

  trust_audit = audit_self_reported_fields(
    study,
    _SIGNOFF_PROTECTED_FIELDS,
    derivation_manifest,
    strict=strict_derived,
  )
  violations.extend(trust_audit["violations"])
  unresolved.extend(trust_audit["unresolved"])

  vesda = study.get("vesda_zones") or []
  enclosures = study.get("clean_agent_enclosures") or []
  ist = study.get("ist_matrices") or []
  topos = study.get("topology_redundancy") or []

  checks = {
    "vesda_zones": _check_vesda_zones(vesda, violations, unresolved),
    "clean_agent_enclosures": _check_clean_agent_enclosures(enclosures, violations, unresolved),
    "ist_matrices": _check_ist_coverage(ist, violations, unresolved),
    "topology_redundancy": _check_topology_redundancy(topos, violations, unresolved),
  }

  if not study["complete"]:
    _add_unresolved(unresolved, "incomplete-signoff-readiness", scope, "Signoff readiness input marked complete=false.")
  if not any([vesda, enclosures, ist, topos]):
    _add_unresolved(unresolved, "empty-signoff-readiness-inventory", scope, "No VESDA, clean-agent, IST, or topology entries provided.")

  status = "fail" if violations else ("indeterminate" if unresolved else "pass")
  return {
    "schema_version": 1,
    "kind": "signoff-readiness-study",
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
