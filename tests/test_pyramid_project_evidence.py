"""Cross-check candidate provenance, necessary load bounds, branch limits and file replay."""

from copy import deepcopy
import json
import math
from pathlib import Path
import shutil
import tomllib
from xml.etree import ElementTree

import numpy as np
import pytest

from texsys.cad_sheet_projector import project_cad_sheet_svg
from texsys.detail_dresser import dress_pyramid_details
from texsys.evidence import canonical_digest, write_json
from texsys.field_overlay import compile_field_overlays, read_field_slice, verify_field_overlays
from texsys.project import ProjectError
from texsys.pyramid_source import INTENT, LAYOUT, load_bounds
from texsys.pyramid_trace import (
  PyramidTraceValidationError, explore_pyramid_space, load_pyramid_trace, project_trace, validate_pyramid_trace,
)

PROJECT = Path(__file__).resolve().parents[1] / "examples/aidc-pyramid-space-showcase"
C = "cand_c_pareto_star"
A = "cand_a_geo_only"
S2 = "S2_grid_outage_10s"


@pytest.fixture
def trace():
  return explore_pyramid_space(workspace=PROJECT)


@pytest.fixture
def scratch(tmp_path):
  project = tmp_path / "examples" / PROJECT.name
  shutil.copytree(PROJECT, project, ignore=shutil.ignore_patterns("build"))
  for package in tomllib.loads((PROJECT / "texsys.lock").read_text())["packages"]:
    src = (PROJECT / package["path"]).resolve()
    shutil.copytree(src, tmp_path / "packages" / src.name,
                    ignore=shutil.ignore_patterns("__pycache__", "*.egg-info", "build", "*.pyc"))
  return project


def test_rehashed_claims_never_replace_project_replay(trace):
  for path, new in (
    (("source_digest",), "sha256:"+"0"*64),
    (("candidates", 2, "metrics_5d", "pue"), 0.1),
    (("candidates", 2, "params", "buffer_tank_m3"), 999),
    (("candidates", 2, "routes", 1, "waypoints"), []),
    (("equipment", 0, "rated_kw"), 3000),
    (("simready_assets", "cdu"), "examples/foreign/build/geometry.usda"),
    (("evaluations", C, S2, "frames"), []),
    (("evaluations", C, S2, "solver_evidence", "peak_coldplate_tj_c"), 555),
    (("evaluations", C, S2, "input_digest"), trace["candidates"][0]["input_digest"]),
    (("identity_indices", C), trace["identity_indices"][A]),
    (("scenarios",), trace["scenarios"][:-1]),
    (("candidates",), [trace["candidates"][0]]*3),
    (("engineering_valid",), True),
  ):
    altered = deepcopy(trace)
    container = altered
    for part in path[:-1]:
      container = container[part]
    container[path[-1]] = new
    altered["trace_digest"] = canonical_digest({k: v for k, v in altered.items() if k not in {"trace_digest", "generated_at"}})
    with pytest.raises(PyramidTraceValidationError):
      validate_pyramid_trace(altered)
  for project in (project_cad_sheet_svg, dress_pyramid_details, compile_field_overlays):
    with pytest.raises(PyramidTraceValidationError):
      project(altered)
  for project in (project_cad_sheet_svg, dress_pyramid_details):
    with pytest.raises(PyramidTraceValidationError, match="Unknown"):
      project(trace, candidate_id="missing")


def test_input_revisions_and_no_importing_cached_overrides(scratch):
  path = scratch / "build/design.pyrtrace.json"
  base = project_trace(scratch)
  write_json(path, base)
  assert project_trace(scratch)["trace_digest"] == base["trace_digest"]
  prior = base
  for key, value in (("thermal", 18), ("hall", 0.77)):
    intent = json.loads((scratch / INTENT).read_text())
    intent[key]["outage_duration_s" if key == "thermal" else "primary_beam_depth_m"] = value
    write_json(scratch / INTENT, intent)
    with pytest.raises(PyramidTraceValidationError, match="changed"):
      project_trace(scratch)
    new = explore_pyramid_space(workspace=scratch)
    assert new["trace_digest"] != prior["trace_digest"]
    assert new["candidates"][0]["input_digest"] != prior["candidates"][0]["input_digest"]
    if key == "thermal":
      assert new["evaluations"][A][S2]["frames"][-1]["t_s"] == 22
      assert new["evaluations"][A][S2]["solver_evidence"]["peak_coldplate_tj_c"] > prior["evaluations"][A][S2]["solver_evidence"]["peak_coldplate_tj_c"]
    else:
      assert new["candidates"][0]["pex"]["hydraulic"] != prior["candidates"][0]["pex"]["hydraulic"]
    write_json(path, new)
    prior = new
  write_json(path, explore_pyramid_space(workspace=scratch, outage_duration_s=4))
  assert load_pyramid_trace(path)["snapshot"]["overrides"]["outage_duration_s"] == 4
  with pytest.raises(PyramidTraceValidationError, match="what-if"):
    project_trace(scratch)
  with pytest.raises(PyramidTraceValidationError):
    validate_pyramid_trace(dict(base))
  with pytest.raises(PyramidTraceValidationError):
    explore_pyramid_space(workspace=scratch, outage_duration_s=float("nan"))
  layout = json.loads((scratch / LAYOUT).read_text())
  del layout["equipment"][0]["rated_kw"]
  write_json(scratch / LAYOUT, layout)
  with pytest.raises(PyramidTraceValidationError, match="rated_kw"):
    explore_pyramid_space(workspace=scratch)


def test_foreign_or_unlocked_visual_rejected_prior_to_export(scratch):
  visual = scratch.parents[1] / "packages/aidc-vendor-pdk/src/library/modules/supermicro-48u-dlc2-rack/assets/visual.usda"
  visual.write_text("#usda 1.0\n")
  with pytest.raises(ProjectError):
    explore_pyramid_space(workspace=scratch)
  (scratch / "texsys.lock").unlink()
  with pytest.raises((ProjectError, PyramidTraceValidationError)):
    explore_pyramid_space(workspace=scratch)


def test_load_upper_bounds_and_scenario_separation(trace):
  demand = 24 * 135
  ceiling = math.sqrt(3)*415*1580/1000
  for cid, scenarios in trace["evaluations"].items():
    for sid, units in (("S0_steady", 2), ("S1_n_minus_1", 1)):
      ev = scenarios[sid]
      b = ev["solver_evidence"]["load_bounds"]
      assert b["it_kw"] == demand and b["air_kw"] + b["liquid_kw"] == pytest.approx(demand)
      assert b["liquid_margin_kw"] == pytest.approx(units*1350 - demand*0.88)
      assert {d["target"] for d in ev["diagnostics"] if d["code"] == "EEO-BUS-IT-CAPACITY"} == {"BUS-A","BUS-B"}
      assert all(b["rows"][r]["margin_kw"] == pytest.approx(ceiling-demand/2) for r in "AB")
      assert ev["status"] == "fail"
    assert "GRC-GRAVITY-SLOPE" in [x["code"] for x in scenarios["S0_steady"]["diagnostics"]]
    assert {d.get("structure_id") for d in scenarios["S0_steady"]["diagnostics"] if d["code"] == "GRC-PARALLEL-BEAM"} == {"BEAM-S2"}
  # Independent limiting case at fixed IT power. This purely mathematical bound cannot qualify a product.
  trial = deepcopy(trace["equipment"])
  for cdu in (x for x in trial if x["kind"] == "cdu"):
    cdu["rated_kw"] = demand * 0.88/2
  limits = deepcopy(trace["source_limits"])
  limits["electrical"]["busbar_rated_current_a"] = math.nextafter(1000*demand/2/math.sqrt(3)/415, math.inf)
  assert load_bounds(trial, limits)["status"] == "pass"
  assert load_bounds(trial, limits, failed="CDU-02")["status"] == "fail"
  for kind in ("mep-plan", "sld", "pid"):
    svg = project_cad_sheet_svg(trace, kind=kind, candidate_id=C)
    root = ElementTree.fromstring(svg)
    assert root.attrib["data-trace-digest"] == trace["trace_digest"]
    assert "NOT FOR CONSTRUCTION / FAIL" in svg and "VERIFIED" not in svg


def test_display_samples_digest_and_precision(trace, tmp_path):
  path = tmp_path / "x.bin"
  manifest = compile_field_overlays(trace, path)
  fields = manifest["candidates"][C]
  assert fields["airflow_cfd_streamlines"]["streamlines"] == []
  for name in ("moc_water_hammer", "coldplate_chf_thermal", "busbar_eddy_thermal"):
    meta = fields[name]
    arr = read_field_slice(path, meta, trace=trace)
    ev = trace["evaluations"][C][meta["scenario_id"]]
    original = np.asarray([f[meta["field"]] for f in ev["frames"]])
    assert arr.shape == original.shape
    assert arr.ndim == (2 if name == "moc_water_hammer" else 1)
    assert np.abs(original-arr).max() <= np.ptp(original)/131070 + 1e-10
  altered = bytearray(path.read_bytes())
  altered[-1] ^= 1
  path.write_bytes(altered)
  with pytest.raises(PyramidTraceValidationError):
    verify_field_overlays(path, trace)
  compile_field_overlays(trace, path)
  fields["moc_water_hammer"]["colorbar"]["max"] *= 2
  with pytest.raises(PyramidTraceValidationError, match="Unknown field slice"):
    read_field_slice(path, fields["moc_water_hammer"], trace=trace)
  altered = json.loads(path.with_suffix(".fields.json").read_text())
  altered["candidates"][C]["busbar_eddy_thermal"]["peak_value"] = 1
  altered.pop("manifest_digest")
  altered["manifest_digest"] = canonical_digest(altered)
  write_json(path.with_suffix(".fields.json"), altered)
  with pytest.raises(PyramidTraceValidationError):
    verify_field_overlays(path, trace)


def test_imposed_flow_is_not_a_network_solution():
  from texsys_datacenter.pex import extract_hydraulic_pex, run_full_loop_pex
  route = {"net_id": "supply", "discipline":"tcs", "connected":True, "waypoints":[[0,0,2],[2,0,2]],
           "dn_mm":100, "mass_flow_kg_s":24.5}
  ref = run_full_loop_pex(routes=[route])
  assert ref["screen_status"] == "pass" and ref["status"] == "indeterminate"
  assert ref["summary"]["conservation_balanced"] is None and ref["hydraulic"][0]["solved_flow_kg_s"] is None
  for missing in ("connected", "dn_mm", "mass_flow_kg_s"):
    assert run_full_loop_pex(routes=[{k:v for k,v in route.items() if k != missing}])["screen_status"] == "indeterminate"
  empty = run_full_loop_pex(routes=[])
  assert empty["status"] == "indeterminate" and empty["summary"]["min_coldplate_chf_margin"] is None
  for key, value in (("mass_flow_kg_s", 0), ("mass_flow_kg_s", float("nan")), ("dn_mm", False), ("dn_mm", -1)):
    with pytest.raises(ValueError):
      run_full_loop_pex(routes=[{**route, key: value}])
  bad = run_full_loop_pex(routes=[{**route,"dn_mm":1}])
  assert bad["status"] == "fail" and bad["hydraulic"][0]["far_end_flow_ratio"] == 0
  assert bad["hydraulic"][0]["inner_diameter_m"] == pytest.approx(0.00094, abs=5.1e-5)
  assert any(d["code"] == "PEX-HEAD-EXHAUSTED" for d in bad["diagnostics"])
  tube = extract_hydraulic_pex(net_id="r",waypoints=[[0,0,2],[0,0,0]],dn_mm=100,mass_flow_kg_s=24.5)
  assert tube.dp_static_kpa == pytest.approx(-2*1024*9.80665/1000)
  assert tube.dp_total_kpa == pytest.approx(tube.dp_friction_kpa+tube.dp_static_kpa)
  velocity = 24.5/1024/(math.pi*0.094**2/4)
  assert tube.joukowsky_dp_kpa == pytest.approx(1024*tube.moc_wave_speed_m_s*velocity/1000)


def test_gravity_and_equal_priority_routes_keep_fixed_ports():
  from dataclasses import replace
  from texsys_datacenter.pnr import BeamAwareRouteRequest, route_beam_aware_3d

  def route(*args):
    return route_beam_aware_3d(requests=args, beams=[])

  r = BeamAwareRouteRequest(net_id="D",discipline="drainage",start_xyz=(0,0,4),end_xyz=(20,0,3.8),
                            nominal_diameter_m=0.1,slope_ratio=0.01)
  ok = route(r)
  assert ok.status == "pass" and ok.routes[0].waypoints_3d == (r.start_xyz, r.end_xyz)
  bad = replace(r, end_xyz=(20,0,3.802))
  assert route(bad).status == "fail" and route(bad).routes[0].waypoints_3d[-1] == bad.end_xyz
  assert route(r, replace(r, net_id="other")).diagnostics[0]["code"] == "GRC-ROUTE-CLEARANCE"
  assert route(replace(r,start_xyz=(0,0,6))).diagnostics[0]["code"] == "GRC-PORT-HEIGHT"
  with pytest.raises(ValueError):
    route()
