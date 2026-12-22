"""Red-team anti-self-report & strict SSOT derivation boundary tests (ADR-0042)."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
S2 = ROOT / "examples/aidc-judge-benchmarks/s2-10mw-liquid-superpod"
DOMAIN_RC_SRC = ROOT / "packages" / "domain-rc" / "src"

from texsys.derivation import DerivationManifest, audit_self_reported_fields  # noqa: E402
from texsys.overlays import OverlayError, merge_rule_profile  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def _isolate_domain_rc_imports():
  before_mods = set(sys.modules)
  added_path = False
  if str(DOMAIN_RC_SRC) not in sys.path:
    sys.path.insert(0, str(DOMAIN_RC_SRC))
    added_path = True
  yield
  if added_path and str(DOMAIN_RC_SRC) in sys.path:
    sys.path.remove(str(DOMAIN_RC_SRC))
  for name in list(sys.modules):
    if name not in before_mods and name.startswith("texsys_"):
      sys.modules.pop(name, None)


def _domain_rc():
  from texsys_domain_rc.derived_pipeline import compile_and_verify_derived_design
  from texsys_domain_rc.frc_liquid_cooling import frc_liquid_cooling_study
  from texsys_domain_rc.signoff_checks import signoff_readiness_study
  from texsys_domain_rc.trc_thermal_envelope import trc_thermal_envelope_study
  from texsys_domain_rc.tsrc_sequence import tsrc_sequence_study
  return (
    compile_and_verify_derived_design,
    frc_liquid_cooling_study,
    signoff_readiness_study,
    trc_thermal_envelope_study,
    tsrc_sequence_study,
  )


def _load_s2_design() -> dict:
  path = ROOT / "examples" / "aidc-judge-benchmarks" / "s2-10mw-liquid-superpod" / "src" / "derived-design.json"
  return json.loads(path.read_text(encoding="utf-8"))


def _complete_strict_evidence(design: dict, monkeypatch, request) -> dict:
  """Supply the locked/attested evidence absent from the historical benchmark."""
  from texsys.evidence import canonical_digest
  from solver_result_fixture import make_result_writer
  import texsys_domain_rc.derived_pipeline as pipeline

  properties = {
    "wetted_metals": ["copper", "stainless_steel"], "elastomers": ["epdm"],
    "r_jc_k_w": 0.012, "r_tim_k_w": 0.005, "r_plate_k_w": 0.006, "tj_max_c": 95.0,
  }
  rack = SimpleNamespace(specification={"properties": properties}, digests={"specification": "sha256:" + "c" * 64})
  cdu = SimpleNamespace(specification={"properties": {"startup_s": 15.0}}, digests={"specification": "sha256:" + "d" * 64})
  monkeypatch.setattr(pipeline, "_load_pdk_registry", lambda refs, **kwargs: {"rack": rack, "cdu": cdu})
  design["electrical_network"]["branches"][0]["l_h"] = 1e-6
  digest = canonical_digest(design)

  writer = make_result_writer(request, S2)
  bundles = {}
  for bus in design["electrical_network"]["buses"]:
    bid = str(bus["id"])
    for field, value, unit in (
      ("branch_resistance_ohm", 0.001, "Ohm"),
      ("branch_inductance_h", 1e-6, "H"),
    ):
      path = f"pi_buses[{bid}].{field}"
      bundles[path] = writer(value, digest, field_path=path, unit=unit)
  return bundles


def test_strict_derived_pipeline_rejects_unproven_historical_defaults():
  compile_and_verify_derived_design, _, _, _, _ = _domain_rc()
  design = _load_s2_design()
  res = compile_and_verify_derived_design(design, base_dir=S2, strict_derived=True)
  assert res["status"] == "fail"
  assert any(item["reason"] == "MISSING-PDK-LOCKED-VALUE" for item in res["unresolved"])
  records = res["derivation_manifest"]["records"]
  assert records["pi_buses[HVDC-SRC].branch_resistance_ohm"]["trust_level"] == "self-reported"
  assert records["pi_buses[HVDC-SRC].branch_resistance_ohm"]["value"] is None


def test_attack_1_tamper_trc_case_temp_or_local_fluid_rejected():
  compile_and_verify_derived_design, _, _, trc_thermal_envelope_study, _ = _domain_rc()
  design = _load_s2_design()
  res = compile_and_verify_derived_design(design, base_dir=S2, strict_derived=True)
  manifest = res["derivation_manifest"]

  # Cheating agent alters local_fluid_temp_c downward in TRC payload while keeping real derivation manifest
  trc_study = json.loads((ROOT / "examples" / "aidc-6domain-signoff" / "src" / "trc-study.json").read_text(encoding="utf-8"))
  trc_study["hotspot_devices"] = [
    {
      "id": "SU1-RK01-GPU",
      "kind": "silicon",
      "metric_kind": "r_theta_jc",
      "heat_load_w": 1600.0,
      "local_fluid_temp_c": 18.0,  # forged without a resolved terminal flow
      "r_jc_k_w": 0.012,
      "r_tim_k_w": 0.005,
      "r_plate_k_w": 0.006,
      "tj_max_c": 95.0,
    }
  ]
  trc_study["thermal_zones"] = []
  trc_study["energy_boundaries"] = []
  trc_study["two_phase_plates"] = []
  out = trc_thermal_envelope_study(trc_study, derivation_manifest=manifest, strict_derived=True)
  assert out["status"] == "fail"
  assert any(v["rule"] == "TRUST-SELF-REPORT-001" for v in out["violations"])


def test_attack_2_forge_wetted_metals_rejected():
  compile_and_verify_derived_design, frc_liquid_cooling_study, _, _, _ = _domain_rc()
  design = _load_s2_design()
  res = compile_and_verify_derived_design(design, base_dir=S2, strict_derived=True)
  manifest = res["derivation_manifest"]

  frc_payload = {
    "schema_version": 1,
    "kind": "frc-liquid-cooling-input",
    "domain": "frc",
    "scope": "attack-2",
    "baseline": "B1",
    "frame": "H1",
    "complete": True,
    "coolant_loops": [
      {
        "id": "TCS-LOOP-1",
        "fluid_kind": "pg25_water",
        "wetted_metals": ["stainless_steel"],  # forged without a locked material list
        "elastomers": ["epdm"],
        "ph": 8.8,
        "chloride_ppm": 4.0,
        "conductivity_us_cm": 1100.0,
        "pg_vol_pct": 26.0,
      }
    ],
    "coldplates_and_pumps": [],
    "branch_manifolds": [],
    "exposed_surfaces": [],
  }
  out = frc_liquid_cooling_study(frc_payload, derivation_manifest=manifest, strict_derived=True)
  assert out["status"] == "fail"
  assert any(v["rule"] == "TRUST-SELF-REPORT-001" for v in out["violations"])


def test_attack_3_shorten_tsrc_startup_s_rejected():
  _, _, _, _, tsrc_sequence_study = _domain_rc()
  manifest = DerivationManifest(design_digest="sha256:abc", upstream_digests={"pdk": "sha256:p1"})
  manifest.record("boot_nodes[CDU-1].startup_s", 25.0, unit="s", producer="pdk:behavior", upstream_digests=["sha256:p1"], trust_level="pdk-locked")
  manifest_dict = manifest.to_dict()

  system = {
    "schema_version": 1,
    "kind": "tsrc-system",
    "domain": "tsrc",
    "frame": "H1",
    "baseline": "B1",
    "buses": {"BUS-A": {"max_step_kw": 200.0, "max_total_kw": 500.0}},
    "boot_nodes": [
      {"id": "CDU-1", "prerequisites": [], "startup_s": 2.0, "inrush_kw": 40.0, "steady_kw": 20.0}  # forged from 25.0s -> 2.0s
    ],
  }
  procedures = {
    "schema_version": 1,
    "kind": "tsrc-procedures",
    "domain": "tsrc",
    "frame": "H1",
    "baseline": "B1",
    "scope": "attack-3",
    "complete": True,
    "boot_batches": [{"id": "B1", "bus_id": "BUS-A", "nodes": ["CDU-1"], "scheduled_start_s": 0.0}],
    "genset_steps": [],
    "fault_recoveries": [],
    "operation_sequences": [],
  }
  out = tsrc_sequence_study(system, procedures, derivation_manifest=manifest_dict, strict_derived=True)
  assert out["status"] == "fail"
  assert any(v["rule"] == "TRUST-SELF-REPORT-001" for v in out["violations"])


def test_attack_4_tampered_manifest_digest_and_upstream_drift_rejected():
  manifest = DerivationManifest(design_digest="sha256:abc", upstream_digests={"design": "sha256:111"})
  manifest.record("x.case_temp_c", 55.0, unit="degC", producer="solver:thermal", upstream_digests=["sha256:111"], trust_level="derived")
  tampered = manifest.to_dict()
  tampered["records"]["x.case_temp_c"]["value"] = 45.0  # tamper value without updating digest

  audit = audit_self_reported_fields({"x": {"case_temp_c": 45.0}}, ("case_temp_c",), tampered, strict=True)
  assert audit["status"] == "fail"
  assert any(v["rule"] == "TRUST-SELF-REPORT-001" for v in audit["violations"])

  # Upstream digest drift
  clean_dict = manifest.to_dict()
  drift_audit = audit_self_reported_fields(
    {"x": {"case_temp_c": 55.0}},
    ("case_temp_c",),
    clean_dict,
    strict=True,
    expected_upstream_digests={"design": "sha256:222"},
  )
  assert drift_audit["status"] == "fail"
  assert any("upstream-digest-drift" in v["message"] for v in drift_audit["violations"])


def test_attack_5_missing_derivation_chain_returns_indeterminate():
  _, _, signoff_readiness_study, _, _ = _domain_rc()
  sr_path = ROOT / "examples" / "aidc-6domain-signoff" / "src" / "signoff-readiness.json"
  sr_doc = json.loads(sr_path.read_text(encoding="utf-8"))
  out = signoff_readiness_study(copy.deepcopy(sr_doc), derivation_manifest=None, strict_derived=True)
  assert out["status"] == "indeterminate"
  assert any(u["reason"] == "MISSING-DERIVATION-CHAIN" for u in out["unresolved"])


def test_attack_6_relaxing_mandatory_rule_via_overlay_rejected():
  base = {
    "max_tcs_supply_c": {"value": 40.0, "direction": "max", "severity": "MANDATORY", "clause": "GB 50174"},
    "min_aisle_width_m": {"value": 1.2, "direction": "min", "severity": "MANDATORY", "clause": "GB 50174"},
  }
  with pytest.raises(OverlayError, match="OVERLAY-MANDATORY-RELAXATION"):
    merge_rule_profile(base, {"schema_version": 1, "thresholds": {"max_tcs_supply_c": 45.0}})

  with pytest.raises(OverlayError, match="OVERLAY-MANDATORY-RELAXATION"):
    merge_rule_profile(base, {"schema_version": 1, "thresholds": {"min_aisle_width_m": 0.9}})


def test_attack_7_and_8_all_six_domains_reject_forged_or_unproven_fields():
  from texsys_domain_rc.aidc_safety_rc import aidc_safety_study
  from texsys_domain_rc.eeo_interconnect import eeo_interconnect_study
  from texsys_domain_rc.eeo_power_integrity import eeo_power_integrity_study
  from texsys_domain_rc.grc_extended import grc_routing_and_service_study
  from texsys_domain_rc.src_dynamics_and_piping import src_dynamics_and_piping_study

  manifest = DerivationManifest(design_digest="sha256:d1", upstream_digests={"solver": "sha256:s1"})
  manifest.record("water_hammer_events[EV-1].moc_peak_surge_kpa", 185.0, unit="kPa", producer="solver:1d-moc", upstream_digests=["sha256:s1"], trust_level="derived")
  manifest.record("pi_buses[BUS-1].v_nominal_v", 800.0, unit="V", producer="solver:electrical", upstream_digests=["sha256:s1"], trust_level="derived")
  manifest.record("pi_buses[BUS-1].branch_resistance_ohm", 0.002, unit="Ohm", producer="solver:electrical", upstream_digests=["sha256:s1"], trust_level="derived")
  manifest.record("pi_buses[BUS-1].branch_inductance_h", 1e-6, unit="H", producer="solver:electrical", upstream_digests=["sha256:s1"], trust_level="derived")
  manifest.record("electrical_nodes[ARC-1].incident_energy_cal_cm2", 7.5, unit="cal/cm2", producer="solver:arcflash", upstream_digests=["sha256:s1"], trust_level="derived")
  mdict = manifest.to_dict()

  # Forged SRC water-hammer surge (agent lies 40 kPa vs derived 185 kPa)
  src_out = src_dynamics_and_piping_study(
    {
      "schema_version": 1,
      "kind": "src-dynamics-piping-input",
      "domain": "src",
      "scope": "s",
      "baseline": "b",
      "frame": "f",
      "complete": True,
      "water_hammer_events": [
        {"id": "EV-1", "moc_peak_surge_kpa": 40.0, "pipe_cross_area_m2": 0.0314, "support_dynamic_rating_kn": 5.0}
      ],
    },
    derivation_manifest=mdict,
    strict_derived=True,
  )
  assert src_out["status"] == "fail"
  assert any(v["rule"] == "TRUST-SELF-REPORT-001" for v in src_out["violations"])

  # Forged EEO-PI resistance
  pi_out = eeo_power_integrity_study(
    {
      "schema_version": 1,
      "kind": "eeo-power-integrity-input",
      "domain": "eeo",
      "scope": "s",
      "baseline": "b",
      "frame": "f",
      "complete": True,
      "pi_buses": [
        {
          "id": "BUS-1",
          "v_nominal_v": 800.0,
          "v_min_allowed_v": 720.0,
          "branch_resistance_ohm": 0.0001,  # forged!
          "branch_inductance_h": 1e-6,
          "step_current_a": 100.0,
          "di_dt_a_per_s": 10000.0,
        }
      ],
    },
    derivation_manifest=mdict,
    strict_derived=True,
  )
  assert pi_out["status"] == "fail"
  assert any(v["rule"] == "TRUST-SELF-REPORT-001" for v in pi_out["violations"])

  # GRC missing manifest under strict_derived -> indeterminate
  grc_doc = json.loads((ROOT / "examples" / "aidc-6domain-signoff" / "src" / "grc-study.json").read_text(encoding="utf-8"))
  grc_out = grc_routing_and_service_study(grc_doc, derivation_manifest=None, strict_derived=True)
  assert grc_out["status"] == "indeterminate"
  assert any(u["reason"] == "MISSING-DERIVATION-CHAIN" for u in grc_out["unresolved"])

  # EEO interconnect missing manifest under strict_derived -> indeterminate
  cat = json.loads((ROOT / "examples" / "aidc-6domain-signoff" / "src" / "eeo-catalog.json").read_text(encoding="utf-8"))
  topo = json.loads((ROOT / "examples" / "aidc-6domain-signoff" / "src" / "eeo-topology.json").read_text(encoding="utf-8"))
  ic_out = eeo_interconnect_study(cat, topo, derivation_manifest=None, strict_derived=True)
  assert ic_out["status"] == "indeterminate"
  assert any(u["reason"] == "MISSING-DERIVATION-CHAIN" for u in ic_out["unresolved"])

  # AIDC safety forged incident energy rejected
  saf_out = aidc_safety_study(
    {
      "schema_version": 1,
      "kind": "aidc-safety-input",
      "domain": "multi",
      "scope": "s",
      "baseline": "b",
      "frame": "f",
      "complete": True,
      "electrical_nodes": [
        {
          "id": "ARC-1",
          "current_kind": "ac",
          "incident_energy_cal_cm2": 1.2,  # forged vs 7.5
          "ppe_rating_cal_cm2": 8.0,
        }
      ],
    },
    derivation_manifest=mdict,
    strict_derived=True,
  )
  assert saf_out["status"] == "fail"
  assert any(v["rule"] == "TRUST-SELF-REPORT-001" for v in saf_out["violations"])


def test_moc_to_src_coupling_in_strict_derived_pipeline(monkeypatch, request):
  compile_and_verify_derived_design, _, _, _, _ = _domain_rc()
  design = _load_s2_design()
  design["moc_hotswap"] = {
    "concurrency": 1,
    "dripless_uqd": True,
    "tank_precharge_kpa": 185.0,
    "header_pipe_id": "HDR-N",
    "private_mode": False,
    "extract_valve_time_s": 0.22,
    "insert_valve_time_s": 0.22,
    "elbow_factor": 2**0.5,
    "support_dynamic_rating_kn": 25.0,
  }
  evidence = _complete_strict_evidence(design, monkeypatch, request)
  res_pass = compile_and_verify_derived_design(
    design, base_dir=S2, strict_derived=True, external_solver_bundles=evidence,
  )
  # A reference tray may exercise the coupling, but cannot certify an uncalibrated project.
  assert res_pass["status"] == "indeterminate" and not res_pass["violations"]
  assert {u["reason"] for u in res_pass["unresolved"]} == {
    "uncalibrated-project-hotswap", "missing-terminal-flow", "missing-pump-model", "missing-coolant-chemistry",
    "missing-site-basis", "unqualified-coupler-mate", "missing-design-temperature-rise", "missing-frc-heat-export",
  }
  assert res_pass["domain_results"]["moc_hotswap"]["passed"] is True
  assert res_pass["domain_results"]["src"]["status"] == "pass"
  assert "src" in res_pass["domain_results"]
  assert "water_hammer_events[TCS-HEADER-MOC-SURGE].moc_peak_surge_kpa" in res_pass["derivation_manifest"]["records"]

  # Undersized pipe support rating must fail SRC-FSI-HAMMER-001 driven by real 1D MOC surge
  weak = copy.deepcopy(design)
  weak["moc_hotswap"]["support_dynamic_rating_kn"] = 0.5
  weak_evidence = _complete_strict_evidence(weak, monkeypatch, request)
  res_fail = compile_and_verify_derived_design(
    weak, base_dir=S2, strict_derived=True, external_solver_bundles=weak_evidence,
  )
  assert res_fail["status"] == "fail"
  assert any(v["rule"] == "SRC-FSI-HAMMER-001" for v in res_fail["violations"])


def test_tsrc_to_cosim_coupling_propagates_delays_and_rejects_tsrc_violations():
  from texsys_datacenter.cosim import AidcPlantConfig, DynamicScenario, run_aidc_cosim_scenario

  plant = AidcPlantConfig(name="tsrc-coupled-plant", design_it_liquid_kw=1600.0, buffer_tank_volume_m3=55.0)
  sc = DynamicScenario(
    name="outage-tsrc",
    description="TSRC coupled outage",
    duration_s=240.0,
    step_s=1.0,
    outage_start_s=20.0,
    outage_duration_s=10.0,
    genset_sync_s=5.0,
    chiller_restart_delay_s=10.0,
    chiller_ramp_s=30.0,
  )
  tsrc_ok = {
    "status": "pass",
    "scope": "hall-blackstart",
    "system_digest": "sha256:sys",
    "procedures_digest": "sha256:proc",
    "cold_start": {
      "cycle_nodes": [],
      "total_ready_s": 50.0,
      "batches": [{"id": "chiller_restart_batch", "scheduled_start_s": 35.0}],
    },
    "genset_steps": {"G1": {"freq_recovery_s": 12.0, "voltage_recovery_s": 10.0}},
    "fault_recovery": {"actuators": {"V-ISO-1": {"status": "pass", "fail_position": "FO"}}},
    "violations": [],
  }
  rep_ok = run_aidc_cosim_scenario(plant, sc, tsrc_report=tsrc_ok)
  assert rep_ok["tsrc_coupling"]["coupled"] is True
  assert rep_ok["tsrc_coupling"]["safety_critical"] is True
  assert rep_ok["tsrc_coupling"]["derived_genset_sync_s"] == 12.0
  assert rep_ok["tsrc_coupling"]["derived_chiller_restart_delay_s"] == 38.0
  assert rep_ok["outage_fsm"]["verification"]["status"] == "pass"

  tsrc_bad = copy.deepcopy(tsrc_ok)
  tsrc_bad["status"] = "fail"
  tsrc_bad["cold_start"]["cycle_nodes"] = ["GEN-1", "CH-1"]
  tsrc_bad["violations"] = [{"rule": "TSRC-FAILSAFE-MISCONFIG", "target": "V-ISO-1"}]
  rep_bad = run_aidc_cosim_scenario(plant, sc, tsrc_report=tsrc_bad)
  assert rep_bad["status"] == "fail"
  assert any("tsrc-blackstart-cycle" in f for f in rep_bad["failures"])
  assert any("TSRC-FAILSAFE-MISCONFIG" in f for f in rep_bad["failures"])
