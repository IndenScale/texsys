"""Bind greenfield cooling models to the verifier's PRD and checked dependency closure."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
from typing import Any

from texsys.dependencies import LockedPackage, lock_project
from texsys.evidence import canonical_digest
from texsys.pdk import LibertyTable, load_pdk_module
from texsys.project import ProjectError


class ModelBindingError(ValueError):
  """Distinguish unsupported/missing evidence from a contract violation or a corrupt lock."""

  def __init__(self, message: str, status: str = "indeterminate") -> None:
    super().__init__(message)
    self.status = status


@dataclass(frozen=True)
class CoolingModels:
  cdu: LibertyTable
  chiller: LibertyTable
  chiller_inputs: dict[str, float]
  evidence: dict[str, Any]


@dataclass(frozen=True)
class _CurveContract:
  role: str
  model_number: str
  model: str
  temperatures: tuple[str, ...]
  outputs: dict[str, str]


# The PRD selects the module. This list identifies the physical interfaces understood by
# this verifier, never alternative choices for an unavailable module.
_CONTRACTS = {
  "@aidc-vendor-pdk/vertiv-liebert-xdu1350-cdu": _CurveContract(
    "cdu", "Liebert-XDU-1350", "vertiv-liebert-xdu1350-n-plus-1", ("fws_supply_c",),
    {"approach_k": "K", "max_cooling_kw": "kW"},
  ),
  "@aidc-vendor-pdk/york-yz-600rt-chiller": _CurveContract(
    "chiller", "YORK-YZ-600RT", "york-yz-600rt-r1233zd-maglev", ("wet_bulb_c", "chw_supply_c"),
    {"capacity_factor": "1", "cop": "1"},
  ),
  "@aidc-vendor-pdk/carrier-30xv-500t-air-chiller": _CurveContract(
    "chiller", "30XV-500", "carrier-30xv-500t-air-chiller", ("ambient_dry_bulb_c",),
    {"cooling_capacity_kw": "kW", "cop": "1"},
  ),
}


def _verified_package(workspace: Path, spec: dict[str, Any]) -> LockedPackage:
  try:
    packages = lock_project(workspace, check=True).packages
  except (ProjectError, OSError, ValueError) as exc:
    raise ModelBindingError(f"COOLING-LOCK-INVALID: {exc}", "error") from exc
  expected = (spec.get("expected_manifest") or {}).get("locked_packages")
  if not expected or {p.name: p.digest for p in packages} != expected:
    raise ModelBindingError("COOLING-LOCK-MISMATCH: verifier requires an exact pinned closure.", "error")
  if any(p.root.is_relative_to(workspace.resolve()) for p in packages):
    raise ModelBindingError("COOLING-LOCK-LOCAL: workspace packages are prohibited.", "error")
  vendor = next((p for p in packages if p.name == "aidc-vendor-pdk" and p.direct), None)
  if vendor is None:
    raise ModelBindingError("COOLING-PDK-NOT-LOCKED: aidc-vendor-pdk")
  return vendor


def _load_curve(package: LockedPackage, role: str, ref: str) -> tuple[LibertyTable, dict[str, Any]]:
  contract = _CONTRACTS.get(ref)
  if contract is None or contract.role != role:
    raise ModelBindingError(f"UNSUPPORTED-COOLING-MODEL: {role}={ref!r}")
  slug = ref.split("/", 1)[1]
  folder = package.root / "src" / "library" / "modules" / slug
  try:
    module = load_pdk_module(folder)
  except (OSError, ValueError, ProjectError) as exc:
    raise ModelBindingError(f"COOLING-MODULE-UNAVAILABLE: {ref}: {exc}") from exc
  table = module.liberty
  assets = [(key, item) for key, item in module.manifest["assets"].items() if item["kind"] == "liberty"]
  if table is None or len(assets) != 1:
    raise ModelBindingError(f"COOLING-LIBERTY-REQUIRED: {ref} requires exactly one performance table.")
  key, asset = assets[0]
  model_number = (module.specification or {}).get("model_number")
  if model_number != contract.model_number or table.model != contract.model:
    raise ModelBindingError(f"COOLING-MODEL-MISMATCH: {ref} -> {model_number!r}, {table.model!r}", "error")
  expected_axes = {"load_fraction": "1", **dict.fromkeys(contract.temperatures, "degC")}
  if (
    table.state not in {"known", "calibrated-reference"}
    or {axis.name: axis.unit for axis in table.axes} != expected_axes
    or any(k not in table.outputs or table.outputs[k].unit != unit for k, unit in contract.outputs.items())
  ):
    raise ModelBindingError(f"COOLING-LIBERTY-INCOMPATIBLE: {ref} ({table.model})")
  return table, {
    "ref": ref,
    "model_number": model_number,
    "module_version": module.version,
    "module_manifest_digest": module.digests["module.toml"],
    "asset": (folder / asset["path"]).relative_to(package.root).as_posix(),
    "asset_digest": module.digests[key],
    "asset_source": asset["source"],
    "model": table.model,
    "table_digest": table.digest,
    "source": table.source,
    "state": table.state,
    "uncertainty_pct": table.uncertainty_pct,
    "axes": {axis.name: {"unit": axis.unit, "min": axis.minimum, "max": axis.maximum} for axis in table.axes},
    "operating_envelope": table.operating_envelope,
    "limitations": table.limitations,
  }


def _temperature(site: dict[str, Any], key: str, assumptions: dict[str, Any]) -> tuple[float, str]:
  if key in site:
    value, source = site[key], f"site_conditions.{key}"
  else:
    assumption = assumptions.get(key)
    if not isinstance(assumption, dict) or not str(assumption.get("source") or "").strip():
      raise ModelBindingError(f"MISSING-COOLING-CONDITION: {key}")
    value, source = assumption.get("value"), f"grader_spec.slow_loop.assumptions.{key}: {assumption['source']}"
  if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
    raise ModelBindingError(f"INVALID-COOLING-CONDITION: {key}={value!r}", "error")
  return float(value), source


def bind_cooling_models(workspace: Path, design: dict[str, Any], spec: dict[str, Any]) -> CoolingModels:
  """Verify the immutable PRD, role references, actual package bytes and model interfaces."""
  relative = "specs/prd.json"
  try:
    raw = (workspace / relative).read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != (spec.get("immutable_files") or {}).get(relative):
      raise ModelBindingError("COOLING-PRD-DIGEST-MISMATCH", "fail")
    requirements = json.loads(raw)["requirements"]
    required = requirements["vendor_pdk_modules"]
  except (OSError, KeyError, TypeError, json.JSONDecodeError, UnicodeDecodeError) as exc:
    raise ModelBindingError(f"COOLING-PRD-UNAVAILABLE: {exc}") from exc
  refs = design.get("pdk_refs")
  for role in ("cdu", "chiller"):
    if not isinstance(refs, dict) or not isinstance(refs.get(role), str) or not refs[role]:
      raise ModelBindingError(f"MISSING-COOLING-REF: pdk_refs.{role}")
    if not isinstance(required, dict) or not required.get(role):
      raise ModelBindingError(f"MISSING-COOLING-PRD-REF: {role}")
    if refs[role] != required[role]:
      raise ModelBindingError(f"COOLING-REF-MISMATCH: {role} requires {required[role]}, got {refs[role]!r}", "fail")

  package = _verified_package(workspace, spec)
  cdu, cdu_record = _load_curve(package, "cdu", refs["cdu"])
  chiller, chiller_record = _load_curve(package, "chiller", refs["chiller"])
  site = design.get("site_conditions") or {}
  if not isinstance(site, dict):
    raise ModelBindingError("INVALID-COOLING-SITE-CONDITIONS", "error")
  assumptions = (spec.get("slow_loop") or {}).get("assumptions") or {}
  conditions = {}
  inputs = {}
  for key in ("fws_supply_c", *_CONTRACTS[refs["chiller"]].temperatures):
    value, source = _temperature(site, key, assumptions if key == "chw_supply_c" else {})
    conditions[key] = {"value": value, "unit": "degC", "source": source}
    if key != "fws_supply_c":
      inputs[key] = value
  if "ambient_dry_bulb_c" in inputs:
    # The Carrier curve is only valid at the documented 12/18 °C CHW condition.
    chw, source = _temperature(site, "chw_supply_c", assumptions)
    if chw != 12.0:
      raise ModelBindingError(f"CHILLER-FIXED-CHW-OUT-OF-ENVELOPE: {chw} != 12.0 degC")
    conditions["chw_supply_c"] = {"value": chw, "unit": "degC", "source": source}

  evidence = {
    "prd_digest": f"sha256:{digest}",
    "package": {"name": package.name, "version": package.version, "digest": package.digest},
    "cdu": cdu_record,
    "chiller": chiller_record,
    "conditions": conditions,
    "cdu_load_basis": "requested valve cooling duty / project rated duty",
    "chiller_load_basis": "full-load available capacity at the declared chiller conditions",
  }
  evidence["digest"] = canonical_digest(evidence)
  return CoolingModels(cdu, chiller, inputs, evidence)
