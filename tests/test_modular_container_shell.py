"""Regression tests for Modular ISO 40ft & Wide-Body Container Shell + Pluggable Fit-Out SimReady assets."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from pxr import Usd
from cli_process import ProjectCliRunner as CliRunner

from texsys.cli import app
from cli_process import ProjectMcpRunner as TexsysMcpServer
from texsys.providers import load_shell_provider
from texsys.spatial_bvh import extract_usd_primitives
from texsys_structure.container_shell_simready import (
  VALID_FITOUT_PROFILES,
  build_container_shell_simready,
  evaluate_container_shell,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_ISO40 = REPO_ROOT / "examples" / "aidc-container-iso40"
EXAMPLE_WIDE = REPO_ROOT / "examples" / "aidc-container-wide"


def _copy_example(src: Path, tmp_path: Path, name: str) -> Path:
  dest = tmp_path / name
  shutil.copytree(src, dest, ignore=shutil.ignore_patterns("build", ".texsys"))
  from texsys.dependencies import lock_project
  manifest = dest / "texsys.toml"
  manifest.write_text(manifest.read_text().replace("../../packages/", f"{REPO_ROOT}/packages/"))
  lock_project(dest)
  return dest


@pytest.mark.parametrize("preset", ("iso_40ft_hc", "wide_prefab_cabin"))
def test_shell_reusability_across_all_6_fitout_profiles(tmp_path: Path, preset: str) -> None:
  tare_masses: set[float] = set()
  for profile in VALID_FITOUT_PROFILES:
    proj = tmp_path / f"{preset}_{profile}"
    (proj / "src").mkdir(parents=True, exist_ok=True)
    (proj / "src" / "container.spec.json").write_text(
      json.dumps(
        {
          "schema_version": 1,
          "project_name": f"{preset}-{profile}",
          "shell": {"preset": preset, "fire_rating_hours": 1.5},
          "fitout": {"profile": profile},
        },
        indent=2,
      ),
      encoding="utf-8",
    )
    report = evaluate_container_shell(proj)
    assert report["status"] == "pass", f"{preset}+{profile} failed: {report['violations']}"
    assert report["occt_clash"]["collision_count"] == 0
    tare_masses.add(report["mass_summary"]["shell_tare_kg"])
    if profile == "empty_shell":
      assert report["mass_summary"]["fitout_mass_kg"] == 0.0
    else:
      assert report["mass_summary"]["fitout_mass_kg"] > 5000.0
  # Identical reusable Shell tare across all domain fit-out profiles
  assert len(tare_masses) == 1


@pytest.mark.parametrize(("src_dir", "label"), [(EXAMPLE_ISO40, "iso40"), (EXAMPLE_WIDE, "wide")])
def test_container_examples_build_simready_ifc_and_cutaway(tmp_path: Path, src_dir: Path, label: str) -> None:
  proj = _copy_example(src_dir, tmp_path, label)
  built = build_container_shell_simready(proj, output_dir="build/container-simready")
  assert built["status"] == "pass"
  assert built["ifc_validation"]["express_valid"] is True
  assert built["simready_inspection"]["aif_compliant"] is True
  assert built["simready_inspection"]["connection_points"] == 10

  for key in ("report", "bom", "ifc", "step", "simready_usd", "external_payload", "internal_payload"):
    assert (proj / built["artifacts"][key]).is_file()

  # Verify ISO 10303-21 STEP B-rep assembly export
  step_meta = built["step_export"]
  assert step_meta["has_iso10303_header"] is True
  assert step_meta["step_size_bytes"] > 100_000
  assert step_meta["advanced_face_count"] >= 400
  assert step_meta["cylindrical_surface_count"] >= 50
  assert built["brep_mesh_summary"]["backend"] == "netgen-occt-7.8.1"
  assert built["brep_mesh_summary"]["total_vertices"] > 20_000
  assert built["brep_mesh_summary"]["total_triangles"] > 40_000

  # Verify External vs Internal Payload isolation & high-fidelity B-rep meshes (not plain 8-vertex boxes)
  ext_st = Usd.Stage.Open(str(proj / built["artifacts"]["external_payload"]))
  ext_root = ext_st.GetDefaultPrim()
  assert ext_root.GetAttribute("texsys:representation").Get() == "promo_mesh"
  assert ext_root.GetAttribute("texsys:engineeringValid").Get() is False
  wall_prim = ext_st.GetPrimAtPath("/World/Parts/EXT_WALL_LEFT")
  assert wall_prim.IsValid()
  assert len(wall_prim.GetAttribute("points").Get()) > 100
  cc_prim = ext_st.GetPrimAtPath("/World/Parts/ISO_CC_FLB")
  assert cc_prim.IsValid()
  assert len(cc_prim.GetAttribute("points").Get()) > 50
  assert ext_st.GetPrimAtPath("/World/Parts/EXT_RAIN_HOOD_LOUVER").IsValid()
  assert ext_st.GetPrimAtPath("/World/Parts/EXT_FWS_SUPPLY_FLANGE").IsValid()

  int_st = Usd.Stage.Open(str(proj / built["artifacts"]["internal_payload"]))
  int_root = int_st.GetDefaultPrim()
  assert int_root.GetAttribute("texsys:representation").Get() == "promo_mesh"
  assert int_root.GetAttribute("texsys:engineeringValid").Get() is False
  for label in ("external_payload", "internal_payload", "simready_usd"):
    with pytest.raises(ValueError, match="BREP-PROVENANCE-MISMATCH"):
      extract_usd_primitives(proj / built["artifacts"][label])
  check = built["ifc_validation"]
  assert check["status"] == "pass" and check["verified_members"] == check["entity_count"] > 0
  assert check["source_digest"] == built["input_digest"]
  measures = built["brep_mesh_summary"]["part_fidelity"]
  assert len(measures) == check["entity_count"]
  assert all(item["status"] == "pass" and item["unpaired_edges"] == item["degenerate_faces"] == 0
             and item["relative_volume_error"] <= 0.01 for item in measures.values())
  assert measures["FIT_FILTER_25UM"]["scope"] == "display-only"
  xm_prim = int_st.GetPrimAtPath("/World/Parts/CHASSIS_XM_01")
  assert xm_prim.IsValid()
  assert len(xm_prim.GetAttribute("points").Get()) > 24

  root_st = Usd.Stage.Open(str(proj / built["artifacts"]["simready_usd"]))
  vsets = root_st.GetDefaultPrim().GetVariantSets()
  assert vsets.HasVariantSet("shellVisibility")
  assert set(vsets.GetVariantSet("shellVisibility").GetVariantNames()) == {"assembled", "cutaway_internal"}

  bom = json.loads((proj / built["artifacts"]["bom"]).read_text(encoding="utf-8"))
  assert bom["shell_part_count"] >= 40
  assert bom["fitout_part_count"] >= 15


@pytest.mark.parametrize(
  ("expected_rule", "mutator"),
  [
    (
      "CNT-WEIGHT-001",
      lambda d: d["fitout"].__setitem__(
        "extra_equipment",
        [{"id": "OVERWEIGHT_BLOCK", "origin_m": [10.0, 1.5, 0.3], "size_m": [0.4, 0.4, 0.4], "mass_kg": 18000.0}],
      ),
    ),
    (
      "CNT-CLEARANCE-001",
      lambda d: d["fitout"].__setitem__(
        "extra_equipment",
        [{"id": "OUT_OF_BOUNDS", "origin_m": [0.0, 0.0, 0.5], "size_m": [0.5, 0.5, 0.5], "mass_kg": 50.0}],
      ),
    ),
    (
      "CNT-OCCT-CLASH-001",
      lambda d: d["fitout"].__setitem__(
        "extra_equipment",
        [{"id": "CLASH_WITH_CDU", "origin_m": [0.5, 0.3, 0.3], "size_m": [0.5, 0.5, 0.5], "mass_kg": 50.0}],
      ),
    ),
    ("CNT-FIRE-001", lambda d: d["shell"].__setitem__("fire_rating_hours", 5.0)),
    ("CNT-STRUCT-PYNITE-001", lambda d: d["shell"].__setitem__("stack_tiers", 30)),
  ],
)
def test_container_negative_rules(tmp_path: Path, expected_rule: str, mutator: Any) -> None:
  proj = _copy_example(EXAMPLE_ISO40, tmp_path, "neg")
  spec_path = proj / "src" / "container.spec.json"
  doc = json.loads(spec_path.read_text(encoding="utf-8"))
  mutator(doc)
  spec_path.write_text(json.dumps(doc, indent=2), encoding="utf-8")

  report = evaluate_container_shell(proj)
  assert report["status"] == "fail"
  rules = {v["rule"] for v in report["violations"]}
  assert expected_rule in rules, f"Expected {expected_rule}, got {sorted(rules)} ({report['violations']})"


def test_container_cli_and_mcp(tmp_path: Path) -> None:
  proj = _copy_example(EXAMPLE_WIDE, tmp_path, "wide-cli")
  assert load_shell_provider().evaluate_container_shell(proj)["status"] == "pass"

  runner = CliRunner()
  chk = runner.invoke(app, ["shell", "check-container", str(proj), "--json"])
  assert chk.exit_code == 0, chk.output
  assert json.loads(chk.stdout)["status"] == "pass"

  bld = runner.invoke(app, ["shell", "build-container", str(proj), "--output", "build/cli-cnt", "--json"])
  assert bld.exit_code == 0, bld.output
  assert json.loads(bld.stdout)["ifc_validation"]["express_valid"] is True

  server = TexsysMcpServer(tmp_path)
  tools_resp = server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
  assert "texsys_container_evaluate" in {t["name"] for t in tools_resp["result"]["tools"]}

  mcp_resp = server.handle_message(
    {
      "jsonrpc": "2.0",
      "id": 7,
      "method": "tools/call",
      "params": {
        "name": "texsys_container_evaluate",
        "arguments": {"path": proj.name, "write_artifacts": True, "output_dir": "build/mcp-cnt"},
      },
    }
  )
  payload = json.loads(mcp_resp["result"]["content"][0]["text"])
  assert payload["status"] == "pass"
  assert (proj / "build" / "mcp-cnt" / "container.ifc").is_file()
