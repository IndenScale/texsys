"""Regression tests for parametric Steel-Frame Industrial Hall SimReady OpenUSD Shell POC."""

from __future__ import annotations

import json
from pathlib import Path
import shutil

from cli_process import ProjectCliRunner
from pxr import Usd, UsdGeom, UsdPhysics, UsdShade
import pytest

from texsys.cli import app
from texsys.dependencies import lock_project
from texsys.simready_adapter import inspect_simready_usd
from texsys_structure.steel_hall_simready import build_steel_hall_simready, evaluate_steel_hall

REPO_ROOT = Path(__file__).resolve().parents[1]
HALL_EXAMPLE = REPO_ROOT / "examples" / "steel-hall-simready-shell"
runner = ProjectCliRunner()


def _copy_hall_project(tmp_path: Path, name: str = "steel-hall-simready-shell") -> Path:
  target = tmp_path / name
  shutil.copytree(HALL_EXAMPLE, target, ignore=shutil.ignore_patterns("build", ".texsys", "__pycache__"))
  toml_path = target / "texsys.toml"
  toml_text = toml_path.read_text(encoding="utf-8")
  toml_text = toml_text.replace("../../packages/", f"{(REPO_ROOT / 'packages').resolve().as_posix()}/")
  toml_path.write_text(toml_text, encoding="utf-8")
  lock_project(target)
  return target


def _edit_spec(project_dir: Path, mutator) -> dict:
  spec_path = project_dir / "src" / "steel-hall.spec.json"
  spec = json.loads(spec_path.read_text(encoding="utf-8"))
  mutator(spec)
  spec_path.write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
  return spec


def test_steel_hall_simready_build_and_cli_positive(tmp_path: Path) -> None:
  proj = _copy_hall_project(tmp_path)

  chk = runner.invoke(app, ["shell", "check-hall", str(proj), "--json"])
  assert chk.exit_code == 0, chk.stdout
  chk_data = json.loads(chk.stdout)
  assert chk_data["status"] == "pass"
  assert chk_data["structural_verification"]["equilibrium_conserved"] is True
  assert chk_data["structural_verification"]["equilibrium_error_pct"] < 1.0
  assert chk_data["mesh_verification"]["all_watertight"] is True
  assert chk_data["mesh_verification"]["mesh_count"] > 400

  bld = runner.invoke(app, ["shell", "build-hall", str(proj), "--json"])
  assert bld.exit_code == 0, bld.stdout
  bld_data = json.loads(bld.stdout)
  assert bld_data["status"] == "pass"
  assert bld_data["ifc_validation"]["express_valid"] is True
  assert bld_data["ifc_validation"]["entity_count"] > 350

  root_usd = proj / bld_data["artifacts"]["root_usd"]
  assert root_usd.is_file()

  # 1. Verify SimReady AIF compliance via official adapter & CLI
  sim = inspect_simready_usd(root_usd)
  assert sim["status"] == "pass"
  assert sim["aif_compliant"] is True
  assert len(sim["sublayers"]) == 4
  assert len(sim["payloads"]) == 2
  cp_types = {cp["connection_type"] for cp in sim["connection_points"]}
  assert {
    "mep-roof-hanger",
    "mv-electrical-entry",
    "fws-pipe-sleeve",
    "equipment-logistics-portal",
    "ventilation-louver",
    "equipment-floor-bay",
  }.issubset(cp_types)

  cli_sim = runner.invoke(app, ["shell", "inspect-simready", str(root_usd)])
  assert cli_sim.exit_code == 0, cli_sim.stdout

  # 2. Verify OpenUSD stage contains UsdShade PBR materials, UsdPhysics colliders, faceVarying normals, and VariantSet
  stage = Usd.Stage.Open(str(root_usd))
  world = stage.GetPrimAtPath("/World")
  assert world.IsValid()
  vset = world.GetVariantSets().GetVariantSet("shellDisplay")
  assert set(vset.GetVariantNames()) == {"assembled", "cutaway_structure", "frame_only", "exterior_envelope"}

  shader_count = 0
  bound_meshes = 0
  collider_count = 0
  meshes_with_normals = 0
  for prim in stage.Traverse():
    if prim.IsA(UsdShade.Shader):
      shader_count += 1
    if prim.IsA(UsdGeom.Mesh):
      binding = UsdShade.MaterialBindingAPI(prim).GetDirectBinding()
      if binding.GetMaterialPath():
        bound_meshes += 1
      n_attr = UsdGeom.Mesh(prim).GetNormalsAttr()
      if n_attr and n_attr.HasAuthoredValue():
        meshes_with_normals += 1
    if prim.HasAPI(UsdPhysics.CollisionAPI):
      collider_count += 1

  assert shader_count >= 15
  assert bound_meshes > 400
  assert meshes_with_normals == bound_meshes
  assert collider_count >= 40

  # 3. Verify BOM file matches report summary
  bom_data = json.loads((proj / bld_data["artifacts"]["bom"]).read_text(encoding="utf-8"))
  assert bom_data["summary"]["unique_sku_count"] >= 30
  assert bom_data["summary"]["field_pieces_excl_fasteners"] >= 400
  assert bom_data["summary"]["total_pieces_incl_fasteners"] > bom_data["summary"]["field_pieces_excl_fasteners"]
  assert bom_data["summary"]["steel_mass_kg"] > 50000.0


def test_undersized_rafter_fails_structural_gate(tmp_path: Path) -> None:
  proj = _copy_hall_project(tmp_path)

  def _shrink_rafter(spec: dict) -> None:
    spec["sections"]["rafter"] = {"name": "H200x100x5x8", "depth_mm": 200, "width_mm": 100, "web_mm": 5, "flange_mm": 8}

  _edit_spec(proj, _shrink_rafter)
  res = runner.invoke(app, ["shell", "check-hall", str(proj), "--json"])
  assert res.exit_code == 1
  data = json.loads(res.stdout)
  assert data["status"] == "fail"
  rules = {v["rule"] for v in data["violations"]}
  assert "HALL-STEEL-001" in rules or "HALL-STEEL-002" in rules


def test_thin_fireproof_coating_fails_fire_gate(tmp_path: Path) -> None:
  proj = _copy_hall_project(tmp_path)
  _edit_spec(proj, lambda s: s["loads_and_fire"].update({"fire_coating_thickness_mm": 2.0}))
  rep = evaluate_steel_hall(proj)
  assert rep["status"] == "fail"
  assert any(v["rule"] == "HALL-FIRE-001" for v in rep["violations"])


def test_door_clearance_and_crane_overload_fail_gates(tmp_path: Path) -> None:
  proj = _copy_hall_project(tmp_path)

  def _break_clearance_and_crane(spec: dict) -> None:
    spec["geometry"]["openings"]["rollup_doors"][0]["height_m"] = 8.8
    spec["geometry"]["crane_capacity_t"] = 80.0

  _edit_spec(proj, _break_clearance_and_crane)
  rep = evaluate_steel_hall(proj)
  assert rep["status"] == "fail"
  rules = {v["rule"] for v in rep["violations"]}
  assert "HALL-CLEAR-001" in rules
  assert "HALL-CRANE-001" in rules


def test_missing_and_out_of_range_inputs_return_indeterminate_or_error(tmp_path: Path) -> None:
  proj = _copy_hall_project(tmp_path)
  _edit_spec(proj, lambda s: s["geometry"].pop("span_m"))
  res = runner.invoke(app, ["shell", "check-hall", str(proj), "--json"])
  assert res.exit_code == 3
  data = json.loads(res.stdout)
  assert data["status"] == "indeterminate"
  assert any(u["target"] == "geometry.span_m" for u in data["unresolved"])

  proj2 = _copy_hall_project(tmp_path, name="bad-range")
  _edit_spec(proj2, lambda s: s["geometry"].update({"bay_spacing_m": -6.0}))
  rep2 = evaluate_steel_hall(proj2)
  assert rep2["status"] == "indeterminate"

  err_rep = evaluate_steel_hall(proj2, spec_file="src/does-not-exist.json")
  assert err_rep["status"] == "error"


def test_parametric_scaling_invalidates_digest_and_scales_bom_and_cps(tmp_path: Path) -> None:
  proj = _copy_hall_project(tmp_path)
  base = build_steel_hall_simready(proj)
  assert base["status"] == "pass"

  _edit_spec(proj, lambda s: s["geometry"].update({"bay_count": 8}))
  scaled = build_steel_hall_simready(proj)
  assert scaled["status"] == "pass"
  assert scaled["input_digest"] != base["input_digest"]
  assert scaled["dimensions_m"]["length_m"] == pytest.approx(48.0)
  assert scaled["bom_summary"]["steel_mass_kg"] > base["bom_summary"]["steel_mass_kg"]
  assert scaled["bom_summary"]["field_pieces_excl_fasteners"] > base["bom_summary"]["field_pieces_excl_fasteners"]
  assert scaled["connection_points_count"] > base["connection_points_count"]

  sim_scaled = inspect_simready_usd(proj / scaled["artifacts"]["root_usd"])
  assert sim_scaled["aif_core"]["aif:core:overallGeometryDimensions"][0] == pytest.approx(48000.0)
