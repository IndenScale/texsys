"""End-to-end tests with real project processes and independent immutable inputs."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from texsys.dependencies import lock_project
from texsys.locked_assets import locked_module, locked_package_roots
from texsys.pdk_authoring import inspect_pdk_module
from texsys.project import ProjectError

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "examples/aidc-row-study"


def _run(script, *args, env=None):
  run = subprocess.run([sys.executable, "-B", str(ROOT / "tools" / script), *map(str, args)],
                       capture_output=True, text=True, env=env, check=False, timeout=240)
  assert run.stdout, run.stderr
  return run.returncode, json.loads(run.stdout)


def _project(tmp):
  path = tmp / "row"
  shutil.copytree(PROJECT, path, ignore=shutil.ignore_patterns(".texsys", "build"))
  manifest = path / "texsys.toml"
  manifest.write_text(manifest.read_text().replace("../../packages/", f"{ROOT}/packages/"))
  lock_project(path)
  return path


@pytest.mark.integration
def test_exact_t04_regressions_and_host_shadow(tmp_path):
  host = tmp_path / "host"
  shadow = host / "texsys_datacenter"
  shadow.mkdir(parents=True)
  (shadow / "__init__.py").write_text('raise RuntimeError("host shadow executed")')
  path = tmp_path / "audit.json"
  code, verdict = _run("audit_t04.py", "--output", path,
                       env={**os.environ, "PYTHONPATH": os.pathsep.join((str(host), os.getenv("PYTHONPATH", "")))})
  assert code == 0 and verdict == {"status": "pass", "false_passes": 0, "mismatch": []}
  rows = json.loads(path.read_text())["cases"]
  assert len(rows) == 9 and all(row["ok"] for row in rows)
  assert rows[0]["score_100"] > 0 and all(not row["hard_gate"] for row in rows[1:])
  assert all(row["diagnostic_score_100"] == 0 for row in rows if row["verdict"] == "indeterminate")


@pytest.mark.integration
def test_row_replay_and_eco_invalidation(tmp_path):
  project = _project(tmp_path)
  out = tmp_path / "evidence"
  def run(arg):
    return _run("verify_aidc_row.py", "--project", project, arg, out)
  code, report = run("--output")
  assert code == 1 and report["status"] == "fail"
  assert report["screen"] == {
    "baseline": "pass", "load-only": "fail", "upgrade": "fail", "partial": "fail", "joint": "pass", "missing": "indeterminate",
    "change-1": "fail", "change-2": "fail", "restored": "pass",
  }
  cases = json.loads((out / "report.json").read_text())["cases"]
  for name, case in cases.items():
    assert case["bounds"]["status"] == "pass"
    assert case["status"] != "pass"
    air = json.loads((out / name / "air-input.json").read_text())
    assert air["design_digest"] == case["design_digest"]
    assert not air["executed"] and case["gates"]["air-input"] == "indeterminate"
    assert sum(z["heat_w"] for z in air["zones"]) == pytest.approx(27000 if name == "baseline" else 36000)
    assert "air-input" in case["recomputed"]
    assert (out / name / "strict.json").is_file()
    fault = json.loads((out / name / "faults.json").read_text())
    assert "faults" in case["recomputed"] and "event_reference" in case["recomputed"]
    if name in ("baseline", "joint", "restored"):
      assert len(fault["scenarios"]) == 27 and case["gates"]["event_reference"] == "pass"
      control = json.loads((out / name / "gain-control.json").read_text())
      assert control["original"] == fault["input_digest"] != control["variant"]
      assert control["status"] == control["reference"]["status"] == "pass"
      assert len(control["unchanged_cases"]) == 26 and not control["engineering_release"]
      assert not control["case"]["control_history"]["hunting_at_s"]
    else:
      assert not (out / name / "gain-control.json").exists()
      assert fault["scenarios"] == [] and case["gates"]["event_reference"] == "indeterminate"
      assert "base-verification-not-passed" in fault["reason"]
  for key, prior, affected in (("change-1", "joint", "electrical_network"), ("change-2", "change-1", "hydraulic_network")):
    assert cases[key]["parent_digest"] == cases[prior]["design_digest"]
    assert cases[key]["invalidated_inputs"] == [affected]
    assert affected in cases[key]["changed_results"]
    assert "air-input" in cases[key]["changed_results"]
  assert cases["restored"]["component_digests"] == cases["joint"]["component_digests"]
  assert cases["joint"]["gates"]["reference"] == "pass"
  assert cases["joint"]["gates"]["specialties"] == "indeterminate"
  ref = json.loads((out / "joint/reference.json").read_text())
  assert ref["dc_current_a"] == pytest.approx(4557.10994)
  assert all(r["solved_lpm"] > r["required_lpm"] for r in ref["racks"].values())
  assert run("--verify")[1]["replay"] == "identical"
  assert run("--output")[0] == 2
  (out / "joint/bom.json").write_text("[]")
  assert run("--verify") == (3, {"status": "indeterminate", "replay": "mismatch", "changed": ["joint/bom.json"]})
  source = project / "src/derived-design.json"
  d = json.loads(source.read_text())
  d["electrical_network"]["branches"][0]["ampacity_a"] = 4499
  source.write_text(json.dumps(d))
  code, review = run("--verify")
  assert code == 3 and "joint/screen.json" in review["changed"]
  source.unlink()
  assert run("--verify")[0] == 3


@pytest.mark.parametrize("attack", ["missing-package", "wrong-version", "lock-digest", "package-content", "no-lock"])
def test_lock_corruption_and_absent_packages(tmp_path, attack):
  project = _project(tmp_path)
  manifest, lock = project / "texsys.toml", project / "texsys.lock"
  origin = ROOT / "packages/aidc-vendor-pdk"
  local = tmp_path / origin.name
  shutil.copytree(origin, local, ignore=shutil.ignore_patterns("build", ".texsys", "__pycache__"))
  vendor_manifest = local / "texsys.toml"
  vendor_manifest.write_text(vendor_manifest.read_text().replace("../ocp-pdk", str(ROOT / "packages/ocp-pdk")))
  manifest.write_text(manifest.read_text().replace(str(origin), str(local)))
  lock_project(project)
  assert locked_module(locked_package_roots(project), "@aidc-vendor-pdk/nvidia-gb300-nvl72-rack").is_relative_to(local)
  if attack == "missing-package":
    local.rename(tmp_path / "absent")
  elif attack == "wrong-version":
    f = local / "texsys.toml"
    f.write_text(f.read_text().replace('version = "0.1.0"', 'version = "9.9.9"', 1))
  elif attack == "lock-digest":
    lock.write_text(lock.read_text().replace('digest = "sha256:', 'digest = "sha256:0', 2))
  elif attack == "package-content":
    asset = local / "src/library/modules/nvidia-gb300-nvl72-rack/assets/liberty.json"
    asset.write_text(asset.read_text() + " ")
  else:
    lock.unlink()
  with pytest.raises(ProjectError):
    locked_package_roots(project)


def test_wrong_package_name_cannot_resolve_existing_slug(tmp_path):
  project = _project(tmp_path)
  for ref in ("@sibling/nvidia-gb300-nvl72-rack", "@electrical/nvidia-gb300-nvl72-rack"):
    with pytest.raises(ProjectError):
      inspect_pdk_module(project, ref)
  with pytest.raises(ProjectError):
    locked_module(locked_package_roots(project), "../../packages/aidc-vendor-pdk")


def test_no_ideal_setpoint_is_reported_as_solved_flow():
  from texsys_domain_rc.derived_pipeline import compile_and_verify_derived_design

  doc = json.loads((PROJECT / "src/derived-design.json").read_text())
  pipe = next(p for p in doc["hydraulic_network"]["pipes"] if p["id"] == "BR-POD1")
  pipe.pop("valve")
  pipe.pop("kv_m3_h_bar")
  result = compile_and_verify_derived_design(doc, base_dir=PROJECT, strict_derived=False)
  supply = result["domain_results"]["rack_supply"]["SU1-RK01"]
  assert supply["delivered_lpm"] is None and supply["regulated_estimate_lpm"] == supply["required_lpm"]
  for field in ("coldplates_and_pumps[SU1-RK01].plate_outlet_temp_c", "hotspot_devices[SU1-RK01-GPU].local_fluid_temp_c"):
    assert field not in result["derivation_manifest"]["records"]
  assert supply["outlet_temp_c"] is None
  assert "SU1-RK01" not in result["domain_results"]["frc"]["checks"]["subcooling_npsh"]
  strict = compile_and_verify_derived_design(doc, base_dir=PROJECT)
  assert any(i["reason"] == "missing-terminal-flow" and i["target"] == "SU1-RK01" for i in strict["unresolved"])
  doc.pop("hydraulic_network")
  result = compile_and_verify_derived_design(doc, base_dir=PROJECT, strict_derived=False)
  assert result["status"] == "indeterminate"
  assert result["domain_results"]["hydraulic_network"]["converged"] is False
  assert all(s["regulated_estimate_lpm"] is s["delivered_lpm"] is None
             for s in result["domain_results"]["rack_supply"].values())


@pytest.mark.parametrize("setting,expected,reason", [
  (7.5, "fail", "insufficient-rack-flow"), (10, "pass", None), (13, "fail", "solved-flow-over-limit"),
  (None, "indeterminate", "invalid-valve-binding"),
])
def test_fixed_valve_setting_controls_supply_and_connector_limits(setting, expected, reason):
  from texsys_domain_rc.derived_pipeline import compile_and_verify_derived_design

  doc = json.loads((PROJECT / "src/derived-design.json").read_text())
  pipe = next(p for p in doc["hydraulic_network"]["pipes"] if p["id"] == "BR-POD1")
  pipe["kv_m3_h_bar"] = setting
  result = compile_and_verify_derived_design(doc, base_dir=PROJECT, strict_derived=False)
  assert result["status"] == expected
  if reason:
    assert any(issue.get("reason") == reason for issue in result["unresolved"] + result["violations"])


@pytest.mark.parametrize("defect", ["orphan", "duplicate", "wrong-family", "non-object", "zero", "boolean"])
def test_valve_requires_unique_binding_before_network_solve(defect):
  from texsys_domain_rc.derived_pipeline import compile_and_verify_derived_design

  doc = json.loads((PROJECT / "src/derived-design.json").read_text())
  first, second = [p for p in doc["hydraulic_network"]["pipes"] if p.get("valve")]
  if defect == "orphan":
    first.pop("valve")
  elif defect == "duplicate":
    first["valve"]["id"] = second["valve"]["id"]
  elif defect == "wrong-family":
    first["valve"]["family"] = "rack"
  elif defect == "non-object":
    first["valve"] = True
  else:
    first["kv_m3_h_bar"] = 0 if defect == "zero" else True
  result = compile_and_verify_derived_design(doc, base_dir=PROJECT, strict_derived=False)
  assert result["status"] == "indeterminate"
  issues = [i for i in result["unresolved"] if i.get("rule") == "FRC-VALVE-001"]
  assert {i["target"] for i in issues} == ({"BR-POD1", "BR-POD2"} if defect == "duplicate" else {"BR-POD1"})
  assert all(i["reason"] == "invalid-valve-binding" for i in issues)
  assert result["domain_results"]["hydraulic_network"]["execution"] == "not-run"
  assert all(s["delivered_lpm"] is None for s in result["domain_results"]["rack_supply"].values())


def test_rack_terminal_flow_requires_unique_distribution_and_keeps_demand_separate():
  from texsys_domain_rc.derived_pipeline import compile_and_verify_derived_design

  doc = json.loads((PROJECT / "src/derived-design.json").read_text())
  result = compile_and_verify_derived_design(doc, base_dir=PROJECT, strict_derived=False)
  assert result["status"] == "pass"
  check = result["domain_results"]["frc"]["checks"]
  mf = check["branch_couplers"]["SU1-RK01-MANIFOLD"]
  assert mf["branch_flow_basis"] == "required-at-design-delta-t"
  s = result["domain_results"]["rack_supply"]["SU1-RK01"]
  assert s["delivered_lpm"] > s["required_lpm"]
  assert s["mean_delivered_branch_flow_lpm"] == pytest.approx(s["delivered_lpm"] / 24)
  assert mf["required_branch_flow_lpm"] == pytest.approx(s["required_lpm"] / 24, abs=0.00005)
  assert s["individual_branch_flows_lpm"] is None
  assert s["outlet_temp_c"] == pytest.approx(33 + 162 * 60 / (s["delivered_lpm"] * 1.015 * 3.92), abs=0.00051)
  assert check["subcooling_npsh"]["SU1-RK01"]["npsh_a_m"] is None
  assert not any(k.endswith(".pump_suction_abs_kpa") for k in result["derivation_manifest"]["records"])
  doc["racks"][1]["hydraulic_pipe_id"] = "BR-POD1"
  result = compile_and_verify_derived_design(doc, base_dir=PROJECT, strict_derived=False)
  assert result["status"] == "indeterminate"
  assert {i["target"] for i in result["unresolved"] if i["reason"] == "ambiguous-rack-flow"} == {"SU1-RK01", "SU1-RK02"}
  assert all(s["available_lpm"] is s["delivered_lpm"] is None for s in result["domain_results"]["rack_supply"].values())


def test_pump_inlet_and_rating_are_not_defaults():
  from texsys_domain_rc.network_solvers import solve_hydraulic_network

  nodes = [{"id": k, "kind": "fixed-head", "pressure_kpa": v} for k, v in (("low", 5), ("suction", 100), ("out", 150))]
  pipes = [{"id": "line", "from_node": "out", "to_node": "low", "length_m": 80, "diameter_mm": 50}]
  pump = {"id": "P", "from_node": "suction", "to_node": "out", "shutoff_head_m": 20, "curve_c_m_per_m3s2": 100000}
  fluid = {"density_kg_m3": 1000, "atm_pressure_kpa": 99}
  def solve():
    return solve_hydraulic_network(nodes, pipes, [pump], fluid)["pumps"]["P"]
  assert solve()["suction_abs_kpa"] == 199
  assert solve()["npsh_margin_m"] is solve()["npsh_required_m"] is solve()["npsh_available_m"] is None
  fluid["vapor_pressure_kpa"] = 4
  assert solve()["npsh_margin_m"] is None
  pump["npsh_required_m"] = 3
  assert solve()["npsh_margin_m"] == pytest.approx(195 / 9.80665 - 3, abs=0.00051)
  pump["npsh_required_m"] = 21
  assert solve()["npsh_margin_m"] < 0


@pytest.mark.parametrize("air,uncertainty,reason", [
  (23, 1, None), (30, 1, "cfd-evidence-required-on-margin-boundary"),
  (15, 1, "cfd-evidence-required-on-margin-boundary"), (23, None, "missing-inlet-uncertainty"),
])
def test_declarative_cfd_cannot_clear_either_edge_of_inlet_band(air, uncertainty, reason):
  from texsys_domain_rc.trc_thermal_envelope import trc_thermal_envelope_study

  doc = json.loads((ROOT / "examples/aidc-6domain-signoff/src/trc-study.json").read_text())
  zone = doc["thermal_zones"][0]
  zone.update(it_inlet_air_c=air, plume_recirculation_rise_c=1, inlet_uncertainty_c=uncertainty, cfd_surface_field_attached=True)
  doc["energy_boundaries"] = []
  result = trc_thermal_envelope_study(doc)
  if reason:
    assert result["status"] == "indeterminate"
    assert any(i["reason"] == reason and i["target"] == zone["id"] for i in result["unresolved"])
  else:
    assert result["status"] == "pass"


def test_zero_bore_and_empty_network_excluded():
  from texsys_domain_rc.network_solvers import solve_hydraulic_network

  net = json.loads((PROJECT / "src/derived-design.json").read_text())["hydraulic_network"]
  with pytest.raises(ValueError, match="nonempty"):
    solve_hydraulic_network([], [])
  for param in ("diameter_mm", "kv_m3_h_bar"):
    pipes = [dict(p) for p in net["pipes"]]
    pipes[0][param] = 0
    with pytest.raises(ValueError):
      solve_hydraulic_network(net["nodes"], pipes)


def test_family_inverse_and_conflicting_pump_cells():
  from texsys.pdk import load_pdk_module
  from texsys_datacenter.cosim import pump_basis_issue

  refs = json.loads((PROJECT / "src/derived-design.json").read_text())["pdk_refs"]
  roots = locked_package_roots(PROJECT)
  rack, cdu = (load_pdk_module(locked_module(roots, refs[role])).liberty for role in ("rack", "cdu"))
  def point(target):
    return rack.invert_increasing_output("load_fraction", "total_power_kw", target, {"tcs_supply_c": 33})
  assert point(135)["outputs"]["total_power_kw"]["value"] == pytest.approx(135)
  assert point(180)["reason"] == "output-outside-table"
  for temp, reason in ((18, None), (26, "dual-pump-uncertainty-crosses-limit"), (34, "dual-pump-envelope-conflict")):
    value = cdu.evaluate({"load_fraction": 1, "fws_supply_c": temp})
    assert pump_basis_issue(cdu, value) == reason


def test_single_cut_and_independent_thermal_clock(monkeypatch):
  monkeypatch.syspath_prepend(str(ROOT))
  from tools import row_review
  from texsys_domain_rc.derived_pipeline import compile_and_verify_derived_design
  from texsys_domain_rc.network_solvers import solve_hydraulic_network
  from texsys_datacenter.row_faults import run_row_faults

  trial = vars(row_review)
  design = json.loads((PROJECT / "src/derived-design.json").read_text())
  verification = compile_and_verify_derived_design(design, base_dir=PROJECT, strict_derived=False)
  results = trial["single_outages"](design, verification, solve_hydraulic_network)
  assert results["status"] == "fail"
  cuts = results["cuts"]
  assert set(cuts) == {"SST-1", "DC-BUS-1", "XDU-01", "HDR-N", "HDR-S", "TIE-NS", "BR-POD1", "BR-POD2"}
  assert cuts["SST-1"]["lost_loads_kw"] == cuts["DC-BUS-1"]["lost_loads_kw"] == {"POD1-DC": 3600}
  assert cuts["XDU-01"]["remaining_cdus"] == []
  assert cuts["HDR-N"]["reverse_flow"] == ["TIE-NS"]
  for pipe in ("HDR-N", "HDR-S", "TIE-NS"):
    assert cuts[pipe]["status"] == "pass" and min(cuts[pipe]["margin_lpm"].values()) > 5
  assert cuts["BR-POD1"]["affected_racks"] == ["SU1-RK01"]
  assert cuts["BR-POD2"]["affected_racks"] == ["SU1-RK02"]
  spec = json.loads((PROJECT / "src/faults.json").read_text())
  faults = run_row_faults(design, verification, spec, hydraulic_solver=solve_hydraulic_network)
  check = trial["check_events"](faults, design, verification, spec)
  assert check["status"] == "pass" and len(check["cases"]) == 27, check.get("reason")
  for rack in check["cases"]["cdu-trip"]["racks"].values():
    assert rack["first_sample_s"] == 16
    assert rack["continuous_threshold_s"] == pytest.approx(15.86645, abs=1e-5)
    assert rack["independent_recovery_sample_s"] == 71
  faults["scenarios"][1]["by_rack"]["SU1-RK01"]["at_s"] -= 1
  assert trial["check_events"](faults, design, verification, spec)["status"] == "error"
  assert trial["check_events"]({"scenarios": []})["status"] == "indeterminate"
  design["hydraulic_network"]["pipes"][0]["length_m"] += 1
  assert trial["single_outages"](design, verification, solve_hydraulic_network)["reason"] == "stale-network"


@pytest.mark.integration
def test_real_decision_source_overload_waiver_and_rehashed_cache(tmp_path):
  out = tmp_path / "audit.json"
  rc, result = _run("audit_decision_inputs.py", "--output", out)
  assert rc == 0 and result == {"status": "pass", "mismatched": []}
  data = json.loads(out.read_text())
  rows = data["cases"]
  assert len(rows) == 10 and not data["engineering_release"]
  assert rows["normal"]["score"] > 0 and rows["missing"]["status"] == "indeterminate"
  assert rows["stale-solution"]["score"] == 0 and not rows["stale-solution"]["hard_gate"]
  assert rows["stale-solution"]["warnings"][0]["rule"] == "VALUATION-STALE-INPUT"
  assert rows["waiver"]["verdict"] == rows["changed-cache"]["verdict"] == "fail"
  assert rows["changed-cache"]["original"] == rows["changed-cache"]["replayed"] != rows["changed-cache"]["tamper"]


def test_wetted_identity_is_distinct_from_compatibility_and_general_bom(monkeypatch):
  from copy import deepcopy
  from dataclasses import replace
  from texsys.pdk import load_pdk_module
  from texsys_domain_rc.derived_pipeline import review_wetted_material
  monkeypatch.syspath_prepend(str(ROOT))
  from tools.aidc_families import assess_assembly
  from tools.row_review import check_wetted_sources

  design, assembly = [json.loads((PROJECT / "src" / f).read_text()) for f in ("derived-design.json", "assembly.json")]
  roots = locked_package_roots(PROJECT)
  selection = assess_assembly(design, roots, assembly)
  water = check_wetted_sources(design, assembly, selection, roots)
  assert water["status"] == water["compatibility"] == "indeterminate"
  assert {k: p["value"] for k, p in water["parts"].items() if p["status"] == "pass"} == {
    "coldplate": "C11000-Copper", "filter": "SS316L", "hose": "Peroxide-EPDM", "primary": "SS304",
    "rejector": "C12200-Copper",
  }
  assert {k for k, p in water["parts"].items() if p["status"] == "indeterminate"} == {
    "cdu", "pump", "valve", "coupler", "manifold",
  }
  selected = next(row for row in selection["bom"] if row["role"] == "coldplate")
  ref = selected["ref"]
  model = load_pdk_module(locked_module(roots, ref))
  record = selected["wetted_source"]
  for key, alternate in (("source_digest", "sha256:test"), ("asset", "assets/visual.usda"), ("value", "SS304"),
                         ("producer", "compatibility-default"), ("producer", "design-input:explicit-override"),
                         ("version", "999"), ("state", "uncalibrated-reference"), ("manufacturing_tolerance", 0)):
    fault = review_wetted_material("coldplate", ref, model, {**record, key: alternate})
    assert fault["status"] == "fail" and fault["violations"][0]["target"] == "coldplate.wetted_material"
  missing = dict(record)
  del missing["value"]
  assert review_wetted_material("coldplate", ref, model, missing)["status"] == "indeterminate"
  simulation = deepcopy(model.simulation)
  metrics, = [t["metrics"] for t in simulation["tiers"].values() if "wetted_material" in (t.get("metrics") or {})]
  metrics["wetted_material"] = "SS316L"
  different = review_wetted_material("coldplate", ref, replace(model, simulation=simulation), record)
  assert different["violations"][0]["reason"] == "conflicting-simulation-material"
  selected["materials"].remove(record["value"])
  assert check_wetted_sources(design, assembly, selection, roots)["status"] == "fail"
  selection["bom"].append(deepcopy(selected))
  assert check_wetted_sources(design, assembly, selection, roots)["parts"]["coldplate"]["reason"] == "ambiguous-or-substituted-part"
