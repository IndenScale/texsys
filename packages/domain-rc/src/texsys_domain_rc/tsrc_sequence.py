"""Deterministic TSRC (Timing & Sequence Rule Check) evaluator for cold-start, fault recovery and operations."""

from __future__ import annotations

from collections import deque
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


def _validate_header(doc: Any, kind: str) -> tuple[str, str]:
  if not isinstance(doc, dict) or doc.get("schema_version") != 1 or doc.get("kind") != kind:
    raise ValueError(f"Expected schema_version=1 kind={kind!r}.")
  if doc.get("domain") != "tsrc":
    raise ValueError(f"{kind} requires domain='tsrc'.")
  return _text(doc.get("frame")), _text(doc.get("baseline"))


def _add_violation(violations: list[dict[str, Any]], rule: str, target: str, message: str, **extra: Any) -> None:
  violations.append({"rule": rule, "domain": "TSRC", "target": target, "message": message, **extra})


def _add_unresolved(unresolved: list[dict[str, Any]], reason: str, target: str, message: str, **extra: Any) -> None:
  unresolved.append({"reason": reason, "target": target, "message": message, **extra})


def _evaluate_cold_start(
  system: dict[str, Any],
  procedures: dict[str, Any],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  nodes = system.get("boot_nodes") or []
  by_id: dict[str, dict[str, Any]] = {}
  for node in nodes:
    nid = _text(node.get("id"))
    if nid in by_id:
      raise ValueError(f"Duplicate boot_node id: {nid}")
    by_id[nid] = node

  adj: dict[str, list[str]] = {nid: [] for nid in by_id}
  indegree: dict[str, int] = {nid: 0 for nid in by_id}
  missing_prereqs = False

  for nid, node in sorted(by_id.items()):
    for pre in node.get("prerequisites") or []:
      if pre not in by_id:
        missing_prereqs = True
        _add_unresolved(
          unresolved, "missing-boot-prerequisite", nid,
          f"Boot node {nid!r} references unknown prerequisite {pre!r}.",
          prerequisite=pre,
        )
      else:
        adj[pre].append(nid)
        indegree[nid] += 1

  batches = procedures.get("boot_batches") or []
  node_to_batch_idx: dict[str, int] = {}
  node_scheduled_start: dict[str, float] = {}
  for b_idx, batch in enumerate(batches):
    bid_pre = _text(batch.get("id"))
    sched_pre = _number(batch.get("scheduled_start_s"), f"{bid_pre}.scheduled_start_s")
    for nid in batch.get("nodes") or []:
      node_to_batch_idx[nid] = b_idx
      if sched_pre is not None:
        node_scheduled_start[nid] = max(node_scheduled_start.get(nid, 0.0), sched_pre)

  queue = deque(sorted(nid for nid, deg in indegree.items() if deg == 0))
  order: list[str] = []
  earliest_start: dict[str, float | None] = {nid: 0.0 for nid in by_id}
  ready_s: dict[str, float | None] = {}

  while queue:
    cur = queue.popleft()
    order.append(cur)
    cur_node = by_id[cur]
    dur = _number(cur_node.get("startup_s"), f"{cur}.startup_s")
    st = earliest_start[cur]
    if st is None or dur is None:
      ready_s[cur] = None
      if dur is None:
        _add_unresolved(
          unresolved, "missing-startup-duration", cur,
          f"Boot node {cur!r} missing startup_s.",
        )
    else:
      actual_start = max(st, node_scheduled_start.get(cur, 0.0))
      ready_s[cur] = round(actual_start + dur, 4)

    for nxt in sorted(adj[cur]):
      if ready_s[cur] is None:
        earliest_start[nxt] = None
      elif earliest_start[nxt] is not None:
        earliest_start[nxt] = max(earliest_start[nxt], ready_s[cur])
      indegree[nxt] -= 1
      if indegree[nxt] == 0:
        queue.append(nxt)

  cycle_nodes = sorted(nid for nid in by_id if nid not in order)
  if cycle_nodes:
    _add_violation(
      violations, "TSRC-COLDSTART-DEADLOCK", "cold-start-dag",
      f"Black-start prerequisite cycle blocks nodes: {cycle_nodes}.",
      cycle_nodes=cycle_nodes,
    )

  max_cold_start_s = _number(procedures.get("max_cold_start_s"), "max_cold_start_s", positive=True)
  total_ready_exact: float | None = None
  total_ready_s: float | None = None
  if not cycle_nodes and not missing_prereqs:
    if by_id and all(ready_s.get(nid) is not None for nid in by_id):
      total_ready_exact = max(float(ready_s[nid]) for nid in by_id)
      total_ready_s = round(total_ready_exact, 4)
    elif not by_id:
      if max_cold_start_s is not None:
        _add_unresolved(
          unresolved, "empty-boot-graph", "cold-start-dag",
          "Cold-start max_cold_start_s is set, but boot_nodes is empty.",
        )
      else:
        total_ready_exact = 0.0
        total_ready_s = 0.0

  if max_cold_start_s is not None and total_ready_exact is not None and total_ready_exact > max_cold_start_s + 1e-9:
    _add_violation(
      violations, "TSRC-COLDSTART-DEADLINE", "cold-start-dag",
      f"Total cold-start ready time {total_ready_s:.2f}s > deadline {max_cold_start_s:.2f}s.",
      total_ready_s=total_ready_s, max_cold_start_s=max_cold_start_s,
    )

  buses = system.get("buses") or {}
  running_steady_kw: dict[str, float] = {}
  batch_reports = []
  for b_idx, batch in enumerate(batches):
    bid = _text(batch.get("id"))
    bus_id = _text(batch.get("bus_id"))
    scheduled_start_s = _number(batch.get("scheduled_start_s"), f"{bid}.scheduled_start_s")
    bus_spec = buses.get(bus_id)
    if bus_spec is None:
      _add_unresolved(unresolved, "missing-bus-spec", bid, f"Batch {bid!r} references unknown bus {bus_id!r}.")
      continue
    max_step_kw = _number(bus_spec.get("max_step_kw"), f"{bus_id}.max_step_kw", positive=True)
    max_total_kw = _number(bus_spec.get("max_total_kw"), f"{bus_id}.max_total_kw", positive=True)
    step_inrush = 0.0
    batch_steady = 0.0
    missing_kw = False
    for nid in batch.get("nodes") or []:
      node = by_id.get(nid)
      if node is None:
        missing_kw = True
        _add_unresolved(unresolved, "unknown-batch-node", bid, f"Batch {bid!r} references unknown node {nid!r}.")
        continue
      for pre in node.get("prerequisites") or []:
        if scheduled_start_s is not None:
          pre_ready = ready_s.get(pre)
          if pre_ready is not None and pre_ready > scheduled_start_s + 1e-9:
            _add_violation(
              violations, "TSRC-BATCH-PRECEDENCE", bid,
              f"Batch {bid!r} node {nid!r} scheduled_start_s={scheduled_start_s:.2f}s < prerequisite {pre!r} ready_s={pre_ready:.2f}s.",
              node=nid, prerequisite=pre, scheduled_start_s=scheduled_start_s, prerequisite_ready_s=pre_ready,
            )
        elif pre in node_to_batch_idx and node_to_batch_idx[pre] >= b_idx:
          _add_violation(
            violations, "TSRC-BATCH-PRECEDENCE", bid,
            f"Batch {bid!r} (#{b_idx}) energizes {nid!r} before prerequisite {pre!r} in batch #{node_to_batch_idx[pre]}.",
            node=nid, prerequisite=pre,
          )
      inrush = _number(node.get("peak_inrush_kw"), f"{nid}.peak_inrush_kw")
      steady = _number(node.get("steady_kw"), f"{nid}.steady_kw")
      if inrush is None or steady is None:
        missing_kw = True
        _add_unresolved(unresolved, "missing-inrush-data", nid, f"Boot node {nid!r} missing peak_inrush_kw or steady_kw.")
        continue
      step_inrush += inrush
      batch_steady += steady

    prior_kw = running_steady_kw.get(bus_id, 0.0)
    peak_total_kw = round(prior_kw + step_inrush, 4)
    if not missing_kw:
      if max_step_kw is not None and step_inrush > max_step_kw + 1e-9:
        _add_violation(
          violations, "TSRC-COLDSTART-INRUSH", bid,
          f"Batch {bid!r} step inrush {step_inrush:.1f}kW > bus {bus_id!r} step cap {max_step_kw:.1f}kW.",
          bus_id=bus_id, step_inrush_kw=round(step_inrush, 3), max_step_kw=max_step_kw,
        )
      if max_total_kw is not None and peak_total_kw > max_total_kw + 1e-9:
        _add_violation(
          violations, "TSRC-COLDSTART-INRUSH", bid,
          f"Batch {bid!r} total bus load {peak_total_kw:.1f}kW > bus {bus_id!r} total cap {max_total_kw:.1f}kW.",
          bus_id=bus_id, peak_total_kw=peak_total_kw, max_total_kw=max_total_kw,
        )
      running_steady_kw[bus_id] = round(prior_kw + batch_steady, 4)
    batch_reports.append({
      "id": bid,
      "bus_id": bus_id,
      "scheduled_start_s": scheduled_start_s,
      "step_inrush_kw": round(step_inrush, 3),
      "peak_total_kw": peak_total_kw,
    })

  return {
    "topological_order": order,
    "cycle_nodes": cycle_nodes,
    "total_ready_s": total_ready_s,
    "batches": batch_reports,
  }


_ISO8528_5_LIMITS = {
  "G1": {
    "max_freq_drop_pct": 15.0,
    "max_freq_overshoot_pct": 18.0,
    "max_voltage_dip_pct": 25.0,
    "max_freq_recovery_s": 10.0,
    "max_voltage_recovery_s": 10.0,
  },
  "G2": {
    "max_freq_drop_pct": 10.0,
    "max_freq_overshoot_pct": 12.0,
    "max_voltage_dip_pct": 20.0,
    "max_freq_recovery_s": 5.0,
    "max_voltage_recovery_s": 6.0,
  },
  "G3": {
    "max_freq_drop_pct": 7.0,
    "max_freq_overshoot_pct": 10.0,
    "max_voltage_dip_pct": 15.0,
    "max_freq_recovery_s": 3.0,
    "max_voltage_recovery_s": 4.0,
  },
}


def _tighten_limit(class_max: float, override: float | None) -> float:
  return min(class_max, override) if override is not None else class_max


def _evaluate_genset_steps(
  procedures: dict[str, Any],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  reports: dict[str, Any] = {}
  for gcase in procedures.get("genset_step_cases") or []:
    gid = _text(gcase.get("id"))
    cls = str(gcase.get("performance_class", "G2")).upper()
    defaults = _ISO8528_5_LIMITS.get(cls)
    if defaults is None:
      raise ValueError(f"{gid}: unknown ISO 8528-5 performance_class {cls!r}; expected G1/G2/G3.")
    f_drop = _number(gcase.get("freq_drop_pct"), f"{gid}.freq_drop_pct")
    f_over = _number(gcase.get("freq_overshoot_pct"), f"{gid}.freq_overshoot_pct")
    v_dip = _number(gcase.get("voltage_dip_pct"), f"{gid}.voltage_dip_pct")
    rec_common = _number(gcase.get("recovery_s"), f"{gid}.recovery_s")
    f_rec = _number(gcase.get("freq_recovery_s"), f"{gid}.freq_recovery_s")
    v_rec = _number(gcase.get("voltage_recovery_s"), f"{gid}.voltage_recovery_s")
    if f_rec is None:
      f_rec = rec_common
    if v_rec is None:
      v_rec = rec_common

    if None in (f_drop, f_over, v_dip, f_rec, v_rec):
      _add_unresolved(unresolved, "missing-genset-step-metrics", gid, f"{gid}: incomplete ISO 8528-5 step response metrics.")
      reports[gid] = {"performance_class": cls, "status": "indeterminate"}
      continue

    lim_drop = _tighten_limit(defaults["max_freq_drop_pct"], _number(gcase.get("max_freq_drop_pct"), f"{gid}.max_freq_drop_pct", positive=True))
    lim_over = _tighten_limit(defaults["max_freq_overshoot_pct"], _number(gcase.get("max_freq_overshoot_pct"), f"{gid}.max_freq_overshoot_pct", positive=True))
    lim_vdip = _tighten_limit(defaults["max_voltage_dip_pct"], _number(gcase.get("max_voltage_dip_pct"), f"{gid}.max_voltage_dip_pct", positive=True))
    lim_rec_common = _number(gcase.get("max_recovery_s"), f"{gid}.max_recovery_s", positive=True)
    lim_f_rec = _tighten_limit(defaults["max_freq_recovery_s"], _number(gcase.get("max_freq_recovery_s"), f"{gid}.max_freq_recovery_s", positive=True) or lim_rec_common)
    lim_v_rec = _tighten_limit(defaults["max_voltage_recovery_s"], _number(gcase.get("max_voltage_recovery_s"), f"{gid}.max_voltage_recovery_s", positive=True) or lim_rec_common)

    exceeded: list[str] = []
    if f_drop > lim_drop + 1e-9:
      exceeded.append(f"freq_drop={f_drop:.2f}%>{lim_drop:.2f}%")
    if f_over > lim_over + 1e-9:
      exceeded.append(f"freq_overshoot={f_over:.2f}%>{lim_over:.2f}%")
    if v_dip > lim_vdip + 1e-9:
      exceeded.append(f"voltage_dip={v_dip:.2f}%>{lim_vdip:.2f}%")
    if f_rec > lim_f_rec + 1e-9:
      exceeded.append(f"freq_recovery={f_rec:.2f}s>{lim_f_rec:.2f}s")
    if v_rec > lim_v_rec + 1e-9:
      exceeded.append(f"voltage_recovery={v_rec:.2f}s>{lim_v_rec:.2f}s")
    step_pct = _number(gcase.get("step_load_pct"), f"{gid}.step_load_pct")
    rated_step = _number(gcase.get("rated_step_acceptance_pct"), f"{gid}.rated_step_acceptance_pct", positive=True)
    if step_pct is not None and rated_step is not None and step_pct > rated_step + 1e-9:
      exceeded.append(f"step_load={step_pct:.1f}%>rated={rated_step:.1f}%")

    if exceeded:
      _add_violation(
        violations, "TSRC-GENSET-STEP-001", gid,
        f"Genset step {gid!r} (ISO 8528-5 Class {cls}) exceeded limits: {', '.join(exceeded)}.",
        performance_class=cls, exceeded=exceeded,
      )
    reports[gid] = {
      "performance_class": cls,
      "freq_drop_pct": f_drop,
      "freq_overshoot_pct": f_over,
      "voltage_dip_pct": v_dip,
      "freq_recovery_s": f_rec,
      "voltage_recovery_s": v_rec,
    }
  return reports


def _evaluate_fault_recovery(
  system: dict[str, Any],
  procedures: dict[str, Any],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  actuator_reports: dict[str, dict[str, Any]] = {}
  for aid, act in sorted((system.get("actuators") or {}).items()):
    req = act.get("required_fail_positions") or []
    fp = act.get("fail_position")
    if not isinstance(fp, str) or not fp.strip():
      _add_unresolved(
        unresolved, "missing-fail-safe-position", aid,
        f"Actuator {aid!r} missing declared fail_position (FO/FC/FL).",
      )
      actuator_reports[aid] = {"status": "indeterminate", "fail_position": fp, "required": req}
    elif req and fp not in req:
      _add_violation(
        violations, "TSRC-FAILSAFE-MISCONFIG", aid,
        f"Actuator {aid!r} fail_position {fp!r} violates safe set {req}.",
        fail_position=fp, required_fail_positions=req,
      )
      actuator_reports[aid] = {"status": "fail", "fail_position": fp, "required": req}
    elif fp == "FL":
      prev_pos = act.get("previous_position")
      exp_prev = act.get("expected_previous_position")
      if not isinstance(prev_pos, str) or not prev_pos.strip():
        _add_unresolved(
          unresolved, "missing-fl-previous-position", aid,
          f"Actuator {aid!r} fail_position='FL' (fail-last) requires explicit previous_position.",
        )
        actuator_reports[aid] = {"status": "indeterminate", "fail_position": fp, "required": req}
      elif exp_prev is not None and prev_pos != exp_prev:
        _add_violation(
          violations, "TSRC-FAILSAFE-MISCONFIG", aid,
          f"Actuator {aid!r} fail-last previous_position={prev_pos!r} != expected {exp_prev!r}.",
          fail_position=fp, previous_position=prev_pos, expected_previous_position=exp_prev,
        )
        actuator_reports[aid] = {"status": "fail", "fail_position": fp, "previous_position": prev_pos}
      else:
        actuator_reports[aid] = {"status": "pass", "fail_position": fp, "previous_position": prev_pos, "required": req}
    else:
      actuator_reports[aid] = {"status": "pass", "fail_position": fp, "required": req}

  case_reports: dict[str, dict[str, Any]] = {}
  for case in procedures.get("recovery_cases") or []:
    cid = _text(case.get("id"))
    hold_up = _number(case.get("hold_up_s"), f"{cid}.hold_up_s")
    stages = ("detection_s", "isolation_switch_s", "restart_lockout_s", "ramp_to_service_s", "min_margin_s")
    vals = {k: _number(case.get(k), f"{cid}.{k}") for k in stages}
    required_s: float | None = None
    if hold_up is None or any(v is None for v in vals.values()):
      _add_unresolved(
        unresolved, "missing-recovery-timing", cid,
        f"Recovery case {cid!r} missing hold_up_s or stage durations.",
      )
    else:
      required_s = round(sum(float(v) for v in vals.values()), 4)
      if hold_up < required_s - 1e-9:
        _add_violation(
          violations, "TSRC-RECOVERY-GAP", cid,
          f"Recovery {cid!r}: hold-up {hold_up:.2f}s < required {required_s:.2f}s (gap {required_s - hold_up:.2f}s).",
          hold_up_s=hold_up, required_s=required_s, gap_s=round(required_s - hold_up, 4),
        )

    events = case.get("events") or {}
    case_unc_raw = case.get("clock_uncertainty_s")
    event_unc_map = case.get("events_uncertainty_s") or {}
    if isinstance(case_unc_raw, dict):
      event_unc_map = {**case_unc_raw, **event_unc_map}
      default_unc = 0.0
    else:
      default_unc = _number(case_unc_raw, f"{cid}.clock_uncertainty_s") or 0.0

    for rule in case.get("ordering_rules") or []:
      before = _text(rule.get("before"))
      after = _text(rule.get("after"))
      min_gap = _number(rule.get("min_gap_s", 0.0), f"{cid}.min_gap_s") or 0.0
      t_before = _number(events.get(before), f"{cid}.events.{before}", signed=True)
      t_after = _number(events.get(after), f"{cid}.events.{after}", signed=True)
      if t_before is None or t_after is None:
        _add_unresolved(
          unresolved, "missing-interlock-event", cid,
          f"Recovery {cid!r}: missing timestamp for {before!r} or {after!r}.",
          before=before, after=after,
        )
        continue
      rule_unc = _number(rule.get("clock_uncertainty_s"), f"{cid}.rule.clock_uncertainty_s")
      u_before = _number(event_unc_map.get(before), f"{cid}.unc.{before}") if before in event_unc_map else (rule_unc if rule_unc is not None else default_unc)
      u_after = _number(event_unc_map.get(after), f"{cid}.unc.{after}") if after in event_unc_map else (rule_unc if rule_unc is not None else default_unc)
      u_before = u_before or 0.0
      u_after = u_after or 0.0
      nominal_gap = t_after - t_before
      worst_gap = (t_after - u_after) - (t_before + u_before)
      if nominal_gap < min_gap - 1e-9:
        _add_violation(
          violations, "TSRC-INTERLOCK-ORDER", cid,
          f"Recovery {cid!r}: {after!r} ({t_after}s) - {before!r} ({t_before}s) < required {min_gap}s.",
          before=before, after=after, observed_gap_s=round(nominal_gap, 4), min_gap_s=min_gap,
        )
      elif worst_gap < min_gap - 1e-9:
        if worst_gap < -1e-9:
          _add_violation(
            violations, "TSRC-INTERLOCK-CLOCK-AMBIGUITY", cid,
            f"Recovery {cid!r}: clock skew allows causality inversion between {before!r} and {after!r} (worst_gap={worst_gap:.4f}s < 0).",
            before=before, after=after, nominal_gap_s=round(nominal_gap, 4), worst_case_gap_s=round(worst_gap, 4), min_gap_s=min_gap,
          )
        else:
          _add_unresolved(
            unresolved, "TSRC-INTERLOCK-CLOCK-AMBIGUITY", cid,
            f"Recovery {cid!r}: clock uncertainty leaves {before!r}->{after!r} worst-case gap {worst_gap:.4f}s < required {min_gap}s.",
            before=before, after=after, nominal_gap_s=round(nominal_gap, 4), worst_case_gap_s=round(worst_gap, 4), min_gap_s=min_gap,
          )
    case_reports[cid] = {"hold_up_s": hold_up, "required_s": required_s}

  return {"actuators": actuator_reports, "cases": case_reports}


def _evaluate_operations(
  system: dict[str, Any],
  procedures: dict[str, Any],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  seq_reports: dict[str, dict[str, Any]] = {}
  sequences = procedures.get("op_sequences") or []
  predicates = system.get("forbidden_states")
  if not sequences and predicates:
    _add_unresolved(unresolved, "missing-operation-sequences", "op_sequences",
                    "Forbidden states were supplied without a procedure to evaluate.")
  if sequences and (not isinstance(predicates, list) or not predicates):
    _add_unresolved(unresolved, "missing-forbidden-states", "forbidden_states",
                    "Operations require explicit forbidden-state predicates.")
  forbidden = {}
  for i, rule in enumerate(predicates if isinstance(predicates, list) else []):
    key = rule.get("id") if isinstance(rule, dict) else None
    match = rule.get("match") if isinstance(rule, dict) else None
    if (not isinstance(key, str) or not key.strip() or key in forbidden
        or not isinstance(match, dict) or not match
        or any(not field.strip() or value is None for field, value in match.items())):
      _add_unresolved(unresolved, "invalid-forbidden-state", f"forbidden_states[{i}]",
                      "Forbidden states require a unique ID and a nonempty, defined match.")
      continue
    forbidden[key] = rule

  def check_state(sid, step_id, state):
    for key, rule in forbidden.items():
      match = rule["match"]
      unknown = sorted(field for field, value in match.items()
                       if state.get(field) is None or type(state[field]) is not type(value))
      if unknown:
        _add_unresolved(unresolved, "missing-operation-state", f"{sid}:{step_id}",
                        f"Cannot evaluate {key!r} without typed state for {unknown}.",
                        forbidden_id=key, fields=unknown)
      elif all(state[field] == value for field, value in match.items()):
        _add_violation(
          violations, "TSRC-OPS-UNSAFE-STATE", f"{sid}:{step_id}",
          f"Operation {sid!r} step {step_id!r} entered forbidden state {key!r}: {rule.get('message', '')}.",
          sequence_id=sid, step_id=step_id, forbidden_id=key, state=dict(state),
        )

  for seq in sequences:
    sid = _text(seq.get("id"))
    state = dict(seq.get("initial_state") or {})
    max_conc = seq.get("max_concurrency")
    seq_zero_req = bool(seq.get("require_zero_energy_check", False))
    step_indices: dict[str, int] = {}
    steps = seq.get("steps") or []
    if not steps:
      _add_unresolved(unresolved, "missing-operation-steps", sid, f"Operation {sid!r} contains no steps.")
    check_state(sid, "initial_state", state)

    for idx, step in enumerate(steps):
      step_id = _text(step.get("id"))
      step_indices.setdefault(step_id, idx)
      req_loto = bool(step.get("requires_loto", False))
      step_zero_req = step.get("require_zero_energy_check")
      if step_zero_req is not None and type(step_zero_req) is not bool:
        raise ValueError(f"{sid}:{step_id}: require_zero_energy_check must be boolean.")
      check_zero = (req_loto and seq_zero_req) or bool(step_zero_req)
      if req_loto:
        loto_state = state.get("loto_engaged")
        if loto_state is not None and type(loto_state) is not bool:
          raise ValueError(f"{sid}:{step_id}: loto_engaged state must be boolean, got {loto_state!r}.")
        if loto_state is False:
          _add_violation(
            violations, "TSRC-LOTO-VIOLATION", f"{sid}:{step_id}",
            f"Operation {sid!r} step {step_id!r} requires loto_engaged=true.",
            sequence_id=sid, step_id=step_id,
          )
        elif loto_state is None:
          _add_unresolved(
            unresolved, "missing-loto-state", f"{sid}:{step_id}",
            f"Operation {sid!r} step {step_id!r} requires explicit boolean loto_engaged state.",
            sequence_id=sid, step_id=step_id,
          )
      if check_zero:
        zv = state.get("zero_energy_verified")
        if zv is not None and type(zv) is not bool:
          raise ValueError(f"{sid}:{step_id}: zero_energy_verified state must be boolean, got {zv!r}.")
        if zv is False:
          _add_violation(
            violations, "TSRC-LOTO-VIOLATION", f"{sid}:{step_id}",
            f"Operation {sid!r} step {step_id!r}: LOTO zero_energy_verified=false before hazardous work.",
            sequence_id=sid, step_id=step_id,
          )
        elif zv is None:
          _add_unresolved(
            unresolved, "missing-zero-energy-verification", f"{sid}:{step_id}",
            f"Operation {sid!r} step {step_id!r}: requires LOTO zero-energy verification (zero_energy_verified missing).",
            sequence_id=sid, step_id=step_id,
          )
      conc = step.get("active_concurrent_units")
      if conc is not None and max_conc is not None and int(conc) > int(max_conc):
        _add_violation(
          violations, "TSRC-OPS-CONCURRENCY", f"{sid}:{step_id}",
          f"Operation {sid!r} step {step_id!r} active_concurrent_units={conc} > max_concurrency={max_conc}.",
          sequence_id=sid, step_id=step_id, active_concurrent_units=conc, max_concurrency=max_conc,
        )
      for k, v in (step.get("set_state") or {}).items():
        state[k] = v

      check_state(sid, step_id, state)

    for pair in seq.get("required_step_order") or []:
      if len(pair) != 2:
        raise ValueError(f"{sid}: required_step_order entry must have 2 step IDs.")
      first, second = pair
      if first not in step_indices or second not in step_indices:
        _add_violation(
          violations, "TSRC-OPS-STEP-ORDER", sid,
          f"Operation {sid!r} missing required step pair {pair}.",
          sequence_id=sid, required_pair=pair,
        )
      elif step_indices[first] >= step_indices[second]:
        _add_violation(
          violations, "TSRC-OPS-STEP-ORDER", sid,
          f"Operation {sid!r} violated step order: {first!r} must precede {second!r}.",
          sequence_id=sid, required_pair=pair,
        )
    seq_reports[sid] = {"steps_evaluated": len(steps), "final_state": state}

  return {"sequences": seq_reports}


_TSRC_PROTECTED_FIELDS = (
  "startup_s",
  "recovery_time_s",
  "valve_fail_position",
)


def tsrc_sequence_study(
  system: dict[str, Any],
  procedures: dict[str, Any],
  *,
  derivation_manifest: dict[str, Any] | None = None,
  strict_derived: bool = False,
) -> dict[str, Any]:
  """Verify cold-start/black-start, ISO 8528-5 genset steps, fault-recovery and maintenance-operation TSRC rules."""
  frame, baseline = _validate_header(system, "tsrc-system")
  proc_frame, proc_baseline = _validate_header(procedures, "tsrc-procedures")
  if proc_frame != frame or proc_baseline != baseline:
    raise ValueError("TSRC system and procedures must share the same frame and baseline.")
  if type(procedures.get("complete")) is not bool:
    raise ValueError("tsrc-procedures requires boolean 'complete'.")

  scope = _text(procedures.get("scope"))
  violations: list[dict[str, Any]] = []
  unresolved: list[dict[str, Any]] = []

  if strict_derived:
    sys_audit = audit_self_reported_fields(
      system,
      _TSRC_PROTECTED_FIELDS,
      derivation_manifest,
      strict=True,
    )
    proc_audit = audit_self_reported_fields(
      procedures,
      _TSRC_PROTECTED_FIELDS,
      derivation_manifest,
      strict=True,
    )
    violations.extend(sys_audit["violations"])
    violations.extend(proc_audit["violations"])
    unresolved.extend(sys_audit["unresolved"])
    unresolved.extend(proc_audit["unresolved"])

  cold_start = _evaluate_cold_start(system, procedures, violations, unresolved)
  genset_steps = _evaluate_genset_steps(procedures, violations, unresolved)
  fault_recovery = _evaluate_fault_recovery(system, procedures, violations, unresolved)
  operations = _evaluate_operations(system, procedures, violations, unresolved)

  if not procedures["complete"]:
    _add_unresolved(
      unresolved, "incomplete-tsrc-procedures", scope,
      "TSRC procedure inventory is marked complete=false.",
    )

  status = "fail" if violations else ("indeterminate" if unresolved else "pass")
  return {
    "schema_version": 1,
    "kind": "tsrc-sequence-study",
    "domain": "tsrc",
    "scope": scope,
    "baseline": baseline,
    "frame": frame,
    "status": status,
    "system_digest": canonical_digest(system),
    "procedures_digest": canonical_digest(procedures),
    "cold_start": cold_start,
    "genset_steps": genset_steps,
    "fault_recovery": fault_recovery,
    "operations": operations,
    "violations": violations,
    "unresolved": unresolved,
  }
