"""End-to-end regression suite for the 5-Layer Representation Pyramid (PB-01 through PB-12).

Covers positive paths, negative/boundary/anti-forgery gates, conservation accuracy,
input-mutation invalidation recomputation, CLI/MCP entrypoints, and separation of visual and engineering data.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import numpy as np
import pytest
from cli_process import ProjectCliRunner as CliRunner

from texsys.cad_sheet_projector import project_cad_sheet_svg
from texsys.cli import app
from texsys.cross_layer_identity import (
  IdentityDriftError,
  build_cross_layer_index_from_sdl,
  resolve_project_identity,
)
from texsys.detail_dresser import (
  dress_pyramid_details,
  export_dressed_usd,
  verify_dressed_usd_rejected_by_l2,
)
from texsys.field_overlay import compile_field_overlays, read_field_slice
from texsys.mcp_server import TexsysMcpServer
from texsys.pyramid_rl_analyzer import analyze_pyramid_trace
from texsys.pyramid_trace import (
  PyramidTraceValidationError,
  default_aidc_hall_structure,
  explore_pyramid_space,
  load_pyramid_trace,
  save_pyramid_trace,
  validate_pyramid_trace,
)
from texsys.pyramid_usd import export_pyramid_space_usd
from texsys_showcase.pyramid_director import render_pyramid_film


REPO_ROOT = Path(__file__).resolve().parents[1]
SHOWCASE_PROJECT = REPO_ROOT / "examples" / "aidc-pyramid-space-showcase"
RUNNER = CliRunner()


@pytest.fixture
def default_trace() -> dict:
  return explore_pyramid_space(workspace=SHOWCASE_PROJECT)


def test_pb01_cross_layer_identity_bijection_and_drift_guard(tmp_path: Path) -> None:
  sdl_path = SHOWCASE_PROJECT / "src" / "aidc_pyramid.sdl.json"
  index = build_cross_layer_index_from_sdl(sdl_path)
  matches = index.resolve("AidcPyramidHall.RACK-A09")
  assert len(matches) == 1
  rec = matches[0]
  assert rec.identity == "AidcPyramidHall.RACK-A09"
  # Round-trip reverse resolution across L1 USD, L2 IFC GUID, L3 SVG, L4 VTU region
  assert index.resolve(rec.usd_prim_path)[0].identity == rec.identity
  assert index.resolve(rec.ifc_guid)[0].identity == rec.identity
  assert index.resolve(rec.svg_id)[0].identity == rec.identity
  assert index.resolve(str(rec.vtu_region_id))[0].identity == rec.identity

  # Negative: unknown handle returns empty, and conflicting USD prim registration triggers IDENTITY-DRIFT
  assert index.resolve("/World/Orphan/GhostPrim_999") == []
  index.validate_integrity()
  with pytest.raises(IdentityDriftError) as drift_exc:
    from texsys.cross_layer_identity import CrossLayerIdentityRecord
    index.register(
      CrossLayerIdentityRecord(
        identity="AidcPyramidHall.DUPLICATE-PRIM",
        kind="equipment",
        discipline="tcs",
        sdl_path="/components/AidcPyramidHall/instances/DUPLICATE",
        svg_id="tx-dup",
        ifc_guid="0e$sfiRWzNyRQS2qZ_dup1",
        brep_handle="brep://dup",
        usd_prim_path=rec.usd_prim_path,
        vtu_region_id=999999,
      )
    )
    index.validate_integrity()
  assert drift_exc.value.code == "IDENTITY-DRIFT"

  # Project-level helper
  proj_rec = resolve_project_identity(SHOWCASE_PROJECT, rec.ifc_guid)
  assert proj_rec["found"] is True
  assert proj_rec["matches"][0]["identity"] == "AidcPyramidHall.RACK-A09"


def test_pb04_aisc_beam_web_opening_and_true_beam_pnr() -> None:
  from texsys_datacenter.pnr import (
    BeamAwareRouteRequest,
    FirePartitionWall,
    StructuralBeam,
    route_beam_aware_3d,
  )
  from texsys_structure.openings import BeamWebOpeningSpec, check_beam_web_opening
  # Positive AISC DG-2 web opening (centered in mid-third, 240mm hole in 700mm deep girder)
  ok = check_beam_web_opening(
    BeamWebOpeningSpec(
      beam_id="BEAM-P1",
      span_m=24.0,
      beam_depth_m=0.70,
      flange_thickness_m=0.028,
      web_thickness_m=0.018,
      opening_center_along_span_m=7.2,
      opening_diameter_m=0.24,
    )
  )
  assert ok.status == "pass"

  # Negative: oversized opening violating AISC DG-2 depth limit (> 0.7 * h0)
  bad = check_beam_web_opening(
    BeamWebOpeningSpec(
      beam_id="BEAM-P1",
      span_m=24.0,
      beam_depth_m=0.70,
      flange_thickness_m=0.028,
      web_thickness_m=0.018,
      opening_center_along_span_m=7.2,
      opening_diameter_m=0.58,
    )
  )
  assert bad.status == "fail"
  assert bad.code == "SRC-BEAM-SLEEVE-FORBIDDEN"

  # True-beam 3D routing: under-beam U-bend vs AISC web sleeve
  struct = default_aidc_hall_structure()
  beams = [
    StructuralBeam(
      beam_id=b["id"], kind=b["kind"], axis=b["axis"], coord_m=b["coord_m"],
      start_m=b["start_m"], end_m=b["end_m"], top_z_m=b["top_z_m"],
      depth_m=b["depth_m"], width_m=b["width_m"],
      flange_thickness_m=b["flange_thickness_m"], web_thickness_m=b["web_thickness_m"],
    )
    for b in struct["beams"]
  ]
  walls = [
    FirePartitionWall(
      wall_id=w["id"], axis=w["axis"], coord_m=w["coord_m"],
      start_m=w["start_m"], end_m=w["end_m"], thickness_m=w["thickness_m"],
      bottom_z_m=w["bottom_z_m"], top_z_m=w["top_z_m"], fire_rating_hr=w["fire_rating_hr"],
    )
    for w in struct["fire_walls"]
  ]
  req_ubend = BeamAwareRouteRequest(
    net_id="TCS-SUPPLY-A", discipline="tcs",
    start_xyz=(6.8, 7.2, 4.90), end_xyz=(29.4, 7.2, 4.90),
    nominal_diameter_m=0.114, insulation_thickness_m=0.025,
    allow_web_sleeve=False, dn_mm=100,
  )
  res_ubend = route_beam_aware_3d(
    requests=[req_ubend], beams=beams, fire_walls=walls, slab_soffit_z_m=5.4, min_headroom_z_m=2.85
  )
  assert res_ubend.clash_count == 0
  assert res_ubend.routes[0].ubend_count == 2
  assert sum(1 for c in res_ubend.routes[0].compromises if c.action == "beam_web_sleeve") == 0

  req_sleeve = BeamAwareRouteRequest(
    net_id="TCS-SUPPLY-A", discipline="tcs",
    start_xyz=(6.8, 7.2, 4.90), end_xyz=(29.4, 7.2, 4.90),
    nominal_diameter_m=0.168, insulation_thickness_m=0.025,
    allow_web_sleeve=True, dn_mm=150,
  )
  res_sleeve = route_beam_aware_3d(
    requests=[req_sleeve], beams=beams, fire_walls=walls, slab_soffit_z_m=5.4, min_headroom_z_m=2.85
  )
  assert res_sleeve.clash_count == 0
  assert res_sleeve.routes[0].ubend_count == 0
  assert sum(1 for c in res_sleeve.routes[0].compromises if c.action == "beam_web_sleeve") == 2


def test_pb05_crane_tp410_and_electrical_pex_conservation_and_lvs_guard() -> None:
  from texsys_datacenter.pex import OpenRouteLvsError, extract_electrical_pex, extract_hydraulic_pex, run_full_loop_pex
  straight_pts = [(6.8, 7.2, 4.9), (29.4, 7.2, 4.9)]
  ubend_pts = [
    (6.8, 7.2, 4.9), (17.5, 7.2, 4.9), (17.5, 7.2, 4.4), (18.5, 7.2, 4.4), (18.5, 7.2, 4.9),
    (23.5, 7.2, 4.9), (23.5, 7.2, 4.4), (24.5, 7.2, 4.4), (24.5, 7.2, 4.9), (29.4, 7.2, 4.9),
  ]
  h_straight = extract_hydraulic_pex(net_id="TCS-A", waypoints=straight_pts, dn_mm=100, mass_flow_kg_s=24.5, ubend_count=0)
  h_ubend = extract_hydraulic_pex(net_id="TCS-A", waypoints=ubend_pts, dn_mm=100, mass_flow_kg_s=24.5, ubend_count=2)
  # Physical monotonicity: 2x under-beam U-bends strictly increase minor loss & total pressure drop
  assert h_ubend.dp_minor_kpa > h_straight.dp_minor_kpa * 1.5
  assert h_ubend.dp_total_kpa > h_straight.dp_total_kpa
  assert h_ubend.joukowsky_dp_kpa > 400.0

  # Electrical proximity/eddy monotonicity: narrow phase spacing produces higher eddy loss & hotspot temp
  e_narrow = extract_electrical_pex(net_id="BUS-A", waypoints=straight_pts, rated_current_a=1580.0, cross_section_mm2=520.0, phase_spacing_mm=13.0)
  e_wide = extract_electrical_pex(net_id="BUS-A", waypoints=straight_pts, rated_current_a=1580.0, cross_section_mm2=960.0, phase_spacing_mm=26.0)
  assert e_narrow.hotspot_temp_c > e_wide.hotspot_temp_c + 20.0

  # Negative LVS-OPEN-ROUTE guard on disconnected branch
  with pytest.raises(OpenRouteLvsError) as exc_info:
    run_full_loop_pex(
      routes=[{"net_id": "TCS-ORPHAN", "discipline": "tcs", "waypoints": straight_pts, "dn_mm": 100, "connected": False}]
    )
  assert exc_info.value.code == "LVS-OPEN-ROUTE"


def test_pb02_pyramid_trace_antiforgery_and_invalidation_recompute(default_trace: dict, tmp_path: Path) -> None:
  v = validate_pyramid_trace(default_trace)
  assert v["valid"] is True and v["engineering_valid"] is False
  assert v["pareto_frontier"] == []
  assert all(path.startswith("packages/") for path in default_trace["simready_assets"].values())
  assert ".vtu" not in json.dumps(default_trace)
  assert default_trace["evaluations"]["cand_c_pareto_star"]["S3_moc_water_hammer"]["status"] == "pass"

  # Persistence round-trip
  out_path = save_pyramid_trace(default_trace, tmp_path / "test.pyrtrace.json")
  reloaded = load_pyramid_trace(out_path, workspace=SHOWCASE_PROJECT)
  assert reloaded["source_digest"] == default_trace["source_digest"]

  # Anti-forgery 1: stripped digest
  forged_digest = copy.deepcopy(default_trace)
  forged_digest["candidates"][0]["input_digest"] = "fake"
  with pytest.raises(PyramidTraceValidationError) as e1:
    validate_pyramid_trace(forged_digest)
  assert e1.value.code == "PYRTRACE-MISSING-DIGEST"

  # Anti-forgery 2: silent indeterminate -> pass fold
  forged_fold = copy.deepcopy(default_trace)
  forged_fold["evaluations"]["cand_c_pareto_star"]["S0_steady"]["raw_tier_status"] = "indeterminate"
  with pytest.raises(PyramidTraceValidationError) as e2:
    validate_pyramid_trace(forged_fold)
  assert e2.value.code == "PYRTRACE-INDETERMINATE-FOLD"

  # Anti-forgery 3: candidate marked pareto_optimal despite failing scenarios
  forged_pareto = copy.deepcopy(default_trace)
  forged_pareto["candidates"][0]["pareto_optimal"] = True
  with pytest.raises(PyramidTraceValidationError):
    validate_pyramid_trace(forged_pareto)

  # Invalidation recompute: changing outage_duration_s changes source_digest and shifts Tj
  mutated = explore_pyramid_space(workspace=SHOWCASE_PROJECT, outage_duration_s=18.0)
  assert mutated["source_digest"] != default_trace["source_digest"]
  tj_base = default_trace["evaluations"]["cand_a_geo_only"]["S2_grid_outage_10s"]["solver_evidence"]["peak_coldplate_tj_c"]
  tj_mut = mutated["evaluations"]["cand_a_geo_only"]["S2_grid_outage_10s"]["solver_evidence"]["peak_coldplate_tj_c"]
  assert tj_mut > tj_base


def test_pb03_pb06_pb07_pb08_pb10_downstream_projections(default_trace: dict, tmp_path: Path) -> None:
  # PB-03: OpenUSD VariantSet + Scenario SubLayers
  usd_rep = export_pyramid_space_usd(default_trace, tmp_path / "space.usda")
  assert len(usd_rep["candidates"]) == 3
  assert len(usd_rep["scenario_sublayers"]) >= 5
  root_usda = (tmp_path / "space.usda").read_text(encoding="utf-8")
  base_usda = Path(usd_rep["base_layer_path"]).read_text(encoding="utf-8")
  assert "subLayers" in root_usda
  assert 'variantSet "designCandidate"' in base_usda
  assert "aidc-steel-hall-36x24x9.usda" in base_usda

  from pxr import Usd
  from texsys.spatial_bvh import extract_usd_primitives
  from texsys.usd_brep import encode_sdl_token

  with pytest.raises(ValueError, match="BREP-PROVENANCE-MISMATCH"):
    extract_usd_primitives(usd_rep["output_path"], require_engineering=True)
  stage = Usd.Stage.Open(usd_rep["output_path"])
  world = stage.GetDefaultPrim()
  assert world.GetAttribute("texsys:engineeringValid").Get() is False
  assert stage.GetTimeCodesPerSecond() == 1
  for c in default_trace["candidates"]:
    cid = c["candidate_id"]
    world.GetVariantSets().GetVariantSet("designCandidate").SetVariantSelection(cid)
    assert world.GetAttribute("texsys:scenarioInputDigest").Get() == world.GetAttribute("texsys:candidateDigest").Get() == c["input_digest"]
    ev = default_trace["evaluations"][cid]["S2_grid_outage_10s"]
    rack = stage.GetPrimAtPath("/World/Equipment/" + encode_sdl_token("AidcHall.RACK-A12"))
    assert rack.GetAttribute("texsys:faultActive").Get() == (ev["status"] == "fail")
    temp = rack.GetAttribute("texsys:tempC")
    assert temp.GetTimeSamples() == [f["t_s"] for f in ev["frames"]]
    assert all(temp.Get(f["t_s"]) == f["coldplate_tj_c"] for f in ev["frames"])
  # PB-06: White-background SVG sheets (mep-plan, sld, pid) + NOT FOR CONSTRUCTION stamp
  for kind in ("mep-plan", "sld", "pid"):
    svg_a = project_cad_sheet_svg(default_trace, kind=kind, candidate_id="cand_a_geo_only")
    assert "data-texsys-id=" in svg_a
    assert "NOT FOR CONSTRUCTION / FAIL" in svg_a
  svg_c = project_cad_sheet_svg(default_trace, kind="mep-plan", candidate_id="cand_c_pareto_star")
  assert "ISSUED FOR SIGNOFF" not in svg_c and "NOT FOR CONSTRUCTION / FAIL" in svg_c

  # PB-07: SSOT High-density detail dresser + L1->L2 rejection gate (BREP-PROVENANCE-MISMATCH)
  dressed = dress_pyramid_details(default_trace, candidate_id="cand_c_pareto_star")
  assert dressed["instance_count"] > 1000
  assert dressed["floating_rod_count"] == 0
  dressed_rep = export_dressed_usd(default_trace, tmp_path / "dressed.usda", candidate_id="cand_c_pareto_star")
  assert dressed_rep["representation"] == "promo_mesh"
  assert dressed_rep["engineering_valid"] is False
  gate = verify_dressed_usd_rejected_by_l2(tmp_path / "dressed.usda")
  assert gate["rejected"] is True
  assert gate["error_code"] == "BREP-PROVENANCE-MISMATCH"

  # PB-08: Float32/uint16 physics field overlay compiler + indeterminate unverified_hatching guard
  mut_ind = copy.deepcopy(default_trace)
  mut_ind["evaluations"]["cand_b_transition"]["S3_moc_water_hammer"]["status"] = "indeterminate"
  bin_path = tmp_path / "fields.bin"
  with pytest.raises(PyramidTraceValidationError):
    compile_field_overlays(mut_ind, output_bin_path=bin_path)
  assert not bin_path.exists()
  ov = compile_field_overlays(default_trace, output_bin_path=bin_path)
  assert bin_path.is_file() and bin_path.stat().st_size > 0
  moc_b = ov["candidates"]["cand_b_transition"]["airflow_cfd_streamlines"]
  assert moc_b["render_mode"] == "unverified_hatching"
  moc_a = ov["candidates"]["cand_a_geo_only"]["moc_water_hammer"]
  arr = read_field_slice(bin_path, moc_a, trace=default_trace)
  assert isinstance(arr, np.ndarray) and arr.size > 0

  # PB-09: Director rejects forged trace BEFORE invoking Blender
  bad_trace = copy.deepcopy(default_trace)
  bad_trace["candidates"][0]["input_digest"] = "bad"
  bad_path = tmp_path / "forged.pyrtrace.json"
  bad_path.write_text(json.dumps(bad_trace), encoding="utf-8")
  with pytest.raises(PyramidTraceValidationError):
    render_pyramid_film(bad_path, tmp_path / "out.mp4", stills_only=True)

  # PB-10: Harbor RL trace analyzer + TexSysGymEnv.export_pyramid_trace()
  rl_rep = analyze_pyramid_trace(default_trace, report_path=tmp_path / "rl_report.md")
  assert rl_rep["pareto_frontier"] == [] and rl_rep["engineering_valid"] is False
  assert (tmp_path / "rl_report.md").is_file()
  from texsys_datacenter.rl_env import TexSysGymEnv
  env = TexSysGymEnv()
  env.reset()
  env.step({
    "row_count": 2,
    "aisle_width_m": 2.4,
    "cdu_topology": "end-of-row",
    "tcs_header_dn_mm": 150,
    "buffer_tank_m3": 24.0,
    "fws_supply_c": 22.0,
    "pid_profile": "balanced",
  })
  env_trace = env.export_pyramid_trace()
  assert validate_pyramid_trace(env_trace, training=True)["scope"] == "unverified-training-history"
  with pytest.raises(PyramidTraceValidationError):
    project_cad_sheet_svg(env_trace)


def test_pb11_pb12_cli_mcp_and_studio_viewbridge_contract(tmp_path: Path) -> None:
  # PB-12: Spec contract reserved without touching frozen Tex Studio code
  host_spec = (REPO_ROOT / "spec" / "studio" / "03-host-adapters.md").read_text(encoding="utf-8")
  assert "view.pyramidTrace" in host_spec

  # CLI end-to-end smoke
  tr_out = tmp_path / "cli.pyrtrace.json"
  r1 = RUNNER.invoke(app, ["sysda", "explore", str(SHOWCASE_PROJECT), "--out", str(tr_out), "--json"])
  assert r1.exit_code == 0, r1.output
  assert json.loads(r1.output)["pareto_frontier"] == []
  assert set(json.loads(r1.output)["engineering_status"].values()) == {"fail"}

  r2 = RUNNER.invoke(app, ["trace", "resolve-id", "AidcPyramidHall.RACK-A09", "--project", str(SHOWCASE_PROJECT), "--json"])
  assert r2.exit_code == 0, r2.output
  assert json.loads(r2.output)["matches"][0]["identity"] == "AidcPyramidHall.RACK-A09"

  r3 = RUNNER.invoke(app, ["pnr", "route", "--project", str(SHOWCASE_PROJECT), "--allow-web-openings", "--dn", "150", "--json"])
  assert r3.exit_code == 0, r3.output
  assert json.loads(r3.output)["total_web_sleeves"] == 2

  r4 = RUNNER.invoke(app, ["export", "cad-sheet", str(SHOWCASE_PROJECT), "--kind", "mep-plan", "--out", str(tmp_path / "sheet.svg"), "--json"])
  assert r4.exit_code == 0, r4.output

  r5 = RUNNER.invoke(app, ["harbor", "analyze-trace", str(tr_out), "--project", str(SHOWCASE_PROJECT), "--report", str(tmp_path / "rep.md"), "--json"])
  assert r5.exit_code == 0, r5.output

  # MCP tool: texsys_trace_resolve_identity
  server = TexsysMcpServer(REPO_ROOT)
  mcp_res = server._call_tool(
    "texsys_trace_resolve_identity",
    {"query": "AidcPyramidHall.RACK-A09", "path": "examples/aidc-pyramid-space-showcase"},
  )
  assert mcp_res["found"] is True
  assert mcp_res["matches"][0]["identity"] == "AidcPyramidHall.RACK-A09"
  assert mcp_res["matches"][0]["layers"]["L1_visual"]["usd_prim_path"].startswith("/World/")
