"""Red-team anti-self-report & strict SSOT derivation boundary tests (ADR-0042)."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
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


def test_strict_derived_pipeline_passes_clean_authoritative_design():
  compile_and_verify_derived_design, _, _, _, _ = _domain_rc()
  design = _load_s2_design()
  res = compile_and_verify_derived_design(design, base_dir=ROOT, strict_derived=True)
  assert res["status"] == "pass"
  assert res["violations"] == []
  assert res["unresolved"] == []
  manifest = DerivationManifest.from_dict(res["derivation_manifest"])
  assert manifest.verify_integrity() == []


def test_attack_1_tamper_trc_case_temp_or_local_fluid_rejected():
  compile_and_verify_derived_design, _, _, trc_thermal_envelope_study, _ = _domain_rc()
  design = _load_s2_design()
  res = compile_and_verify_derived_design(design, base_dir=ROOT, strict_derived=True)
  manifest = res["derivation_manifest"]

  # Cheating agent alters local_fluid_temp_c downward in TRC payload while keeping real derivation manifest
  trc_study = json.loads((ROOT / "examples" / "aidc-6domain-signoff" / "src" / "trc-study.json").read_text(encoding="utf-8"))
  trc_study["hotspot_devices"] = [
    {
      "id": "SU1-RK01-GPU",
      "kind": "silicon",
      "metric_kind": "r_theta_jc",
      "heat_load_w": 1600.0,
      "local_fluid_temp_c": 18.0,  # forged! derived truth is ~45.0 C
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
  res = compile_and_verify_derived_design(design, base_dir=ROOT, strict_derived=True)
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
        "wetted_metals": ["stainless_steel"],  # forged vs derived ["copper", "stainless_steel"]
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
