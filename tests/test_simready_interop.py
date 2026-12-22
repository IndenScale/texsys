"""Regression tests for TexSys <-> SimReady OpenUSD interoperability, SSOT supremacy, and trust guards."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

from cli_process import ProjectCliRunner
from project_process import build_project, checkout_cached_example
from pxr import Gf, Sdf, Usd, UsdGeom
import pytest

from texsys.cli import app
from texsys.dependencies import lock_project
from texsys.mcp_server import TexsysMcpServer
from texsys.pdk import load_pdk_module
from texsys.simready_adapter import (
  check_pdk_simready_projection,
  export_project_to_simready,
  import_simready_to_pdk_scaffold,
  inspect_simready_usd,
  project_pdk_simready_surface,
)
from texsys.spatial_bvh import extract_usd_primitives

REPO_ROOT = Path(__file__).resolve().parents[1]
VENDOR_PDK_DIR = REPO_ROOT / "packages" / "aidc-vendor-pdk" / "src" / "library" / "modules"
STRUCTURE_SHELL_DIR = REPO_ROOT / "packages" / "structure" / "src" / "library" / "modules"
runner = ProjectCliRunner()


def _load_domain_rc_compiler():
  try:
    from texsys_domain_rc.derived_pipeline import compile_and_verify_derived_design

    return compile_and_verify_derived_design
  except ModuleNotFoundError:
    cand = REPO_ROOT / "packages" / "domain-rc" / "src"
    if str(cand) not in sys.path:
      sys.path.insert(0, str(cand))
    from texsys_domain_rc.derived_pipeline import compile_and_verify_derived_design

    return compile_and_verify_derived_design


def _write_external_simready_cdu(
  usd_path: Path,
  *,
  manufacturer: str = "Vertiv",
  model_number: str = "Liebert-XDU2300-SR",
  weight_kg: float = 1620.0,
  dims_mm: tuple[float, float, float] = (1200.0, 1300.0, 2200.0),
) -> Path:
  usd_path.parent.mkdir(parents=True, exist_ok=True)
  stage = Usd.Stage.CreateNew(str(usd_path))
  UsdGeom.SetStageMetersPerUnit(stage, 1)
  UsdGeom.SetStageUpAxis(stage, "Z")
  root = UsdGeom.Xform.Define(stage, "/Root").GetPrim()
  stage.SetDefaultPrim(root)
  root.CreateAttribute("aif:core:manufacturer", Sdf.ValueTypeNames.String, custom=True).Set(manufacturer)
  root.CreateAttribute("aif:core:modelNumber", Sdf.ValueTypeNames.String, custom=True).Set(model_number)
  root.CreateAttribute("aif:core:assetClass", Sdf.ValueTypeNames.String, custom=True).Set("CDU")
  root.CreateAttribute("aif:core:overallGeometryDimensions", Sdf.ValueTypeNames.Float3, custom=True).Set(
    Gf.Vec3f(*dims_mm)
  )
  root.CreateAttribute("aif:core:weight", Sdf.ValueTypeNames.Float, custom=True).Set(float(weight_kg))
  root.CreateAttribute("aif:spec:ratedCoolingKw", Sdf.ValueTypeNames.Float, custom=True).Set(2300.0)

  cube = UsdGeom.Cube.Define(stage, "/Root/VisualShell")
  cube.CreateSizeAttr(1.0)
  sx, sy, sz = dims_mm[0] / 1000.0, dims_mm[1] / 1000.0, dims_mm[2] / 1000.0
  cube.AddTranslateOp().Set(Gf.Vec3d(sx / 2.0, sy / 2.0, sz / 2.0))
  cube.AddScaleOp(UsdGeom.XformOp.PrecisionDouble).Set(Gf.Vec3d(sx, sy, sz))

  UsdGeom.Scope.Define(stage, "/Root/ConnectionPoints")
  for name, pos, ctype in (
    ("fws_supply", (0.25, 0.9, 2.2), "fws-supply"),
    ("fws_return", (0.45, 0.9, 2.2), "fws-return"),
    ("tcs_supply", (0.75, 0.9, 2.2), "tcs-supply"),
    ("tcs_return", (0.95, 0.9, 2.2), "tcs-return"),
    ("power_a", (0.3, 0.3, 2.2), "ac-power"),
  ):
    cp = UsdGeom.Xform.Define(stage, f"/Root/ConnectionPoints/{name}")
    cp.CreatePurposeAttr(UsdGeom.Tokens.guide)
    cp.AddTranslateOp().Set(Gf.Vec3d(*pos))
    cp.GetPrim().CreateAttribute("aif:connectionType", Sdf.ValueTypeNames.String, custom=True).Set(ctype)
    cp.GetPrim().CreateAttribute("texsys:normal", Sdf.ValueTypeNames.Double3, custom=True).Set(
      Gf.Vec3d(0.0, 0.0, 1.0)
    )
  stage.Save()
  return usd_path


def test_sync_simready_pdk_check_passes_for_all_36_modules_and_enforces_anti_drift(tmp_path: Path) -> None:
  proc = subprocess.run(
    [sys.executable, str(REPO_ROOT / "tools" / "sync_simready_pdk.py"), "--check"],
    cwd=REPO_ROOT,
    capture_output=True,
    text=True,
  )
  assert proc.returncode == 0, proc.stderr or proc.stdout

  sample_vendor = VENDOR_PDK_DIR / "vertiv-liebert-xdu1350-cdu"
  inspected = inspect_simready_usd(sample_vendor / "assets" / "visual.usda")
  assert inspected["aif_compliant"] is True
  assert inspected["representation"] == "promo_mesh"
  assert inspected["engineering_valid"] is False
  assert inspected["projection_source"] == "ssot-derived"
  assert inspected["source_digest"]
  assert any(cp["purpose"] == "guide" and cp["normal"] is not None for cp in inspected["connection_points"])

  ext_chk = inspect_simready_usd(sample_vendor / "assets" / "payloads" / "external.usda")
  assert ext_chk["representation"] == "promo_mesh"
  assert ext_chk["engineering_valid"] is False

  # Negative 1: hand-editing derived *_Properties.usda triggers deterministic drift failure
  mod_copy = tmp_path / "vertiv-liebert-xdu1350-cdu"
  shutil.copytree(sample_vendor, mod_copy)
  assert check_pdk_simready_projection(mod_copy, check_visual=True)["status"] == "pass"

  prop_file = mod_copy / "assets" / "vertiv-liebert-xdu1350-cdu_Properties.usda"
  prop_file.write_text(prop_file.read_text(encoding="utf-8") + "\n# manual edit drift\n", encoding="utf-8")
  drift_rep = check_pdk_simready_projection(mod_copy, check_visual=True)
  assert drift_rep["status"] == "fail"
  assert "assets/vertiv-liebert-xdu1350-cdu_Properties.usda" in drift_rep["drifted_files"]

  # Re-projecting from SSOT eliminates drift
  project_pdk_simready_surface(mod_copy, write=True, include_visual=True, update_manifest=False)
  assert check_pdk_simready_projection(mod_copy, check_visual=True)["status"] == "pass"

  # Negative 2: changing SSOT specification.json without re-projecting causes sourceDigest drift failure
  spec_path = mod_copy / "assets" / "specification.json"
  spec_doc = json.loads(spec_path.read_text(encoding="utf-8"))
  spec_doc["mass_kg"] = float(spec_doc["mass_kg"]) + 25.0
  spec_path.write_text(json.dumps(spec_doc, indent=2) + "\n", encoding="utf-8")
  stale_rep = check_pdk_simready_projection(mod_copy, check_visual=True)
  assert stale_rep["status"] == "fail"
  assert len(stale_rep["drifted_files"]) >= 3


def test_controlled_simready_import_trust_degradation_and_post_calibration_upgrade(tmp_path: Path) -> None:
  proj = tmp_path / "demo_project"
  proj.mkdir()
  (proj / "src").mkdir()
  (proj / "assets").mkdir()
  (proj / "texsys.toml").write_text(
    'schema_version = 1\n[project]\nname = "simready-import-test"\n[layout]\nsource = "src"\nassets = "assets"\nbuild = "build"\n',
    encoding="utf-8",
  )
  ext_usd = _write_external_simready_cdu(tmp_path / "external_assets" / "Vertiv_XDU2300.usda")

  rep = import_simready_to_pdk_scaffold(ext_usd, proj, slug="vertiv-xdu2300-imported")
  assert rep["status"] == "imported_uncalibrated"
  assert rep["source_trust"] == "external-simready-uncalibrated"
  assert rep["strict_qualified"] is False
  assert {item["code"] for item in rep["qualification_issues"]} >= {
    "TRUST-SIMREADY-UNCALIBRATED-001",
    "MISSING-ENGINEERING-BREP",
    "MISSING-CALIBRATED-LIBERTY",
  }
  mod_dir = Path(rep["module_dir"])
  loaded = load_pdk_module(mod_dir)
  assert loaded.source_trust == "external-simready-uncalibrated"
  assert loaded.specification["state"] == "uncalibrated-reference"
  assert loaded.views["visual"] is True
  assert loaded.views["lef"] is True

  # 1. Negative: promo_mesh / uncalibrated USD assets are strictly rejected from BVH collision extraction
  for forbidden_usd in (
    mod_dir / "assets" / "visual.usda",
    mod_dir / "assets" / "payloads" / "external.usda",
    mod_dir / "assets" / "geometry.usda",
  ):
    with pytest.raises(ValueError, match="BREP-PROVENANCE-MISMATCH"):
      extract_usd_primitives(forbidden_usd)

  # 2. Negative: strict-derived verification rejects uncalibrated imported PDK & promo_mesh USD scene
  compile_and_verify_derived_design = _load_domain_rc_compiler()
  design = {
    "schema_version": 1,
    "kind": "aidc-derived-design",
    "project_name": "simready-strict-block",
    "usd_scene": (mod_dir / "assets" / "visual.usda").relative_to(proj).as_posix(),
    "pdk_refs": {
      "cdu": rep["relative_dir"],
      "rack": str(VENDOR_PDK_DIR / "nvidia-gb300-nvl72-rack"),
    },
    "racks": [
      {"id": "R1", "power_kw": 120.0, "liquid_cooling_fraction": 0.9, "coupler_family": "orv3-bmqc", "branch_count": 18}
    ],
  }
  from texsys.dependencies import lock_project
  from texsys.locked_assets import project_module_digest
  from texsys.project import ProjectError

  pin = project_module_digest(proj, rep["relative_dir"])
  with (proj / "texsys.toml").open("a") as manifest:
    manifest.write(f'\n[project.pdk_sources]\n"{mod_dir.name}" = "{pin}"\n')
    manifest.write(f'\n[dependencies.aidc-vendor-pdk]\npath = "{REPO_ROOT}/packages/aidc-vendor-pdk"\nversion = "0.1.0"\n')
  lock_project(proj)
  with pytest.raises(ProjectError, match="PDK-INVALID-REFERENCE"):
    compile_and_verify_derived_design(design, base_dir=proj, strict_derived=True)
  design["pdk_refs"]["rack"] = "@aidc-vendor-pdk/nvidia-gb300-nvl72-rack"
  blocked = compile_and_verify_derived_design(design, base_dir=proj, strict_derived=True)
  assert blocked["status"] == "fail"
  rules = {v["rule"] for v in blocked["violations"]}
  assert "TRUST-SIMREADY-UNCALIBRATED-001" in rules
  assert "BREP-PROVENANCE-MISMATCH" in rules

  # 3. Positive: supplying calibrated engineering_brep + calibrated liberty unlocks qualification
  spec_path = mod_dir / "assets" / "specification.json"
  spec_doc = json.loads(spec_path.read_text(encoding="utf-8"))
  spec_doc["state"] = "calibrated-reference"
  spec_doc["source_trust"] = "pdk-calibrated"
  spec_doc["calibration_status"] = "calibrated"
  spec_path.write_text(json.dumps(spec_doc, indent=2) + "\n", encoding="utf-8")

  eng_geom = {
    "schema_version": 1,
    "representation": "engineering_brep",
    "envelope_m": spec_doc["envelope_m"],
    "datum_ref": "DATUM-FLOOR",
    "parts": [{"id": "Cabinet", "shape": "box", "origin_m": [0, 0, 0], "size_m": spec_doc["envelope_m"]}],
    "layers": [],
    "tolerances": [],
  }
  (mod_dir / "assets" / "geometry_engineering.json").write_text(json.dumps(eng_geom, indent=2) + "\n", encoding="utf-8")

  # Rewrite calibrated geometry.usda with engineering_brep
  st = Usd.Stage.CreateNew(str(mod_dir / "assets" / "geometry.usda"))
  UsdGeom.SetStageMetersPerUnit(st, 1)
  UsdGeom.SetStageUpAxis(st, "Z")
  rp = UsdGeom.Xform.Define(st, "/Module").GetPrim()
  st.SetDefaultPrim(rp)
  rp.CreateAttribute("texsys:representation", Sdf.ValueTypeNames.Token, custom=True).Set("engineering_brep")
  rp.CreateAttribute("texsys:engineeringValid", Sdf.ValueTypeNames.Bool, custom=True).Set(True)
  cube = UsdGeom.Cube.Define(st, "/Module/Geometry/Body")
  cube.CreateSizeAttr(1.0)
  st.Save()

  # Supply calibrated liberty.json & register both in module.toml
  shutil.copy2(VENDOR_PDK_DIR / "vertiv-liebert-xdu1350-cdu" / "assets" / "liberty.json", mod_dir / "assets" / "liberty.json")
  toml_txt = (mod_dir / "module.toml").read_text(encoding="utf-8")
  toml_txt += (
    '\n[assets.engineering_geometry]\n'
    'kind = "engineering-geometry"\n'
    'path = "assets/geometry_engineering.json"\n'
    'source = "Calibrated B-rep"\n'
    'fidelity = "Calibrated solid envelope"\n\n'
    '[assets.liberty]\n'
    'kind = "liberty"\n'
    'path = "assets/liberty.json"\n'
    'source = "Vendor datasheet"\n'
    'fidelity = "Calibrated 2D curve"\n'
  )
  (mod_dir / "module.toml").write_text(toml_txt, encoding="utf-8")

  upgraded = load_pdk_module(mod_dir)
  with pytest.raises(ProjectError, match="PDK-SOURCE-NOT-LOCKED"):
    compile_and_verify_derived_design(design, base_dir=proj, strict_derived=True)
  assert upgraded.source_trust == "pdk-calibrated"
  assert upgraded.strict_qualification_issues() == []
  assert len(extract_usd_primitives(mod_dir / "assets" / "geometry.usda")) == 1


def test_export_sysda_and_shell_to_simready_whole_station_scene(tmp_path: Path) -> None:
  sysda_dir = tmp_path / "sysda_out"
  sysda_dir.mkdir()
  routing_doc = {
    "schema_version": 1,
    "project_name": "ai-factory-unit",
    "obstacles": [
      {"obstacle_id": "COL_A1", "x_min": 3.0, "y_min": 3.0, "x_max": 3.6, "y_max": 3.6, "height_m": 5.0, "kind": "column"}
    ],
    "units": [
      {"unit_id": "CDU_01", "kind": "cdu", "cx": 2.0, "cy": 5.0, "width_m": 1.2, "depth_m": 1.2, "height_m": 2.2},
      {"unit_id": "RACK_01", "kind": "liquid-rack", "cx": 6.0, "cy": 5.0, "width_m": 0.8, "depth_m": 1.2, "height_m": 2.4},
    ],
    "routes": [
      {
        "net_id": "TCS_SUP_01",
        "discipline": "tcs",
        "waypoints_3d": [[2.0, 5.0, 2.5], [2.0, 8.0, 2.5], [6.0, 8.0, 2.5], [6.0, 5.0, 2.5]],
      },
      {
        "net_id": "BUSWAY_A",
        "discipline": "busway",
        "waypoints_3d": [[1.0, 5.0, 3.2], [7.0, 5.0, 3.2]],
      },
    ],
  }
  (sysda_dir / "recommended-routing.json").write_text(json.dumps(routing_doc, indent=2), encoding="utf-8")

  shell_copy = tmp_path / "aidc-shell-core"
  shutil.copytree(REPO_ROOT / "examples" / "aidc-shell-core", shell_copy, ignore=shutil.ignore_patterns("build", ".texsys"))
  out_dir = tmp_path / "simready_export"

  res = export_project_to_simready(sysda_dir, out_dir, shell_project=shell_copy, scene_name="ai_station")
  assert res["status"] == "pass"
  assert res["aif_compliant"] is True
  assert res["composition_errors"] == []
  counts = res["counts"]
  assert counts["shell"] >= 11
  assert counts["equipment"] == 2
  assert counts["pipes"] == 3
  assert counts["elbows"] >= 2
  assert counts["flanges"] == 6
  assert counts["busbars"] == 1
  assert counts["hangers"] >= 3
  assert counts["connection_points"] >= 10

  root_usd = Path(res["output_usd"])
  stage = Usd.Stage.Open(str(root_usd))
  assert not stage.GetCompositionErrors()
  assert inspect_simready_usd(out_dir / "payloads" / "external.usda")["representation"] == "promo_mesh"
  assert inspect_simready_usd(out_dir / "payloads" / "external.usda")["engineering_valid"] is False
  assert inspect_simready_usd(out_dir / "payloads" / "internal.usda")["representation"] == "engineering_brep"
  assert inspect_simready_usd(out_dir / "payloads" / "internal.usda")["engineering_valid"] is True

  # Verify texsys:identity anchors are preserved on composed scene prims
  cdu_prim = stage.GetPrimAtPath("/World/Equipment/CDU_01")
  assert cdu_prim.IsValid()
  assert cdu_prim.GetAttribute("texsys:identity").Get() == "asset/CDU_01"
  assert cdu_prim.GetAttribute("aif:core:assetClass").Get() == "AIDC-Equipment"


@pytest.mark.e2e
def test_dcr_simready_coordination_peer_target_and_invalidation(tmp_path: Path) -> None:
  root = checkout_cached_example(
    tmp_path,
    REPO_ROOT / "examples" / "datacenter-reference-design",
    REPO_ROOT,
    "aidc-sr",
    warm_targets=("simready-coordination",),
  )
  result = build_project(root, targets=["simready-coordination"])
  assert result.status == "pass", result.diagnostics

  output = root / "build" / "simready" / "aidc-coordination.usda"
  assert output.is_file()
  first_bytes = output.read_bytes()
  manifest = json.loads(output.with_suffix(".manifest.json").read_text(encoding="utf-8"))
  assert manifest["aif_compliant"] is True
  assert manifest["counts"]["shell"] > 0
  assert manifest["counts"]["equipment"] > 100
  assert manifest["counts"]["pipes"] > 100
  assert manifest["counts"]["elbows"] > 0
  assert manifest["counts"]["flanges"] > 0
  assert manifest["counts"]["hangers"] > 0
  assert manifest["counts"]["busbars"] > 0
  assert manifest["counts"]["connection_points"] >= 30

  stage = Usd.Stage.Open(str(output))
  assert not stage.GetCompositionErrors()
  inspected = inspect_simready_usd(output)
  assert inspected["aif_compliant"] is True

  # Clean rebuild reproduces byte-identical USD scene; FWS edit triggers selective invalidation
  shutil.rmtree(root / "build")
  rebuilt = build_project(root, targets=["simready-coordination"])
  assert rebuilt.status == "pass"
  assert output.read_bytes() == first_bytes

  fws_path = root / "src" / "fws-network.json"
  fws = json.loads(fws_path.read_text(encoding="utf-8"))
  fws["legs"]["supply"]["spine_x_m"] += 0.02
  fws_path.write_text(json.dumps(fws, indent=2), encoding="utf-8")
  updated_build = build_project(root, targets=["simready-coordination"])
  assert updated_build.status == "pass"
  updated_manifest = json.loads(output.with_suffix(".manifest.json").read_text(encoding="utf-8"))
  assert updated_manifest["input_digest"] != manifest["input_digest"]


def test_simready_cli_and_mcp_interop_roundtrip(tmp_path: Path) -> None:
  proj = tmp_path / "cli_proj"
  proj.mkdir()
  (proj / "src").mkdir()
  (proj / "assets").mkdir()
  (proj / "texsys.toml").write_text(
    'schema_version = 1\n[project]\nname = "cli-sr"\n[layout]\nsource = "src"\nassets = "assets"\nbuild = "build"\n',
    encoding="utf-8",
  )
  lock_project(proj)

  src_usd = _write_external_simready_cdu(proj / "raw" / "ExternalCdu.usda")

  res_imp = runner.invoke(
    app,
    ["simready", "import", str(src_usd), "-p", str(proj), "--slug", "cli-cdu", "--json"],
  )
  assert res_imp.exit_code == 0, res_imp.output
  imp_payload = json.loads(res_imp.output)
  assert imp_payload["status"] == "imported_uncalibrated"

  res_chk = runner.invoke(
    app,
    ["simready", "project-pdk", str(proj / "pdk-overlays" / "cli-cdu"), "--check", "--no-visual", "--json"],
  )
  assert res_chk.exit_code == 0, res_chk.output
  assert json.loads(res_chk.output)["status"] == "pass"

  # MCP workflow inside proj workspace
  server = TexsysMcpServer(proj)
  mcp_imp = server.handle_message({
    "jsonrpc": "2.0",
    "id": 10,
    "method": "tools/call",
    "params": {
      "name": "texsys_simready_import",
      "arguments": {"usd_path": "raw/ExternalCdu.usda", "slug": "mcp-cdu"},
    },
  })
  mcp_imp_data = json.loads(mcp_imp["result"]["content"][0]["text"])
  assert mcp_imp_data["strict_qualified"] is False

  # Stage SysDA output for export via CLI and MCP
  sysda = proj / "sysda"
  sysda.mkdir()
  (sysda / "recommended-routing.json").write_text(
    json.dumps({
      "units": [{"unit_id": "U1", "kind": "cdu", "cx": 2.0, "cy": 2.0, "width_m": 1.0, "depth_m": 1.0, "height_m": 2.0}],
      "routes": [{"net_id": "TCS_SUP", "discipline": "tcs", "waypoints_3d": [[2.0, 2.0, 2.1], [6.0, 2.0, 2.1]]}],
    }),
    encoding="utf-8",
  )
  mcp_exp = server.handle_message({
    "jsonrpc": "2.0",
    "id": 11,
    "method": "tools/call",
    "params": {
      "name": "texsys_simready_export",
      "arguments": {"source_path": "sysda", "output_dir": "out_mcp", "scene_name": "mcp_station"},
    },
  })
  mcp_exp_data = json.loads(mcp_exp["result"]["content"][0]["text"])
  assert mcp_exp_data["status"] == "pass"
  assert mcp_exp_data["aif_compliant"] is True
