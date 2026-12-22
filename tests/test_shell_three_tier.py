"""Comprehensive tests for Three-Tier Assets, SimReady AIF, and Data Center Shell engineering closure."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

from cli_process import ProjectCliRunner
from pxr import Gf, Sdf, Usd, UsdGeom
import pytest

from texsys.asset_tiers import (
  evaluate_tolerance_chain,
  inspect_three_tier_module,
  validate_engineering_geometry,
  validate_visual_usd,
)
from texsys.cli import app
from texsys.dependencies import lock_project
from cli_process import ProjectMcpRunner as TexsysMcpServer
from texsys.simready_adapter import inspect_simready_usd
from texsys_structure.shell import REQUIRED_SHELL_MODULES, build_shell_project, evaluate_shell_project

REPO_ROOT = Path(__file__).resolve().parents[1]
SHELL_MODULES_DIR = REPO_ROOT / "packages" / "structure" / "src" / "library" / "modules"
SHELL_EXAMPLE = REPO_ROOT / "examples" / "aidc-shell-core"
runner = ProjectCliRunner()


def _copy_shell_project(tmp_path: Path) -> Path:
  target = tmp_path / "aidc-shell-core"
  shutil.copytree(SHELL_EXAMPLE, target, ignore=shutil.ignore_patterns("build", ".texsys", "__pycache__"))
  toml_path = target / "texsys.toml"
  toml_text = toml_path.read_text(encoding="utf-8")
  toml_text = toml_text.replace("../../packages/", f"{(REPO_ROOT / 'packages').resolve().as_posix()}/")
  toml_path.write_text(toml_text, encoding="utf-8")
  lock_project(target)
  return target


def _edit_study(project_dir: Path, mutator) -> dict:
  study_path = project_dir / "src" / "shell.study.json"
  study = json.loads(study_path.read_text(encoding="utf-8"))
  mutator(study)
  study_path.write_text(json.dumps(study, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
  return study


def test_all_ten_shell_modules_pass_three_tier_and_simready_and_generator_check() -> None:
  proc = subprocess.run(
    [sys.executable, str(REPO_ROOT / "packages/structure/tools/generate_shell_modules.py"), "--check"],
    cwd=REPO_ROOT,
    capture_output=True,
    text=True,
  )
  assert proc.returncode == 0, proc.stderr or proc.stdout

  for slug in REQUIRED_SHELL_MODULES:
    mod_dir = SHELL_MODULES_DIR / slug
    tier = inspect_three_tier_module(mod_dir)
    assert tier["status"] == "pass", f"{slug}: {tier}"
    assert tier["three_tier_complete"] is True
    assert set(tier["visual"]["variants"]) == {"context", "callout", "walkthrough", "hero_render"}
    assert tier["engineering_geometry"]["topology_valid"] is True
    assert tier["fire_resistance"] is not None
    assert tier["ancillaries"]

    sim_geom = inspect_simready_usd(mod_dir / "assets" / "geometry.usda")
    assert sim_geom["status"] == "pass" and sim_geom["aif_compliant"] is True
    assert sim_geom["aif_core"].get("aif:core:manufacturer") == "TexSys-Structure-PDK"
    assert sim_geom["payloads"]
    assert sim_geom["connection_points"]


def test_external_vertiv_style_simready_usd_adapter(tmp_path: Path) -> None:
  ext_dir = tmp_path / "vertiv_cdu"
  payload_dir = ext_dir / "payloads"
  payload_dir.mkdir(parents=True)

  ext_payload = Usd.Stage.CreateNew(str(payload_dir / "external.usda"))
  UsdGeom.Xform.Define(ext_payload, "/Root/OuterShell")
  ext_payload.SetDefaultPrim(ext_payload.GetPrimAtPath("/Root"))
  ext_payload.Save()

  main_usd = ext_dir / "Vertiv_XDU2300.usda"
  stage = Usd.Stage.CreateNew(str(main_usd))
  root = UsdGeom.Xform.Define(stage, "/Root").GetPrim()
  stage.SetDefaultPrim(root)
  root.GetPayloads().AddPayload("./payloads/external.usda", "/Root")
  root.CreateAttribute("aif:core:manufacturer", Sdf.ValueTypeNames.String, custom=True).Set("Vertiv")
  root.CreateAttribute("aif:core:modelNumber", Sdf.ValueTypeNames.String, custom=True).Set("Liebert-XDU2300")
  root.CreateAttribute("aif:core:assetClass", Sdf.ValueTypeNames.String, custom=True).Set("CDU")
  root.CreateAttribute("aif:core:overallGeometryDimensions", Sdf.ValueTypeNames.Float3, custom=True).Set(
    Gf.Vec3f(1200.0, 1200.0, 2200.0)
  )
  root.CreateAttribute("aif:spec:ratedCoolingKw", Sdf.ValueTypeNames.Float, custom=True).Set(2300.0)

  UsdGeom.Scope.Define(stage, "/Root/ConnectionPoints")
  cp = UsdGeom.Xform.Define(stage, "/Root/ConnectionPoints/vertiv_tcs_supply_main")
  cp.CreatePurposeAttr(UsdGeom.Tokens.guide)
  cp.AddTranslateOp().Set(Gf.Vec3d(0.6, 0.2, 1.9))
  cp.GetPrim().CreateAttribute("aif:connectionType", Sdf.ValueTypeNames.String, custom=True).Set("tcs-supply")
  stage.Save()

  res = inspect_simready_usd(main_usd)
  assert res["status"] == "pass"
  assert res["aif_compliant"] is True
  assert res["aif_core"]["aif:core:manufacturer"] == "Vertiv"
  assert res["aif_spec"]["aif:spec:ratedCoolingKw"] == pytest.approx(2300.0)
  assert len(res["connection_points"]) == 1
  assert res["connection_points"][0]["name"] == "vertiv_tcs_supply_main"


def test_promo_mesh_rejected_on_engineering_geometry_and_visual_variants_checked(tmp_path: Path) -> None:
  bad_geom = {
    "representation": "promo_mesh",
    "envelope_m": [1.0, 1.0, 1.0],
    "datum_ref": "DATUM-A",
    "parts": [{"id": "Box", "shape": "box", "origin_m": [0, 0, 0], "size_m": [1, 1, 1]}],
    "layers": [],
  }
  res = validate_engineering_geometry(bad_geom)
  assert res["status"] == "error"
  assert res["error_code"] == "BREP-PROVENANCE-MISMATCH"

  # Visual USD missing required variant fails
  bad_vis = tmp_path / "bad_visual.usda"
  st = Usd.Stage.CreateNew(str(bad_vis))
  prim = UsdGeom.Xform.Define(st, "/Module").GetPrim()
  st.SetDefaultPrim(prim)
  prim.CreateAttribute("texsys:representation", Sdf.ValueTypeNames.Token, custom=True).Set("promo_mesh")
  prim.CreateAttribute("texsys:engineeringValid", Sdf.ValueTypeNames.Bool, custom=True).Set(False)
  vs = prim.GetVariantSets().AddVariantSet("visualPurpose")
  vs.AddVariant("context")
  st.Save()
  vis_res = validate_visual_usd(bad_vis)
  assert vis_res["status"] == "fail"


def test_aidc_shell_core_positive_build_conservation_ifc_and_l3_honesty(tmp_path: Path) -> None:
  proj = _copy_shell_project(tmp_path)

  chk = runner.invoke(app, ["check", "--json", "-p", str(proj)])
  assert chk.exit_code == 0, chk.output

  report = build_shell_project(proj)
  assert report["engineering_gate_status"] == "pass"
  assert report["l3_fem_status"] == "indeterminate"
  assert report["simulation_tiers"]["L3_continuum_fem"]["status"] == "indeterminate"
  assert report["simulation_tiers"]["L3_continuum_fem"]["reason"] == "external-fem-solver-not-executed"

  # Load transfer conservation checks
  assert report["conservation_checks"]["hanger_rod_anchor_vertical"]["conserved"] is True
  assert report["conservation_checks"]["floor_to_elevated_grid"]["conserved"] is True

  # IFC4X3 + EXPRESS + OCCT + Pynite 3D P-Delta verification
  assert report["geometry_and_clearance"]["geometry_engine"] == "IfcOpenShell-OCCT"
  assert report["geometry_and_clearance"]["ifc_schema"] == "IFC4X3"
  assert report["structural_and_fire_checks"]["steel_frame"]["solver"] == "PyniteFEA-FEModel3D-PDelta"
  assert report["structural_and_fire_checks"]["mep_hanger"]["solver"] == "PyniteFEA-FEModel3D"
  assert report["structural_and_fire_checks"]["elevated_steel_grid"]["solver"] == "PyniteFEA-FEModel3D"

  ifc_val = report["ifc_validation"]
  assert ifc_val["schema"] == "IFC4X3"
  assert ifc_val["express_valid"] is True
  assert ifc_val["express_errors"] == []
  assert ifc_val["entity_count"] == 12
  assert all(vol > 0.0 for vol in ifc_val["occt_volumes_m3"].values())

  # All 6 deliverables exist and USDs open cleanly
  for rel in report["artifacts"].values():
    assert (proj / rel).is_file(), f"Missing artifact {rel}"
  bom = json.loads((proj / report["artifacts"]["bom"]).read_text(encoding="utf-8"))
  assert bom["item_count"] == 16

  vis_stage = Usd.Stage.Open(str(proj / report["artifacts"]["visual_usd"]))
  vnames = vis_stage.GetDefaultPrim().GetVariantSets().GetVariantSet("visualPurpose").GetVariantNames()
  assert set(vnames) == {"context", "callout", "walkthrough", "hero_render"}

  eng_stage = Usd.Stage.Open(str(proj / report["artifacts"]["engineering_usd"]))
  assert eng_stage.GetDefaultPrim().GetAttribute("texsys:representation").Get() == "engineering_brep"


@pytest.mark.parametrize(
  ("case_name", "mutator", "expected_rule"),
  [
    (
      "steel_fireproofing_too_thin",
      lambda s: s["steel_frame"].update({"fireproofing_thickness_mm": 4.0}),
      "SHELL-FIRE-STEEL-001",
    ),
    (
      "anchor_edge_distance_too_small",
      lambda s: s["concrete_anchor"].update({"edge_distance_mm": 35.0}),
      "SHELL-ANCHOR-003",
    ),
    (
      "cladding_tolerance_chain_exceeds_cleat",
      lambda s: s["tolerance_chains"][0]["contributors"][0].update({"plus_mm": 35.0, "minus_mm": 35.0}),
      "SHELL-TOL-001",
    ),
    (
      "hanger_occupancy_violates_hall_clearance",
      lambda s: s["mep_hanger"].update({"overhead_occupancy_m": 1.25}),
      "SHELL-CLEARANCE-001",
    ),
    (
      "brep_entity_collision_detected",
      lambda s: s["geometry_layout"]["entities"][4].update({"origin_m": [16.0, 0.5, 4.2]}),
      "SHELL-GEO-COLLISION-001",
    ),
    (
      "masonry_firewall_insufficient_ei",
      lambda s: s["masonry_wall"].update({"fire_rating_hours": 1.5}),
      "SHELL-MASONRY-FIRE-001",
    ),
    (
      "waterproofing_dft_too_thin",
      lambda s: s["waterproofing_coating"].update({"dry_film_mm": 0.8}),
      "SHELL-WP-THICK-001",
    ),
    (
      "suspension_rod_tensile_overload",
      lambda s: s["suspension_rod"].update({"net_area_mm2": 4.0}),
      "SHELL-ROD-001",
    ),
    (
      "antistatic_floor_esd_out_of_window",
      lambda s: s["antistatic_floor"].update({"system_resistance_ohm": 5.0e11}),
      "SHELL-FLOOR-ESD-001",
    ),
    (
      "elevated_grid_pedestal_buckling",
      lambda s: s["elevated_steel_grid"].update({"pedestal_buckling_capacity_kn": 2.0}),
      "SHELL-GRID-002",
    ),
    (
      "rc_fire_cover_insufficient",
      lambda s: s["rc_structure"].update({"cover_mm": 12.0}),
      "SHELL-RC-COVER-001",
    ),
  ],
)
def test_shell_negative_counterexamples_fail_with_expected_rule(
  tmp_path: Path, case_name: str, mutator, expected_rule: str
) -> None:
  proj = _copy_shell_project(tmp_path)
  _edit_study(proj, mutator)
  report = evaluate_shell_project(proj)
  assert report["engineering_gate_status"] == "fail", f"{case_name} unexpectedly passed: {report}"
  rules = {v["rule"] for v in report["violations"]}
  assert expected_rule in rules, f"{case_name} expected {expected_rule}, got {rules}"


def test_missing_or_out_of_range_inputs_never_return_pass(tmp_path: Path) -> None:
  proj = _copy_shell_project(tmp_path)
  _edit_study(proj, lambda s: s["masonry_wall"].pop("thickness_mm"))
  report_missing = evaluate_shell_project(proj)
  assert report_missing["engineering_gate_status"] == "indeterminate"
  assert report_missing["unresolved"]

  _edit_study(proj, lambda s: s["masonry_wall"].update({"thickness_mm": -10.0}))
  report_oob = evaluate_shell_project(proj)
  assert report_oob["engineering_gate_status"] == "indeterminate"

  tol_missing = evaluate_tolerance_chain({"chain_id": "broken", "datum_ref": "D", "contributors": []})
  assert tol_missing["status"] == "indeterminate"


def test_input_change_invalidates_digest_and_recomputes(tmp_path: Path) -> None:
  proj = _copy_shell_project(tmp_path)
  base = evaluate_shell_project(proj)
  assert base["engineering_gate_status"] == "pass"

  _edit_study(proj, lambda s: s["steel_frame"].update({"fireproofing_thickness_mm": 5.0}))
  broken = evaluate_shell_project(proj)
  assert broken["input_digest"] != base["input_digest"]
  assert broken["engineering_gate_status"] == "fail"

  _edit_study(proj, lambda s: s["steel_frame"].update({"fireproofing_thickness_mm": 25.0}))
  restored = evaluate_shell_project(proj)
  assert restored["input_digest"] == base["input_digest"]
  assert restored["engineering_gate_status"] == "pass"


def test_shell_cli_and_mcp_end_to_end(tmp_path: Path) -> None:
  proj = _copy_shell_project(tmp_path)

  res_ins = runner.invoke(app, ["shell", "inspect", str(SHELL_MODULES_DIR / "shell-steel-frame"), "--json"])
  assert res_ins.exit_code == 0, res_ins.output
  assert json.loads(res_ins.output)["three_tier_complete"] is True

  res_sim = runner.invoke(
    app,
    ["shell", "inspect-simready", str(SHELL_MODULES_DIR / "shell-steel-frame/assets/geometry.usda"), "--json"],
  )
  assert res_sim.exit_code == 0, res_sim.output
  assert json.loads(res_sim.output)["aif_compliant"] is True

  res_chk = runner.invoke(app, ["shell", "check", str(proj), "--json"])
  assert res_chk.exit_code == 0, res_chk.output
  assert json.loads(res_chk.output)["engineering_gate_status"] == "pass"

  res_bld = runner.invoke(app, ["shell", "build", str(proj), "--json"])
  assert res_bld.exit_code == 0, res_bld.output
  bld_data = json.loads(res_bld.output)
  assert bld_data["ifc_validation"]["express_valid"] is True

  # MCP server end-to-end
  server = TexsysMcpServer(tmp_path)
  tools_resp = server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
  tool_names = {t["name"] for t in tools_resp["result"]["tools"]}
  assert "texsys_shell_evaluate" in tool_names
  assert "texsys_simready_inspect" in tool_names

  eval_resp = server.handle_message({
    "jsonrpc": "2.0",
    "id": 2,
    "method": "tools/call",
    "params": {
      "name": "texsys_shell_evaluate",
      "arguments": {"path": "aidc-shell-core", "write_artifacts": True},
    },
  })
  eval_payload = json.loads(eval_resp["result"]["content"][0]["text"])
  assert eval_payload["engineering_gate_status"] == "pass"
  assert eval_payload["ifc_validation"]["express_valid"] is True

  sim_resp = server.handle_message({
    "jsonrpc": "2.0",
    "id": 3,
    "method": "tools/call",
    "params": {
      "name": "texsys_simready_inspect",
      "arguments": {
        "usd_path": "aidc-shell-core/build/shell/shell.engineering.usda",
      },
    },
  })
  sim_payload = json.loads(sim_resp["result"]["content"][0]["text"])
  assert sim_payload["path"].endswith("shell.engineering.usda")


def _write_simready_cdu(usd_path: Path, *, weight_kg: float, dims_mm: tuple[float, float, float]) -> Path:
  usd_path.parent.mkdir(parents=True, exist_ok=True)
  stage = Usd.Stage.CreateNew(str(usd_path))
  root = UsdGeom.Xform.Define(stage, "/Root").GetPrim()
  stage.SetDefaultPrim(root)
  root.CreateAttribute("aif:core:manufacturer", Sdf.ValueTypeNames.String, custom=True).Set("Vertiv")
  root.CreateAttribute("aif:core:modelNumber", Sdf.ValueTypeNames.String, custom=True).Set("Liebert-XDU2300")
  root.CreateAttribute("aif:core:assetClass", Sdf.ValueTypeNames.String, custom=True).Set("CDU")
  root.CreateAttribute("aif:core:overallGeometryDimensions", Sdf.ValueTypeNames.Float3, custom=True).Set(
    Gf.Vec3f(*dims_mm)
  )
  root.CreateAttribute("aif:core:weight", Sdf.ValueTypeNames.Float, custom=True).Set(float(weight_kg))
  UsdGeom.Scope.Define(stage, "/Root/ConnectionPoints")
  cp = UsdGeom.Xform.Define(stage, "/Root/ConnectionPoints/vertiv_tcs_supply_main")
  cp.CreatePurposeAttr(UsdGeom.Tokens.guide)
  cp.AddTranslateOp().Set(Gf.Vec3d(0.6, 0.2, 1.9))
  stage.Save()
  return usd_path


def test_mounted_simready_cdu_in_shell_positive_and_negative_cases(tmp_path: Path) -> None:
  # 1. Positive: valid Vertiv-style CDU fits raised floor & clears overhead hangers under OCCT
  proj = _copy_shell_project(tmp_path)
  cdu_usd = _write_simready_cdu(proj / "assets" / "Vertiv_XDU2300.usda", weight_kg=1600.0, dims_mm=(1200.0, 1200.0, 2200.0))
  _edit_study(
    proj,
    lambda s: s.update({
      "mounted_simready_equipment": [
        {"id": "CDU_01", "usd_path": cdu_usd.relative_to(proj).as_posix(), "origin_xy_m": [4.0, 8.0], "foot_count": 4}
      ]
    }),
  )
  base_report = evaluate_shell_project(tmp_path / "base_only") if (tmp_path / "base_only").exists() else None
  _ = base_report
  rep = build_shell_project(proj)
  assert rep["engineering_gate_status"] == "pass", rep
  assert rep["ifc_validation"]["schema"] == "IFC4X3"
  assert rep["ifc_validation"]["express_valid"] is True
  assert rep["ifc_validation"]["entity_count"] == 13
  assert rep["conservation_checks"]["floor_to_elevated_grid"]["mounted_equipment_weight_kn"] == pytest.approx(
    1600.0 * 9.80665 / 1000.0, rel=1e-4
  )
  assert rep["conservation_checks"]["floor_to_elevated_grid"]["conserved"] is True
  vis_stage = Usd.Stage.Open(str(proj / rep["artifacts"]["visual_usd"]))
  assert not vis_stage.GetCompositionErrors()
  mounted_prim = vis_stage.GetPrimAtPath("/World/MountedSimReady/CDU_01")
  assert mounted_prim.IsValid() and mounted_prim.HasAuthoredReferences()

  # 2. Negative: overly heavy SimReady equipment exceeds raised floor capacity
  heavy_proj = _copy_shell_project(tmp_path / "heavy")
  heavy_usd = _write_simready_cdu(
    heavy_proj / "assets" / "Heavy_CDU.usda", weight_kg=4000.0, dims_mm=(1200.0, 1200.0, 2200.0)
  )
  _edit_study(
    heavy_proj,
    lambda s: s.update({
      "mounted_simready_equipment": [
        {"id": "CDU_HEAVY", "usd_path": heavy_usd.relative_to(heavy_proj).as_posix(), "origin_xy_m": [4.0, 8.0], "foot_count": 4}
      ]
    }),
  )
  heavy_rep = evaluate_shell_project(heavy_proj)
  assert heavy_rep["engineering_gate_status"] == "fail"
  assert "SHELL-SIMREADY-LOAD-001" in {v["rule"] for v in heavy_rep["violations"]}

  # 3. Negative: tall SimReady equipment collides with overhead MEP_Hanger_Rack_A (y=4.0, z=4.9) in OCCT
  tall_proj = _copy_shell_project(tmp_path / "tall")
  tall_usd = _write_simready_cdu(
    tall_proj / "assets" / "Tall_CDU.usda", weight_kg=1600.0, dims_mm=(1200.0, 1200.0, 4500.0)
  )
  _edit_study(
    tall_proj,
    lambda s: s.update({
      "mounted_simready_equipment": [
        {"id": "CDU_TALL", "usd_path": tall_usd.relative_to(tall_proj).as_posix(), "origin_xy_m": [4.0, 3.5], "foot_count": 4}
      ]
    }),
  )
  tall_rep = evaluate_shell_project(tall_proj)
  assert tall_rep["engineering_gate_status"] == "fail"
  assert "SHELL-GEO-COLLISION-001" in {v["rule"] for v in tall_rep["violations"]}

