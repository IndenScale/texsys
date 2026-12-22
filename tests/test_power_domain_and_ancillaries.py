"""Regression tests for Stage 1-3 Power Domain & Electrical Ancillaries."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from texsys.asset_tiers import inspect_three_tier_module
from texsys.cli import app
from texsys.dependencies import lock_project
from texsys.mcp_server import TexsysMcpServer
from texsys.providers import load_power_provider
from texsys.simready_adapter import check_pdk_simready_projection, inspect_simready_usd
from texsys_electrical.power_domain import build_power_project, evaluate_power_project
from typer.testing import CliRunner

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_POWER = REPO_ROOT / "examples" / "aidc-power-substation"

VENDOR_POWER_SLUGS = (
  "cat-3516e-3000kw-genset",
  "cummins-c2750d5-genset",
  "schneider-canalis-ktc1600-busway",
  "schneider-galaxy-vl-500kw-ups",
  "schneider-trihal-2500kva-transformer",
  "solar-smt130-mobile-turbine",
  "tesla-megapack-2xl-bess",
)

OCP_POWER_SLUGS = (
  "ocp-busway-tap-ac",
  "ocp-mt-diablo-power-rack-800vdc",
  "orv3-bbu-shelf-15kw",
  "orv3-busbar-48v-hpr",
  "orv3-hpr-v2-power-shelf-72kw",
  "orv3-power-shelf-33kw",
)

ELEC_NEW_SLUGS = (
  "elec-shaped-copper-busbar",
  "elec-busbar-lap-joint",
  "elec-mcb-air-switch",
  "elec-breaker-acb-mccb",
  "elec-arc-chute-quencher",
  "elec-power-cable-xlpe",
  "elec-quick-connector-tap",
  "elec-insulation-firestop",
  "elec-transformer-pebble-bed",
  "elec-oil-containment-trench",
  "elec-mv-switchgear-10kv",
  "elec-oil-transformer-2500kva",
  "elec-lv-switchboard-msb",
  "elec-cable-tray-ladder",
)


def _copy_power_example(tmp_path: Path) -> Path:
  dest = tmp_path / "aidc-power-substation"
  shutil.copytree(EXAMPLE_POWER, dest, ignore=shutil.ignore_patterns("build", ".texsys"))
  # The isolated project keeps the same source packages after relocation.
  manifest = dest / "texsys.toml"
  manifest.write_text(manifest.read_text().replace("../../packages/", (REPO_ROOT / "packages").as_posix()+"/"))
  lock_project(dest)
  return dest


def _mutate_study(project_dir: Path, mutator: Any) -> Path:
  study_path = project_dir / "src" / "power.study.json"
  doc = json.loads(study_path.read_text(encoding="utf-8"))
  mutator(doc)
  study_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
  return project_dir


@pytest.mark.parametrize(
  ("pkg_name", "slug"),
  [( "aidc-vendor-pdk", s) for s in VENDOR_POWER_SLUGS]
  + [("ocp-pdk", s) for s in OCP_POWER_SLUGS]
  + [("electrical", s) for s in ELEC_NEW_SLUGS],
)
def test_all_27_power_pdk_modules_three_tier_and_simready(pkg_name: str, slug: str) -> None:
  mod_dir = REPO_ROOT / "packages" / pkg_name / "src" / "library" / "modules" / slug
  tier = inspect_three_tier_module(mod_dir)
  assert tier["three_tier_complete"] is True, f"{slug} failed three-tier audit: {tier}"
  assert tier["status"] == "pass"

  proj = check_pdk_simready_projection(mod_dir, check_visual=True)
  assert proj["status"] == "pass", f"{slug} failed SimReady parity: {proj}"

  vis_rep = inspect_simready_usd(mod_dir / "assets" / "visual.usda")
  assert vis_rep["aif_compliant"] is True
  assert vis_rep["representation"] == "promo_mesh"


def test_pdk_generator_check_modes_pass() -> None:
  for script in (
    REPO_ROOT / "packages" / "electrical" / "tools" / "upgrade_existing_power_pdk.py",
    REPO_ROOT / "packages" / "electrical" / "tools" / "generate_power_modules.py",
  ):
    res = subprocess.run([sys.executable, str(script), "--check"], capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"{script.name} --check failed:\n{res.stdout}\n{res.stderr}"


def test_power_substation_positive_evaluate_and_build(tmp_path: Path) -> None:
  proj_dir = _copy_power_example(tmp_path)
  report = evaluate_power_project(proj_dir)
  assert report["engineering_gate_status"] == "pass"
  assert report["l3_em_fem_status"] == "pass"
  assert report["violations"] == []
  assert report["unresolved"] == []
  assert report["checks"]["network_pandapower"]["status"] == "evaluated"
  assert report["checks"]["protection_tcc"]["status"] == "pass"
  assert len(report["checks"]["arc_flash"]) == 2
  assert all(row["arc_quencher_active"] for row in report["checks"]["arc_flash"])

  l3 = report["checks"]["l3_em_thermal_fem"]
  assert l3["solver"] == "NGSolve"
  assert l3["busbar_em_thermal"]["ac_dc_resistance_ratio"] > 1.0
  assert l3["busbar_em_thermal"]["peak_lorentz_force_n_per_m"] > 0.0
  assert l3["busbar_em_thermal"]["busbar_hotspot_c"] > 35.0
  assert l3["transformer_axisymmetric_thermal"]["transformer_hotspot_c"] > 35.0

  skipped_l3 = evaluate_power_project(proj_dir, run_l3_em_fem=False)
  assert skipped_l3["engineering_gate_status"] == "pass"
  assert skipped_l3["l3_em_fem_status"] == "indeterminate"

  built = build_power_project(proj_dir, output_dir="build/power")
  assert built["engineering_gate_status"] == "pass"
  assert built["l3_em_fem_status"] == "pass"
  assert built["ifc_validation"]["express_valid"] is True
  assert built["ifc_validation"]["entity_count"] >= 16

  for key in ("report", "bom", "ifc", "simready_usd", "em_thermal_handoff", "em_thermal_fields_vtu"):
    assert (proj_dir / built["artifacts"][key]).is_file()

  handoff = json.loads((proj_dir / built["artifacts"]["em_thermal_handoff"]).read_text(encoding="utf-8"))
  assert handoff["status"] == "pass"
  assert handoff["solver"] == "NGSolve"
  assert handoff["vtk_field_file"].endswith("em_thermal_fields.vtu")

  bom = json.loads((proj_dir / built["artifacts"]["bom"]).read_text(encoding="utf-8"))
  assert bom["total_mass_kg"] > 5000.0
  assert bom["total_transformer_oil_m3"] >= 1.4

  usd_check = inspect_simready_usd(proj_dir / built["artifacts"]["simready_usd"])
  assert usd_check["aif_compliant"] is True
  assert usd_check["projection_source"] == "ssot-derived"


def test_power_input_digest_invalidates_on_parameter_change(tmp_path: Path) -> None:
  proj_dir = _copy_power_example(tmp_path)
  r1 = evaluate_power_project(proj_dir)
  _mutate_study(proj_dir, lambda d: d["loads"][0].__setitem__("p_kw", 925.0))
  r2 = evaluate_power_project(proj_dir)
  assert r1["input_digest"] != r2["input_digest"]
  assert r2["summary"]["total_load_kw"] > r1["summary"]["total_load_kw"]


@pytest.mark.parametrize(
  ("expected_rule", "mutator"),
  [
    ("PWR-VDROP-001", lambda d: d["loads"][0].__setitem__("p_kw", 3200.0)),
    ("PWR-SC-ICU-001", lambda d: d["utility_grid"].__setitem__("s_sc_max_mva", 950.0)),
    ("PWR-CABLE-AMPACITY-001", lambda d: d["branches"][0].__setitem__("parallel_runs", 1)),
    ("PWR-CABLE-BEND-001", lambda d: d["branches"][0].__setitem__("actual_bend_radius_mm", 240.0)),
    ("PWR-TRAY-FILL-001", lambda d: d["branches"][0].__setitem__("parallel_runs", 30)),
    (
      "PWR-TCC-SELECTIVITY-001",
      lambda d: d["protection_coordination"]["sections"][1].update({"r_ohm": 0.0005, "x_ohm": 0.002}),
    ),
    ("PWR-ARC-FLASH-001", lambda d: d["arc_flash_scenarios"][0].__setitem__("arc_quencher_active", False)),
    ("PWR-OIL-PEBBLE-001", lambda d: d["substation_containment"][0].__setitem__("pebble_bed_thickness_mm", 140.0)),
    ("PWR-OIL-CONTAINMENT-001", lambda d: d["substation_containment"][0].__setitem__("trench_effective_volume_m3", 1.1)),
    ("PWR-BUSBAR-THERMAL-001", lambda d: d["branches"][1].__setitem__("max_temp_rise_k", 5.0)),
    (
      "PWR-TOLERANCE-001",
      lambda d: d["geometry_layout"]["entities"][10].__setitem__(
        "tolerance_chain",
        {
          "chain_id": "overstressed-busbar-bend",
          "description": "Uncompensated busbar stackup failure",
          "datum_ref": "DATUM-BUSBAR-LAP-A",
          "contributors": [{"name": "Excessive-Bow", "nominal_mm": 0.0, "plus_mm": 8.0, "minus_mm": 8.0}],
          "compensation": {"mechanism": "Slotted bolt hole", "plus_mm": 2.0, "minus_mm": 2.0},
        },
      ),
    ),
    (
      "PWR-GPU-PULSE-001",
      lambda d: d["dc_bus_pulse"].update({"load_step_kw": 900.0, "capacitance_mf": 1.5}),
    ),
    ("PWR-OCCT-CLASH-001", lambda d: d["geometry_layout"]["entities"][3].__setitem__("origin_m", [0.4, 0.2, 1.0])),
    ("PWR-GEO-BREP-001", lambda d: d["geometry_layout"]["entities"][3].__setitem__("representation", "promo_mesh")),
    ("PWR-L3-THERMAL-001", lambda d: d["l3_em_fem"].__setitem__("rms_current_a", 4200.0)),
    ("PWR-L3-LORENTZ-001", lambda d: d["l3_em_fem"].__setitem__("peak_short_circuit_ka", 260.0)),
    ("PWR-L3-TX-HOTSPOT-001", lambda d: d["l3_em_fem"].__setitem__("tx_loading_pct", 98.0)),
  ],
)
def test_power_domain_negative_rules(tmp_path: Path, expected_rule: str, mutator: Any) -> None:
  proj_dir = _copy_power_example(tmp_path)
  _mutate_study(proj_dir, mutator)
  report = evaluate_power_project(proj_dir)
  assert report["engineering_gate_status"] == "fail"
  rules = {v["rule"] for v in report["violations"]}
  assert expected_rule in rules, f"Expected {expected_rule}, got rules={sorted(rules)} violations={report['violations']}"


def test_power_spi_cli_and_mcp_integration(tmp_path: Path) -> None:
  provider = load_power_provider()
  proj_dir = _copy_power_example(tmp_path)
  assert provider.evaluate_power_project(proj_dir)["engineering_gate_status"] == "pass"

  runner = CliRunner()
  inspect_res = runner.invoke(
    app,
    ["power", "inspect", str(REPO_ROOT / "packages" / "electrical" / "src" / "library" / "modules" / "elec-shaped-copper-busbar"), "--json"],
  )
  assert inspect_res.exit_code == 0, inspect_res.output
  assert json.loads(inspect_res.stdout)["three_tier_complete"] is True

  check_res = runner.invoke(app, ["power", "check", str(proj_dir), "--json"])
  assert check_res.exit_code == 0, check_res.output
  check_doc = json.loads(check_res.stdout)
  assert check_doc["engineering_gate_status"] == "pass"
  assert check_doc["l3_em_fem_status"] == "pass"

  no_l3_res = runner.invoke(app, ["power", "check", str(proj_dir), "--no-l3-fem", "--json"])
  assert no_l3_res.exit_code == 0, no_l3_res.output
  assert json.loads(no_l3_res.stdout)["l3_em_fem_status"] == "indeterminate"

  build_res = runner.invoke(app, ["power", "build", str(proj_dir), "--output", "build/cli-power", "--json"])
  assert build_res.exit_code == 0, build_res.output
  build_doc = json.loads(build_res.stdout)
  assert build_doc["ifc_validation"]["express_valid"] is True

  server = TexsysMcpServer(tmp_path)
  tools_resp = server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
  tool_names = {tool["name"] for tool in tools_resp["result"]["tools"]}
  assert "texsys_power_evaluate" in tool_names

  mcp_resp = server.handle_message(
    {
      "jsonrpc": "2.0",
      "id": 42,
      "method": "tools/call",
      "params": {
        "name": "texsys_power_evaluate",
        "arguments": {"path": proj_dir.name, "write_artifacts": True, "output_dir": "build/mcp-power"},
      },
    }
  )
  payload = json.loads(mcp_resp["result"]["content"][0]["text"])
  assert payload["engineering_gate_status"] == "pass"
  assert (proj_dir / "build" / "mcp-power" / "power.simready.usda").is_file()


def _mutate_feeder(project: Path, change) -> None:
  path = project / "src/system.sdl.json"
  data = json.loads(path.read_text())
  feeder = next(item for item in data["components"][data["root"]]["connections"] if item["id"] == "FEEDER_CABLE_1")
  change(feeder)
  path.write_text(json.dumps(data))


def test_sdl_length_propagates_to_solver_and_takeoff(tmp_path: Path) -> None:
  from texsys_electrical.power_domain import _evaluate_power_internal, _build_power_bom
  from texsys_electrical.power_projection import load_study

  project = _copy_power_example(tmp_path)
  def evaluate():
    report, _, _, pdk = _evaluate_power_internal(project, run_l3_em_fem=False)
    study = load_study(project, "src/power.study.json")
    bom = _build_power_bom(study, pdk)
    cable = next(item for item in bom["items"] if item["module_slug"] == "elec-power-cable-xlpe")
    return report["input_digest"], report["checks"]["network_pandapower"]["branches"]["FEEDER_CABLE_1"]["losses_kw"], cable

  before, losses, cable = evaluate()
  assert (cable["quantity"], cable["total_length_m"], cable["total_mass_kg"]) == (4, 80, 672)
  _mutate_feeder(project, lambda br: br["parameters"]["length"].update(value=40))
  after, new_losses, new_cable = evaluate()
  assert before != after and new_losses > losses
  assert (new_cable["quantity"], new_cable["total_length_m"], new_cable["total_mass_kg"]) == (4, 160, 1344)


@pytest.mark.parametrize("change", [
  lambda br: br["bindings"].update(tray="TRAY_TYPO"),
  lambda br: br["bindings"].update(tray="PowerCable"),
  lambda br: br["bindings"].update(equipment="Busbar"),
  lambda br: br["parameters"]["length"].update(unit="mm"),
  lambda br: br["parameters"]["length"].update(value=-1),
  lambda br: br.update(to="BUS_LV_400V.bar"),
])
def test_sdl_bad_bindings_block_analysis(tmp_path: Path, change) -> None:
  project = _copy_power_example(tmp_path)
  _mutate_feeder(project, change)
  report = evaluate_power_project(project)
  assert report["engineering_gate_status"]=="indeterminate"
  assert report["unresolved"]


def test_single_owner_and_dangling_legacy_tray(tmp_path: Path) -> None:
  from texsys_electrical.power_domain import _evaluate_pandapower_network
  from texsys_electrical.power_projection import load_study

  project = _copy_power_example(tmp_path)
  expanded = load_study(project, "src/power.study.json")
  expanded["branches"][0]["tray_id"]="TRAY_TYPO"
  unresolved=[]
  result = _evaluate_pandapower_network(expanded, {}, [], unresolved)
  assert unresolved and result["status"]=="indeterminate"
  _mutate_study(project,lambda s:s["branches"][0].update(length_m=10))
  assert "duplicate authoring" in evaluate_power_project(project)["unresolved"][0]["message"]
