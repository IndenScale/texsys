"""Tests for declarative hybrid FSM IR, formal verification (FSM001-FSM007), Mermaid export, and runtime."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from texsys.fmi import CoSimulationMaster
from texsys.fsm import (
  DeclarativeFsmRuntime,
  FsmError,
  FsmGreyBox,
  export_fsm_mermaid,
  load_fsm_spec,
  parse_fsm_spec,
  verify_fsm,
)


ROOT = Path(__file__).resolve().parents[1]
EQUIP_FSM_PATH = ROOT / "packages/controls/src/library/modules/equipment-mode-fsm/assets/fsm.json"


def _equip_payload() -> dict:
  return json.loads(EQUIP_FSM_PATH.read_text(encoding="utf-8"))


def test_official_equipment_mode_fsm_passes_all_formal_checks_and_lifecycle():
  spec = load_fsm_spec(EQUIP_FSM_PATH)
  report = verify_fsm(spec)
  assert report.status == "pass", report.as_dict()
  assert report.deadlocked_states == ()
  assert report.fail_safe_reachable is True
  assert set(report.reachable_states) == {
    "OFF", "PRECHECK", "STARTING", "RUNNING", "DERATED", "COOLDOWN", "FAULT_LOCKOUT",
  }

  rt = DeclarativeFsmRuntime(spec)
  assert rt.current_state == "OFF"
  # Start command -> PRECHECK
  r1 = rt.step(1.0, {"start_cmd": True, "permissive_ok": True})
  assert r1["state"] == "PRECHECK"
  # Respect min_dwell_s=1.0 -> stays in PRECHECK at t=1.5, moves to STARTING at t=2.1
  assert rt.step(1.5, {"start_cmd": True, "permissive_ok": True})["state"] == "PRECHECK"
  assert rt.step(2.1, {"start_cmd": True, "permissive_ok": True})["state"] == "STARTING"
  # Respect min_dwell_s=2.0 in STARTING -> moves to RUNNING at t=4.2
  assert rt.step(4.2, {"start_cmd": True, "proved": True})["state"] == "RUNNING"
  assert rt.outputs["capacity_limit"] == pytest.approx(1.0)
  # Debounced derate (2.0s)
  assert rt.step(15.0, {"start_cmd": True, "derate_req": True})["state"] == "RUNNING"
  assert rt.step(17.1, {"start_cmd": True, "derate_req": True})["state"] == "DERATED"
  assert rt.outputs["capacity_limit"] == pytest.approx(0.65)
  # Preemptive fault trip bypasses min_dwell_s=5.0 immediately
  trip = rt.step(18.0, {"start_cmd": True, "fault_trip": True})
  assert trip["state"] == "FAULT_LOCKOUT"
  assert trip["outputs"]["run_enable"] is False
  assert trip["outputs"]["alarm_active"] is True
  # Manual reset after min_dwell_s=5.0
  assert rt.step(24.0, {"start_cmd": False, "fault_trip": False, "reset_cmd": True})["state"] == "OFF"


def test_fsm_timeout_and_sensor_quality_trip_to_failsafe():
  spec = load_fsm_spec(EQUIP_FSM_PATH)
  rt = DeclarativeFsmRuntime(spec)
  rt.step(0.0, {"start_cmd": True, "permissive_ok": True})
  rt.step(1.5, {"start_cmd": True, "permissive_ok": True})
  assert rt.current_state == "STARTING"
  # Never proved -> after start_timeout_s=30.0 transitions to FAULT_LOCKOUT
  res = rt.step(32.0, {"start_cmd": True, "proved": False})
  assert res["state"] == "FAULT_LOCKOUT"

  # Bad fault sensor quality also trips preemptively
  rt2 = DeclarativeFsmRuntime(spec)
  rt2.step(0.0, {"start_cmd": True, "permissive_ok": True})
  res_q = rt2.step(0.5, {"start_cmd": True, "fault_trip": False}, qualities={"fault_trip": "bad"})
  assert res_q["state"] == "FAULT_LOCKOUT"


def test_fsm_formal_verifier_catches_fsm001_through_fsm007():
  # FSM001: safety_critical without fail_safe_state
  p1 = _equip_payload()
  del p1["fail_safe_state"]
  rep1 = verify_fsm(parse_fsm_spec(p1))
  assert rep1.status == "fail"
  assert any(d.rule == "FSM001" for d in rep1.diagnostics)

  # FSM002: unreachable state
  p2 = _equip_payload()
  p2["states"]["ORPHAN"] = {"index": 9, "outputs": {"run_enable": False, "alarm_active": False}}
  p2["transitions"].append({"id": "orphan-to-lockout", "from": "ORPHAN", "to": "FAULT_LOCKOUT", "priority": 1})
  rep2 = verify_fsm(parse_fsm_spec(p2))
  assert any(d.rule == "FSM002" and "ORPHAN" in d.message for d in rep2.diagnostics)

  # FSM003: deadlock state
  p3 = _equip_payload()
  p3["transitions"] = [tr for tr in p3["transitions"] if tr["id"] != "preemptive-fault-trip"]
  p3["states"]["TRAP"] = {"index": 10, "outputs": {"run_enable": False, "alarm_active": False}}
  p3["transitions"].append({"id": "off-to-trap", "from": "OFF", "to": "TRAP", "priority": 1})
  rep3 = verify_fsm(parse_fsm_spec(p3))
  assert any(d.rule == "FSM003" and "TRAP" in d.message for d in rep3.diagnostics)

  # FSM004: max_dwell_s without bounded escape
  p4 = _equip_payload()
  p4["transitions"] = [
    tr for tr in p4["transitions"]
    if tr["id"] not in {"preemptive-fault-trip", "starting-timeout"}
  ]
  rep4 = verify_fsm(parse_fsm_spec(p4))
  assert any(d.rule == "FSM004" and "STARTING" in d.message for d in rep4.diagnostics)

  # FSM005: cannot reach fail_safe_state
  p5 = _equip_payload()
  p5["transitions"] = [tr for tr in p5["transitions"] if tr["id"] != "preemptive-fault-trip"]
  p5["states"]["ISLAND_A"] = {"index": 11, "outputs": {"run_enable": False, "alarm_active": False}}
  p5["states"]["ISLAND_B"] = {"index": 12, "outputs": {"run_enable": False, "alarm_active": False}}
  p5["transitions"].append({"id": "off-to-island-a", "from": "OFF", "to": "ISLAND_A", "priority": 1})
  p5["transitions"].append({"id": "island-a-to-b", "from": "ISLAND_A", "to": "ISLAND_B", "priority": 1})
  p5["transitions"].append({"id": "island-b-to-a", "from": "ISLAND_B", "to": "ISLAND_A", "priority": 1})
  rep5 = verify_fsm(parse_fsm_spec(p5))
  assert rep5.fail_safe_reachable is False
  assert any(d.rule == "FSM005" for d in rep5.diagnostics)

  # FSM006: unknown variable in guard
  p6 = _equip_payload()
  p6["transitions"].append({
    "id": "bad-guard",
    "from": "OFF",
    "to": "PRECHECK",
    "guard": {"var": "nonexistent_sensor", "op": ">", "value": 1.0},
  })
  rep6 = verify_fsm(parse_fsm_spec(p6))
  assert any(d.rule == "FSM006" and "nonexistent_sensor" in d.message for d in rep6.diagnostics)

  # FSM007: static Moore output violates safety invariant
  p7 = copy.deepcopy(_equip_payload())
  p7["states"]["RUNNING"]["outputs"]["alarm_active"] = True
  rep7 = verify_fsm(parse_fsm_spec(p7))
  assert any(d.rule == "FSM007" and "RUNNING" in d.message for d in rep7.diagnostics)


def test_fsm_mermaid_deterministic_and_greybox_cosim_events():
  spec = load_fsm_spec(EQUIP_FSM_PATH)
  mmd1 = export_fsm_mermaid(spec)
  mmd2 = export_fsm_mermaid(spec)
  assert mmd1 == mmd2
  assert "stateDiagram-v2" in mmd1
  assert "OFF --> PRECHECK" in mmd1

  gb = FsmGreyBox(spec)
  master = CoSimulationMaster()
  master.add_component("fsm", gb)
  master.set_signal("fsm", "start_cmd", lambda t: 1.0 if t < 20.0 else 0.0)
  master.set_signal("fsm", "permissive_ok", lambda _t: 1.0)
  master.set_signal("fsm", "proved", lambda _t: 1.0)
  master.set_signal("fsm", "fault_trip", lambda t: 1.0 if t >= 12.0 else 0.0)
  res = master.run(start_time=0.0, stop_time=15.0, step_size=1.0)
  assert len(res.event_log) >= 3
  assert res.series("fsm", "state_index")[-1] == 6.0  # FAULT_LOCKOUT
  assert res.series("fsm", "run_enable")[-1] == 0.0


def test_fsm_rejects_malformed_ast_or_eval():
  bad = _equip_payload()
  bad["transitions"][0]["guard"] = {"python_eval": "__import__('os').system('id')"}
  with pytest.raises(FsmError):
    parse_fsm_spec(bad)
