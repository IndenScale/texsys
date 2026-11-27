"""ASME V&V analytical verification for hydraulic/electrical network solvers, 8760h EPW, and solver bridge."""

from __future__ import annotations

import math
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
DOMAIN_RC_SRC = ROOT / "packages" / "domain-rc" / "src"

from texsys.solver_bridge import enforce_rom_uncertainty_gate, verify_external_solver_bundle  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def _isolate_domain_modules():
  before_mods = set(sys.modules)
  added_path = False
  if str(DOMAIN_RC_SRC) not in sys.path:
    sys.path.insert(0, str(DOMAIN_RC_SRC))
    added_path = True
  yield
  if added_path and str(DOMAIN_RC_SRC) in sys.path:
    sys.path.remove(str(DOMAIN_RC_SRC))
  for name in list(sys.modules):
    if name not in before_mods and name.startswith("texsys_"):
      sys.modules.pop(name, None)


def test_hydraulic_network_conservation_and_darcy_analytic_match():
  from texsys_domain_rc.network_solvers import colebrook_white_friction, solve_hydraulic_network
  # Symmetric parallel 2-loop network -> equal flows and strict mass/head residuals
  nodes = [
    {"id": "SUP", "kind": "reservoir", "elevation_m": 0.0, "pressure_kpa": 300.0},
    {"id": "J1", "kind": "junction", "elevation_m": 0.0, "demand_lpm": 0.0},
    {"id": "J2", "kind": "junction", "elevation_m": 0.0, "demand_lpm": 0.0},
    {"id": "RET", "kind": "reservoir", "elevation_m": 0.0, "pressure_kpa": 150.0},
  ]
  pipes = [
    {"id": "MAIN", "from_node": "SUP", "to_node": "J1", "length_m": 20.0, "diameter_mm": 200.0, "k_minor": 1.0},
    {"id": "LOOP-A", "from_node": "J1", "to_node": "J2", "length_m": 30.0, "diameter_mm": 125.0, "k_minor": 2.0},
    {"id": "LOOP-B", "from_node": "J1", "to_node": "J2", "length_m": 30.0, "diameter_mm": 125.0, "k_minor": 2.0},
    {"id": "TAIL", "from_node": "J2", "to_node": "RET", "length_m": 20.0, "diameter_mm": 200.0, "k_minor": 1.0},
  ]
  sol = solve_hydraulic_network(nodes, pipes, fluid={"density_kg_m3": 1000.0, "viscosity_pa_s": 1e-3})
  assert sol["converged"] is True
  assert sol["max_mass_residual_kg_s"] < 1e-8
  assert sol["max_head_residual_pa"] < 1e-5

  q_a = sol["pipes"]["LOOP-A"]["flow_lpm"]
  q_b = sol["pipes"]["LOOP-B"]["flow_lpm"]
  q_main = sol["pipes"]["MAIN"]["flow_lpm"]
  assert math.isclose(q_a, q_b, rel_tol=1e-6)
  assert math.isclose(q_a + q_b, q_main, rel_tol=1e-6)

  # Cross-check Darcy-Weisbach head loss on LOOP-A analytically
  d_m = 0.125
  area = math.pi * (0.5 * d_m) ** 2
  vel = (q_a / 60000.0) / area
  re = 1000.0 * vel * d_m / 1e-3
  f = colebrook_white_friction(re, 0.045e-3 / d_m)
  dp_analytic_kpa = (f * (30.0 / d_m) + 2.0) * 0.5 * 1000.0 * vel * vel / 1000.0
  assert math.isclose(sol["pipes"]["LOOP-A"]["dp_kpa"], dp_analytic_kpa, rel_tol=1e-4)


def test_electrical_iec60909_short_circuit_and_800vdc_droop():
  from texsys_domain_rc.network_solvers import solve_electrical_network
  # Pure 800VDC bus fed through 0.002 + 0.003 = 0.005 ohm -> Ik = 800 / 0.005 / 1000 = 160 kA
  sol = solve_electrical_network(
    buses=[
      {"id": "SRC-BUS", "base_kv": 0.8, "kind": "dc"},
      {"id": "LOAD-BUS", "base_kv": 0.8, "kind": "dc"},
    ],
    branches=[
      {"id": "DC-FDR", "from_bus": "SRC-BUS", "to_bus": "LOAD-BUS", "r_ohm": 0.003, "x_ohm": 0.0, "ampacity_a": 3000.0}
    ],
    sources=[
      {"id": "SST", "bus_id": "SRC-BUS", "v_pu": 1.0, "r_thevenin_ohm": 0.002, "x_thevenin_ohm": 0.0}
    ],
    loads=[
      {"id": "POD", "bus_id": "LOAD-BUS", "p_kw": 800.0, "step_kw": 400.0, "upstream_inductance_h": 2e-6, "di_dt_a_per_s": 50000.0}
    ],
  )
  assert sol["converged"] is True
  # Bolted DC fault at LOAD-BUS: 800 V / 0.005 ohm = 160 kA
  assert math.isclose(sol["buses"]["LOAD-BUS"]["fault_ik_ka"], 160.0, rel_tol=1e-3)
  # Steady-state current ~1000A -> ~3V branch drop + 2V source drop = 5V drop -> ~795V -> < 1% drop
  assert 0.99 < sol["buses"]["LOAD-BUS"]["voltage_pu"] < 0.996
  # Step load transient droop is strictly below steady-state pu
  assert sol["buses"]["LOAD-BUS"]["transient_min_pu"] < sol["buses"]["LOAD-BUS"]["voltage_pu"]


def test_epw_8760_parsing_and_integration(tmp_path: Path):
  from texsys_datacenter.valuation_aidc import evaluate_8760_energy_and_water, parse_epw_weather
  epw_path = tmp_path / "synthetic.epw"
  lines = ["LOCATION,SyntheticCity,State,CHN,TMY,000000,39.9,116.4,8.0,50.0"]
  for h in range(8760):
    month = (h // (24 * 30)) % 12 + 1
    day = (h // 24) % 28 + 1
    hour = (h % 24) + 1
    # Dry bulb 10..26 C, RH 50%
    t_dry = 18.0 + 8.0 * math.sin(2.0 * math.pi * h / 8760.0)
    lines.append(f"2026,{month},{day},{hour},0,?9?9, {t_dry:.2f}, 8.0, 50.0, 101325")
  epw_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

  series = parse_epw_weather(epw_path)
  assert len(series) == 8760
  dim = evaluate_8760_energy_and_water({"it_power_kw": 5000.0, "tcs_supply_c": 34.0}, weather_series=series)
  assert dim.raw_metrics["annual_pue"] > 1.0
  assert dim.raw_metrics["free_cooling_hours"] > 5000


def test_external_solver_bridge_stale_digest_and_rom_uncertainty_gate():
  expected_digest = "sha256:current_design"
  stale_bundle = {
    "schema_version": 1,
    "solver_kind": "openfoam-cfd",
    "solver_version": "v2406",
    "input_digest": "sha256:old_design",
    "converged": True,
    "max_residual": 1e-5,
  }
  stale_res = verify_external_solver_bundle(stale_bundle, expected_input_digest=expected_digest)
  assert stale_res.status == "fail"
  assert any(v["rule"] == "SOLVER-STALE-EVIDENCE-001" for v in stale_res.violations)

  # ROM margin < 2.0 C without external CFD bundle -> indeterminate (SOLVER-ROM-UNCERTAIN-001)
  gate_missing = enforce_rom_uncertainty_gate(
    margin_value=1.2,
    uncertainty_threshold=2.0,
    external_bundle=None,
    expected_input_digest=expected_digest,
    target_id="HALL-ZONE-1",
    metric_name="inlet_temp_margin_c",
  )
  assert gate_missing["status"] == "indeterminate"
  assert gate_missing["unresolved"][0]["reason"] == "SOLVER-ROM-UNCERTAIN-001"

  # With valid fresh converged external CFD bundle -> pass
  valid_bundle = {**stale_bundle, "input_digest": expected_digest}
  gate_ok = enforce_rom_uncertainty_gate(
    margin_value=1.2,
    uncertainty_threshold=2.0,
    external_bundle=valid_bundle,
    expected_input_digest=expected_digest,
    target_id="HALL-ZONE-1",
    metric_name="inlet_temp_margin_c",
  )
  assert gate_ok["status"] == "pass"
