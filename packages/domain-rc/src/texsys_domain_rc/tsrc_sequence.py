"""Deterministic TSRC (Timing & Sequence Rule Check) evaluator for cold-start, fault recovery and operations."""

from __future__ import annotations

from collections import deque
import math
from typing import Any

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
      ready_s[cur] = round(st + dur, 4)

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

  total_ready_s: float | None = None
  if not cycle_nodes and not missing_prereqs:
    if by_id and all(ready_s.get(nid) is not None for nid in by_id):
      total_ready_s = round(max(float(ready_s[nid]) for nid in by_id), 4)
    elif not by_id:
      total_ready_s = 0.0

  max_cold_start_s = _number(procedures.get("max_cold_start_s"), "max_cold_start_s", positive=True)
  if max_cold_start_s is not None and total_ready_s is not None and total_ready_s > max_cold_start_s + 1e-9:
    _add_violation(
      violations, "TSRC-COLDSTART-DEADLINE", "cold-start-dag",
      f"Total cold-start ready time {total_ready_s:.2f}s > deadline {max_cold_start_s:.2f}s.",
      total_ready_s=total_ready_s, max_cold_start_s=max_cold_start_s,
    )

  buses = system.get("buses") or {}
  running_steady_kw: dict[str, float] = {}
  batch_reports = []
  for batch in procedures.get("boot_batches") or []:
    bid = _text(batch.get("id"))
    bus_id = _text(batch.get("bus_id"))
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
    batch_reports.append({"id": bid, "bus_id": bus_id, "step_inrush_kw": round(step_inrush, 3), "peak_total_kw": peak_total_kw})

  return {
    "topological_order": order,
    "cycle_nodes": cycle_nodes,
    "total_ready_s": total_ready_s,
    "batches": batch_reports,
  }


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
      elif (t_after - t_before) < min_gap - 1e-9:
        _add_violation(
          violations, "TSRC-INTERLOCK-ORDER", cid,
          f"Recovery {cid!r}: {after!r} ({t_after}s) - {before!r} ({t_before}s) < required {min_gap}s.",
          before=before, after=after, observed_gap_s=round(t_after - t_before, 4), min_gap_s=min_gap,
        )
    case_reports[cid] = {"hold_up_s": hold_up, "required_s": required_s}

  return {"actuators": actuator_reports, "cases": case_reports}


def _evaluate_operations(
  system: dict[str, Any],
  procedures: dict[str, Any],
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
) -> dict[str, Any]:
  forbidden = system.get("forbidden_states") or []
  seq_reports: dict[str, dict[str, Any]] = {}

  for seq in procedures.get("op_sequences") or []:
    sid = _text(seq.get("id"))
    state = dict(seq.get("initial_state") or {})
    max_conc = seq.get("max_concurrency")
    step_indices: dict[str, int] = {}
    steps = seq.get("steps") or []

    for idx, step in enumerate(steps):
      step_id = _text(step.get("id"))
      step_indices.setdefault(step_id, idx)
      if bool(step.get("requires_loto", False)) and not bool(state.get("loto_engaged", False)):
        _add_violation(
          violations, "TSRC-LOTO-VIOLATION", f"{sid}:{step_id}",
          f"Operation {sid!r} step {step_id!r} requires loto_engaged=true.",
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

      for forb in forbidden:
        match = forb.get("match") or {}
        if match and all(state.get(mk) == mv for mk, mv in match.items()):
          _add_violation(
            violations, "TSRC-OPS-UNSAFE-STATE", f"{sid}:{step_id}",
            f"Operation {sid!r} step {step_id!r} entered forbidden state {forb.get('id')!r}: {forb.get('message', '')}.",
            sequence_id=sid, step_id=step_id, forbidden_id=forb.get("id"), state=dict(state),
          )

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


def tsrc_sequence_study(system: dict[str, Any], procedures: dict[str, Any]) -> dict[str, Any]:
  """Verify cold-start/black-start, fault-recovery and maintenance-operation TSRC rules."""
  frame, baseline = _validate_header(system, "tsrc-system")
  proc_frame, proc_baseline = _validate_header(procedures, "tsrc-procedures")
  if proc_frame != frame or proc_baseline != baseline:
    raise ValueError("TSRC system and procedures must share the same frame and baseline.")
  if type(procedures.get("complete")) is not bool:
    raise ValueError("tsrc-procedures requires boolean 'complete'.")

  scope = _text(procedures.get("scope"))
  violations: list[dict[str, Any]] = []
  unresolved: list[dict[str, Any]] = []

  cold_start = _evaluate_cold_start(system, procedures, violations, unresolved)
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
    "fault_recovery": fault_recovery,
    "operations": operations,
    "violations": violations,
    "unresolved": unresolved,
  }
