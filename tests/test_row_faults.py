"""An inventory-bound synthetic experiment must not grant an engineering acceptance."""

from __future__ import annotations

from copy import deepcopy
import json
import math
from pathlib import Path

import pytest

from texsys.evidence import canonical_digest
from texsys_datacenter.row_faults import run_row_faults as _faults
from texsys_domain_rc.network_solvers import solve_hydraulic_network
from texsys_domain_rc.derived_pipeline import compile_and_verify_derived_design

def run_row_faults(*args):
  return _faults(*args, hydraulic_solver=solve_hydraulic_network)


PROJECT = Path(__file__).resolve().parents[1] / "examples/aidc-row-study"


@pytest.fixture(scope="module")
def row():
  design = json.loads((PROJECT / "src/derived-design.json").read_text())
  spec = json.loads((PROJECT / "src/faults.json").read_text())
  verification = compile_and_verify_derived_design(design, base_dir=PROJECT, strict_derived=False)
  assert verification["status"] == "pass"
  return design, verification, spec


@pytest.fixture(scope="module")
def matrix(row):
  report = run_row_faults(*row)
  assert report["status"] == "indeterminate" and report["missing_evidence"]
  assert report["synthetic_status"] == "fail", report.get("reason")
  assert report["digest"] == canonical_digest({k: v for k, v in report.items() if k != "digest"})
  return {s["id"]: s for s in report["scenarios"]}


def test_normal_transfer_and_controlled_failure(row, matrix):
  design, verification, spec = row
  normal = matrix["normal"]
  assert normal["status"] == "pass"
  assert not normal["affected_racks"]
  for frame in normal["trace"]:
    assert frame["feeder_kw"] == 3600
    assert frame["source_kw"] == pytest.approx(4557.10994 * 0.8 + 5.5, abs=0.001)
    for rack, r in frame["racks"].items():
      assert r["flow_lpm"] == verification["domain_results"]["rack_supply"][rack]["delivered_lpm"]
      assert r["flow_lpm"] == verification["domain_results"]["hydraulic_network"]["pipes"][
        verification["domain_results"]["rack_supply"][rack]["pipe_id"]]["flow_lpm"]
      assert r["return_c"] == pytest.approx(33 + 162 * 60 / (3.92 * 1.015 * r["flow_lpm"]), abs=0.001)
      assert r["liquid_kw"] == 162 and r["air_kw"] == pytest.approx(18)
  transfer = matrix["utility-outage"]
  assert transfer["status"] == "pass"
  assert [(t["at_s"], t["source"]) for t in transfer["transitions"]] == [
    (0, "utility"), (8, "ups"), (20, "standby"), (40, "utility")
  ]
  assert transfer["ups_output_kwh"] == pytest.approx(normal["trace"][0]["source_kw"] * 12 / 3600)
  assert transfer["unserved_feeder_kwh"] == 0
  # Enlarge storage alone: the same failed standby start must now ride through.
  more = deepcopy(spec)
  more["parameters"]["ups_usable"]["value"] = 40
  change = run_row_faults(design, verification, more)
  assert change["input_digest"] != run_row_faults(*row)["input_digest"]
  assert next(s for s in change["scenarios"] if s["mode"] == "standby-start-failure")["status"] == "pass"


@pytest.mark.parametrize("case,amount,until", [("standby-start-failure", 18, 40), ("ups-energy-shortage", 3.6, 20)])
def test_storage_exact_event_and_service_loss(matrix, case, amount, until):
  fault = matrix[case]
  expected = 8 + amount * 3600 * 0.95 / matrix["normal"]["trace"][0]["source_kw"]
  assert fault["status"] == "fail"
  assert fault["first_violation"][0]["at_s"] == pytest.approx(expected)
  assert fault["first_violation"][0]["rule"] == "ROW-IT-CONTINUITY"
  assert fault["unserved_feeder_kwh"] == pytest.approx(3600 * (until - expected) / 3600)
  assert len(fault["first_violation"]) == 2
  assert fault["ups_output_kwh"] == pytest.approx(amount * 0.95)
  assert fault["worst_margin_k"] > 0
  assert fault["it_power_restored_at_s"] == until
  assert fault["recovered_at_s"] == until + 4
  off = next(f for f in fault["trace"] if f["source"] == "offline")
  assert off["source_kw"] == off["pump_kw"] == 0 and not off["control_on"]
  assert all(r["it_kw"] == r["flow_lpm"] == 0 for r in off["racks"].values())


def test_thermal_conservation_tied_first_and_recovery(matrix):
  case = matrix["cdu-trip"]
  # C dT/dt = Q with zero flow. First sampled violation follows continuous crossing.
  initial = max(r["return_c"] for r in matrix["normal"]["trace"][0]["racks"].values())
  margin = 50 - initial
  crossing = 8 + 240 * margin / 162
  assert len(case["first_violation"]) == 2
  assert {v["at_s"] for v in case["first_violation"]} == {math.ceil(crossing)}
  assert case["worst_margin_k"] == pytest.approx(margin - 36 * 162 / 240, abs=0.001)
  # Exact post-restart decay to the original equilibrium.
  reference = 44 + 240 * (initial - 33) / 162 * math.log((36 * 162 / 240) / margin)
  assert case["recovered_at_s"] == math.ceil(reference)
  assert matrix["common-control-loss"]["trace"][8]["control_on"] is False
  assert matrix["cdu-trip"]["trace"][8]["control_on"] is True
  assert matrix["shared-feeder-trip"]["unserved_feeder_kwh"] == pytest.approx(32)
  assert matrix["shared-feeder-trip"]["propagation_paths"]["SU1-RK01"] == [
    "SST-1", "HVDC-SRC", "DC-BUS-1", "HVDC-POD1", "POD1-DC", "SU1-RK01"
  ]
  assert len(matrix) == 27
  for key, s in matrix.items():
    if key in {"normal", "utility-outage"} or s["mode"] == "shared-pipe-isolation":
      assert s["status"] == "pass" and not s["first_violation"]
    else:
      assert s["status"] == "fail", key
      assert s["recovered_at_s"] is not None
    assert s["max_heat_residual_kj"] < 1e-7 and s["ups_residual_kwh"] < 1e-8
    assert [m["step_s"] for m in s["step_study"]] == [2, 1, 0.5]
    assert all(m["worst_margin_k"] == pytest.approx(s["worst_margin_k"], abs=1e-7) for m in s["step_study"])


@pytest.mark.parametrize("pipe,first", [("BR-POD1", "SU1-RK01"), ("BR-POD2", "SU1-RK02")])
def test_local_faults_and_overlapping_maintenance(matrix, pipe, first):
  for mode in ("filter-clog", "leak-isolation", "sensor-drift", "actuator-stuck"):
    case = matrix[f"{mode}:{pipe}"]
    assert case["affected_racks"] == [first]
    perturbed = case["fault_hydraulics"]
    assert perturbed["solution"]["converged"] and perturbed["solution"]["max_mass_residual_kg_s"] < 1e-6
    for rack, value in perturbed["rack_flows_lpm"].items():
      assert case["trace"][8]["racks"][rack]["flow_lpm"] == value
      if rack != first:
        assert value != matrix["normal"]["trace"][8]["racks"][rack]["flow_lpm"]
    assert case["first_violation"][0]["rule"] == "ROW-RETURN-TEMPERATURE"
    assert case["triggers"][0].startswith(f"{pipe}/")
    assert pipe in case["propagation_paths"][first]
  combined = matrix[f"maintenance-plus-trip:{pipe}"]
  assert len(combined["affected_racks"]) == 2
  assert [r["target"] for r in combined["first_violation"]] == [first]


@pytest.mark.parametrize("key", ["ups_usable", "pump_draw", "control_draw", "return_limit", "specific_heat",
                                 "filter_resistance_ratio", "meter_bias", "stuck_opening", "standby_delay",
                                 "oscillation_half_period", "degraded_flow", "second_trip_delay", "restart_delay"])
def test_missing_basis_never_runs_positive(row, key):
  design, verification, scenario = deepcopy(row)
  del scenario["parameters"][key]
  result = run_row_faults(design, verification, scenario)
  assert result["synthetic_status"] == "indeterminate" and key in result["reason"]
  assert not result["scenarios"]


def test_stale_or_broken_network_and_inconsistent_units(row):
  design, verification, spec = deepcopy(row)
  design["racks"][0]["power_kw"] += 1
  assert "stale-design" in run_row_faults(design, verification, spec)["reason"]
  design["racks"][0]["power_kw"] -= 1
  verification["domain_results"]["rack_supply"]["SU1-RK01"]["pipe_id"] = "BR-POD2"
  assert "broken-flow-path" in run_row_faults(design, verification, spec)["reason"]
  spec["parameters"]["pump_draw"]["unit"] = "W"
  assert "unit:pump_draw" in run_row_faults(design, verification, spec)["reason"]
  spec["parameters"]["pump_draw"].update(unit="kW", value=-1)
  assert "pump_draw" in run_row_faults(design, verification, spec)["reason"]


def test_execution_errors_and_incomplete_traces_never_pass(row, monkeypatch):
  design, verification, spec = deepcopy(row)
  verification["status"] = "error"
  report = run_row_faults(design, verification, spec)
  assert report["status"] == report["synthetic_status"] == "error"
  assert not report["scenarios"]
  verification["status"] = "pass"
  monkeypatch.setitem(_faults.__globals__, "_advance", lambda *args: (45, 0))
  report = run_row_faults(design, verification, spec)
  assert report["status"] == "error" and "residual" in report["reason"]
  assert not report["scenarios"]


def test_changed_circuit_recomputes_energy_with_same_load(row):
  design, _, spec = deepcopy(row)
  design["electrical_network"]["branches"][0]["r_ohm"] = 0.0015
  updated = compile_and_verify_derived_design(design, base_dir=PROJECT, strict_derived=False)
  after = run_row_faults(design, updated, spec)
  before = run_row_faults(*row)
  assert after["input_digest"] != before["input_digest"]
  assert after["bindings"]["unallocated_kw"] == before["bindings"]["unallocated_kw"] == 3240
  assert after["bindings"]["loss_kw"] > before["bindings"]["loss_kw"]
  def offline_time(report):
    return next(c["first_violation"][0]["at_s"] for c in report["scenarios"] if c["mode"] == "standby-start-failure")
  assert offline_time(after) < offline_time(before)


def test_feedback_rebalances_measured_water_and_gain_changes_the_verdict(row, matrix):
  case = matrix["controller-oscillation"]
  assert case["recovered_at_s"] == 46 and case["worst_margin_k"] > 1
  assert {(e["rule"], e["at_s"]) for e in case["first_violation"]} == {("ROW-CONNECTOR-FLOW", 10)}
  history = case["control_history"]
  assert history["hunting_at_s"] == {"SU1-RK01": 18, "SU1-RK02": 18}
  assert matrix["forced-pump-cycling"]["control_history"] is None
  assert matrix["forced-pump-cycling"]["first_violation"][0]["at_s"] == 27
  assert [m["at_s"] for m in history["ticks"]] == list(range(8, 120, 2))
  for tick in history["ticks"]:
    t = tick["at_s"]
    state = history["states"][tick["network"]]
    for rid, m in tick["samples"].items():
      prior = case["trace"][t - 1]["racks"][rid]["flow_lpm"]
      assert m["prior_flow_lpm"] == prior
      assert m["measurement_lpm"] == pytest.approx(prior * (1.08 if t == 8 else 1))
      change = 0.8 * (4.6 if t < 40 else 0.8) * (1 - m["measurement_lpm"] / m["setpoint_lpm"])
      assert m["opening_after"] == pytest.approx(max(0.08, min(1, m["opening_before"] + change)))
      assert m["effective_kv"] == pytest.approx(m["opening_after"] * 12.5)
      for sample in case["trace"][t:t + 2]:
        assert sample["control_tick_s"] == t and sample["network"] == tick["network"]
        assert sample["racks"][rid]["flow_lpm"] == state["rack_flows_lpm"][rid]
  # Keep the impulse and all geometry intact, change only the loop gain.
  design, screen, spec = deepcopy(row)
  spec["controller"]["fault_gain"]["value"] = 0.8
  stable = run_row_faults(design, screen, spec)
  assert stable["input_digest"] != run_row_faults(*row)["input_digest"]
  result = next(s for s in stable["scenarios"] if s["id"] == case["id"])
  assert result["status"] == "pass" and result["control_history"]["hunting_at_s"] == {}
  assert all(r["connector_margin_lpm"] >= 0 for t in result["trace"] for r in t["racks"].values())
  assert stable["status"] == "indeterminate"


def test_reverse_tie_and_shared_utility_failures(matrix):
  for header, sign, rack in (("HDR-N", -1, "SU1-RK01"), ("HDR-S", 1, "SU1-RK02")):
    case = matrix["shared-pipe-isolation:" + header]
    state = case["fault_hydraulics"]
    other = "HDR-S" if header == "HDR-N" else "HDR-N"
    pipes = state["solution"]["pipes"]
    assert pipes[header]["flow_lpm"] == 0
    route, = state["routes"][rack]
    assert "TIE-NS" in route["path"] and other in route["path"] and header not in route["path"]
    # The two supply headers have unequal lengths (25/28 m) and local losses (2/2.2).
    assert route["flow_lpm"] == pytest.approx(208.87354 if header == "HDR-N" else 208.88235, abs=1e-5)
    assert route["flow_lpm"] == pytest.approx(sign * pipes["TIE-NS"]["flow_lpm"])
    assert pipes[other]["flow_lpm"] == pytest.approx(sum(state["rack_flows_lpm"].values()))
  for key, restored, recovered, pump in (("source-trip", 40, 40, True), ("utility-ups-inverter-trip", 20, 24, False)):
    fault = matrix[key]
    assert fault["trace"][8]["feeder_kw"] == 0
    assert (fault["trace"][8]["pump_kw"] > 0) is pump
    assert fault["it_power_restored_at_s"] == restored
    assert fault["recovered_at_s"] == recovered
    assert fault["ups_output_kwh"] == 0


@pytest.mark.parametrize("key,value", [("period", None), ("period", 3), ("gain", False), ("gain", -1),
                                       ("opening_min", 0.9), ("pulse", 1), ("hunting_cycles", 2.2),
                                       ("hunting_span", 0.00001), ("fault_gain", "4.6")])
def test_no_feedback_without_complete_control_contract(row, key, value):
  d, v, s = deepcopy(row)
  if value is None:
    del s["controller"][key]
  else:
    s["controller"][key]["value"] = value
  report = run_row_faults(d, v, s)
  assert report["synthetic_status"] == "indeterminate" and "controller" in report["reason"]
  assert not report["scenarios"]


def test_solved_flow_cannot_be_substituted_or_relabelled(row):
  d, v, s = deepcopy(row)
  r = v["domain_results"]["rack_supply"]["SU1-RK01"]
  r["delivered_lpm"] = r["required_lpm"]
  assert "broken-flow-path" in run_row_faults(d, v, s)["reason"]
  v["domain_results"]["hydraulic_network"]["pipes"]["BR-POD1"]["flow_lpm"] = r["required_lpm"]
  assert "base-hydraulic-solution-mismatch" in run_row_faults(d, v, s)["reason"]
  s["controller"]["period"]["unit"] = "ms"
  assert "invalid-controller:period" in run_row_faults(d, v, s)["reason"]


def test_independent_recovery_and_thermal_boundary(row, monkeypatch):
  monkeypatch.syspath_prepend(str(PROJECT.parents[1]))
  from tools.row_review import check_events

  review = check_events(run_row_faults(*row), *row)
  assert review["status"] == "pass", review.get("reason")
  pump = review["cases"]["pump-trip"]
  assert 70 < pump["continuous_recovery_s"] <= 70.5
  assert [r["recovered_at_s"] for r in pump["recovery_grids"]] == [72, 71, 70.5]
  assert pump["continuous_recovery_s"] == max(r["continuous_recovery_s"] for r in pump["racks"].values())
  for rid, reading in pump["racks"].items():
    budget = reading["thermal_ledger_kj"]
    assert budget["it"] == pytest.approx(180 * 120)
    assert budget["air"] == pytest.approx(18 * 120)
    assert budget["liquid_input"] == pytest.approx(162 * 120)
    assert 0 < budget["storage_change"] < budget["liquid_input"]
    assert budget["liquid_export"] + budget["storage_change"] == pytest.approx(162 * 120, abs=1e-7)
    assert abs(budget["residual"]) <= 1e-7
    steady = review["cases"]["normal"]["racks"][rid]["thermal_ledger_kj"]
    assert steady["storage_change"] == pytest.approx(0, abs=1e-8)
    assert steady["liquid_export"] == pytest.approx(162 * 120, abs=1e-7)
  assert review["cases"]["normal"]["continuous_recovery_s"] is None
  assert review["cases"]["source-trip"]["continuous_recovery_s"] == 40


def test_rehashed_path_recovery_and_balance_controls(row, monkeypatch):
  monkeypatch.syspath_prepend(str(PROJECT.parents[1]))
  from tools.row_review import check_events

  original = run_row_faults(*row)
  rid = "SU1-RK01"
  for key, reason in (
    ("coarse", "recovery-clock:pump-trip:2"), ("off-grid", "recovery-clock:pump-trip:0.5"),
    ("false-path", "propagation-path:pump-trip"), ("wrong-feed", "propagation-path:shared-feeder-trip"),
    ("unaffected", "propagation-path:normal"), ("identity", "event-target:" + rid),
    ("rack-header", "nominal-rack-path:" + rid), ("controller", "auxiliary-path"),
    ("sources", "power-source-inventory"), ("equipment", "branch-device-inventory"),
    ("ups-balance", "ups-residual"), ("heat-balance", "heat-residual"),
    ("absent-path", "propagation_paths"), ("absent-clock", "recovered_at_s"),
  ):
    sample = deepcopy(original)
    cases = {item["id"]: item for item in sample["scenarios"]}
    pump = cases["pump-trip"]
    b = sample["bindings"]
    if key == "coarse":
      pump["step_study"][0]["recovered_at_s"] = 70
    elif key == "off-grid":
      pump["step_study"][2]["recovered_at_s"] = 70.75
    elif key == "false-path":
      pump["propagation_paths"][rid][4] = "HDR-S"
    elif key == "wrong-feed":
      cases["shared-feeder-trip"]["propagation_paths"][rid][2] = "SST-1"
    elif key == "unaffected":
      cases["normal"]["propagation_paths"][rid] = pump["propagation_paths"][rid]
    elif key == "identity":
      pump["by_rack"][rid]["target"] = "SU1-RK02"
    elif key == "rack-header":
      next(r for r in b["racks"] if r["rack_id"] == rid)["path"][2] = "HDR-S"
    elif key == "controller":
      b["auxiliary_path"].reverse()
    elif key == "sources":
      b["power_sources"]["ups"] = b["power_sources"]["utility"]
    elif key == "equipment":
      b["equipment_by_pipe"]["BR-POD1"].pop()
    elif key == "ups-balance":
      cases["ups-energy-shortage"]["ups_residual_kwh"] = 0.1
    elif key == "heat-balance":
      pump["max_heat_residual_kj"] = 0.1
    elif key == "absent-path":
      del pump["propagation_paths"]
    else:
      del pump["step_study"][2]["recovered_at_s"]
    del sample["digest"]
    sample["digest"] = canonical_digest(sample)
    checked = check_events(sample, *row)
    assert checked["status"] == ("indeterminate" if key.startswith("absent-") else "error"), key
    assert checked["reason"].strip("'") == reason, key
  assert check_events(original, *row)["status"] == "pass"


def test_rehashed_corruption_of_equipment_paths_commands_or_balances(row, monkeypatch):
  monkeypatch.syspath_prepend(str(PROJECT.parents[1]))
  from tools.row_review import check_events
  original = run_row_faults(*row)
  good = check_events(original, *row)
  assert good["status"] == "pass", good.get("reason")
  ledger = good["cases"]["controller-oscillation"]["ledger"]
  assert list(ledger["transition_states"].values()) == [["BR-POD1", "BR-POD2"]]
  assert list(good["cases"]["sensor-drift:BR-POD1"]["ledger"]["transition_states"].values()) == [["TIE-NS"]]
  assert ledger["max_dissipation_error_w"] < 1e-5 and ledger["max_power_error_kw"] < 1e-7
  assert check_events(original)["status"] == "indeterminate"
  for attack in ("ups", "flow", "temperature", "valve", "route", "identity", "trigger", "scope", "digest", "steps"):
    data = deepcopy(original)
    cases = {s["id"]: s for s in data["scenarios"]}
    control = cases["controller-oscillation"]
    if attack == "ups":
      cases["utility-outage"]["trace"][10]["ups_remaining_kwh"] += 1
    elif attack == "flow":
      cases["normal"]["trace"][3]["racks"]["SU1-RK01"]["flow_lpm"] -= 1
    elif attack == "temperature":
      control["trace"][33]["racks"]["SU1-RK02"]["return_c"] += 0.1
    elif attack == "valve":
      control["control_history"]["ticks"][1]["samples"]["SU1-RK01"]["opening_after"] -= 0.1
    elif attack == "route":
      cases["shared-pipe-isolation:HDR-N"]["fault_hydraulics"]["solution"]["pipes"]["TIE-NS"]["flow_lpm"] *= -1
    elif attack == "identity":
      data["scenarios"][-1] = data["scenarios"][0]
    elif attack == "trigger":
      cases["source-trip"]["triggers"] = ["DC-BUS-1"]
    elif attack == "scope":
      data["status"] = "pass"
    elif attack == "digest":
      data["control_model_digest"] = data["model_digest"]
    else:
      del control["step_study"][2]
    del data["digest"]
    data["digest"] = canonical_digest(data)
    assert check_events(data, *row)["status"] == "error", attack


@pytest.mark.parametrize("re", [0.1, 2200, 2300, 2300.1, 2614.8, 3999.9, 4000, 4050, 100000])
def test_darcy_pressure_inverse_through_transition(re):
  from scipy.optimize import brentq
  rho, mu, d, length, rough, minor = 1000, 0.001, 0.04, 12, 0.000045, 1.5
  def turbulent(r):
    x = brentq(lambda y: y + 2 * math.log10(rough / (3.7 * d) + 2.51 * y / r), 1, 30)
    return r**2 / x**2
  if re <= 2300:
    term = 64 * re
  elif re >= 4000:
    term = turbulent(re)
  else:
    term = (64 * 2300 * (4000 - re) + turbulent(4000) * (re - 2300)) / 1700
  dp = (length / d * term + minor * re**2) * mu**2 / (2 * rho * d**2)
  for direction in (-1, 1):
    data = solve_hydraulic_network(
      [{"id": "a", "kind": "reservoir", "pressure_kpa": direction * dp / 1000},
       {"id": "b", "kind": "reservoir", "pressure_kpa": 0}],
      [{"id": "link", "from_node": "a", "to_node": "b", "diameter_mm": 1000 * d, "roughness_mm": rough * 1000,
        "k_minor": minor, "length_m": length}], [], {"density_kg_m3": rho, "viscosity_pa_s": mu})
    assert data["converged"]
    q = data["pipes"]["link"]["flow_lpm"]
    assert q == pytest.approx(direction * 15000 * math.pi * mu * re * d / rho, rel=3e-7)
    if re not in (2300, 4000):
      assert data["transition_pipes"] == (["link"] if 2300 < re < 4000 else [])


def test_real_transition_cannot_satisfy_strict_gate(row):
  d = deepcopy(row[0])
  targets = {"BR-POD1": 8.397514975727244, "BR-POD2": 9.999450910944958}
  for pipe in d["hydraulic_network"]["pipes"]:
    if pipe["id"] in targets:
      pipe["kv_m3_h_bar"] = targets[pipe["id"]]
  v = compile_and_verify_derived_design(d, base_dir=PROJECT, strict_derived=True)
  net = v["domain_results"]["hydraulic_network"]
  assert net["converged"] and net["max_mass_residual_kg_s"] < 1e-6
  assert net["transition_pipes"] == ["TIE-NS"]
  assert v["status"] != "pass"
  assert any(x["target"] == "TIE-NS" and x["rule"] == "FRC-TRANSITION-001" for x in v["unresolved"])
