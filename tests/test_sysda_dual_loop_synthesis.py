"""End-to-end tests for tight-coupled AIDC fast/slow dual-loop synthesis and CLI entrypoints."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import pytest
from typer.testing import CliRunner

from texsys.cli import app
from texsys.fmi import build_reference_thermal_lag_fmu
from texsys.formal import _load_json


ROOT = Path(__file__).resolve().parents[1]
runner = CliRunner()


def _locked_intent(tmp_path: Path, name: str) -> Path:
  from texsys.dependencies import lock_project
  src = tmp_path / "src"
  src.mkdir()
  manifest = (ROOT / "examples/aidc-sysda-synthesis/texsys.toml").read_text()
  (tmp_path / "texsys.toml").write_text(manifest.replace("../../packages/", f"{ROOT}/packages/"))
  lock_project(tmp_path)
  return src / name


@pytest.fixture(scope="module", autouse=True)
def _isolate_ambient_domain_modules():
  before = set(sys.modules)
  yield
  for name in list(sys.modules):
    if name not in before and name.startswith("texsys_"):
      sys.modules.pop(name, None)


def _synth():
  from texsys_datacenter import synthesis
  return synthesis


def test_dual_loop_synthesis_catches_fragile_pareto_traps_and_signs_off_winner(tmp_path: Path):
  intent_path = ROOT / "examples/aidc-sysda-synthesis/src/aidc.intent.json"
  out_dir = tmp_path / "sysda-out"
  result = runner.invoke(
    app,
    ["sysda", "synthesize", str(intent_path), "--output", str(out_dir), "--top-k", "8", "--json"],
  )
  assert result.exit_code == 0, result.output
  summary = json.loads(result.output)
  assert summary["status"] == "pass"
  assert summary["fast_loop"]["evaluated_count"] == 486
  assert summary["fast_loop"]["pareto_count"] > 0
  # Slow loop MUST reject fragile 6 m3 static Pareto corners and promote a robust winner!
  assert summary["slow_loop"]["rejected_by_slow_loop_count"] >= 1
  assert summary["slow_loop"]["signed_off_count"] >= 1
  assert summary["recommended"] is not None
  assert summary["recommended"]["params"]["buffer_tank_m3"] >= 45.0

  # Verify all four deliverables exist and are valid.
  for key in ("json", "markdown", "svg", "usda"):
    artifact = Path(summary["artifacts"][key])
    assert artifact.is_file() and artifact.stat().st_size > 100
  assert "#usda 1.0" in Path(summary["artifacts"]["usda"]).read_text(encoding="utf-8")
  assert "<svg" in Path(summary["artifacts"]["svg"]).read_text(encoding="utf-8")


def test_copper_timing_wall_perturbation_changes_optical_penalty_capex_and_digest():
  synth = _synth()
  intent_path = ROOT / "examples/aidc-sysda-synthesis/src/aidc.intent.json"
  raw = _load_json(intent_path.read_text(encoding="utf-8"))
  # Restrict sweep to a small slice for fast deterministic perturbation comparison.
  raw["design_space"] = {
    "row_counts": [2, 4],
    "aisle_widths_m": [1.4, 2.0],
    "cdu_topologies": ["end-of-row"],
    "tcs_header_dn_mm": [200],
    "buffer_tank_volumes_m3": [45.0],
    "fws_supply_temps_c": [22.0],
    "pid_profiles": ["balanced"],
  }
  base_report = synth.run_dual_loop_synthesis(synth.parse_synthesis_intent(raw), repo_root=intent_path.parent.parent, top_k=4)

  tight = json.loads(json.dumps(raw))
  tight["interconnect"]["copper_max_reach_m"] = 2.4  # Much tighter copper Timing wall -> forces optical!
  tight_report = synth.run_dual_loop_synthesis(synth.parse_synthesis_intent(tight), repo_root=intent_path.parent.parent, top_k=4)

  assert base_report["status"] == "pass" and tight_report["status"] == "pass"
  assert tight_report["digest"] != base_report["digest"]
  assert tight_report["recommended"]["interconnect"]["optical_links"] > base_report["recommended"]["interconnect"]["optical_links"]
  assert tight_report["recommended"]["ppa"]["capex_musd"] > base_report["recommended"]["ppa"]["capex_musd"]


def test_infeasible_intent_returns_nonzero_exit_code(tmp_path: Path):
  intent_path = ROOT / "examples/aidc-sysda-synthesis/src/aidc.intent.json"
  raw = _load_json(intent_path.read_text(encoding="utf-8"))
  raw["limits"]["max_pue"] = 1.01  # Physically impossible PUE target
  raw["design_space"]["row_counts"] = [2]
  raw["design_space"]["aisle_widths_m"] = [1.4]
  bad_file = _locked_intent(tmp_path, "impossible.intent.json")
  bad_file.write_text(json.dumps(raw), encoding="utf-8")

  res = runner.invoke(app, ["sysda", "synthesize", str(bad_file), "--output", str(tmp_path / "out")])
  assert res.exit_code != 0


def test_cli_pdk_inspect_fmu_inspect_and_native_fmu_dual_loop(tmp_path: Path):
  cdu_dir = ROOT / "packages/hvac-equipment/src/library/modules/coolant-distribution-unit"
  pdk_res = runner.invoke(app, ["sysda", "pdk-inspect", str(cdu_dir), "--json"])
  assert pdk_res.exit_code == 0, pdk_res.output
  pdk_data = json.loads(pdk_res.output)
  assert pdk_data["views"]["liberty"] is True
  assert pdk_data["liberty_model"] == "liquid-to-liquid-cdu-800kw-vfd"

  fmu_path = build_reference_thermal_lag_fmu(tmp_path / "vendor_cdu.fmu", include_source=False)
  fmu_res = runner.invoke(app, ["sysda", "fmu-inspect", str(fmu_path), "--json"])
  assert fmu_res.exit_code == 0, fmu_res.output
  fmu_data = json.loads(fmu_res.output)
  assert fmu_data["fmi_version"] == "2.0"
  assert fmu_data["encrypted_ip"] is True

  # Run dual-loop synthesis with the compiled native FMI 2.0 FMU plugged into CDU-1!
  raw = _load_json((ROOT / "examples/aidc-sysda-synthesis/src/aidc.intent.json").read_text(encoding="utf-8"))
  raw["design_space"] = {
    "row_counts": [2],
    "aisle_widths_m": [1.4],
    "cdu_topologies": ["end-of-row"],
    "tcs_header_dn_mm": [200],
    "buffer_tank_volumes_m3": [60.0],
    "fws_supply_temps_c": [22.0],
    "pid_profiles": ["balanced"],
  }
  mini_file = _locked_intent(tmp_path, "mini.intent.json")
  mini_file.write_text(json.dumps(raw), encoding="utf-8")
  syn_res = runner.invoke(
    app,
    ["sysda", "synthesize", str(mini_file), "--output", str(tmp_path / "fmu-out"), "--fmu", str(fmu_path), "--json"],
  )
  assert syn_res.exit_code == 0, syn_res.output
  report = _load_json((tmp_path / "fmu-out/dual-loop-report.json").read_text(encoding="utf-8"))
  first_sc = report["slow_loop"]["results"][0]["slow_loop_matrix"]["scenarios"][0]
  assert first_sc["native_fmus_used"] == ["CDU-1"]


def test_pareto_frontier_contains_no_dominated_points():
  synth = _synth()
  sample = [
    {"candidate_id": "A", "status": "pass", "ppa": {"capex_musd": 4.0, "pue": 1.25, "footprint_m2": 200.0, "rom_ride_through_s": 80.0}},
    {"candidate_id": "B", "status": "pass", "ppa": {"capex_musd": 4.2, "pue": 1.26, "footprint_m2": 210.0, "rom_ride_through_s": 70.0}},  # dominated by A
    {"candidate_id": "C", "status": "pass", "ppa": {"capex_musd": 4.5, "pue": 1.19, "footprint_m2": 220.0, "rom_ride_through_s": 220.0}},
    {"candidate_id": "D", "status": "fail", "ppa": {"capex_musd": 1.0, "pue": 1.05, "footprint_m2": 50.0, "rom_ride_through_s": 999.0}},  # infeasible DRC fail
  ]
  frontier = synth.extract_pareto_frontier(sample)
  assert {item["candidate_id"] for item in frontier} == {"A", "C"}
