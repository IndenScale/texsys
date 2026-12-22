"""Regression tests for Thermal (Air & Liquid Cooling) Domain: PDK, L0-L2 Schematic, L3 NGSolve FEM & OpenFOAM CFD."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from cli_process import ProjectCliRunner as CliRunner

from texsys.asset_tiers import inspect_three_tier_module
from texsys.cli import app
from texsys.dependencies import lock_project
from cli_process import ProjectMcpRunner as TexsysMcpServer
from texsys.providers import load_thermal_provider
from texsys.simready_adapter import check_pdk_simready_projection, inspect_simready_usd
from texsys_hvac.airflow_cfd_openfoam import openfoam_available
from texsys_hvac.thermal_domain import build_thermal_project, evaluate_thermal_project

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_THERMAL = REPO_ROOT / "examples" / "aidc-thermal-cooling"

THERM_NEW_SLUGS = (
  "therm-microchannel-coldplate",
  "therm-uqd-quick-disconnect",
  "therm-rack-manifold-18u",
  "therm-micron-filter-25um",
  "therm-cdu-plate-hx-2mw",
  "therm-dry-cooler-adiabatic",
  "therm-closed-cooling-tower",
  "therm-chiller-centrifugal",
  "therm-crah-air-handler",
  "therm-insulated-pipe-fws",
  "therm-epdm-hose-tcs",
  "therm-expansion-tank-buffer",
)


def _copy_thermal_example(tmp_path: Path) -> Path:
  dest = tmp_path / "aidc-thermal-cooling"
  shutil.copytree(EXAMPLE_THERMAL, dest, ignore=shutil.ignore_patterns("build", ".texsys"))
  # Relocate only the declared package paths and compare every locked digest.
  manifest = dest / "texsys.toml"
  manifest.write_text(manifest.read_text().replace("../../packages/", f"{REPO_ROOT}/packages/"))
  original = lock_project(EXAMPLE_THERMAL, check=True)
  relocated = lock_project(dest)
  assert [(p.name, p.version, p.digest) for p in original.packages] == [(p.name, p.version, p.digest) for p in relocated.packages]
  return dest


def _mutate_study(project_dir: Path, mutator: Any) -> Path:
  study_path = project_dir / "src" / "thermal.study.json"
  doc = json.loads(study_path.read_text(encoding="utf-8"))
  mutator(doc)
  study_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
  return project_dir


@pytest.mark.parametrize("slug", THERM_NEW_SLUGS)
def test_all_12_thermal_pdk_modules_three_tier_and_simready(slug: str) -> None:
  mod_dir = REPO_ROOT / "packages" / "hvac-equipment" / "src" / "library" / "modules" / slug
  tier = inspect_three_tier_module(mod_dir)
  assert tier["three_tier_complete"] is True, f"{slug} failed three-tier audit: {tier}"
  assert tier["status"] == "pass"

  proj = check_pdk_simready_projection(mod_dir, check_visual=True)
  assert proj["status"] == "pass", f"{slug} failed SimReady parity: {proj}"

  vis_rep = inspect_simready_usd(mod_dir / "assets" / "visual.usda")
  assert vis_rep["aif_compliant"] is True
  assert vis_rep["representation"] == "promo_mesh"


def test_thermal_pdk_generator_check_mode_passes() -> None:
  script = REPO_ROOT / "packages" / "hvac" / "tools" / "generate_thermal_modules.py"
  res = subprocess.run([sys.executable, str(script), "--check"], capture_output=True, text=True, check=False)
  assert res.returncode == 0, f"{script.name} --check failed:\n{res.stdout}\n{res.stderr}"


def test_thermal_cooling_positive_evaluate_and_build(tmp_path: Path) -> None:
  proj_dir = _copy_thermal_example(tmp_path)
  report = evaluate_thermal_project(proj_dir, run_l3_fem=True, run_l3_cfd=False)
  assert report["engineering_gate_status"] == "indeterminate"
  assert report["unresolved"] == [{"target": "airflow_cfd", "reason": "l3-openfoam-cfd-not-executed"}]
  fem = report["checks"]["l3_coldplate_fem"]
  assert fem["mesh_converged"] and len(fem["mesh_study"]) == 3
  assert len(report["checks"]["water_hammer_moc"]["time_step_study"]) == 3
  assert fem["input_digest"] == report["input_digest"]
  assert fem["tim"]["k_w_mk"] == 8.5 and fem["tim"]["thickness_mm"] == 0.15
  assert fem["tim"]["r_tim_k_per_kw"] == pytest.approx(0.00015 / (8.5 * 0.052**2) * 1000)
  assert fem["tim"]["simulation_digest"] == report["source_digests"]["pdk"]["therm-microchannel-coldplate"]["simulation"]
  for grid in fem["mesh_study"]:
    assert max(grid["relative_residuals"].values()) < 1e-7
    assert grid["heat_out_w"] == pytest.approx(1400.0)
    assert grid["microchannel_wall_mean_c"] < grid["microchannel_wall_peak_c"] < grid["copper_peak_c"] < grid["junction_temp_fem_c"]
  assert report["l3_fem_status"] == "pass"
  assert report["l3_cfd_status"] == "indeterminate"
  assert report["violations"] == []
  assert report["checks"]["coolprop_psychrometrics"]["dewpoint_margin_k"] > 3.0
  assert report["checks"]["pandapipes_hydraulics"]["tcs_return_c"] > report["checks"]["pandapipes_hydraulics"]["tcs_supply_c"]
  assert report["checks"]["l3_coldplate_fem"]["solver"] == "NGSolve"
  assert report["checks"]["l3_coldplate_fem"]["junction_temp_fem_c"] < 85.0

  skipped_fem = evaluate_thermal_project(proj_dir, run_l3_fem=False, run_l3_cfd=False)
  assert skipped_fem["engineering_gate_status"] == "indeterminate"
  assert skipped_fem["l3_fem_status"] == "indeterminate"

  has_of = openfoam_available()
  built = build_thermal_project(proj_dir, output_dir="build/thermal", run_l3_fem=True, run_l3_cfd=has_of)
  assert built["engineering_gate_status"] == built["l3_cfd_status"]
  assert built["l3_fem_status"] == "pass"
  exported = built["checks"]["l3_coldplate_fem"]["field_check"]
  assert exported["points"] > 0 and exported["extrema"]["von_mises_mpa"]["min"] >= 0
  assert exported["area_m2"] == pytest.approx(.0002774) and exported["temperature_peak_difference_k"] < .25
  assert built["l3_cfd_status"] in {"pass", "indeterminate"} if has_of else built["l3_cfd_status"] == "indeterminate"
  assert built["ifc_validation"]["express_valid"] is True
  assert built["ifc_validation"]["entity_count"] >= 12

  for key in ("report", "bom", "ifc", "simready_usd", "l3_handoff", "coldplate_vtu"):
    assert (proj_dir / built["artifacts"][key]).is_file()

  if has_of:
    cfd = built["checks"]["l3_airflow_cfd"]
    assert cfd["solver"] == "OpenFOAM-v2606"
    assert len(cfd["mesh_study"]) == 3
    valid = all(grid["residuals"]["converged"] and grid["heat_relative_error"] < 0.01
                and grid["mass_relative_error"] < 1e-3 and not grid["boundary_flux"]["unbound_backflow"]
                for grid in cfd["mesh_study"])
    assert cfd["last_delta_k"] == max(cfd["last_probe_deltas_k"])
    assert len(cfd["last_probe_deltas_k"]) == len(cfd["probe_locations_m"]) == 5
    assert (cfd["status"] == "pass") == (valid and cfd["last_delta_k"] < 0.5)
    assert cfd["max_rack_inlet_c"] <= 27.0
    assert cfd["rack_exhaust_c"] > cfd["supply_temp_c"]

  usd_check = inspect_simready_usd(proj_dir / built["artifacts"]["simready_usd"])
  assert usd_check["aif_compliant"] is True
  assert usd_check["projection_source"] == "ssot-derived"


def test_thermal_input_digest_invalidates_on_parameter_change(tmp_path: Path) -> None:
  proj_dir = _copy_thermal_example(tmp_path)
  r1 = evaluate_thermal_project(proj_dir, run_l3_fem=False, run_l3_cfd=False)
  _mutate_study(proj_dir, lambda d: d["it_load"].__setitem__("total_it_kw", 1650.0))
  r2 = evaluate_thermal_project(proj_dir, run_l3_fem=False, run_l3_cfd=False)
  assert r1["input_digest"] != r2["input_digest"]


@pytest.mark.parametrize(
  ("expected_rule", "mutator", "run_fem"),
  [
    ("THM-DEWPOINT-001", lambda d: d["coolant_loops"].__setitem__("tcs_supply_c", 13.0), False),
    ("THM-FREEZE-001", lambda d: d["environment"].__setitem__("outdoor_winter_min_c", -12.0), False),
    ("THM-HYDRAULIC-001", lambda d: d["coolant_loops"].__setitem__("actual_hose_bend_radius_mm", 90.0), False),
    ("THM-NPSH-001", lambda d: d["coolant_loops"].update({"tcs_static_precharge_bar": 0.0, "filter_dp_kpa": 160.0}), False),
    ("THM-MALDIST-001", lambda d: d["coolant_loops"].__setitem__("manifold_header_dn_mm", 20.0), False),
    ("THM-MANIFOLD-PORTS-001", lambda d: d["it_load"].__setitem__("trays_per_rack", 24), False),
    ("THM-COLDPLATE-RATING-001", lambda d: d["it_load"].__setitem__("gpu_die_power_w", 1401.0), True),
    ("THM-JUNCTION-001", lambda d: d["it_load"].__setitem__("gpu_die_power_w", 3200.0), False),
    ("THM-WATERHAMMER-001", lambda d: d["water_hammer"].__setitem__("valve_closure_s", 0.04), False),
    ("THM-AIR-BALANCE-001", lambda d: d["it_load"].__setitem__("liquid_cooling_fraction", 0.40), False),
    ("THM-TRANSIENT-001", lambda d: d["transient_fault"].update({"buffer_volume_m3": 0.4, "chiller_outage_ride_through_s": 60.0}), False),
    ("THM-GALVANIC-001", lambda d: d.__setitem__("tcs_wetted_materials", ["C11000-Copper", "6061-Aluminum", "SS316L"]), False),
    (
      "THM-TOLERANCE-001",
      lambda d: d["geometry_layout"]["entities"][4].__setitem__(
        "tolerance_chain",
        {
          "chain_id": "overstressed-manifold",
          "description": "Manifold alignment exceeds float",
          "datum_ref": "DATUM-RACK-REAR-RAIL",
          "contributors": [{"name": "Rail-Warp", "nominal_mm": 0.0, "plus_mm": 8.0, "minus_mm": 8.0}],
          "compensation": {"mechanism": "BMQC float", "plus_mm": 2.0, "minus_mm": 2.0},
        },
      ),
      False,
    ),
    ("THM-OCCT-CLASH-001", lambda d: d["geometry_layout"]["entities"][2].__setitem__("origin_m", [0.2, 0.2, 0.0]), False),
    ("THM-GEO-BREP-001", lambda d: d["geometry_layout"]["entities"][0].__setitem__("representation", "promo_mesh"), False),
    ("THM-L3-CHF-001", lambda d: d["l3_coldplate_fem"].update({"die_width_mm": 24.0, "die_depth_mm": 24.0}), True),
    ("THM-L3-THERMAL-STRESS-001", lambda d: d["l3_coldplate_fem"].__setitem__("max_thermal_stress_mpa", 10.0), True),
  ],
)
def test_thermal_domain_negative_rules(tmp_path: Path, expected_rule: str, mutator: Any, run_fem: bool) -> None:
  proj_dir = _copy_thermal_example(tmp_path)
  _mutate_study(proj_dir, mutator)
  report = evaluate_thermal_project(proj_dir, run_l3_fem=run_fem, run_l3_cfd=False)
  assert report["engineering_gate_status"] == "fail"
  rules = {v["rule"] for v in report["violations"]}
  assert expected_rule in rules, f"Expected {expected_rule}, got {sorted(rules)} ({report['violations']})"
  if expected_rule == "THM-COLDPLATE-RATING-001":
    assert report["checks"]["l3_coldplate_fem"]["reason"] == "above-rated-heat-load"
    assert any(v["target"] == "therm-microchannel-coldplate" for v in report["violations"])
  if expected_rule == "THM-MANIFOLD-PORTS-001":
    assert any(v["target"] == "therm-rack-manifold-18u" for v in report["violations"])


def test_thermal_openfoam_cfd_negative_hotspot(tmp_path: Path) -> None:
  if not openfoam_available():
    pytest.skip("OpenFOAM Podman image not available")
  proj_dir = _copy_thermal_example(tmp_path)
  _mutate_study(proj_dir, lambda d: d["l3_airflow_cfd"].update({"supply_temp_c": 29.5, "max_rack_inlet_c": 27.0}))
  report = evaluate_thermal_project(proj_dir, run_l3_fem=False, run_l3_cfd=True)
  assert report["engineering_gate_status"] == "fail"
  assert report["l3_cfd_status"] == "fail"
  assert "THM-L3-CFD-HOTSPOT-001" in {v["rule"] for v in report["violations"]}


def test_thermal_spi_cli_and_mcp_integration(tmp_path: Path) -> None:
  provider = load_thermal_provider()
  proj_dir = _copy_thermal_example(tmp_path)
  assert provider.evaluate_thermal_project(proj_dir, run_l3_fem=True, run_l3_cfd=False)["engineering_gate_status"] == "indeterminate"

  runner = CliRunner()
  insp = runner.invoke(
    app,
    ["thermal", "inspect", str(REPO_ROOT / "packages" / "hvac-equipment" / "src" / "library" / "modules" / "therm-microchannel-coldplate"), "--json"],
  )
  assert insp.exit_code == 0, insp.output
  assert json.loads(insp.stdout)["three_tier_complete"] is True

  chk = runner.invoke(app, ["thermal", "check", str(proj_dir), "--no-l3-cfd", "--json"])
  assert chk.exit_code == 3, chk.output
  chk_doc = json.loads(chk.stdout)
  assert chk_doc["engineering_gate_status"] == "indeterminate"
  assert chk_doc["l3_fem_status"] == "pass"

  bld = runner.invoke(app, ["thermal", "build", str(proj_dir), "--output", "build/cli-thermal", "--no-l3-cfd", "--json"])
  assert bld.exit_code == 3, bld.output
  assert json.loads(bld.stdout)["ifc_validation"]["express_valid"] is True

  server = TexsysMcpServer(tmp_path)
  tools_resp = server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
  assert "texsys_thermal_evaluate" in {t["name"] for t in tools_resp["result"]["tools"]}

  mcp_resp = server.handle_message(
    {
      "jsonrpc": "2.0",
      "id": 99,
      "method": "tools/call",
      "params": {
        "name": "texsys_thermal_evaluate",
        "arguments": {"path": proj_dir.name, "write_artifacts": True, "output_dir": "build/mcp-thermal", "run_l3_cfd": False},
      },
    }
  )
  payload = json.loads(mcp_resp["result"]["content"][0]["text"])
  assert payload["engineering_gate_status"] == "indeterminate"
  assert (proj_dir / "build" / "mcp-thermal" / "thermal.simready.usda").is_file()


def test_l3_tim_conflict_does_not_use_study_override(tmp_path: Path) -> None:
  project = _copy_thermal_example(tmp_path)
  _mutate_study(project, lambda s: s["l3_coldplate_fem"].update(tim_thickness_mm=0.1))
  report = evaluate_thermal_project(project)
  assert report["engineering_gate_status"] == "indeterminate"
  assert "TIM-PDK-CONFLICT" in report["unresolved"][0]["target"]


def test_coldplate_reference_slab_and_wrong_role(tmp_path: Path) -> None:
  project = _copy_thermal_example(tmp_path)
  _mutate_study(project, lambda s: s["l3_coldplate_fem"].update(coldplate_width_mm=52.0))
  fem = evaluate_thermal_project(project)["checks"]["l3_coldplate_fem"]
  slab_r = (0.0008 / 130 + 0.00015 / 8.5 + 0.003 / 385 + 1 / 65000) / 0.052**2
  assert fem["junction_temp_fem_c"] == pytest.approx(fem["coolant_c"] + 1400 * slab_r, abs=1e-5)
  _mutate_study(project, lambda s: s["equipment_refs"].update(coldplate_slug="therm-rack-manifold-18u"))
  invalid = evaluate_thermal_project(project)
  assert invalid["engineering_gate_status"] == "indeterminate"
  assert "unexpected-equipment-role" in invalid["unresolved"][0]["target"]


def test_locked_thermal_rejects_missing_lock_and_foreign_study(tmp_path: Path) -> None:
  project = _copy_thermal_example(tmp_path)
  outside = tmp_path / "other-project.study.json"
  shutil.copyfile(project / "src/thermal.study.json", outside)
  assert evaluate_thermal_project(project, study_file=str(outside))["engineering_gate_status"] == "error"
  (project / "texsys.lock").unlink()
  report = evaluate_thermal_project(project)
  assert report["engineering_gate_status"] == "error"
  assert report["unresolved"][0]["reason"] == "dependency-invalid"


def test_cfd_requires_outer_residuals_and_continuity() -> None:
  from texsys_hvac.airflow_cfd_openfoam import _residuals

  log = "Time = 80\n" + "".join(
    f"Solving for {key}, Initial residual = 1e-6, Final residual = 1e-8, No Iterations 1\n"
    for key in ("Ux", "Uy", "Uz", "T", "p_rgh")
  )
  assert not _residuals(log)["converged"]
  log += "time step continuity errors : sum local = 2e-6, global = -1e-6, cumulative = 0\nEnd\n"
  assert _residuals(log)["converged"]
  assert not _residuals(log.replace("1e-6", "1e-2", 1))["converged"]
  assert not _residuals(log.replace("global = -1e-6", "global = 1.2e-3"))["converged"]


def test_locked_thermal_rejects_nonconvergence_and_execution_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
  from texsys_hvac import thermal_domain

  project = _copy_thermal_example(tmp_path)
  _mutate_study(project, lambda s: s["l3_airflow_cfd"].update(required=False))
  monkeypatch.setattr(thermal_domain, "ngsolve_available", lambda: True)
  monkeypatch.setattr(
    thermal_domain, "run_l3_coldplate_fem",
    lambda *a, **kw: {"status": "indeterminate", "reason": "coldplate-mesh-or-residual-not-converged"},
  )
  report = evaluate_thermal_project(project)
  assert report["engineering_gate_status"] == "indeterminate"
  assert report["unresolved"][0]["reason"] == "coldplate-mesh-or-residual-not-converged"

  def fail(*args: Any, **kwargs: Any) -> None:
    raise RuntimeError("injected solver failure")

  monkeypatch.setattr(thermal_domain, "run_l3_coldplate_fem", fail)
  report = evaluate_thermal_project(project)
  assert report["engineering_gate_status"] == "error"
  assert "injected solver failure" in report["unresolved"][0]["message"]


@pytest.mark.parametrize(("section", "field", "rule", "target"), [
  ("coolant_loops", "tcs_supply_c", "THM-DEWPOINT-001", "tcs_loop"),
  ("coolant_loops", "dewpoint_margin_k", "THM-DEWPOINT-001", "tcs_loop"),
  ("environment", "room_rh_pct", "THM-DEWPOINT-001", "tcs_loop"),
  ("environment", "outdoor_winter_min_c", "THM-FREEZE-001", "fws_loop"),
  ("coolant_loops", "fws_glycol_mass_frac", "THM-FREEZE-001", "fws_loop"),
  ("equipment_refs", "coldplate_slug", "THM-GALVANIC-001", "tcs_wetted_materials"),
])
def test_thermal_missing_boundary_evidence(tmp_path: Path, section: str, field: str, rule: str, target: str) -> None:
  project = _copy_thermal_example(tmp_path)
  _mutate_study(project, lambda d: d[section].pop(field))
  report = evaluate_thermal_project(project)
  assert report["engineering_gate_status"] == "indeterminate"
  assert report["checks"] == {}
  assert any(
    gap["reason"] == "missing-evidence" and gap["rule"] == rule and gap["target"] == target and gap["field"] == field
    for gap in report["unresolved"]
  )


def test_thermal_material_addition_cannot_erase_locked_copper(tmp_path: Path) -> None:
  project = _copy_thermal_example(tmp_path)
  _mutate_study(project, lambda d: d.update(tcs_wetted_materials=["aluminum"]))
  report = evaluate_thermal_project(project)
  assert report["engineering_gate_status"] == "fail"
  assert any(v["rule"] == "THM-GALVANIC-001" and v["target"] == "tcs_wetted_materials" for v in report["violations"])


@pytest.mark.parametrize(("section", "key", "value"), [
  ("environment", "room_rh_pct", 101.0),
  ("coolant_loops", "fws_fluid", "PG35"),
  ("coolant_loops", "fws_glycol_mass_frac", 0.0),
])
def test_thermal_rejects_clamping_and_fluid_label_conflicts(tmp_path: Path, section: str, key: str, value: Any) -> None:
  project = _copy_thermal_example(tmp_path)
  _mutate_study(project, lambda d: d[section].update({key: value}))
  report = evaluate_thermal_project(project)
  assert report["engineering_gate_status"] == "indeterminate"
  assert report["unresolved"][0]["reason"] == "missing-evidence"
