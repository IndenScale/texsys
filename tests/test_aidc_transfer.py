"""用独立小算例核对热量、事件、闭锁优先级与报告时效。"""

import json
from pathlib import Path
import sys

import pytest

from texsys.fsm import DeclarativeFsmRuntime

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
try:
  import aidc_transfer as thermal
  import pack_aidc_demo as demo
  import review_aidc_mdr as mdr
  import study_aidc_transfer as study
  from mdr.register import read
finally:
  sys.path.pop(0)


@pytest.fixture
def definition():
  return read(mdr.REFERENCE / "transfer-control.json")


@pytest.fixture
def model():
  return {
    "scenario": "transfer",
    "plant_out": "P3",
    "rack_kw": 10,
    "active_side": "A",
    "settings": {
      "duration_s": 40,
      "base_blackout_s": 4,
      "sample_s": 1,
      "ramp_s": 4,
      "time_step_s": 1,
      "effective_water_fraction": 1,
      "ride_through_fraction": 1,
      "max_refinement_k": 0.05,
      "recovery_delay_s": 2,
    },
    "primary": {
      "installed_cooling_kw": 20,
      "cw_ceiling_kw": 24,
      "water_kj_k": 100,
      "battery_kwh": 1,
      "critical_kw": 10,
      "nameplate_kw": 20,
      "engine_derate": 0,
      "radiator_kw": 1,
      "fixed_kw": 11,
      "cop": 2,
      "load_kw": 10,
      "setpoint_c": 20,
      "limit_c": 28,
    },
    "loops": {
      "IT01/CduA.tcs_supply": {
        "heat_kw": 10,
        "inventory_kj_k": 100,
        "primary_kw_k": 1,
        "secondary_kw_k": 2,
        "initial_return_c": 33,
        "approach_k": 3,
        "limit_kw": 15,
        "racks": ["IT01/Rack01"],
      }
    },
  }


def test_energy_and_switching(model, definition):
  fsm, _ = study.matrix(definition)
  r = thermal.simulate(model, fsm, delay_s=2, step=1)
  assert [e["at_s"] for e in r["events"]] == [4, 6]
  # Q(0) = min(1,2)*(33-20-3) = 10 kW. First 10 kJ enter the primary side.
  # After a second, Q(1)=9.9 kW and another 0.1 kJ stays in the secondary loop.
  assert r["series"]["IT01/CduA.tcs_supply"][:2] == pytest.approx([28, 28.05])
  assert r["history"][2][4:7] == pytest.approx([19.9, 0.1, 0])
  assert r["history"][6][-1] == 0
  assert r["history"][7][-1] == pytest.approx(2.5)
  assert r["peak_kw"] == pytest.approx(19)
  assert r["remaining_battery_kwh"] == pytest.approx(1 - 40 / 3600)
  for time, _, _, _, p, s, removed in r["history"]:
    assert time * 10 == pytest.approx(p + s + removed, abs=1e-8)
  model["primary"]["fixed_kw"] += 3
  limited = thermal.simulate(model, fsm, delay_s=2, step=1)
  assert limited["history"][-1][-1] < r["history"][-1][-1]
  assert limited["series"]["IT01/CduA.tcs_supply"][-1] > r["series"]["IT01/CduA.tcs_supply"][-1]


@pytest.mark.parametrize("port", ["supply_proved", "plant_ready", "flow_proved"])
@pytest.mark.parametrize("defect", ["bad", "stale", "lost"])
def test_lost_input_preempts_enable(definition, port, defect):
  fsm, _ = study.matrix(definition)
  engine = DeclarativeFsmRuntime(fsm)
  inputs = {k: True for k in fsm.inputs}
  assert engine.step(1, inputs)["state"] == "RESTART"
  assert engine.step(2, inputs)["outputs"]["allow_cooling"]
  qualities = {}
  if defect == "lost":
    inputs[port] = False
  else:
    qualities[port] = defect
  step = engine.step(3, inputs, qualities=qualities)
  assert step["state"] == "BLOCKED" and not step["outputs"]["allow_cooling"]
  assert engine.step(4, {k: True for k in fsm.inputs})["state"] == "BLOCKED"


@pytest.mark.parametrize(
  ("field", "key", "value"),
  [
    ("settings", "effective_water_fraction", 1.1),
    ("primary", "battery_kwh", 1e-4),
    ("primary", "engine_derate", -0.1),
    ("settings", "base_blackout_s", 4.5),
    ("primary", "load_kw", 11),
    ("primary", "water_kj_k", float("nan")),
  ],
)
def test_invalid_limits(model, definition, field, key, value):
  model[field][key] = value
  with pytest.raises(ValueError):
    thermal.simulate(model, study.matrix(definition)[0], delay_s=2, step=1)


def test_unconfirmed_flow_and_step_bounds(model, definition):
  criteria = {
    "quantity": "tcs_supply_c",
    "unit": "degC",
    "scenario": "transfer",
    "blackout_s": 4,
    "plant_out": "P3",
    "active_side": "A",
    "pods": ["IT01"],
    "racks": ["Rack01"],
    "rack_kw": 10,
    "start_s": 0,
    "end_s": 40,
    "step_s": 1,
    "maximum": 32,
  }
  fsm, _ = study.matrix(definition)
  stopped = thermal.experiment(model, fsm, criteria, delay_s=2, flow_feedback=False)
  assert stopped["assessment"]["raw_status"] == "indeterminate"
  assert stopped["events"][0]["transition_id"] == "flow-lost"
  assert not stopped["series"] and stopped["associated_it_kw"] is None
  model["settings"]["max_refinement_k"] = 1e-9
  with pytest.raises(ArithmeticError, match="步长差"):
    thermal.experiment(model, fsm, criteria, delay_s=2)
  definition["transitions"][-1]["after_s"] = 1
  with pytest.raises(ValueError, match="状态机"):
    study.matrix(definition)


def test_change_invalidates_trace_and_report(tmp_path, model, definition):
  criteria = read(mdr.REFERENCE / "transfer.json")["criteria"]
  criteria.update(pods=["IT01"], racks=["Rack01"], rack_kw=10, blackout_s=4, plant_out="P3", end_s=40, step_s=1)
  a = study.evaluate(model, definition, criteria, {"delivery": "analytic"})
  folder = tmp_path / "check"
  mdr.export(a, folder, replaying=False, markdown=study.report(a))
  mdr.export(a, folder, replaying=True, markdown=study.report(a))
  (folder / "review.md").write_text("accepted")
  with pytest.raises(ValueError, match="改写"):
    mdr.export(a, folder, replaying=True, markdown=study.report(a))
  model["settings"]["recovery_delay_s"] = 8
  b = study.evaluate(model, definition, criteria, {"delivery": "analytic"})
  assert a["summary"]["snapshot"] != b["summary"]["snapshot"]
  assert a["reference"]["series"] != b["reference"]["series"]
  assert a["delayed"]["series"] == b["delayed"]["series"]
  assert study.report(a) != study.report(b)


def test_archive_rejects_mixed_snapshots(monkeypatch, tmp_path):
  ident = {"delivery": "D1", "manifest": "M1"}
  base = {
    "summary": {"snapshot": "R1", "engineering_release": False, "status": "indeterminate"},
    "evidence": {"identity": ident},
  }
  trial = {
    "summary": {"snapshot": "S1", "engineering_release": False, "status": "fail"},
    "basis": {"identity": {"delivery": "D1", "review": "R1"}, "control": {"source": "test"}},
  }
  monkeypatch.setattr(mdr, "REFERENCE", tmp_path)
  (tmp_path / "transfer.json").write_text("{}")
  (tmp_path / "trials.json").write_text("{}")
  original = b'{ "source": "test" }\n'
  (tmp_path / "transfer-control.json").write_bytes(original)
  trial["basis"]["identity"]["fsm"] = demo.digest(original)
  monkeypatch.setattr(mdr, "replay", lambda _: base)
  monkeypatch.setattr(mdr, "_basis", lambda _: ({}, {}, {}, ident))
  monkeypatch.setattr(study, "replay", lambda _: trial)
  monkeypatch.setattr(study, "report", lambda _: "研究试验未通过")
  receipt = {"snapshot": "D1", "digest": "M1"}
  packet = demo.transfer_packet(receipt)
  manifest = json.loads(packet.pop("transfer/manifest.json"))
  assert manifest["status"] == {"review": "indeterminate", "study": "fail"}
  assert manifest["files"] == {name: demo.digest(content) for name, content in packet.items()}
  assert packet["transfer/study/review.md"].decode() == "研究试验未通过"
  with pytest.raises(ValueError, match="快照不一致"):
    demo.transfer_packet({**receipt, "digest": "older"})
  trial["basis"]["identity"]["review"] = "R0"
  with pytest.raises(ValueError, match="快照不一致"):
    demo.transfer_packet(receipt)
  trial["basis"]["identity"]["review"] = "R1"
  assert packet["transfer/inputs/transfer-control.json"] == original
  (tmp_path / "transfer-control.json").write_bytes(original.strip())
  with pytest.raises(ValueError, match="源文件"):
    demo.transfer_packet(receipt)
  trial["summary"]["engineering_release"] = True
  with pytest.raises(ValueError, match="快照不一致"):
    demo.transfer_packet(receipt)
