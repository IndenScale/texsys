"""ADR-0042 trust-boundary tests for derived materials, solver evidence and signoff."""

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


@pytest.fixture(scope="module", autouse=True)
def _domain_rc_path():
  added = str(DOMAIN_RC_SRC) not in sys.path
  if added:
    sys.path.insert(0, str(DOMAIN_RC_SRC))
  yield
  if added:
    sys.path.remove(str(DOMAIN_RC_SRC))


def _design() -> dict:
  path = ROOT / "examples" / "aidc-judge-benchmarks" / "s2-10mw-liquid-superpod" / "src" / "derived-design.json"
  return json.loads(path.read_text(encoding="utf-8"))


def _compile():
  from texsys_domain_rc.derived_pipeline import compile_and_verify_derived_design
  return compile_and_verify_derived_design


@pytest.fixture
def attestation_writer(request):
  from solver_result_fixture import make_result_writer
  return make_result_writer(request, S2)


def test_strict_legacy_material_override_is_rejected_and_source_retained() -> None:
  design = _design()
  design["pdk_wetted_metals_override"] = ["titanium"]
  result = _compile()(design, base_dir=S2, strict_derived=True)

  assert result["status"] == "fail"
  assert any(item["rule"] == "TRUST-PDK-LOCK-001" and item["source"].endswith("legacy-pdk_wetted_metals_override")
             for item in result["violations"])
  records = result["derivation_manifest"]["records"]
  assert records["design_input_overrides.pdk_wetted_metals"]["value"] == ["titanium"]
  assert records["design_input_overrides.pdk_wetted_metals"]["trust_level"] == "self-reported"
  assert records["coolant_loops[TCS-LOOP-1].wetted_metals"]["value"] == []
  assert any(i["reason"] == "MISSING-PDK-LOCKED-VALUE" and i["target"] == "pdk_wetted_metals" for i in result["unresolved"])


def test_strict_explicit_material_override_is_rejected_without_using_its_value() -> None:
  design = _design()
  design["design_input_overrides"] = {
    "pdk_wetted_metals": {"value": ["titanium"], "source": "project:material-selection"}
  }
  result = _compile()(design, base_dir=S2, strict_derived=True)

  assert result["status"] == "fail"
  assert any(item["rule"] == "TRUST-PDK-LOCK-001" and item["target"] == "pdk_wetted_metals"
             for item in result["violations"])
  records = result["derivation_manifest"]["records"]
  assert records["design_input_overrides.pdk_wetted_metals"]["value"] == ["titanium"]
  assert records["coolant_loops[TCS-LOOP-1].wetted_metals"]["value"] == []
  assert any(i["reason"] == "MISSING-PDK-LOCKED-VALUE" and i["target"] == "pdk_wetted_metals" for i in result["unresolved"])


def test_non_strict_explicit_material_override_is_supported_but_never_pdk_locked() -> None:
  design = _design()
  design["design_input_overrides"] = {
    "pdk_wetted_metals": {"value": ["titanium"], "source": "project:material-selection"}
  }
  result = _compile()(design, base_dir=S2, strict_derived=False)

  assert result["status"] == "pass"
  records = result["derivation_manifest"]["records"]
  assert records["coolant_loops[TCS-LOOP-1].wetted_metals"]["value"] == ["titanium"]
  assert records["coolant_loops[TCS-LOOP-1].wetted_metals"]["trust_level"] == "self-reported"
  assert records["coolant_loops[TCS-LOOP-1].wetted_metals"]["producer"] == "design-input:compatibility-material"
  assert any(item["rule"] == "TRUST-EXPLICIT-OVERRIDE-001" and item["target"] == "pdk_wetted_metals"
             for item in result["policy_warnings"])


def test_strict_design_impedance_is_not_mislabeled_as_solver_output() -> None:
  design = _design()
  result = _compile()(design, base_dir=S2, strict_derived=True)
  records = result["derivation_manifest"]["records"]

  missing = records["pi_buses[HVDC-SRC].branch_resistance_ohm"]
  assert missing["value"] is None
  assert missing["trust_level"] == "self-reported"
  assert missing["producer"] == "unresolved:electrical-network"
  assert any(item["reason"] == "MISSING-DERIVATION-CHAIN" and "HVDC-SRC" in item["target"]
             for item in result["unresolved"])
  assert result["domain_results"]["eeo_power_integrity"]["status"] == "indeterminate"

  compatible = _compile()(design, base_dir=S2, strict_derived=False)
  legacy = compatible["derivation_manifest"]["records"]
  assert legacy["pi_buses[HVDC-SRC].branch_resistance_ohm"]["value"] == 0.002
  assert legacy["pi_buses[HVDC-SRC].branch_resistance_ohm"]["trust_level"] == "self-reported"
  assert legacy["pi_buses[HVDC-SRC].branch_resistance_ohm"]["producer"] == "design-input:electrical-network"
  assert any(item["rule"] == "TRUST-COMPATIBILITY-INPUT-001"
             for item in compatible["policy_warnings"])


def test_external_solver_attestation_is_a_legal_strict_path_and_drift_is_rejected(attestation_writer) -> None:
  _attestation = attestation_writer
  from texsys.evidence import canonical_digest

  compile_design = _compile()
  design = _design()
  design["electrical_network"]["branches"][0]["l_h"] = 1e-6
  digest = canonical_digest(design)
  bundles = {
    "pi_buses[HVDC-SRC].branch_resistance_ohm": _attestation(0.001, digest),
    "pi_buses[HVDC-SRC].branch_inductance_h": _attestation(
      1e-6, digest, field_path="pi_buses[HVDC-SRC].branch_inductance_h", unit="H",
    ),
  }
  result = compile_design(design, base_dir=S2, strict_derived=True, external_solver_bundles=bundles)
  records = result["derivation_manifest"]["records"]
  assert records["pi_buses[HVDC-SRC].branch_resistance_ohm"]["trust_level"] == "external-solver-attested"
  assert "external/bus-impedance.json" in records["pi_buses[HVDC-SRC].branch_resistance_ohm"]["producer"]

  bundles["pi_buses[HVDC-SRC].branch_resistance_ohm"] = _attestation(0.001, "sha256:" + "b" * 64)
  drifted = compile_design(design, base_dir=S2, strict_derived=True, external_solver_bundles=bundles)
  assert any(item["rule"] == "TRUST-EXTERNAL-ATTESTATION-001" and "input_digest" in item["message"]
             for item in drifted["violations"])

  tampered = copy.deepcopy(bundles)
  tampered["pi_buses[HVDC-SRC].branch_resistance_ohm"]["value"] = 0.002
  rejected = compile_design(design, base_dir=S2, strict_derived=True, external_solver_bundles=tampered)
  assert any(item["rule"] == "TRUST-EXTERNAL-ATTESTATION-001" and "value_digest" in item["message"]
             for item in rejected["violations"])
  assert rejected["derivation_manifest"]["records"]["pi_buses[HVDC-SRC].branch_resistance_ohm"][
    "trust_level"
  ] == "self-reported"
  assert rejected["derivation_manifest"]["records"]["pi_buses[HVDC-SRC].branch_resistance_ohm"]["value"] == 0.002
  assert rejected["domain_results"]["eeo_power_integrity"]["status"] == "indeterminate"


def test_malformed_external_solver_attestation_is_rejected_without_crashing() -> None:
  design = _design()
  design["electrical_network"]["branches"][0]["l_h"] = 1e-6
  result = _compile()(
    design,
    base_dir=S2,
    strict_derived=True,
    external_solver_bundles={"pi_buses[HVDC-SRC].branch_resistance_ohm": "not-an-object"},
  )

  assert any(item["rule"] == "TRUST-EXTERNAL-ATTESTATION-001" and "must be an object" in item["message"]
             for item in result["violations"])
  assert result["domain_results"]["eeo_power_integrity"]["status"] == "indeterminate"


def test_signoff_readiness_uses_strict_audit_instead_of_fixed_compatibility_mode() -> None:
  design = _design()
  signoff_path = ROOT / "examples" / "aidc-6domain-signoff" / "src" / "signoff-readiness.json"
  design["signoff_readiness"] = json.loads(signoff_path.read_text(encoding="utf-8"))

  strict = _compile()(design, base_dir=S2, strict_derived=True)
  assert strict["domain_results"]["signoff_readiness"]["status"] in {"fail", "indeterminate"}
  assert any(item["reason"] == "MISSING-DERIVATION-CHAIN"
             for item in strict["domain_results"]["signoff_readiness"]["unresolved"])

  compatible = _compile()(design, base_dir=S2, strict_derived=False)
  assert compatible["domain_results"]["signoff_readiness"]["status"] == "pass"


def test_external_solver_attestation_rejects_negative_residual_and_unbound_source(attestation_writer) -> None:
  _attestation = attestation_writer
  from texsys.derivation import external_solver_attestation_record
  from texsys.evidence import canonical_digest

  digest = canonical_digest({"design": "input"})
  attestation = _attestation(0.001, digest, residual=-1.0)
  with pytest.raises(ValueError, match="outside"):
    external_solver_attestation_record(
      "pi_buses[HVDC-SRC].branch_resistance_ohm", 0.001, attestation,
      expected_input_digest=digest, unit="Ohm", base_dir=S2,
    )

  attestation = _attestation(0.001, digest)
  attestation["source_digest"] = "sha256:" + "f" * 64
  with pytest.raises(ValueError, match="source_digest"):
    external_solver_attestation_record(
      "pi_buses[HVDC-SRC].branch_resistance_ohm", 0.001, attestation,
      expected_input_digest=digest, unit="Ohm", base_dir=S2,
    )


def test_missing_pdk_thermal_values_never_become_pdk_locked(monkeypatch) -> None:
  import texsys_domain_rc.derived_pipeline as pipeline

  rack = SimpleNamespace(specification={"properties": {}}, digests={"specification": "sha256:" + "c" * 64})
  monkeypatch.setattr(pipeline, "_load_pdk_registry", lambda refs, **kwargs: {"rack": rack})
  result = pipeline.compile_and_verify_derived_design(_design(), base_dir=S2, strict_derived=True)
  records = result["derivation_manifest"]["records"]
  assert records["hotspot_devices[SU1-RK01-GPU].r_jc_k_w"]["trust_level"] == "self-reported"
  assert records["hotspot_devices[SU1-RK01-GPU].r_jc_k_w"]["value"] is None
  assert any(item["reason"] == "MISSING-PDK-LOCKED-VALUE" and item["target"] == "r_jc_k_w"
             for item in result["unresolved"])


def test_chiller_startup_design_input_is_never_pdk_locked(monkeypatch) -> None:
  import texsys_domain_rc.derived_pipeline as pipeline

  design = _design()
  design["tsrc_design"] = {
    "system": {"boot_nodes": [{"id": "CHILLER-1"}, {"id": "CDU-1"}]},
    "procedures": {}, "chiller_startup_s": 35.0,
  }
  monkeypatch.setattr(pipeline, "tsrc_sequence_study", lambda *args, **kwargs: {"status": "pass"})
  result = pipeline.compile_and_verify_derived_design(design, base_dir=S2, strict_derived=True)
  records = result["derivation_manifest"]["records"]
  assert records["boot_nodes[CHILLER-1].startup_s"]["trust_level"] == "self-reported"
  assert records["boot_nodes[CHILLER-1].startup_s"]["producer"] == "design-input:tsrc"


def test_attested_source_bus_does_not_certify_unmeasured_hydraulics(monkeypatch, attestation_writer) -> None:
  _attestation = attestation_writer
  from texsys.evidence import canonical_digest
  import texsys_domain_rc.derived_pipeline as pipeline

  properties = {
    "wetted_metals": ["copper", "stainless_steel"],
    "elastomers": ["epdm"],
    "r_jc_k_w": 0.012,
    "r_tim_k_w": 0.005,
    "r_plate_k_w": 0.006,
    "tj_max_c": 95.0,
    "startup_s": 15.0,
  }
  rack = SimpleNamespace(specification={"properties": properties}, digests={"specification": "sha256:" + "c" * 64})
  cdu = SimpleNamespace(specification={"properties": {"startup_s": 15.0}}, digests={"specification": "sha256:" + "d" * 64})
  monkeypatch.setattr(pipeline, "_load_pdk_registry", lambda refs, **kwargs: {"rack": rack, "cdu": cdu})

  design = _design()
  design["electrical_network"]["branches"][0]["l_h"] = 1e-6
  digest = canonical_digest(design)
  bundles = {}
  for bus in design["electrical_network"]["buses"]:
    bid = str(bus["id"])
    for field, value, unit in (
      ("branch_resistance_ohm", 0.001, "Ohm"),
      ("branch_inductance_h", 1e-6, "H"),
    ):
      path = f"pi_buses[{bid}].{field}"
      bundles[path] = _attestation(value, digest, field_path=path, unit=unit)
  result = pipeline.compile_and_verify_derived_design(
    design, base_dir=S2, strict_derived=True, external_solver_bundles=bundles,
  )
  assert result["status"] == "indeterminate" and not result["violations"], result["violations"]
  assert {"missing-terminal-flow", "missing-pump-model", "missing-coolant-chemistry", "missing-site-basis",
          "unqualified-coupler-mate", "missing-design-temperature-rise", "missing-frc-heat-export"} == {i["reason"] for i in result["unresolved"]}
  assert result["domain_results"]["eeo_power_integrity"]["status"] == "pass"


@pytest.mark.parametrize("change", [
  "claim", "wrong-contents", "host", "traversal", "symlink", "unit", "solver_version", "project_digest",
  "lock_digest", "residual", "field_path", "input_digest", "duplicate", "missing-source", "missing-version",
])
def test_external_result_must_bind_real_project_bytes(change, attestation_writer):
  from texsys.derivation import external_solver_value_digest
  from texsys.evidence import canonical_digest, file_digest, write_json
  from texsys_domain_rc.derived_pipeline import review_attestation

  digest = canonical_digest(_design())
  field = "pi_buses[HVDC-SRC].branch_resistance_ohm"
  envelope = attestation_writer(0.001, digest)
  path = S2 / envelope["source_path"]
  data = json.loads(path.read_text())
  original = review_attestation(field, "Ohm", digest, envelope, S2)
  assert original["status"] == "pass" and original["record"]["value"] == 0.001
  if change == "claim":
    envelope["value"] = 0.002
    envelope["value_digest"] = external_solver_value_digest(field, 0.002, "Ohm")
  elif change in {"wrong-contents", "host", "traversal", "symlink"}:
    source = "src/derived-design.json"
    if change == "symlink":
      link = path.with_name("linked.json")
      link.symlink_to(path)
      source = link.relative_to(S2).as_posix()
    elif change == "host":
      source = str(path.resolve())
    elif change == "traversal":
      source = "build/../" + envelope["source_path"]
    envelope.update(source=source, source_path=source, source_digest=file_digest(S2 / source))
  elif change == "missing-source":
    path.unlink()
  else:
    if change == "duplicate":
      path.write_text('{"value":0.5,' + path.read_text()[1:])
    else:
      if change == "missing-version":
        data.pop("solver_version")
      else:
        data[change] = 0.0 if change == "residual" else "different"
      write_json(path, data)
    envelope["source_digest"] = file_digest(path)
  failed = review_attestation(field, "Ohm", digest, envelope, S2)
  assert failed["record"] is None
  if change.startswith("missing"):
    assert failed["status"] == "indeterminate" and failed["unresolved"][0]["reason"] == "missing-external-solver-source"
  else:
    assert failed["status"] == "fail" and failed["violations"][0]["target"] == field


def test_missing_external_startup_does_not_execute_with_design_default(attestation_writer):
  from texsys.evidence import canonical_digest
  design = _design()
  design["tsrc_design"] = {"system": {"boot_nodes": [{"id": "CHILLER-1"}]}, "procedures": {}, "chiller_startup_s": 35.}
  field = "boot_nodes[CHILLER-1].startup_s"
  envelope = attestation_writer(30., canonical_digest(design), field_path=field, unit="s")
  (S2 / envelope["source_path"]).unlink()
  result = _compile()(design, base_dir=S2, strict_derived=True, external_solver_bundles={field: envelope})
  assert result["domain_results"]["tsrc"]["execution"] == "not-run"
  assert result["derivation_manifest"]["records"][field]["value"] is None
  assert any(row.get("target") == field and row["reason"] == "missing-external-solver-source"
             for row in result["unresolved"])
