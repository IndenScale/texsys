"""Domain-neutral strict Single-Source-of-Truth (SSOT) derivation manifest and anti-self-report audit."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import re
from typing import Any

from texsys.evidence import canonical_digest

DERIVATION_SCHEMA_VERSION = 1
VALID_TRUST_LEVELS = frozenset({"pdk-locked", "derived", "external-solver-attested", "self-reported"})
TRUSTED_DERIVATION_LEVELS = frozenset({"pdk-locked", "derived", "external-solver-attested"})
_NUMERIC_TOL = 1e-9


@dataclass(frozen=True)
class DerivationRecord:
  """Provenance record binding a derived observable to its producer and upstream SHA-256 digests."""

  field_path: str
  value: Any
  unit: str
  producer: str
  upstream_digests: tuple[str, ...]
  trust_level: str

  def __post_init__(self) -> None:
    if not self.field_path.strip():
      raise ValueError("DerivationRecord.field_path must be non-empty.")
    if self.trust_level not in VALID_TRUST_LEVELS:
      raise ValueError(f"Unsupported trust_level: {self.trust_level!r}")

  def as_dict(self) -> dict[str, Any]:
    return {
      "field_path": self.field_path,
      "value": self.value,
      "unit": self.unit,
      "producer": self.producer,
      "upstream_digests": list(self.upstream_digests),
      "trust_level": self.trust_level,
    }

  @classmethod
  def from_dict(cls, raw: dict[str, Any]) -> DerivationRecord:
    if not isinstance(raw, dict):
      raise ValueError("DerivationRecord entry must be an object.")
    upstream = raw.get("upstream_digests") or ()
    return cls(
      field_path=str(raw["field_path"]),
      value=raw.get("value"),
      unit=str(raw.get("unit") or ""),
      producer=str(raw.get("producer") or ""),
      upstream_digests=tuple(str(item) for item in upstream),
      trust_level=str(raw.get("trust_level") or "self-reported"),
    )


def external_solver_value_digest(field_path: str, value: Any, unit: str = "") -> str:
  return canonical_digest({"field_path": field_path, "value": value, "unit": unit})


class MissingSolverEvidence(ValueError):
  """Required bytes are unavailable. The result cannot be admitted or disproved."""


def _unique_fields(pairs):
  data = {}
  for key, value in pairs:
    if key in data:
      raise ValueError(f"duplicate result key: {key}")
    data[key] = value
  return data


def _read_solver_file(base: Path, relative: str) -> tuple[bytes, str]:
  ref = Path(relative)
  if ref.is_absolute() or ".." in ref.parts or ref.as_posix() != relative or not ref.parts:
    raise ValueError("external solver source_path must be a canonical project-relative file")
  path = base / ref
  if path.resolve() != path:
    raise ValueError("external solver source_path must not use symlinks")
  if not path.is_file():
    raise MissingSolverEvidence(f"external solver record is unavailable: {relative}")
  try:
    contents = path.read_bytes()
  except OSError as error:
    raise MissingSolverEvidence(f"cannot read external solver record: {relative}") from error
  return contents, "sha256:" + hashlib.sha256(contents).hexdigest()


def external_solver_attestation_record(
  field_path: str,
  value: Any,
  attestation: dict[str, Any],
  *,
  expected_input_digest: str,
  unit: str = "",
  max_residual: float = 1e-6,
  base_dir: Path | None = None,
) -> DerivationRecord:
  """Validate an external solver result before admitting it as derived evidence."""
  if not isinstance(attestation, dict):
    raise ValueError("external solver attestation must be an object")
  for name in ("producer", "source", "source_path", "source_digest", "input_digest", "value_digest"):
    if not isinstance(attestation.get(name), str) or not attestation[name].strip():
      raise ValueError(f"external solver attestation requires {name}")
  if not re.fullmatch(r"sha256:[0-9a-f]{64}", attestation["source_digest"]):
    raise ValueError("external solver attestation source_digest must be sha256:<64 hex>")
  if base_dir is None:
    raise MissingSolverEvidence("external solver requires a project root")
  base = base_dir.resolve()
  contents, actual_source_digest = _read_solver_file(base, attestation["source_path"])
  if attestation["source_digest"] != actual_source_digest:
    raise ValueError("external solver attestation source_digest does not match source_path")
  if not re.fullmatch(r"sha256:[0-9a-f]{64}", attestation["value_digest"]):
    raise ValueError("external solver attestation value_digest must be sha256:<64 hex>")
  if type(value) not in (float, int) or not math.isfinite(value) or value < 0 or (unit == "V" and value == 0):
    raise ValueError("external solver attestation requires a finite physical value in range")
  if (attestation["value_digest"] != external_solver_value_digest(field_path, value, unit)
      or canonical_digest(attestation.get("value")) != canonical_digest(value)):
    raise ValueError("external solver attestation value_digest does not match the admitted field value")
  if attestation["input_digest"] != expected_input_digest:
    raise ValueError("external solver attestation input_digest does not match the authoritative design")
  if attestation.get("converged") is not True:
    raise ValueError("external solver attestation must report converged=true")
  residual = attestation.get("residual")
  if isinstance(residual, bool) or not isinstance(residual, (int, float)) or not math.isfinite(float(residual)):
    raise ValueError("external solver attestation requires a finite residual")
  if not 0.0 <= float(residual) <= max_residual:
    raise ValueError(f"external solver attestation residual {residual} is outside [0, {max_residual}]")
  if attestation.get("trust_level", "external-solver-attested") != "external-solver-attested":
    raise ValueError("external solver attestation cannot declare another trust level")
  # The envelope alone cannot bind an arbitrary file to a claimed scalar.
  if not re.fullmatch(r"sha256:[0-9a-f]{64}", expected_input_digest):
    raise ValueError("expected input_digest must be sha256:<64 hex>")
  document = json.loads(contents.decode("utf-8"), object_pairs_hook=_unique_fields)
  if (not isinstance(document, dict) or document.get("kind") != "texsys.external-solver-result"
      or type(document.get("schema_version")) is not int or document["schema_version"] != 1):
    raise ValueError("source_path must contain a texsys.external-solver-result v1 record")
  version = document.get("solver_version")
  if not isinstance(version, str) or not version.strip():
    raise MissingSolverEvidence("external solver record missing solver_version")
  if attestation["source"] != attestation["source_path"]:
    raise ValueError("external solver source must identify the actual source_path")
  _, lock_digest = _read_solver_file(base, "texsys.lock")
  _, project_digest = _read_solver_file(base, "texsys.toml")
  expected = {"project_digest": project_digest, "lock_digest": lock_digest, "field_path": field_path,
              "unit": unit, "input_digest": expected_input_digest, "value": value, "producer": attestation["producer"],
              "solver_version": attestation.get("solver_version"), "converged": True, "residual": residual}
  for key, expected_value in expected.items():
    if key not in document or expected_value is None:
      raise MissingSolverEvidence(f"external solver record missing {key}")
    if canonical_digest(document[key]) != canonical_digest(expected_value):
      raise ValueError(f"external solver result {key} differs from attestation or project")
  return DerivationRecord(
    field_path=field_path,
    value=value,
    unit=unit,
    producer=f"{attestation['producer']} {version} ({attestation['source']}, {actual_source_digest})",
    upstream_digests=(expected_input_digest, actual_source_digest, project_digest, lock_digest),
    trust_level="external-solver-attested",
  )


class DerivationManifest:
  """Immutable collection of derived observables protected against self-reported tampering."""
  def __init__(
    self,
    *,
    design_digest: str,
    records: dict[str, DerivationRecord] | None = None,
    upstream_digests: dict[str, str] | None = None,
  ) -> None:
    self.design_digest = str(design_digest)
    self.records: dict[str, DerivationRecord] = dict(records or {})
    self.upstream_digests: dict[str, str] = dict(upstream_digests or {})

  def record(
    self,
    field_path: str,
    value: Any,
    *,
    unit: str = "",
    producer: str,
    upstream_digests: tuple[str, ...] | list[str] = (),
    trust_level: str = "derived",
  ) -> DerivationRecord:
    entry = DerivationRecord(
      field_path=field_path,
      value=value,
      unit=unit,
      producer=producer,
      upstream_digests=tuple(str(d) for d in upstream_digests),
      trust_level=trust_level,
    )
    self.records[field_path] = entry
    return entry

  @property
  def manifest_digest(self) -> str:
    payload = {
      "schema_version": DERIVATION_SCHEMA_VERSION,
      "design_digest": self.design_digest,
      "upstream_digests": dict(sorted(self.upstream_digests.items())),
      "records": {k: self.records[k].as_dict() for k in sorted(self.records)},
    }
    return canonical_digest(payload)

  def to_dict(self) -> dict[str, Any]:
    return {
      "schema_version": DERIVATION_SCHEMA_VERSION,
      "kind": "derivation-manifest",
      "design_digest": self.design_digest,
      "upstream_digests": dict(sorted(self.upstream_digests.items())),
      "records": {k: self.records[k].as_dict() for k in sorted(self.records)},
      "manifest_digest": self.manifest_digest,
    }

  @classmethod
  def from_dict(cls, raw: dict[str, Any]) -> DerivationManifest:
    if not isinstance(raw, dict) or raw.get("schema_version") != DERIVATION_SCHEMA_VERSION:
      raise ValueError("Expected schema_version=1 derivation-manifest.")
    raw_records = raw.get("records")
    if not isinstance(raw_records, dict):
      raise ValueError("derivation-manifest requires 'records' mapping.")
    parsed_records = {str(k): DerivationRecord.from_dict(v) for k, v in raw_records.items()}
    upstream = raw.get("upstream_digests") or {}
    if not isinstance(upstream, dict):
      raise ValueError("derivation-manifest 'upstream_digests' must be a mapping.")
    manifest = cls(
      design_digest=str(raw.get("design_digest") or ""),
      records=parsed_records,
      upstream_digests={str(k): str(v) for k, v in upstream.items()},
    )
    declared_digest = raw.get("manifest_digest")
    if declared_digest is not None and declared_digest != manifest.manifest_digest:
      raise ValueError(
        f"DerivationManifest digest mismatch: declared={declared_digest!r}, computed={manifest.manifest_digest!r}."
      )
    return manifest

  def verify_integrity(self, expected_upstream_digests: dict[str, str] | None = None) -> list[str]:
    issues: list[str] = []
    if not self.design_digest:
      issues.append("missing-design-digest")
    for k, rec in sorted(self.records.items()):
      if rec.field_path != k:
        issues.append(f"field-path-key-mismatch:{k}!={rec.field_path}")
      if rec.trust_level not in TRUSTED_DERIVATION_LEVELS:
        issues.append(f"untrusted-level:{k}:{rec.trust_level}")
      if not rec.upstream_digests:
        issues.append(f"missing-upstream-digests:{k}")
    if expected_upstream_digests:
      for key, expected_val in sorted(expected_upstream_digests.items()):
        actual = self.upstream_digests.get(key)
        if actual != expected_val:
          issues.append(f"upstream-digest-drift:{key}")
    return issues


def _values_match(actual: Any, derived: Any, tol: float = _NUMERIC_TOL) -> bool:
  if type(actual) is bool or type(derived) is bool:
    return actual is derived
  if isinstance(actual, (int, float)) and isinstance(derived, (int, float)):
    return abs(float(actual) - float(derived)) <= tol * max(1.0, abs(float(derived)))
  if isinstance(actual, list) and isinstance(derived, list):
    if len(actual) != len(derived):
      return False
    return all(_values_match(a, b, tol=tol) for a, b in zip(actual, derived))
  if isinstance(actual, set) or isinstance(derived, set):
    return set(actual) == set(derived)
  if isinstance(actual, dict) and isinstance(derived, dict):
    if set(actual.keys()) != set(derived.keys()):
      return False
    return all(_values_match(actual[k], derived[k], tol=tol) for k in actual)
  return actual == derived


def _iter_protected_values(payload: Any, field_name: str, prefix: str = "") -> list[tuple[str, Any]]:
  matches: list[tuple[str, Any]] = []
  if isinstance(payload, dict):
    for k, v in payload.items():
      path = f"{prefix}.{k}" if prefix else str(k)
      if k == field_name and v is not None:
        matches.append((path, v))
      elif isinstance(v, (dict, list)):
        matches.extend(_iter_protected_values(v, field_name, path))
  elif isinstance(payload, list):
    for idx, item in enumerate(payload):
      item_id = item.get("id") if isinstance(item, dict) else None
      seg = f"[{item_id}]" if isinstance(item_id, str) and item_id.strip() else f"[{idx}]"
      matches.extend(_iter_protected_values(item, field_name, f"{prefix}{seg}" if prefix else seg))
  return matches


def audit_self_reported_fields(
  payload: dict[str, Any],
  protected_field_paths: tuple[str, ...] | list[str],
  derivation_manifest: DerivationManifest | dict[str, Any] | None,
  *,
  strict: bool = True,
  expected_upstream_digests: dict[str, str] | None = None,
) -> dict[str, Any]:
  """Audit protected observables in payload against a verified DerivationManifest.

  Returns:
    dict with keys: status ('pass' | 'fail' | 'indeterminate'), violations, unresolved, audited_count.
  """
  if not strict:
    return {"status": "pass", "violations": [], "unresolved": [], "audited_count": 0}

  violations: list[dict[str, Any]] = []
  unresolved: list[dict[str, Any]] = []

  if derivation_manifest is None:
    unresolved.append({
      "reason": "MISSING-DERIVATION-CHAIN",
      "target": "derivation_manifest",
      "message": "strict_derived=True requires a verified DerivationManifest; self-reported fields cannot be trusted.",
    })
    return {"status": "indeterminate", "violations": violations, "unresolved": unresolved, "audited_count": 0}

  if isinstance(derivation_manifest, dict):
    try:
      manifest = DerivationManifest.from_dict(derivation_manifest)
    except ValueError as error:
      violations.append({
        "rule": "TRUST-SELF-REPORT-001",
        "domain": "TRUST",
        "target": "derivation_manifest",
        "message": f"Invalid or tampered DerivationManifest: {error}",
      })
      return {"status": "fail", "violations": violations, "unresolved": unresolved, "audited_count": 0}
  else:
    manifest = derivation_manifest

  integrity_issues = manifest.verify_integrity(expected_upstream_digests=expected_upstream_digests)
  for issue in integrity_issues:
    violations.append({
      "rule": "TRUST-SELF-REPORT-001",
      "domain": "TRUST",
      "target": "derivation_manifest",
      "message": f"Derivation integrity failure: {issue}",
    })

  # Index records by exact path and suffix for flexible matching across nested payloads
  by_path = manifest.records
  audited_count = 0

  for protected in protected_field_paths:
    occurrences = _iter_protected_values(payload, protected)
    for path, val in occurrences:
      audited_count += 1
      rec = by_path.get(path)
      if rec is None:
        # Try matching suffix (e.g. "RUBIN-GPU-PKG.r_jc_k_w" or "*.r_jc_k_w")
        candidates = [r for k, r in by_path.items() if k == path or k.endswith(f".{protected}") and path.endswith(k)]
        if len(candidates) == 1:
          rec = candidates[0]
      if rec is None:
        unresolved.append({
          "reason": "MISSING-DERIVATION-CHAIN",
          "target": path,
          "message": f"Protected observable {path!r} has no DerivationRecord in manifest (self-report rejected).",
        })
        continue
      if rec.trust_level not in TRUSTED_DERIVATION_LEVELS:
        violations.append({
          "rule": "TRUST-SELF-REPORT-001",
          "domain": "TRUST",
          "target": path,
          "message": f"Observable {path!r} has untrusted trust_level={rec.trust_level!r}.",
        })
        continue
      if not _values_match(val, rec.value):
        violations.append({
          "rule": "TRUST-SELF-REPORT-001",
          "domain": "TRUST",
          "target": path,
          "message": (
            f"Self-reported observable {path!r}={val!r} diverges from derived truth "
            f"{rec.value!r} (producer={rec.producer})."
          ),
          "reported_value": val,
          "derived_value": rec.value,
          "producer": rec.producer,
        })

  status = "fail" if violations else ("indeterminate" if unresolved else "pass")
  return {
    "status": status,
    "violations": violations,
    "unresolved": unresolved,
    "audited_count": audited_count,
  }
