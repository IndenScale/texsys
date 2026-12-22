"""Independent checks of signed wave propagation, loop timing, lock-bound exposure and invalidation."""

from copy import deepcopy
import json
import math
from pathlib import Path

import pytest

from texsys.evidence import canonical_digest
from texsys.locked_assets import locked_module, locked_package_roots
from texsys.pdk import load_pdk_module
from texsys_datacenter.row_surge import run_row_surge
from texsys_domain_rc.derived_pipeline import compile_and_verify_derived_design
from texsys_domain_rc.network_solvers import solve_hydraulic_network

ROOT = Path(__file__).resolve().parents[1] / "examples/aidc-row-study"


def read(name):
  return json.loads((ROOT / "src" / name).read_text())


def evaluate(data):
  return compile_and_verify_derived_design(data, base_dir=ROOT, strict_derived=False)


def compute(row):
  return run_row_surge(*row, hydraulic_solver=solve_hydraulic_network)


@pytest.fixture(scope="module")
def row():
  data = read("derived-design.json")
  ref = read("assembly.json")["families"]["coupler"]
  spec = load_pdk_module(locked_module(locked_package_roots(ROOT), ref)).specification
  return data, evaluate(data), read("surge.json"), spec


@pytest.fixture(scope="module")
def waves(row):
  return compute(row)


def test_wave_balance_and_first_arrival(row, waves):
  assert waves["status"] == "indeterminate" and waves["missing_evidence"]
  assert waves["digest"] == canonical_digest({k: v for k, v in waves.items() if k != "digest"})
  hold, slow, rapid, _, _, _, both = waves["scenarios"]
  assert hold["status"] == "pass" and not hold["first"]
  assert max(v["max_abs_delta_kpa"] for v in hold["grids"][-1]["extrema"]) < 1e-9
  assert all(v["status"] == "fail" for v in waves["scenarios"][1:])
  assert both["margin_kpa"] < rapid["margin_kpa"] < slow["margin_kpa"] < 0
  assert {r["rack"] for r in both["first"]} == {"SU1-RK01", "SU1-RK02"}
  q0 = row[1]["domain_results"]["hydraulic_network"]["pipes"]["BR-POD1"]["flow_lpm"]
  area = math.pi * 0.125**2 / 4
  dp = 1015 * 500 * q0 / 60000 / area / 1000
  base = 150 + 101.5 * (q0 * 0.06 / 10)**2
  t_limit = (344.7 - base) * 0.02 / dp
  first, = rapid["first"]
  assert first["previous_s"] <= t_limit < first["sample_s"]
  trace = rapid["grids"][-1]["trace"]
  assert trace[40][1] == pytest.approx(base + dp)
  assert trace[40][2] == pytest.approx(0)
  # A disturbance must traverse BR-POD1, TIE-NS and BR-POD2 before the other valve can see it.
  arrival = next(t for t, _, _, p2, _ in trace if abs(p2 - trace[0][3]) > 1e-7)
  assert arrival == pytest.approx((30 + 8 + 30) / 500 + 0.0005)
  for case in waves["scenarios"]:
    assert case["grid_spread_kpa"] < 1e-8
    assert [g["dt_s"] for g in case["grids"]] == [0.002, 0.001, 0.0005]
    for grid in case["grids"]:
      assert grid["work_j"] == pytest.approx(grid["stored_j"], abs=1e-9)
      assert abs(grid["volume_residual_m3"]) < 1e-12
      assert grid["junction_residual_m3_s"] < 1e-12
      for end in grid["extrema"]:
        if end["pipe"] == "BR-POD1":
          assert end["peak_axial_increment_kn"] == pytest.approx(area * end["max_abs_delta_kpa"])


@pytest.mark.parametrize("fault", ["stale", "duplicate", "time", "wave", "length", "rating", "delivery", "flow"])
def test_bad_or_missing_physics_never_creates_an_acceptable_waveform(row, fault):
  design, report, cfg, connector = test = deepcopy(row)
  if fault == "stale":
    design["racks"][0]["branch_count"] -= 1
  elif fault == "duplicate":
    design["racks"][0]["hydraulic_pipe_id"] = "BR-POD2"
    report["design_digest"] = canonical_digest(design)
  elif fault == "time":
    del cfg["fast_s"]
  elif fault == "wave":
    cfg["wave_speed_m_s"] = True
  elif fault == "length":
    del design["hydraulic_network"]["pipes"][1]["length_m"]
    report["design_digest"] = canonical_digest(design)
  elif fault == "rating":
    del connector["properties"]["max_working_pressure_kpa_g"]
  elif fault == "delivery":
    report["domain_results"]["rack_supply"]["SU1-RK02"]["delivered_lpm"] = 10
  else:
    report["domain_results"]["hydraulic_network"]["pipes"]["HDR-N"]["flow_lpm"] += 1
  result = compute(test)
  assert result["status"] == "indeterminate" and result["reason"] and not result["scenarios"]


def test_length_change_and_cavitation_domain(row, waves):
  design, _, cfg, connector = deepcopy(row)
  pipe = design["hydraulic_network"]["pipes"][3]
  pipe["length_m"] += 2
  revised = compute((design, evaluate(design), cfg, connector))
  assert revised["input_digest"] != waves["input_digest"]
  assert revised["scenarios"][2]["grids"][0]["reference"]["BR-POD1"]["first_return_s"] == 0.128
  assert revised["scenarios"][2]["margin_kpa"] != waves["scenarios"][2]["margin_kpa"]
  pipe["diameter_mm"] = 5
  extreme = compute((design, evaluate(design), cfg, connector))["scenarios"][2]
  assert extreme["status"] == "indeterminate" and extreme["grids"][-1]["outside_domain"]


@pytest.mark.parametrize(("key", "reason"), [
  ("header_pipe_id", "missing-or-inconsistent-moc-header"),
  ("private_mode", "missing-moc-profile"),
  ("extract_valve_time_s", "missing-or-invalid-moc-valve-time"),
  ("insert_valve_time_s", "missing-or-invalid-moc-valve-time"),
  ("tank_precharge_kpa", "missing-moc-precharge"),
  ("support_dynamic_rating_kn", "missing-fsi-hammer-params"),
  ("elbow_factor", "missing-moc-support-binding"),
  ("concurrency", "invalid-moc-concurrency"),
])
def test_tray_basis_never_defaults_to_pass(row, key, reason):
  trial = read("tray-reference.json")
  del trial[key]
  result = evaluate({**row[0], "moc_hotswap": trial})
  assert result["status"] == "indeterminate" and reason in {d["reason"] for d in result["unresolved"]}


def test_tray_invalid_concurrency_and_stale_hammer_rejected(row):
  trial = read("tray-reference.json")
  trial["concurrency"] = 5
  data = {**row[0], "moc_hotswap": trial, "src_study": {
    "kind": "src-dynamics-piping-input", "schema_version": 1, "domain": "src", "scope": "ROW",
    "baseline": "TEST", "frame": "ROW", "complete": True,
    "water_hammer_events": [{"id": "E", "derive_from_moc": True, "moc_peak_surge_kpa": 0.01,
                             "pipe_cross_area_m2": 0.01, "elbow_factor": 1.0, "support_dynamic_rating_kn": 200}],
  }}
  report = evaluate(data)
  assert report["status"] == "indeterminate"
  assert report["domain_results"]["moc_hotswap"]["execution"] == "not-run"
  assert report["domain_results"]["src"]["checks"]["fsi_water_hammer"]["E"]["fsi_thrust_kn"] is None
