"""Cross-check active FMEA regressions against the registered engineering claims."""

from __future__ import annotations

from copy import deepcopy
import json
import math
from pathlib import Path
import runpy
import subprocess

import pytest

from texsys.evidence import canonical_digest, file_digest

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools/audit_invariants.py"
AUDIT = runpy.run_path(str(TOOL))


@pytest.fixture(scope="module")
def evidence(tmp_path_factory):
  output = tmp_path_factory.mktemp("fmea") / "audit.json"
  run = subprocess.run(
    ["uv", "run", "--locked", str(TOOL), "--output", str(output)],
    cwd=ROOT, text=True, capture_output=True, timeout=900,
  )
  assert run.returncode == 3, (run.stdout, run.stderr)
  report = json.loads(output.read_text(encoding="utf-8"))
  digest = report.pop("digest")
  assert digest == canonical_digest(report) == json.loads(run.stdout)["digest"]
  return report


def _probe(evidence, rule):
  probe, = [p for project in evidence["projects"] for p in project["probes"] if p["rule"] == rule]
  return probe


@pytest.mark.slow
@pytest.mark.integration
def test_locked_regressions_do_not_promote_unexecuted_rules_or_project_signoff(evidence):
  assert evidence["status"] == "indeterminate"
  assert evidence["errors"] == [] and not evidence["orphaned_probes"]
  assert evidence["invariant_count"] == 35
  assert evidence["registry"] == file_digest(AUDIT["REGISTRY"])
  projects = {g["project"]: g for g in evidence["projects"]}
  assert set(projects) == {
    "colossus2-aidc-industrial", "aidc-6domain-signoff", "aidc-row-study", "steel-hall-simready-shell",
    "aidc-container-iso40", "datacenter-reference-design", "datacenter-hybrid-unit",
  }
  assert evidence["total_probes"] == evidence["verified_probes"] >= 126
  assert evidence["total_rule_ids"] == evidence["verified_rule_ids"] + len(evidence["unexecuted"])
  assert all(row["not_run_reason"] for row in evidence["records"] if row["verification"] == "not-run")
  for name, project in projects.items():
    assert project["evidence_class"] == "synthetic-regression"
    assert project["runtime"]["status"] == "ready"
    assert project["sources"]["texsys.lock"] == file_digest(ROOT / "examples" / name / "texsys.lock")
    for probe in project["probes"]:
      cases = probe["runs"]
      assert {key: case["result"]["status"] for key, case in cases.items()} == {
        "normal": "pass", "fault": "fail", "missing": "indeterminate",
      }
      assert canonical_digest(probe["normal_input"]) == cases["normal"]["input_digest"]
      assert len({case["input_digest"] for case in cases.values()}) == 3
      assert all(case["matches"] for case in cases.values())
      assert any(item["rule"] == probe["rule"] and item.get("target", item.get("domain")) == probe["target"]
                 for item in cases["fault"]["result"]["violations"])
  rows = evidence["records"]
  assert all(row["lines"] and row["sha256"] == file_digest(ROOT / row["path"]) for row in rows)
  assert set(evidence["unexecuted"]) == {
    r["key"] for r in rows if r["kind"] == "rule" and r["verification"] == "not-run"
  }
  assert evidence["unexecuted"] == ["THM-L3-CFD-HOTSPOT-001"]
  claim = _probe(evidence, "TRUST-PDK-LOCK-001")["normal_input"]
  assert claim["value"] == "C11000-Copper" and claim["state"] == "calibrated-reference"
  assert claim["source_digest"] == file_digest(ROOT / "packages/hvac-equipment/src/library/modules" /
                                               "therm-microchannel-coldplate/assets/specification.json")
  for rule in ("TRUST-PDK-LOCK-001", "TRUST-COMPATIBILITY-DEFAULT-001", "TRUST-EXPLICIT-OVERRIDE-001",
               "TRUST-SIMREADY-UNCALIBRATED-001", "MISSING-DERIVATION-CHAIN"):
    trial = _probe(evidence, rule)
    assert trial["normal_input"] == claim
    assert trial["runs"]["fault"]["result"]["violations"][0]["target"] == "coldplate.wetted_material"
    assert trial["runs"]["missing"]["result"]["unresolved"][0]["reason"] == "missing-material-evidence"
  assert _probe(evidence, "JUDGE-SOURCE-AUTHORITY-001")["target"] == "src/derived-design.json"
  assert not evidence["unexecuted_fields"]
  assert all(row["verification"] == "pass" for row in rows if row["severity"] == "S4")
  trial = _probe(evidence, "TRUST-EXTERNAL-ATTESTATION-001")
  original = trial["normal_input"]["source"]
  assert original["field_path"] == "pi_buses[HVDC-SRC].branch_resistance_ohm"
  assert original["value"] == 0.001 and original["unit"] == "Ohm"
  assert original["converged"] is True and original["residual"] < 1e-6
  assert trial["runs"]["fault"]["result"]["source_digest"] == trial["runs"]["normal"]["result"]["source_digest"]
  for rule in ("HALL-IFC-001", "CNT-IFC-001"):
    trial = _probe(evidence, rule)
    cases = trial["runs"]
    ok, bad, missing = [cases[k]["result"] for k in ("normal", "fault", "missing")]
    assert ok["verified_members"] == bad["entity_count"] == ok["entity_count"]
    assert ok["verified_members"] - bad["verified_members"] == 1
    assert ok["schedule_digest"] == bad["schedule_digest"] and ok["artifact_digest"] != bad["artifact_digest"]
    assert ok["express_valid"] is bad["express_valid"] is True
    assert missing["express_valid"] is None
    mismatch, = bad["violations"]
    assert mismatch["member"] == trial["normal_input"]["trial"]["member"]
    assert mismatch["observed_bounds_m"][-1] - mismatch["expected_bounds_m"][-1] == pytest.approx(0.02)
  trial = _probe(evidence, "HALL-SIMREADY-001")
  good, bad, absent = [trial["runs"][k]["result"] for k in ("normal", "fault", "missing")]
  assert good["aif_compliant"] is bad["aif_compliant"] is True
  assert good["artifact_digest"] != bad["artifact_digest"] and good["schedule_digest"] == bad["schedule_digest"]
  assert bad["violations"][0]["member"] == trial["normal_input"]["trial"]["member"]
  assert absent["unresolved"][0]["layer"] == trial["normal_input"]["trial"]["missing_layer"]
  for code, expected, gap, deficit in (("PWR", 1.3, 1.3, -0.7), ("THM", 7.5, 1.5, -1.5)):
    trial = _probe(evidence, f"{code}-TOLERANCE-001")
    for case, run in trial["runs"].items():
      result = run["result"]
      checks = result["checks"]["geometry_and_tolerances"]["tolerances"]
      instance, = [x for x in checks if x["origin"] == "instance"]
      assert instance["id"] == trial["target"]
      family, = [x for x in checks if x["origin"] == "family" and x["chain_id"] == instance["chain_id"]]
      assert family["worst_case_margin_mm"] == pytest.approx(expected)
      if case == "missing":
        assert instance["status"] == "indeterminate" and "compensation" in instance["reason"]
      else:
        assert instance["compensation_margin_plus_mm"] == pytest.approx(expected if case == "normal" else deficit)
        assert instance["gap_lower_margin_mm"] == pytest.approx(gap)
  b = _probe(evidence, "BREP-PROVENANCE-MISMATCH")["runs"]
  counts = [b[c]["result"]["domain_results"]["geometry_3d"]["primitive_count"] for c in ("normal", "fault", "missing")]
  assert counts[1] == counts[2] == counts[0] - 1
  basis = _probe(evidence, "AIDC_LATERAL_BEARING")["normal_input"]
  normal = _probe(evidence, "AIDC_LATERAL_BEARING")["runs"]["normal"]["result"]
  for label in ("low", "high"):
    assert normal["bounds"][label]["resultants"] == pytest.approx(
      [basis[f"normal_{label}_kn"], *basis["first_moments_kn_m"]], abs=1e-6)
  assert normal["sliding"] == pytest.approx(math.hypot(*basis["shear_kn"]) /
                                           (basis["normal_low_kn"] * basis["soil_friction_coefficient"]))
  contact = _probe(evidence, "AIDC_LATERAL_CONTACT")["runs"]["fault"]["result"]
  assert contact["bounds"]["low"]["state"] == "overturned"
  egress = _probe(evidence, "EGR-SHARED-CAPACITY-001")["runs"]
  assert egress["normal"]["result"]["assigned_by_exit"] == {"East": 248, "West": 0}
  assert egress["fault"]["result"]["link_assigned"]["Discharge-East"] == 180
  assert egress["fault"]["result"]["unassigned"] == 68
  assert _probe(evidence, "FRC-MOC-SURGE-001")["runs"]["missing"]["result"]["domain_results"]["moc_hotswap"]["execution"] == "not-run"
  assert all(row["verification"] == "pass" for row in rows if row["invariant"].startswith("INV-FIR-"))
  assert {row["key"] for row in rows if row["invariant"] == "INV-FIR-004"} == {
    "LGT-SPD-RATING", "LGT-SPD-DECOUPLE", "LGT-SPD-UP-MARGIN",
  }
  assert {row["key"] for row in rows if row["invariant"] == "INV-FIR-005"} == {
    "GND-GRID-RG", "GND-TOUCH-VOLTAGE", "GND-STEP-VOLTAGE",
  }
  for rule, section in (("PWR-L3-LORENTZ-001", "l3_em_thermal_fem"),
                        ("THM-L3-THERMAL-STRESS-001", "l3_coldplate_fem")):
    cases = _probe(evidence, rule)["runs"]
    for case in ("normal", "fault"):
      fem = cases[case]["result"]["checks"][section]
      assert len(fem["mesh_study"]) >= 3
      assert all(grid["relative_residuals"] and grid["mesh_elements"] for grid in fem["mesh_study"])
    assert cases["missing"]["result"]["checks"][section]["status"] == "indeterminate"
  shell = _probe(evidence, "CNT-STRUCT-PYNITE-001")["runs"]["normal"]["result"]
  basis = shell["structural_pynite"]["lift_basis"]
  assert (basis["factor"], basis["legacy_factor"]) == (1.5, 1.25)
  assert 2 * 12.192 * basis["rail_load_n_m"] == pytest.approx(1.5 * 9.81 * shell["mass_summary"]["gross_mass_kg"])
  _ground_resistance_voltage_and_spd_independent_arithmetic(evidence)
  _recovery_time_and_physical_risk_domains_stay_distinct(evidence)
  _refuse_cross_binding_missing_literal_and_stale_solver(evidence)


def _ground_resistance_voltage_and_spd_independent_arithmetic(evidence):
  # The simplified model uses nearest-integer mesh counts, not a spacing limit.
  grid = _probe(evidence, "GND-GRID-RG")["runs"]
  area = 182 * 517
  length = 19 * 517 + 53 * 182 + 120 * 3.5
  shape = 1 / length + (1 + 1 / (1 + 0.85 * math.sqrt(20 / area))) / math.sqrt(20 * area)
  for case, resistivity in (("normal", 65), ("fault", 400)):
    metrics = grid[case]["result"]["metrics"]
    assert metrics["total_buried_length_m"] == length
    assert metrics["grid_resistance_ohm"] == pytest.approx(shape * resistivity, abs=0.000005)
    assert metrics["gpr_v"] == pytest.approx(4500 * shape * resistivity, abs=0.005)
  touch = _probe(evidence, "GND-TOUCH-VOLTAGE")["runs"]["fault"]["result"]["metrics"]
  assert touch["calculated_mesh_voltage_v"] > touch["allowable_touch_voltage_v"]
  assert touch["calculated_step_voltage_v"] < touch["allowable_step_voltage_v"]
  step = _probe(evidence, "GND-STEP-VOLTAGE")["runs"]["fault"]["result"]["metrics"]
  assert step["calculated_step_voltage_v"] > step["allowable_step_voltage_v"]
  for case, up in (("normal", 0.8), ("fault", 1.8)):
    spd = _probe(evidence, "LGT-SPD-UP-MARGIN")["runs"][case]["result"]["metrics"]["stages"][-1]
    assert spd["up_eff_kv"] == pytest.approx(up + 0.3)
    assert spd["allowable_up_kv"] == pytest.approx(0.8 * 1.5)
  pair = _probe(evidence, "LGT-SPD-DECOUPLE")["runs"]["fault"]["result"]["metrics"]["interstage_links"][0]
  assert pair["effective_inductance_uh"] == 1 < pair["required_min_inductance_uh"]


def _recovery_time_and_physical_risk_domains_stay_distinct(evidence):
  runs = _probe(evidence, "TSRC-RECOVERY-GAP")["runs"]
  for key, hold in (("normal", 120), ("fault", 40)):
    case = runs[key]["result"]["fault_recovery"]["cases"]["BATT-RIDE-THROUGH"]
    assert case == {"hold_up_s": hold, "required_s": 2 + 12 + 30 + 35 + 10}
  for rule, target in (("EEO-SRLG-VIOLATION", "test-pair"), ("EEO-RAIL-SHARED-TRAY", "test-rails")):
    probe = _probe(evidence, rule)
    assert probe["target"] == target
    assert [v["rule"] for v in probe["runs"]["fault"]["result"]["violations"]] == [rule]


def _refuse_cross_binding_missing_literal_and_stale_solver(evidence):
  registry = json.loads(AUDIT["REGISTRY"].read_text(encoding="utf-8"))
  item = next(i for i in registry["invariants"] if i["id"] == "INV-FIR-004")
  item["solver_mapping"]["module"] = "texsys_domain_rc.eeo_power_integrity"
  mismatched = AUDIT["locate"]({"invariants": [item]})
  assert all(not r["lines"] for r in mismatched)
  probe = _probe(evidence, "LGT-SPD-DECOUPLE")
  result = AUDIT["_coverage"](mismatched, [probe])
  assert result["status"] == "fail" and result["orphaned_probes"] == [probe["rule"]]
  rows = deepcopy([r for r in evidence["records"] if r["key"] == probe["rule"]])
  result = AUDIT["_coverage"](rows, [{**probe, "solver_digest": "bad-digest"}])
  assert result["status"] == "fail" and result["errors"][0]["verification"] == "fail"
  assert result["verified_probes"] == 0
  failed = deepcopy(probe)
  failed["matches"] = False
  failed["runs"]["normal"]["result"]["status"] = "error"
  result = AUDIT["_coverage"](rows, [failed])
  assert result["status"] == "error" and result["execution_errors"][0]["case"] == "normal"
  room = next(p for g in evidence["projects"] for p in g["probes"] if p["invariant"] == "INV-FIR-001")
  rows = deepcopy([r for r in evidence["records"] if r["key"] == room["rule"]])
  AUDIT["_coverage"](rows, [room])
  assert {row["invariant"]: row["verification"] for row in rows} == {"INV-FIR-001": "pass", "INV-FIR-002": "not-run"}


@pytest.mark.parametrize("defect", ["rule", "target", "message", "reason", "unchanged"])
def test_any_rejection_cannot_substitute_for_a_matching_counterexample(defect):
  probe = AUDIT["Probe"]("LGT-SPD-RATING", "i_imp_ka", 10, "T1", "missing-rating", message_contains="LPL")

  def fake(sample):
    if not sample:
      reason = "other" if defect == "reason" else probe.missing_reason
      return {"status": "indeterminate", "unresolved": [{"target": "T1", "reason": reason}]}
    if sample["i_imp_ka"] == 25:
      return {"status": "pass", "violations": []}
    item = {"target": "T1", "rule": probe.rule, "message": "below LPL minimum"}
    item[defect] = "unrelated"
    return {"status": "fail", "violations": [item]}

  sample = {"i_imp_ka": 10 if defect == "unchanged" else 25}
  assert not AUDIT["_run_probe"](sample, fake, probe)["matches"]


def _six_study(file):
  path = ROOT / "examples/aidc-6domain-signoff/src" / file
  return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("key", ["shi", "max_shi"])
def test_recirculation_cannot_disappear_on_an_incomplete_input(key):
  from texsys_domain_rc.frc_liquid_cooling import frc_liquid_cooling_study
  from texsys_domain_rc.trc_thermal_envelope import trc_thermal_envelope_study

  fluid = frc_liquid_cooling_study(_six_study("frc-study.json"))
  data = _six_study("trc-study.json")
  target = data["thermal_zones"][0]
  normal = trc_thermal_envelope_study(data, fluid)
  assert normal["status"] == "pass"
  target["shi"] = 0.3
  fault = trc_thermal_envelope_study(data, fluid)
  assert fault["status"] == "fail"
  assert any(v["rule"] == "TRC-RECIRC-ROM-001" and v["target"] == target["id"] for v in fault["violations"])
  target.pop(key)
  missing = trc_thermal_envelope_study(data, fluid)
  assert missing["status"] == "indeterminate"
  assert any(v["reason"] == "missing-recirculation-basis" and v["target"] == target["id"] and v["fields"] == [key]
             for v in missing["unresolved"])
  assert len({s["input_digest"] for s in (normal, fault, missing)}) == 3


def test_interlock_rejects_bad_initial_state_missing_forbidden_predicate_and_unknown_state():
  from texsys_domain_rc.tsrc_sequence import tsrc_sequence_study

  system = _six_study("tsrc-system.json")
  procedure = _six_study("tsrc-procedures.json")
  assert tsrc_sequence_study(system, procedure)["status"] == "pass"
  sequence = procedure["op_sequences"][0]
  sequence["initial_state"]["loto_engaged"] = True
  fault = tsrc_sequence_study(system, procedure)
  assert fault["status"] == "fail"
  assert any(v["rule"] == "TSRC-OPS-UNSAFE-STATE" and v["target"] == sequence["id"] + ":initial_state"
             and v["forbidden_id"] == "UNSAFE-LOTO" for v in fault["violations"])
  del sequence["initial_state"]["loto_engaged"]
  missing = tsrc_sequence_study(system, procedure)
  assert missing["status"] == "indeterminate"
  assert missing["unresolved"][0]["reason"] == "missing-operation-state"
  sequence["initial_state"]["loto_engaged"] = False
  for criteria in (None, [], [{"id": "safety", "match": {}}]):
    system["forbidden_states"] = criteria
    missing = tsrc_sequence_study(system, procedure)
    assert missing["status"] == "indeterminate"
    assert missing["unresolved"][0]["reason"] in {"missing-forbidden-states", "invalid-forbidden-state"}


def test_prescribed_corner_casting_loads_and_material_cannot_be_invented():
  from texsys_structure.seismic_nvh_fem import evaluate_seismic_nvh_suite, run_corner_casting_l3_fem

  path = ROOT / "examples/colossus2-aidc-industrial/src/seismic_nvh.study.json"
  study = json.loads(path.read_text(encoding="utf-8"))
  cfg = study["corner_casting_l3_fem"]
  for key in ("lifting_load_kn", "lateral_load_kn", "youngs_modulus_gpa", "poissons_ratio",
              "yield_strength_mpa", "min_safety_factor", "maxh_m"):
    incomplete = cfg.copy()
    del incomplete[key]
    result = run_corner_casting_l3_fem(incomplete)
    assert result["status"] == "indeterminate"
    assert any(d["field"] == key and d["code"] == "MISSING_INPUT" for d in result["diagnostics"])
  skipped = evaluate_seismic_nvh_suite(study, run_l3_fem=False)
  assert skipped["status"] == "indeterminate"
  assert any(d["field"] == "corner_casting_l3_fem" and d["code"] == "NOT_EXECUTED" for d in skipped["diagnostics"])


def test_missing_custom_equipment_and_unidentified_preset_block_geometry_and_mass(tmp_path):
  from texsys_structure.container_shell_simready import evaluate_container_shell

  spec = json.loads((ROOT / "examples/aidc-container-iso40/src/container.spec.json").read_text(encoding="utf-8"))
  (tmp_path / "src").mkdir()
  path = tmp_path / "src/container.spec.json"
  for key, value in (("preset", "unknown"), ("fire_rating_hours", None), ("stack_tiers", -1)):
    invalid = deepcopy(spec)
    invalid["shell"][key] = value
    path.write_text(json.dumps(invalid))
    result = evaluate_container_shell(tmp_path)
    assert result["status"] == "indeterminate" and "structural_pynite" not in result
    assert result["unresolved"][0]["field"] == "shell." + key
  spec["fitout"]["extra_equipment"] = [{"id": "MISSING-MASS", "origin_m": [1, 1, 1], "size_m": [1, 1, 1]}]
  path.write_text(json.dumps(spec))
  result = evaluate_container_shell(tmp_path)
  assert result["status"] == "indeterminate" and "mass_summary" not in result
  assert result["unresolved"][0]["target"] == "MISSING-MASS"
