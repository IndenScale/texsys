"""Requirements-as-Code traceability, performance budget verification, and waiver governance.

Implements ADR-0026 and ADR-0038 boundaries: declarative requirements and
performance budgets live in versioned project sources, bind deterministically to
existing TexSys verification mechanisms, and emit machine- and human-readable
traceability evidence without embedding DevOps/approval workflows into core.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
import json
import math
from pathlib import Path, PurePosixPath
from typing import Any
import xml.etree.ElementTree as ET

from texsys.build_records import input_records, timestamp
from texsys.engineering import inspect_engineering, run_engineering
from texsys.evidence import canonical_digest, file_digest, write_json
from texsys.execution import build_project, evaluate_project, test_project
from texsys.formal import DuplicateKeyError, _load_json, check_project
from texsys.pex import extract_pex, load_pex_artifacts
from texsys.project import ProjectError, inspect_project

REQUIREMENTS_SCHEMA_VERSION = 1
REQUIREMENTS_TRACE_SCHEMA_VERSION = 1

SUPPORTED_TIERS = ("fast", "pr", "nightly")
SUPPORTED_PRIORITIES = ("mandatory", "advisory")
SUPPORTED_OPERATORS = ("<=", "<", ">=", ">", "==")
SUPPORTED_VERIFICATION_KINDS = (
  "formal-check",
  "build-target",
  "engineering-check",
  "scenario",
  "pex-budget",
  "package-test",
  "manual-signoff",
)

DEFAULT_PROFILES: dict[str, tuple[str, ...]] = {
  "fast": ("fast",),
  "pr": ("fast", "pr"),
  "nightly": ("fast", "pr", "nightly"),
  "all": ("fast", "pr", "nightly"),
}

_TRACE_JSON_REL = "reports/requirements-trace.json"
_TRACE_MD_REL = "reports/requirements-trace.md"
_STAMPS_REL = "reports/.requirements-stamps.json"


def _is_finite_number(value: Any) -> bool:
  return type(value) in (int, float) and math.isfinite(value)


def _safe_project_file(root: Path, raw_path: Any, label: str) -> Path:
  if not isinstance(raw_path, str) or not raw_path or "\\" in raw_path or "\0" in raw_path:
    raise ProjectError(f"{label} must be a non-empty project-relative path.")
  rel = PurePosixPath(raw_path)
  if rel.is_absolute() or ".." in rel.parts or rel.as_posix() != raw_path:
    raise ProjectError(f"{label} must stay inside the project root: {raw_path}")
  candidate = root / raw_path
  if not candidate.is_relative_to(root):
    raise ProjectError(f"{label} escapes the project root: {raw_path}")
  if candidate.exists() or candidate.is_symlink():
    if candidate.is_symlink() or candidate.resolve() != candidate:
      raise ProjectError(f"{label} cannot use symlinks: {raw_path}")
  return candidate


def _check_safe_relative_path(root: Path, raw_path: Any) -> tuple[bool, Path | None, str | None]:
  if not isinstance(raw_path, str) or not raw_path or "\\" in raw_path or "\0" in raw_path:
    return False, None, "Path must be a non-empty project-relative POSIX path."
  rel = PurePosixPath(raw_path)
  if rel.is_absolute() or ".." in rel.parts or rel.as_posix() != raw_path:
    return False, None, f"Path escapes project root: {raw_path}"
  candidate = root / raw_path
  if not candidate.is_relative_to(root):
    return False, None, f"Path escapes project root: {raw_path}"
  if candidate.is_symlink() or (candidate.exists() and candidate.resolve() != candidate):
    return False, None, f"Path cannot use symlinks: {raw_path}"
  if not candidate.is_file():
    return False, None, f"Referenced file does not exist: {raw_path}"
  return True, candidate, None


def discover_requirements_files(root: Path, source_dir: str = "src") -> tuple[Path, ...]:
  """Find `src/requirements.json` and `src/**/*.requirements.json` without symlinks."""
  resolved_root = root.expanduser().resolve()
  src_root = resolved_root / source_dir
  if not src_root.exists():
    return ()
  if src_root.is_symlink() or src_root.resolve() != src_root:
    raise ProjectError(f"Source directory cannot use symlinks: {source_dir}")
  if not src_root.is_dir():
    return ()

  found: list[Path] = []
  seen: set[Path] = set()
  direct = src_root / "requirements.json"
  candidates = [direct, *sorted(src_root.rglob("*.requirements.json"))]
  for item in candidates:
    if not item.exists() and not item.is_symlink():
      continue
    if item.is_symlink() or item.resolve() != item:
      raise ProjectError(f"Requirements file cannot use symlinks: {item.relative_to(resolved_root)}")
    if not item.is_file() or not item.is_relative_to(src_root):
      continue
    if item not in seen:
      seen.add(item)
      found.append(item)
  return tuple(sorted(found, key=lambda p: p.relative_to(resolved_root).as_posix()))


def _validate_budget_decl(raw: Any, label: str) -> dict[str, Any]:
  if not isinstance(raw, dict):
    raise ProjectError(f"{label} must be a JSON object.")
  operator = raw.get("operator")
  if operator not in SUPPORTED_OPERATORS:
    raise ProjectError(f"{label}.operator must be one of {', '.join(SUPPORTED_OPERATORS)}.")
  limit = raw.get("limit")
  if not _is_finite_number(limit):
    raise ProjectError(f"{label}.limit must be a finite number.")
  warn_margin_pct = raw.get("warn_margin_pct", 10.0)
  if not _is_finite_number(warn_margin_pct) or float(warn_margin_pct) < 0:
    raise ProjectError(f"{label}.warn_margin_pct must be a non-negative finite number.")
  unit = raw.get("unit")
  if unit is not None and not isinstance(unit, str):
    raise ProjectError(f"{label}.unit must be a string when provided.")
  result: dict[str, Any] = {
    "operator": operator,
    "limit": float(limit),
    "unit": unit or "",
    "warn_margin_pct": float(warn_margin_pct),
  }
  if "id" in raw:
    bid = raw.get("id")
    if not isinstance(bid, str) or not bid.strip():
      raise ProjectError(f"{label}.id must be a non-empty string.")
    result["id"] = bid.strip()
  if "metric" in raw:
    if not isinstance(raw["metric"], str) or not raw["metric"].strip():
      raise ProjectError(f"{label}.metric must be a non-empty string.")
    result["metric"] = raw["metric"].strip()
  if "description" in raw and isinstance(raw["description"], str):
    result["description"] = raw["description"]
  return result


def _validate_verification(raw: Any, label: str) -> dict[str, Any]:
  if not isinstance(raw, dict):
    raise ProjectError(f"{label} must be a JSON object.")
  kind = raw.get("kind")
  if kind not in SUPPORTED_VERIFICATION_KINDS:
    raise ProjectError(f"{label}.kind must be one of {', '.join(SUPPORTED_VERIFICATION_KINDS)}.")
  out = dict(raw)
  if kind == "build-target":
    if not isinstance(raw.get("target"), str) or not raw["target"].strip():
      raise ProjectError(f"{label}.target is required for build-target verification.")
  elif kind == "engineering-check":
    if not isinstance(raw.get("adapter"), str) or not raw["adapter"].strip():
      raise ProjectError(f"{label}.adapter is required for engineering-check verification.")
  elif kind == "scenario":
    if not isinstance(raw.get("scenario"), str) or not raw["scenario"].strip():
      raise ProjectError(f"{label}.scenario is required for scenario verification.")
    backend = raw.get("backend", "scipy")
    if backend not in {"scipy", "openmodelica"}:
      raise ProjectError(f"{label}.backend must be 'scipy' or 'openmodelica'.")
    out["backend"] = backend
  elif kind == "pex-budget":
    if "discipline" in raw and raw["discipline"] is not None and not isinstance(raw["discipline"], str):
      raise ProjectError(f"{label}.discipline must be a string when provided.")
  elif kind == "package-test":
    if "test_name" in raw and raw["test_name"] is not None and not isinstance(raw["test_name"], str):
      raise ProjectError(f"{label}.test_name must be a string when provided.")
  elif kind == "manual-signoff":
    if not isinstance(raw.get("artifact"), str) or not raw["artifact"].strip():
      raise ProjectError(f"{label}.artifact is required for manual-signoff verification.")
    if not isinstance(raw.get("reviewer"), str) or not raw["reviewer"].strip():
      raise ProjectError(f"{label}.reviewer is required for manual-signoff verification.")
  return out


def load_requirements_suite(root: Path) -> dict[str, Any]:
  """Load and validate all declarative requirements and performance budgets for a project."""
  resolved_root = root.expanduser().resolve()
  project = inspect_project(resolved_root)
  if project is None:
    raise ProjectError(f"Project is not initialized: {resolved_root}")

  files = discover_requirements_files(resolved_root, project.source)
  if not files:
    raise ProjectError(
      f"No requirements files found under {project.source}/ (expected requirements.json or *.requirements.json)."
    )

  profiles: dict[str, tuple[str, ...]] = dict(DEFAULT_PROFILES)
  budgets: dict[str, dict[str, Any]] = {}
  requirements: list[dict[str, Any]] = []
  seen_req_ids: set[str] = set()
  suite_names: list[str] = []
  source_digests: list[dict[str, str]] = []

  for file_path in files:
    rel = file_path.relative_to(resolved_root).as_posix()
    try:
      doc = _load_json(file_path.read_text(encoding="utf-8"))
    except (OSError, DuplicateKeyError, ValueError) as error:
      raise ProjectError(f"Invalid requirements file {rel}: {error}") from error
    if not isinstance(doc, dict):
      raise ProjectError(f"Requirements file {rel} must contain a JSON object.")
    if doc.get("schema_version") != REQUIREMENTS_SCHEMA_VERSION:
      raise ProjectError(f"Requirements file {rel} must declare schema_version = {REQUIREMENTS_SCHEMA_VERSION}.")

    source_digests.append({"path": rel, "digest": file_digest(file_path)})
    if isinstance(doc.get("suite"), str) and doc["suite"].strip():
      suite_names.append(doc["suite"].strip())

    raw_profiles = doc.get("profiles")
    if raw_profiles is not None:
      if not isinstance(raw_profiles, dict):
        raise ProjectError(f"{rel}: profiles must be an object.")
      for pname, tiers in raw_profiles.items():
        if not isinstance(pname, str) or not pname.strip():
          raise ProjectError(f"{rel}: profile name must be a non-empty string.")
        if not isinstance(tiers, list) or not tiers or not all(t in SUPPORTED_TIERS for t in tiers):
          raise ProjectError(f"{rel}: profile {pname!r} must be a non-empty list of {SUPPORTED_TIERS}.")
        profiles[pname.strip()] = tuple(dict.fromkeys(tiers))

    raw_budgets = doc.get("budgets", [])
    if not isinstance(raw_budgets, list):
      raise ProjectError(f"{rel}: budgets must be an array.")
    for idx, raw_budget in enumerate(raw_budgets):
      validated = _validate_budget_decl(raw_budget, f"{rel}#/budgets/{idx}")
      bid = validated.get("id")
      if not bid:
        raise ProjectError(f"{rel}#/budgets/{idx} must define a non-empty id.")
      if bid in budgets:
        raise ProjectError(f"Duplicate performance budget id: {bid}")
      validated["source_file"] = rel
      validated["json_pointer"] = f"/budgets/{idx}"
      budgets[bid] = validated

    raw_reqs = doc.get("requirements")
    if not isinstance(raw_reqs, list):
      raise ProjectError(f"{rel}: requirements must be an array.")
    for idx, raw_req in enumerate(raw_reqs):
      label = f"{rel}#/requirements/{idx}"
      if not isinstance(raw_req, dict):
        raise ProjectError(f"{label} must be a JSON object.")
      req_id = raw_req.get("id")
      title = raw_req.get("title")
      if not isinstance(req_id, str) or not req_id.strip():
        raise ProjectError(f"{label}.id must be a non-empty string.")
      req_id = req_id.strip()
      if req_id in seen_req_ids:
        raise ProjectError(f"Duplicate requirement id: {req_id}")
      seen_req_ids.add(req_id)
      if not isinstance(title, str) or not title.strip():
        raise ProjectError(f"{label}.title must be a non-empty string.")

      tier = raw_req.get("tier", "pr")
      if tier not in SUPPORTED_TIERS:
        raise ProjectError(f"{label}.tier must be one of {', '.join(SUPPORTED_TIERS)}.")
      priority = raw_req.get("priority", "mandatory")
      if priority not in SUPPORTED_PRIORITIES:
        raise ProjectError(f"{label}.priority must be one of {', '.join(SUPPORTED_PRIORITIES)}.")

      verification = _validate_verification(raw_req.get("verification"), f"{label}.verification")

      budget_id = raw_req.get("budget_id")
      if budget_id is not None:
        if not isinstance(budget_id, str) or budget_id not in budgets:
          raise ProjectError(f"{label}.budget_id references unknown budget: {budget_id!r}")

      inline_budget = None
      if "budget" in raw_req and raw_req["budget"] is not None:
        inline_budget = _validate_budget_decl(raw_req["budget"], f"{label}.budget")

      raw_objects = raw_req.get("objects", [])
      if not isinstance(raw_objects, list) or not all(isinstance(o, str) and o.strip() for o in raw_objects):
        raise ProjectError(f"{label}.objects must be an array of non-empty strings.")

      source_ref = raw_req.get("source_ref")
      if source_ref is not None and not isinstance(source_ref, str):
        raise ProjectError(f"{label}.source_ref must be a string when provided.")

      requirements.append(
        {
          "id": req_id,
          "title": title.strip(),
          "description": str(raw_req.get("description") or ""),
          "source_ref": source_ref,
          "tier": tier,
          "priority": priority,
          "objects": [o.strip() for o in raw_objects],
          "budget_id": budget_id,
          "budget": inline_budget,
          "verification": verification,
          "waiver": raw_req.get("waiver"),
          "source_file": rel,
          "json_pointer": f"/requirements/{idx}",
        }
      )

  if not requirements:
    raise ProjectError("Requirements suite must declare at least one requirement.")

  return {
    "project": project,
    "root": resolved_root,
    "suite_name": ", ".join(dict.fromkeys(suite_names)) if suite_names else project.name,
    "files": source_digests,
    "profiles": profiles,
    "budgets": budgets,
    "requirements": requirements,
    "suite_digest": canonical_digest({"files": source_digests, "profiles": profiles, "budgets": budgets, "requirements": requirements}),
  }


def _select_requirements(
  suite: dict[str, Any],
  *,
  profile: str | None = None,
  tier: str | None = None,
) -> tuple[str, str | None, list[dict[str, Any]]]:
  profiles = suite["profiles"]
  selected_profile = profile or ("all" if tier is None else tier)
  if selected_profile not in profiles:
    supported = ", ".join(sorted(profiles))
    raise ProjectError(f"Unknown requirements profile {selected_profile!r}; expected one of: {supported}")
  if tier is not None and tier not in SUPPORTED_TIERS:
    raise ProjectError(f"Unknown requirements tier {tier!r}; expected one of: {', '.join(SUPPORTED_TIERS)}")

  allowed_tiers = set(profiles[selected_profile])
  if tier is not None:
    allowed_tiers = {tier} if tier in allowed_tiers or profile is None else set()

  selected = [req for req in suite["requirements"] if req["tier"] in allowed_tiers]
  return selected_profile, tier, selected


def _evaluate_budget(actual: Any, budget: dict[str, Any]) -> dict[str, Any]:
  op = budget["operator"]
  limit = float(budget["limit"])
  unit = str(budget.get("unit") or "")
  warn_margin_pct = float(budget.get("warn_margin_pct", 10.0))

  if not _is_finite_number(actual):
    return {
      "budget_id": budget.get("id"),
      "operator": op,
      "limit": limit,
      "unit": unit,
      "actual": actual,
      "passed": False,
      "margin": None,
      "margin_pct": None,
      "utilization_pct": None,
      "budget_status": "indeterminate",
    }

  val = float(actual)
  if op == "<=":
    passed = val <= limit
    margin = limit - val
  elif op == "<":
    passed = val < limit
    margin = limit - val
  elif op == ">=":
    passed = val >= limit
    margin = val - limit
  elif op == ">":
    passed = val > limit
    margin = val - limit
  else:  # "=="
    passed = val == limit
    margin = -abs(val - limit)

  margin_pct = round((margin / abs(limit)) * 100.0, 3) if limit != 0 else None
  utilization_pct = round((val / limit) * 100.0, 3) if op in {"<=", "<"} and limit > 0 else None

  if not passed:
    b_status = "exceeded"
  elif op != "==" and margin_pct is not None and margin_pct < warn_margin_pct:
    b_status = "warning"
  else:
    b_status = "ok"

  return {
    "budget_id": budget.get("id"),
    "operator": op,
    "limit": limit,
    "unit": unit,
    "actual": round(val, 6),
    "passed": passed,
    "margin": round(margin, 6),
    "margin_pct": margin_pct,
    "utilization_pct": utilization_pct,
    "budget_status": b_status,
  }


def _evaluate_waiver(root: Path, raw_waiver: Any) -> dict[str, Any] | None:
  if raw_waiver is None:
    return None
  if not isinstance(raw_waiver, dict):
    return {
      "present": True,
      "valid": False,
      "code": "REQ_WAIVER_INVALID",
      "message": "Waiver declaration must be a JSON object.",
    }
  wid = raw_waiver.get("id")
  reason = raw_waiver.get("reason")
  approved_by = raw_waiver.get("approved_by")
  if not all(isinstance(v, str) and v.strip() for v in (wid, reason, approved_by)):
    return {
      "present": True,
      "valid": False,
      "id": wid if isinstance(wid, str) else None,
      "code": "REQ_WAIVER_INVALID",
      "message": "Waiver requires non-empty id, reason, and approved_by.",
    }

  expires_at = raw_waiver.get("expires_at")
  if expires_at is not None:
    if not isinstance(expires_at, str):
      return {
        "present": True,
        "valid": False,
        "id": wid.strip(),
        "code": "REQ_WAIVER_INVALID",
        "message": "Waiver expires_at must be an ISO date string (YYYY-MM-DD).",
      }
    try:
      exp_date = date.fromisoformat(expires_at.strip())
    except ValueError:
      return {
        "present": True,
        "valid": False,
        "id": wid.strip(),
        "code": "REQ_WAIVER_INVALID",
        "message": f"Invalid waiver expires_at date: {expires_at!r}",
      }
    today = datetime.now(timezone.utc).date()
    if exp_date < today:
      return {
        "present": True,
        "valid": False,
        "id": wid.strip(),
        "reason": reason.strip(),
        "approved_by": approved_by.strip(),
        "expires_at": exp_date.isoformat(),
        "code": "REQ_WAIVER_EXPIRED",
        "message": f"Waiver {wid.strip()} expired on {exp_date.isoformat()}.",
      }

  alt_evidence = raw_waiver.get("alternative_evidence")
  if alt_evidence is not None:
    ok, _, err_msg = _check_safe_relative_path(root, alt_evidence)
    if not ok:
      return {
        "present": True,
        "valid": False,
        "id": wid.strip(),
        "code": "REQ_WAIVER_INVALID",
        "message": f"Waiver {wid.strip()} alternative_evidence invalid: {err_msg}",
      }

  return {
    "present": True,
    "valid": True,
    "id": wid.strip(),
    "reason": reason.strip(),
    "approved_by": approved_by.strip(),
    "expires_at": expires_at.strip() if isinstance(expires_at, str) else None,
    "alternative_evidence": alt_evidence,
    "code": None,
    "message": None,
  }


def _build_execution_plan(selected: list[dict[str, Any]]) -> dict[str, Any]:
  formal_check = False
  build_targets: list[str] = []
  engineering_adapters: list[str] = []
  scenarios: list[dict[str, str]] = []
  seen_scenarios: set[tuple[str, str]] = set()
  pex_extract = False
  package_test = False
  manual_signoffs: list[str] = []

  for req in selected:
    v = req["verification"]
    kind = v["kind"]
    if kind == "formal-check":
      formal_check = True
    elif kind == "build-target":
      t = v["target"].strip()
      if t not in build_targets:
        build_targets.append(t)
    elif kind == "engineering-check":
      a = v["adapter"].strip()
      if a not in engineering_adapters:
        engineering_adapters.append(a)
    elif kind == "scenario":
      sc = v["scenario"].strip()
      be = v.get("backend", "scipy")
      if (sc, be) not in seen_scenarios:
        seen_scenarios.add((sc, be))
        scenarios.append({"scenario": sc, "backend": be})
    elif kind == "pex-budget":
      pex_extract = True
    elif kind == "package-test":
      package_test = True
    elif kind == "manual-signoff":
      manual_signoffs.append(req["id"])

  return {
    "formal_check": formal_check,
    "build_targets": build_targets,
    "engineering_adapters": engineering_adapters,
    "scenarios": scenarios,
    "pex_extract": pex_extract,
    "package_test": package_test,
    "manual_signoffs": manual_signoffs,
  }


def plan_requirement_execution(
  path: Path,
  *,
  profile: str | None = None,
  tier: str | None = None,
) -> dict[str, Any]:
  """Compute a deduplicated verification execution plan for the selected profile/tier."""
  suite = load_requirements_suite(path)
  selected_profile, selected_tier, selected = _select_requirements(suite, profile=profile, tier=tier)
  plan = _build_execution_plan(selected)
  return {
    "profile": selected_profile,
    "tier": selected_tier,
    "requirement_count": len(selected),
    "requirement_ids": [r["id"] for r in selected],
    **plan,
  }


def _load_stamps(build_root: Path) -> dict[str, Any]:
  stamps_path = build_root / _STAMPS_REL
  if not stamps_path.is_file():
    return {"scenarios": {}, "pex": None, "package_test": None}
  try:
    data = json.loads(stamps_path.read_text(encoding="utf-8"))
  except (OSError, ValueError):
    return {"scenarios": {}, "pex": None, "package_test": None}
  if not isinstance(data, dict):
    return {"scenarios": {}, "pex": None, "package_test": None}
  return {
    "scenarios": data.get("scenarios") if isinstance(data.get("scenarios"), dict) else {},
    "pex": data.get("pex") if isinstance(data.get("pex"), dict) else None,
    "package_test": data.get("package_test") if isinstance(data.get("package_test"), dict) else None,
  }


def _save_stamps(build_root: Path, stamps: dict[str, Any]) -> None:
  write_json(build_root / _STAMPS_REL, stamps)


def _max_input_mtime_ns(root: Path, records: list[dict[str, str]]) -> int:
  latest = 0
  for item in records:
    p = root / item["path"]
    try:
      mtime = p.stat().st_mtime_ns
      if mtime > latest:
        latest = mtime
    except OSError:
      continue
  return latest


def _scenario_results_path(root: Path, build_dir: str, scenario: str, backend: str) -> Path:
  stem = Path(scenario).stem
  return root / build_dir / "tests" / "scenarios" / stem / backend / "results.json"


def _scenario_is_fresh(
  root: Path,
  build_dir: str,
  scenario: str,
  backend: str,
  current_input_digest: str,
  stamps: dict[str, Any],
  max_input_mtime_ns: int,
) -> tuple[bool, str, Path]:
  results_path = _scenario_results_path(root, build_dir, scenario, backend)
  if not results_path.is_file():
    return False, "missing", results_path
  scenario_path = root / scenario
  if not scenario_path.is_file():
    return False, "missing", results_path
  try:
    payload = json.loads(results_path.read_text(encoding="utf-8"))
  except (OSError, ValueError):
    return False, "error", results_path
  if not isinstance(payload, dict):
    return False, "error", results_path
  declared_src_digest = (payload.get("scenario_source") or {}).get("digest")
  if declared_src_digest != file_digest(scenario_path):
    return False, "stale", results_path
  key = f"{scenario}::{backend}"
  stamp = stamps["scenarios"].get(key)
  if isinstance(stamp, dict):
    if stamp.get("input_digest") == current_input_digest and stamp.get("results_digest") == file_digest(results_path):
      return True, "current", results_path
    return False, "stale", results_path
  try:
    if results_path.stat().st_mtime_ns < max_input_mtime_ns:
      return False, "stale", results_path
  except OSError:
    return False, "stale", results_path
  return True, "current", results_path


def _pex_is_fresh(
  root: Path,
  artifacts: list[tuple[Path, dict[str, Any]]],
  current_input_digest: str,
  stamps: dict[str, Any],
  max_input_mtime_ns: int,
) -> tuple[bool, str]:
  if not artifacts:
    return False, "missing"
  stamp = stamps.get("pex")
  if isinstance(stamp, dict):
    if stamp.get("input_digest") == current_input_digest:
      return True, "current"
    return False, "stale"
  for artifact_path, _ in artifacts:
    try:
      if artifact_path.stat().st_mtime_ns < max_input_mtime_ns:
        return False, "stale"
    except OSError:
      return False, "stale"
  return True, "current"


def _package_test_is_fresh(
  root: Path,
  build_dir: str,
  current_input_digest: str,
  stamps: dict[str, Any],
  max_input_mtime_ns: int,
) -> tuple[bool, str, Path]:
  results_path = root / build_dir / "tests" / "results.json"
  if not results_path.is_file():
    return False, "missing", results_path
  stamp = stamps.get("package_test")
  if isinstance(stamp, dict):
    if stamp.get("input_digest") == current_input_digest and stamp.get("results_digest") == file_digest(results_path):
      return True, "current", results_path
    return False, "stale", results_path
  try:
    if results_path.stat().st_mtime_ns < max_input_mtime_ns:
      return False, "stale", results_path
  except OSError:
    return False, "stale", results_path
  return True, "current", results_path


def _build_is_fresh_for_targets(
  root: Path,
  build_dir: str,
  needed_targets: list[str],
  current_input_digest: str,
) -> tuple[bool, dict[str, Any] | None]:
  build_json = root / build_dir / "build.json"
  if not build_json.is_file():
    return False, None
  try:
    payload = json.loads(build_json.read_text(encoding="utf-8"))
  except (OSError, ValueError):
    return False, None
  if not isinstance(payload, dict):
    return False, None
  if payload.get("input_digest") != current_input_digest or not payload.get("inputs_consistent", False):
    return False, payload
  built_ids = {t.get("id") for t in payload.get("targets", []) if isinstance(t, dict)}
  if any(t not in built_ids for t in needed_targets):
    return False, payload
  return True, payload


def _combined_status(statuses: set[str], empty: str = "pass") -> str:
  if not statuses:
    return empty
  if "error" in statuses:
    return "error"
  if "fail" in statuses:
    return "fail"
  if "indeterminate" in statuses:
    return "indeterminate"
  return "pass"


def _resolve_requirement_evidence(
  req: dict[str, Any],
  *,
  root: Path,
  project_build: str,
  current_input_digest: str,
  max_input_mtime_ns: int,
  stamps: dict[str, Any],
  budgets: dict[str, dict[str, Any]],
  formal_cache: dict[str, Any],
  build_payload: dict[str, Any] | None,
  build_freshness: str,
  engineering_cache: dict[str, dict[str, Any]],
  pex_artifacts: list[tuple[Path, dict[str, Any]]],
  pex_freshness: str,
  execution_errors: dict[str, str],
) -> dict[str, Any]:
  v = req["verification"]
  kind = v["kind"]
  raw_status = "indeterminate"
  freshness = "missing"
  evidence_ref: str | None = None
  actual: Any = None
  upstream_limit: Any = None
  upstream_unit = ""
  message = ""
  resolved_objects = list(req["objects"])

  if kind == "formal-check":
    freshness = "current"
    evidence_ref = "src/"
    rule_filter = v.get("rule_id")
    file_filter = v.get("file")
    matched_diags = [
      d
      for d in formal_cache["diagnostics"]
      if (not rule_filter or d.rule == rule_filter) and (not file_filter or d.file == file_filter)
    ]
    bad = [d for d in matched_diags if d.status != "pass"]
    if bad:
      raw_status = "error" if any(d.status == "error" for d in bad) else "fail"
      message = "; ".join(f"{d.file}: {d.rule} - {d.message}" for d in bad[:3])
    else:
      raw_status = "pass"
      message = f"Formal checks passed ({formal_cache['files']} file(s) checked)."

  elif kind == "build-target":
    target_id = v["target"].strip()
    evidence_ref = f"{project_build}/build.json"
    err_key = f"build:{target_id}"
    if err_key in execution_errors:
      raw_status = "error"
      freshness = "error"
      message = execution_errors[err_key]
    elif build_payload is None:
      raw_status = "indeterminate"
      freshness = "missing"
      message = f"Build report {evidence_ref} does not exist; run `texsys build --target {target_id}`."
    elif build_freshness != "current":
      raw_status = "indeterminate"
      freshness = build_freshness
      message = f"Build report {evidence_ref} is {build_freshness} for current inputs; rebuild required."
    else:
      target_rec = next(
        (t for t in build_payload.get("targets", []) if isinstance(t, dict) and t.get("id") == target_id),
        None,
      )
      if target_rec is None:
        raw_status = "indeterminate"
        freshness = "missing"
        message = f"Target {target_id!r} was not built in {evidence_ref}."
      else:
        freshness = "current"
        t_status = str(target_rec.get("status", "indeterminate"))
        raw_status = t_status if t_status in {"pass", "fail", "indeterminate", "error"} else "indeterminate"
        diags = target_rec.get("diagnostics") or []
        if diags:
          message = "; ".join(str(d.get("message") or "") for d in diags[:3] if isinstance(d, dict))
        else:
          message = f"Target {target_id} finished with status={raw_status}."

  elif kind == "engineering-check":
    adapter = v["adapter"].strip()
    check_id = v.get("check_id")
    err_key = f"eng:{adapter}"
    if err_key in execution_errors:
      raw_status = "error"
      freshness = "error"
      message = execution_errors[err_key]
    else:
      state = engineering_cache.get(adapter)
      if state is None:
        try:
          state = inspect_engineering(root, adapter)
        except ProjectError as error:
          state = {"error": str(error)}
        engineering_cache[adapter] = state
      if "error" in state:
        raw_status = "error"
        freshness = "error"
        message = state["error"]
      else:
        latest = state.get("latest")
        if not isinstance(latest, dict):
          raw_status = "indeterminate"
          freshness = "missing"
          message = f"No engineering evaluation run exists for adapter {adapter}."
        else:
          evidence_ref = latest.get("path")
          freshness = "current" if latest.get("current") and latest.get("freshness") == "current" else "stale"
          if freshness != "current":
            raw_status = "indeterminate"
            message = f"Engineering run for {adapter} is stale ({latest.get('freshness')}); re-run required."
          elif latest.get("execution") == "error":
            raw_status = "error"
            diags = latest.get("diagnostics") or []
            message = "; ".join(str(d.get("message") or "") for d in diags[:2]) or f"Engineering run {adapter} errored."
          else:
            result = latest.get("result") or {}
            checks = result.get("checks") or []
            if check_id:
              matched = next((c for c in checks if isinstance(c, dict) and c.get("id") == check_id), None)
              if matched is None:
                raw_status = "indeterminate"
                message = f"Check {check_id!r} not found in engineering adapter {adapter}."
              else:
                c_status = str(matched.get("status", "indeterminate"))
                raw_status = "pass" if c_status == "not-applicable" else c_status
                actual = matched.get("actual")
                upstream_limit = matched.get("limit")
                upstream_unit = str(matched.get("unit") or "")
                message = str(matched.get("message") or f"{check_id}: {raw_status}")
                obj_ref = matched.get("object_ref")
                if isinstance(obj_ref, str) and obj_ref and obj_ref not in resolved_objects:
                  resolved_objects.append(obj_ref)
            else:
              assess = str(result.get("assessment", "indeterminate"))
              raw_status = assess if assess in {"pass", "fail", "indeterminate"} else "indeterminate"
              message = f"Engineering adapter {adapter} assessment={raw_status}."

  elif kind == "scenario":
    scenario = v["scenario"].strip()
    backend = v.get("backend", "scipy")
    variable = v.get("variable")
    err_key = f"scenario:{scenario}::{backend}"
    results_path = _scenario_results_path(root, project_build, scenario, backend)
    evidence_ref = results_path.relative_to(root).as_posix()
    if err_key in execution_errors:
      raw_status = "error"
      freshness = "error"
      message = execution_errors[err_key]
    else:
      is_fresh, sc_freshness, _ = _scenario_is_fresh(
        root, project_build, scenario, backend, current_input_digest, stamps, max_input_mtime_ns
      )
      freshness = sc_freshness
      if not is_fresh:
        raw_status = "indeterminate" if sc_freshness != "error" else "error"
        message = f"Scenario {scenario} ({backend}) results are {sc_freshness}; run evaluation to update evidence."
      else:
        try:
          payload = json.loads(results_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
          raw_status = "error"
          freshness = "error"
          message = f"Cannot parse scenario results {evidence_ref}: {error}"
          payload = None
        if isinstance(payload, dict):
          if variable:
            assertions = [
              a
              for a in (payload.get("assertions") or [])
              if isinstance(a, dict)
              and a.get("variable") == variable
              and (v.get("operator") is None or a.get("operator") == v.get("operator"))
            ]
            if not assertions:
              raw_status = "indeterminate"
              message = f"Assertion for variable {variable!r} not found in {evidence_ref}."
            else:
              idx = int(v.get("assertion_index", 0))
              if idx < 0 or idx >= len(assertions):
                raw_status = "indeterminate"
                message = f"Assertion index {idx} out of range for variable {variable!r}."
              else:
                picked = assertions[idx]
                a_status = str(picked.get("status", "indeterminate"))
                raw_status = a_status if a_status in {"pass", "fail", "indeterminate", "error"} else "indeterminate"
                actual = picked.get("actual")
                upstream_limit = picked.get("value")
                upstream_unit = str(picked.get("unit") or "")
                message = (
                  f"{variable} actual={actual} {upstream_unit} "
                  f"(scenario assertion {picked.get('operator', '')} {upstream_limit} {upstream_unit})"
                ).strip()
                prefix = variable.rsplit(".", 1)[0] if "." in variable else variable
                if prefix and prefix not in resolved_objects:
                  resolved_objects.append(prefix)
          else:
            sc_status = str(payload.get("status", "indeterminate"))
            raw_status = sc_status if sc_status in {"pass", "fail", "indeterminate", "error"} else "indeterminate"
            message = f"Scenario {scenario} ({backend}) overall status={raw_status}."

  elif kind == "pex-budget":
    discipline = v.get("discipline")
    entity_id = v.get("entity_id")
    parameter = v.get("parameter")
    check_mode = v.get("check", "budget")
    err_key = "pex"
    if err_key in execution_errors:
      raw_status = "error"
      freshness = "error"
      message = execution_errors[err_key]
    elif not pex_artifacts:
      raw_status = "indeterminate"
      freshness = "missing"
      message = "No PEX artifacts found; run `texsys pex extract`."
    elif pex_freshness != "current":
      raw_status = "indeterminate"
      freshness = pex_freshness
      message = f"PEX artifacts are {pex_freshness} for current inputs; re-extract required."
    else:
      freshness = "current"
      selected_artifacts = [
        (p, d) for p, d in pex_artifacts if discipline is None or d.get("discipline") == discipline
      ]
      if not selected_artifacts:
        raw_status = "indeterminate"
        message = f"No PEX artifact matches discipline={discipline!r}."
      else:
        evidence_ref = selected_artifacts[0][0].relative_to(root).as_posix()
        if check_mode == "lvs":
          bad_lvs = []
          for p, d in selected_artifacts:
            lvs = d.get("lvs") or {}
            if lvs.get("open") or lvs.get("orphan") or lvs.get("unrouted"):
              bad_lvs.append(
                f"{d.get('discipline')}: open={len(lvs.get('open', []))} "
                f"orphan={len(lvs.get('orphan', []))} unrouted={len(lvs.get('unrouted', []))}"
              )
          if bad_lvs:
            raw_status = "fail"
            message = "PEX LVS mismatch: " + "; ".join(bad_lvs)
          else:
            raw_status = "pass"
            message = "PEX LVS matched across all selected nets."
        else:
          matched_checks: list[tuple[Path, dict[str, Any], dict[str, Any]]] = []
          for p, d in selected_artifacts:
            for net in (d.get("nets") or {}).values():
              if not isinstance(net, dict):
                continue
              net_ent = net.get("entity_id")
              net_inst = net.get("target_instance")
              if entity_id and entity_id not in {net_ent, net_inst, net.get("net_id")}:
                continue
              for chk in net.get("budget_checks") or []:
                if not isinstance(chk, dict):
                  continue
                if parameter and chk.get("parameter") != parameter:
                  continue
                matched_checks.append((p, net, chk))
          if not matched_checks:
            raw_status = "indeterminate"
            message = f"No PEX budget check matched entity={entity_id!r}, parameter={parameter!r}."
          else:
            p, net, chk = matched_checks[0]
            evidence_ref = p.relative_to(root).as_posix()
            c_status = str(chk.get("status", "indeterminate"))
            if any(item[2].get("status") == "fail" for item in matched_checks):
              raw_status = "fail"
              p, net, chk = next(item for item in matched_checks if item[2].get("status") == "fail")
              evidence_ref = p.relative_to(root).as_posix()
            else:
              raw_status = c_status if c_status in {"pass", "fail", "indeterminate"} else "indeterminate"
            actual = chk.get("actual")
            upstream_limit = chk.get("budget_max") if chk.get("budget_max") is not None else chk.get("budget_min")
            upstream_unit = str(chk.get("unit") or "")
            message = (
              f"PEX {net.get('entity_id')}.{chk.get('parameter')}={actual} {upstream_unit} "
              f"(status={raw_status})"
            ).strip()
            if net.get("entity_id") and net["entity_id"] not in resolved_objects:
              resolved_objects.append(net["entity_id"])

  elif kind == "package-test":
    test_name = v.get("test_name")
    metric = v.get("metric")
    err_key = "package_test"
    results_path = root / project_build / "tests" / "results.json"
    evidence_ref = results_path.relative_to(root).as_posix()
    if err_key in execution_errors:
      raw_status = "error"
      freshness = "error"
      message = execution_errors[err_key]
    else:
      is_fresh, pt_freshness, _ = _package_test_is_fresh(
        root, project_build, current_input_digest, stamps, max_input_mtime_ns
      )
      freshness = pt_freshness
      if not is_fresh:
        raw_status = "indeterminate"
        message = f"Package test results {evidence_ref} are {pt_freshness}; run `texsys test`."
      else:
        try:
          payload = json.loads(results_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
          raw_status = "error"
          freshness = "error"
          message = f"Cannot parse {evidence_ref}: {error}"
          payload = None
        if isinstance(payload, dict):
          items = [
            item
            for item in (payload.get("results") or [])
            if isinstance(item, dict) and (not test_name or item.get("name") == test_name)
          ]
          if not items:
            raw_status = "indeterminate"
            message = f"No package test result matched test_name={test_name!r}."
          else:
            picked_item = items[0]
            if metric:
              assertions = [
                a
                for a in (picked_item.get("assertions") or [])
                if isinstance(a, dict) and a.get("metric") == metric
              ]
              if not assertions:
                raw_status = "indeterminate"
                message = f"Metric {metric!r} not found in test {picked_item.get('name')!r}."
              else:
                a = assertions[0]
                a_status = str(a.get("status", "indeterminate"))
                raw_status = a_status if a_status in {"pass", "fail", "indeterminate", "error"} else "indeterminate"
                actual = a.get("actual")
                upstream_limit = a.get("expected")
                message = f"{picked_item.get('name')}.{metric} actual={actual} ({raw_status})"
            else:
              t_status = str(picked_item.get("status", "indeterminate"))
              raw_status = t_status if t_status in {"pass", "fail", "indeterminate", "error"} else "indeterminate"
              message = f"Package test {picked_item.get('name')} status={raw_status}."

  elif kind == "manual-signoff":
    artifact_rel = v["artifact"].strip()
    reviewer = v["reviewer"].strip()
    expected_digest = v.get("evidence_digest")
    evidence_ref = artifact_rel
    ok, artifact_path, path_err = _check_safe_relative_path(root, artifact_rel)
    if not ok or artifact_path is None:
      raw_status = "indeterminate"
      freshness = "missing"
      message = path_err or f"Manual sign-off artifact missing: {artifact_rel}"
    elif not isinstance(expected_digest, str) or not expected_digest.startswith("sha256:"):
      raw_status = "indeterminate"
      freshness = "unpinned"
      message = (
        f"Manual sign-off by {reviewer} requires pinned evidence_digest (sha256:...) "
        f"for {artifact_rel} (current: {file_digest(artifact_path)})."
      )
    else:
      actual_digest = file_digest(artifact_path)
      if actual_digest != expected_digest:
        raw_status = "fail"
        freshness = "stale"
        message = (
          f"REQ_SIGNOFF_DIGEST_MISMATCH: Sign-off artifact {artifact_rel} changed "
          f"(expected {expected_digest[:20]}..., got {actual_digest[:20]}...)."
        )
      else:
        raw_status = "pass"
        freshness = "current"
        message = f"Manual sign-off verified by {reviewer} ({artifact_rel}, {actual_digest[:20]}...)."

  # Apply declared performance budget cross-check whenever a budget is bound
  budget_decl = budgets[req["budget_id"]] if req.get("budget_id") else req.get("budget")
  budget_eval: dict[str, Any] | None = None
  if budget_decl is not None:
    if freshness == "current" and _is_finite_number(actual):
      budget_eval = _evaluate_budget(actual, budget_decl)
      if not budget_eval["passed"]:
        raw_status = "fail"
        message = (
          f"{message}; budget violated: {budget_eval['actual']} {budget_eval['unit']} "
          f"does not satisfy {budget_eval['operator']} {budget_eval['limit']} {budget_eval['unit']}"
        ).strip("; ")
    else:
      budget_eval = {
        "budget_id": budget_decl.get("id"),
        "operator": budget_decl["operator"],
        "limit": budget_decl["limit"],
        "unit": budget_decl.get("unit", ""),
        "actual": actual,
        "passed": False if raw_status in {"fail", "error"} else None,
        "margin": None,
        "margin_pct": None,
        "utilization_pct": None,
        "budget_status": "indeterminate",
      }

  waiver = _evaluate_waiver(root, req.get("waiver"))
  effective_status = raw_status
  waiver_diag: dict[str, Any] | None = None
  if waiver is not None:
    if not waiver["valid"]:
      waiver_diag = {"code": waiver["code"], "message": waiver["message"]}
      if raw_status == "pass":
        # Invalid/expired waiver on a passing requirement still warns, does not hide failure
        pass
    elif raw_status in {"fail", "indeterminate"}:
      effective_status = "waived"

  return {
    "id": req["id"],
    "title": req["title"],
    "description": req["description"],
    "source_ref": req["source_ref"],
    "tier": req["tier"],
    "priority": req["priority"],
    "source_file": req["source_file"],
    "json_pointer": req["json_pointer"],
    "objects": resolved_objects,
    "verification": v,
    "freshness": freshness,
    "raw_status": raw_status,
    "effective_status": effective_status,
    "evidence_ref": evidence_ref,
    "actual": actual,
    "upstream_limit": upstream_limit,
    "unit": (budget_eval["unit"] if budget_eval and budget_eval["unit"] else upstream_unit),
    "budget": budget_eval,
    "waiver": waiver,
    "waiver_diagnostic": waiver_diag,
    "message": message,
  }


def _compute_report(
  suite: dict[str, Any],
  *,
  profile: str,
  tier: str | None,
  selected: list[dict[str, Any]],
  plan: dict[str, Any],
  current_input_digest: str,
  executed_actions: list[dict[str, Any]],
  req_records: list[dict[str, Any]],
) -> dict[str, Any]:
  project = suite["project"]
  mandatory_statuses = {
    (r["raw_status"] if r["effective_status"] == "waived" else r["effective_status"])
    for r in req_records
    if r["priority"] == "mandatory" and r["effective_status"] != "waived"
  }
  # Any invalid/expired waiver on a failing/indeterminate requirement keeps raw_status
  overall_status = _combined_status(mandatory_statuses, empty="pass")

  passed = sum(1 for r in req_records if r["effective_status"] == "pass")
  failed = sum(1 for r in req_records if r["effective_status"] == "fail")
  indeterminate = sum(1 for r in req_records if r["effective_status"] == "indeterminate")
  errored = sum(1 for r in req_records if r["effective_status"] == "error")
  waived = sum(1 for r in req_records if r["effective_status"] == "waived")
  verified_count = sum(1 for r in req_records if r["effective_status"] in {"pass", "waived"})
  total = len(req_records)
  coverage_pct = round((verified_count / total) * 100.0, 2) if total else 100.0

  budget_warnings = sum(1 for r in req_records if r.get("budget") and r["budget"]["budget_status"] == "warning")
  budget_exceeded = sum(1 for r in req_records if r.get("budget") and r["budget"]["budget_status"] == "exceeded")

  object_trace: dict[str, list[dict[str, Any]]] = {}
  for r in req_records:
    for obj in r["objects"]:
      object_trace.setdefault(obj, []).append(
        {
          "requirement_id": r["id"],
          "title": r["title"],
          "tier": r["tier"],
          "priority": r["priority"],
          "status": r["effective_status"],
          "budget_status": r["budget"]["budget_status"] if r.get("budget") else None,
        }
      )

  budgets_summary: list[dict[str, Any]] = []
  for bid, bdecl in suite["budgets"].items():
    consumers = [r for r in req_records if r.get("budget") and r["budget"].get("budget_id") == bid]
    budgets_summary.append(
      {
        "id": bid,
        "metric": bdecl.get("metric"),
        "operator": bdecl["operator"],
        "limit": bdecl["limit"],
        "unit": bdecl.get("unit", ""),
        "consumers": [
          {
            "requirement_id": r["id"],
            "actual": r["budget"]["actual"],
            "margin": r["budget"]["margin"],
            "margin_pct": r["budget"]["margin_pct"],
            "budget_status": r["budget"]["budget_status"],
            "effective_status": r["effective_status"],
          }
          for r in consumers
        ],
      }
    )

  payload: dict[str, Any] = {
    "schema_version": REQUIREMENTS_TRACE_SCHEMA_VERSION,
    "project": project.name,
    "suite": suite["suite_name"],
    "profile": profile,
    "tier": tier,
    "created_at": timestamp(),
    "input_digest": current_input_digest,
    "suite_digest": suite["suite_digest"],
    "files": suite["files"],
    "status": overall_status,
    "summary": {
      "total": total,
      "mandatory": sum(1 for r in req_records if r["priority"] == "mandatory"),
      "advisory": sum(1 for r in req_records if r["priority"] == "advisory"),
      "passed": passed,
      "failed": failed,
      "indeterminate": indeterminate,
      "error": errored,
      "waived": waived,
      "coverage_pct": coverage_pct,
      "budget_warnings": budget_warnings,
      "budget_exceeded": budget_exceeded,
    },
    "execution_plan": plan,
    "executed_actions": executed_actions,
    "budgets": budgets_summary,
    "requirements": req_records,
    "object_trace": dict(sorted(object_trace.items())),
    "artifacts": {
      "json": f"{project.build}/{_TRACE_JSON_REL}",
      "markdown": f"{project.build}/{_TRACE_MD_REL}",
    },
  }
  payload["record_digest"] = canonical_digest({k: v for k, v in payload.items() if k != "record_digest"})
  return payload


def _write_trace_reports(root: Path, build_dir: str, report: dict[str, Any]) -> None:
  build_root = root / build_dir
  write_json(build_root / _TRACE_JSON_REL, report)
  md_path = build_root / _TRACE_MD_REL
  md_path.parent.mkdir(parents=True, exist_ok=True)
  md_path.write_text(format_requirements_markdown(report) + "\n", encoding="utf-8")


def trace_requirements(
  path: Path,
  *,
  profile: str | None = None,
  tier: str | None = None,
  write_reports: bool = True,
) -> dict[str, Any]:
  """Trace declared requirements against existing project evidence without running solvers."""
  return verify_requirements(
    path,
    profile=profile,
    tier=tier,
    execute=False,
    dry_run=False,
    write_reports=write_reports,
  )


def verify_requirements(
  path: Path,
  *,
  profile: str | None = None,
  tier: str | None = None,
  execute: bool = True,
  dry_run: bool = False,
  write_reports: bool = True,
) -> dict[str, Any]:
  """Verify requirements and performance budgets, optionally executing missing/stale verifiers."""
  suite = load_requirements_suite(path)
  root = suite["root"]
  project = suite["project"]
  build_root = root / project.build

  selected_profile, selected_tier, selected = _select_requirements(suite, profile=profile, tier=tier)
  plan = _build_execution_plan(selected)

  records = input_records(root, project.source, project.assets)
  current_input_digest = canonical_digest(records)
  max_mtime_ns = _max_input_mtime_ns(root, records)
  stamps = _load_stamps(build_root)
  stamps_dirty = False
  executed_actions: list[dict[str, Any]] = []
  execution_errors: dict[str, str] = {}

  if execute and not dry_run:
    if plan["build_targets"]:
      fresh, _ = _build_is_fresh_for_targets(root, project.build, plan["build_targets"], current_input_digest)
      if not fresh:
        try:
          res = build_project(root, targets=tuple(plan["build_targets"]))
          executed_actions.append({"kind": "build-target", "targets": plan["build_targets"], "status": res.status})
        except Exception as error:
          msg = str(error)
          for t in plan["build_targets"]:
            execution_errors[f"build:{t}"] = msg
          executed_actions.append({"kind": "build-target", "targets": plan["build_targets"], "status": "error", "error": msg})

    for adapter in plan["engineering_adapters"]:
      try:
        state = inspect_engineering(root, adapter)
        latest = state.get("latest")
        if not isinstance(latest, dict) or not latest.get("current"):
          run_res = run_engineering(root, adapter)
          executed_actions.append(
            {
              "kind": "engineering-check",
              "adapter": adapter,
              "status": run_res.get("result", {}).get("assessment", "indeterminate"),
              "run_id": run_res.get("run_id"),
            }
          )
      except Exception as error:
        msg = str(error)
        execution_errors[f"eng:{adapter}"] = msg
        executed_actions.append({"kind": "engineering-check", "adapter": adapter, "status": "error", "error": msg})

    for sc_item in plan["scenarios"]:
      sc = sc_item["scenario"]
      be = sc_item["backend"]
      is_fresh, _, _ = _scenario_is_fresh(
        root, project.build, sc, be, current_input_digest, stamps, max_mtime_ns
      )
      if not is_fresh:
        try:
          res = evaluate_project(root, sc, backend=be)
          results_path = _scenario_results_path(root, project.build, sc, be)
          stamps["scenarios"][f"{sc}::{be}"] = {
            "input_digest": current_input_digest,
            "results_digest": file_digest(results_path) if results_path.is_file() else None,
          }
          stamps_dirty = True
          executed_actions.append({"kind": "scenario", "scenario": sc, "backend": be, "status": res.status})
        except Exception as error:
          msg = str(error)
          execution_errors[f"scenario:{sc}::{be}"] = msg
          executed_actions.append({"kind": "scenario", "scenario": sc, "backend": be, "status": "error", "error": msg})

    if plan["pex_extract"]:
      pex_artifacts = load_pex_artifacts(root)
      pex_fresh, _ = _pex_is_fresh(root, pex_artifacts, current_input_digest, stamps, max_mtime_ns)
      if not pex_fresh:
        try:
          res = extract_pex(root)
          stamps["pex"] = {"input_digest": current_input_digest}
          stamps_dirty = True
          executed_actions.append({"kind": "pex-budget", "status": res.status})
        except Exception as error:
          msg = str(error)
          execution_errors["pex"] = msg
          executed_actions.append({"kind": "pex-budget", "status": "error", "error": msg})

    if plan["package_test"]:
      pt_fresh, _, _ = _package_test_is_fresh(root, project.build, current_input_digest, stamps, max_mtime_ns)
      if not pt_fresh:
        try:
          res = test_project(root)
          results_path = root / project.build / "tests" / "results.json"
          stamps["package_test"] = {
            "input_digest": current_input_digest,
            "results_digest": file_digest(results_path) if results_path.is_file() else None,
          }
          stamps_dirty = True
          executed_actions.append({"kind": "package-test", "status": res.status})
        except Exception as error:
          msg = str(error)
          execution_errors["package_test"] = msg
          executed_actions.append({"kind": "package-test", "status": "error", "error": msg})

    if stamps_dirty:
      _save_stamps(build_root, stamps)

  # Collect current snapshots for evidence resolution
  formal_res = check_project(root)
  formal_cache = {"files": formal_res.files, "diagnostics": formal_res.diagnostics}

  build_fresh_flag, build_payload = _build_is_fresh_for_targets(
    root, project.build, plan["build_targets"], current_input_digest
  )
  build_freshness = "current" if build_fresh_flag else ("missing" if build_payload is None else "stale")

  pex_artifacts = load_pex_artifacts(root)
  _, pex_freshness = _pex_is_fresh(root, pex_artifacts, current_input_digest, stamps, max_mtime_ns)

  engineering_cache: dict[str, dict[str, Any]] = {}
  req_records = [
    _resolve_requirement_evidence(
      req,
      root=root,
      project_build=project.build,
      current_input_digest=current_input_digest,
      max_input_mtime_ns=max_mtime_ns,
      stamps=stamps,
      budgets=suite["budgets"],
      formal_cache=formal_cache,
      build_payload=build_payload,
      build_freshness=build_freshness,
      engineering_cache=engineering_cache,
      pex_artifacts=pex_artifacts,
      pex_freshness=pex_freshness,
      execution_errors=execution_errors,
    )
    for req in selected
  ]

  report = _compute_report(
    suite,
    profile=selected_profile,
    tier=selected_tier,
    selected=selected,
    plan=plan,
    current_input_digest=current_input_digest,
    executed_actions=executed_actions,
    req_records=req_records,
  )
  if dry_run:
    report["dry_run"] = True
  elif write_reports:
    _write_trace_reports(root, project.build, report)
  return report


def format_requirements_text(report: dict[str, Any]) -> str:
  s = report["summary"]
  lines = [
    f"Requirements ({report['project']} | profile={report['profile']}): {report['status']}",
    f"Summary: total={s['total']} pass={s['passed']} fail={s['failed']} "
    f"indeterminate={s['indeterminate']} error={s['error']} waived={s['waived']} "
    f"coverage={s['coverage_pct']}%",
  ]
  for r in report["requirements"]:
    budget_txt = ""
    if r.get("budget") and r["budget"].get("actual") is not None:
      b = r["budget"]
      budget_txt = (
        f" [actual={b['actual']} {b['unit']} vs {b['operator']} {b['limit']} {b['unit']}, "
        f"margin={b['margin']} ({b['margin_pct']}%), budget={b['budget_status']}]"
      )
    lines.append(
      f"  [{r['effective_status'].upper()}] {r['id']} ({r['tier']}/{r['priority']}): "
      f"{r['title']} (freshness={r['freshness']}){budget_txt}"
    )
    if r["effective_status"] != "pass" and r.get("message"):
      lines.append(f"    -> {r['message']}")
  return "\n".join(lines)


def format_requirements_markdown(report: dict[str, Any]) -> str:
  s = report["summary"]
  lines = [
    f"## Texsys Requirements & Budget Traceability — `{report['project']}`",
    "",
    f"- **Suite**: `{report['suite']}`",
    f"- **Profile**: `{report['profile']}`" + (f" (tier=`{report['tier']}`)" if report.get("tier") else ""),
    f"- **Overall Status**: `{report['status']}`",
    f"- **Coverage**: `{s['passed'] + s['waived']}/{s['total']}` (`{s['coverage_pct']}%`) — "
    f"pass=`{s['passed']}`, fail=`{s['failed']}`, indeterminate=`{s['indeterminate']}`, "
    f"error=`{s['error']}`, waived=`{s['waived']}`",
    f"- **Budgets**: warnings=`{s['budget_warnings']}`, exceeded=`{s['budget_exceeded']}`",
    "",
    "| ID | Title | Tier | Priority | Status | Freshness | Actual / Budget | Margin | Evidence |",
    "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
  ]
  for r in report["requirements"]:
    b = r.get("budget")
    if b and b.get("actual") is not None:
      actual_cell = f"`{b['actual']} {b['unit']}` / `{b['operator']} {b['limit']} {b['unit']}`"
      margin_cell = f"`{b['margin']}` (`{b['margin_pct']}%`)" if b.get("margin_pct") is not None else f"`{b['margin']}`"
    elif r.get("actual") is not None:
      actual_cell = f"`{r['actual']} {r.get('unit', '')}`"
      margin_cell = "—"
    else:
      actual_cell = "—"
      margin_cell = "—"
    ev = f"`{r['evidence_ref']}`" if r.get("evidence_ref") else "—"
    status_cell = f"`{r['effective_status']}`"
    if r["effective_status"] == "waived":
      status_cell = f"`waived` (raw=`{r['raw_status']}`)"
    lines.append(
      f"| `{r['id']}` | {r['title']} | `{r['tier']}` | `{r['priority']}` | "
      f"{status_cell} | `{r['freshness']}` | {actual_cell} | {margin_cell} | {ev} |"
    )

  non_passing = [r for r in report["requirements"] if r["effective_status"] != "pass" or r.get("waiver_diagnostic")]
  if non_passing:
    lines.append("")
    lines.append("### Findings & Waivers")
    for r in non_passing:
      lines.append(f"- **`{r['id']}`** (`{r['effective_status']}`): {r.get('message') or 'No details.'}")
      if r.get("waiver_diagnostic"):
        wd = r["waiver_diagnostic"]
        lines.append(f"  - Waiver diagnostic `{wd['code']}`: {wd['message']}")

  return "\n".join(lines)


def write_requirements_junit_xml(target: Path, report: dict[str, Any]) -> Path:
  """Write standard JUnit XML for requirements traceability results."""
  resolved = target.expanduser().resolve()
  resolved.parent.mkdir(parents=True, exist_ok=True)

  testsuites = ET.Element("testsuites", name=f"texsys:requirements:{report['profile']}")
  suite_name = f"texsys:requirements:{report['project']}:{report['profile']}"
  testsuite = ET.SubElement(testsuites, "testsuite", name=suite_name)

  total = 0
  failures = 0
  errors = 0
  skipped = 0

  for req in report["requirements"]:
    total += 1
    eff = req["effective_status"]
    tc = ET.SubElement(
      testsuite,
      "testcase",
      classname=f"requirements.{req['tier']}.{req['priority']}",
      name=f"{req['id']}: {req['title']}",
    )
    if eff == "fail":
      if req["priority"] == "advisory":
        skipped += 1
        el = ET.SubElement(tc, "skipped", message=f"Advisory requirement failed: {req.get('message', '')}")
        el.text = req.get("message", "")
      else:
        failures += 1
        el = ET.SubElement(tc, "failure", message=req.get("message") or f"{req['id']} failed")
        el.text = f"raw_status={req['raw_status']} freshness={req['freshness']} evidence={req.get('evidence_ref')}"
    elif eff == "indeterminate":
      if req["priority"] == "advisory":
        skipped += 1
        el = ET.SubElement(tc, "skipped", message=f"Advisory indeterminate: {req.get('message', '')}")
        el.text = req.get("message", "")
      else:
        errors += 1
        el = ET.SubElement(tc, "error", message=req.get("message") or f"{req['id']} indeterminate")
        el.text = f"freshness={req['freshness']} evidence={req.get('evidence_ref')}"
    elif eff == "error":
      errors += 1
      el = ET.SubElement(tc, "error", message=req.get("message") or f"{req['id']} execution error")
      el.text = f"freshness={req['freshness']}"
    elif eff == "waived":
      skipped += 1
      w = req.get("waiver") or {}
      el = ET.SubElement(tc, "skipped", message=f"Waived ({w.get('id', 'waiver')}): {w.get('reason', '')}")
      el.text = f"approved_by={w.get('approved_by')} raw_status={req['raw_status']}"

  testsuite.set("tests", str(total))
  testsuite.set("failures", str(failures))
  testsuite.set("errors", str(errors))
  testsuite.set("skipped", str(skipped))
  testsuites.set("tests", str(total))
  testsuites.set("failures", str(failures))
  testsuites.set("errors", str(errors))

  tree = ET.ElementTree(testsuites)
  ET.indent(tree, space="  ")
  tree.write(resolved, encoding="utf-8", xml_declaration=True)
  return resolved
