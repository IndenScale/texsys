"""Declarative Sign-Off Deck specification, immutable packaging, detached attestation, and offline verification.

Implements ADR-0041 and spec/engineering/03-signoff-deck.md:
- Declarative `.deck.json` specs live in versioned `src/` without runtime outputs or signatures
  (preventing self-referential `input_digest` invalidation cycles).
- Sealed `.txdeck` directories and deterministic `.txdeck.tar.gz` archives capture the 6 dimensions:
  baseline, scope, disciplines, principals, rule sets & solver toolchains, and check verdicts/deliverables.
- Detached attestations (`attestations/*.sig.json`) bind to `deck_digest` via asymmetric OpenSSL
  signatures (Ed25519/ECDSA/RSA), HMAC-SHA256, or structured engineering statements without mutating `deck_digest`.
"""

from __future__ import annotations

import base64
from contextlib import contextmanager
import gzip
import hashlib
import hmac
from importlib import metadata
import io
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shutil
import subprocess
import tarfile
import tempfile
import tomllib
from typing import Any, Iterator

from texsys.build_records import build_freshness, distribution_versions, input_records, timestamp
from texsys.dependencies import LOCK_NAME, lock_project
from texsys.diagnostics import collect_project_diagnostics, diagnostics_to_sarif
from texsys.engineering import _discover as discover_engineering_adapters, inspect_engineering, run_engineering
from texsys.evidence import canonical_digest, file_digest, write_json
from texsys.execution import build_project, evaluate_project
from texsys.formal import VALUE_STATES, DuplicateKeyError, _load_json, check_project
from texsys.project import MANIFEST_NAME, ProjectError, inspect_project
from texsys.requirements import discover_requirements_files, trace_requirements, verify_requirements

SIGNOFF_SPEC_SCHEMA_VERSION = 1
SIGNOFF_DECK_SCHEMA_VERSION = 1
SIGNOFF_ATTESTATION_SCHEMA_VERSION = 1
SIGNOFF_DIFF_SCHEMA_VERSION = 1

PACK_MODES = ("full", "manifest-only")
ATTESTATION_DECISIONS = ("approved", "approved-with-waivers", "rejected")
VERIFICATION_LEVELS = ("cryptographic-signature", "hmac-signature", "declared-statement")

_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
_SHA256_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_PDK_SUFFIXES = (".lib", ".fmu", ".lef.json")


def _texsys_version() -> str:
  try:
    return metadata.version("texsys")
  except metadata.PackageNotFoundError:
    return "0.1.1"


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


def _safe_rel_posix(raw: Any, label: str) -> str:
  if not isinstance(raw, str) or not raw.strip() or "\\" in raw or "\0" in raw:
    raise ProjectError(f"{label} must be a non-empty POSIX relative path.")
  rel = PurePosixPath(raw.strip())
  if rel.is_absolute() or ".." in rel.parts or rel.as_posix() != raw.strip():
    raise ProjectError(f"{label} must stay inside the root without '..': {raw!r}")
  if any(part.startswith(".stage-") for part in rel.parts):
    raise ProjectError(f"{label} cannot reference internal build staging paths: {raw!r}")
  return rel.as_posix()


def _slugify(value: str) -> str:
  cleaned = re.sub(r"[^A-Za-z0-9_-]+", "-", value.strip()).strip("-_").lower()
  return cleaned or "principal"


def discover_signoff_deck_files(root: Path, source_dir: str = "src") -> tuple[Path, ...]:
  """Discover `src/signoff.deck.json` and `src/**/*.deck.json` without symlinks."""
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
  candidates = [src_root / "signoff.deck.json", *sorted(src_root.rglob("*.deck.json"))]
  for item in candidates:
    if not item.exists() and not item.is_symlink():
      continue
    if item.is_symlink() or item.resolve() != item:
      raise ProjectError(f"Sign-Off Deck spec cannot use symlinks: {item.relative_to(resolved_root)}")
    if not item.is_file() or not item.is_relative_to(src_root):
      continue
    if item not in seen:
      seen.add(item)
      found.append(item)
  return tuple(sorted(found, key=lambda p: p.relative_to(resolved_root).as_posix()))


def _normalize_str_list(raw: Any, label: str) -> list[str]:
  if raw is None:
    return []
  if not isinstance(raw, list) or not all(isinstance(x, str) and x.strip() for x in raw):
    raise ProjectError(f"{label} must be an array of non-empty strings.")
  return list(dict.fromkeys(x.strip() for x in raw))


def _normalize_disciplines(raw: Any, label: str) -> list[dict[str, Any]]:
  if raw is None:
    return []
  items: list[tuple[str, Any]] = []
  if isinstance(raw, dict):
    items = [(str(k), v) for k, v in raw.items()]
  elif isinstance(raw, list):
    for idx, entry in enumerate(raw):
      if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
        raise ProjectError(f"{label}[{idx}] must be an object with string 'id'.")
      items.append((entry["id"], entry))
  else:
    raise ProjectError(f"{label} must be an object or array.")

  seen: set[str] = set()
  normalized: list[dict[str, Any]] = []
  for raw_id, entry in items:
    disc_id = raw_id.strip()
    if not _SLUG_RE.fullmatch(disc_id):
      raise ProjectError(f"{label}.{disc_id}: discipline id must match {_SLUG_RE.pattern}.")
    if disc_id in seen:
      raise ProjectError(f"Duplicate discipline id in Sign-Off Deck spec: {disc_id}")
    seen.add(disc_id)
    if not isinstance(entry, dict):
      raise ProjectError(f"{label}.{disc_id} must be an object.")
    name = entry.get("name")
    if not isinstance(name, str) or not name.strip():
      raise ProjectError(f"{label}.{disc_id}.name must be a non-empty string.")
    req_artifacts = [
      _safe_rel_posix(p, f"{label}.{disc_id}.required_artifacts")
      for p in _normalize_str_list(entry.get("required_artifacts"), f"{label}.{disc_id}.required_artifacts")
    ]
    open_items = _normalize_str_list(entry.get("open_items"), f"{label}.{disc_id}.open_items")
    stage = entry.get("current_stage")
    if stage is not None and (not isinstance(stage, str) or not stage.strip()):
      raise ProjectError(f"{label}.{disc_id}.current_stage must be a non-empty string when provided.")
    lead_role = entry.get("lead_role")
    if lead_role is not None and (not isinstance(lead_role, str) or not _SLUG_RE.fullmatch(lead_role.strip())):
      raise ProjectError(f"{label}.{disc_id}.lead_role must be a valid role slug when provided.")
    normalized.append(
      {
        "id": disc_id,
        "name": name.strip(),
        "current_stage": stage.strip() if isinstance(stage, str) else None,
        "lead_role": lead_role.strip() if isinstance(lead_role, str) else None,
        "required_artifacts": req_artifacts,
        "open_items": open_items,
      }
    )
  return sorted(normalized, key=lambda d: d["id"])


def _normalize_principals(raw: Any, label: str) -> list[dict[str, Any]]:
  if raw is None:
    return []
  if not isinstance(raw, list):
    raise ProjectError(f"{label} must be an array.")
  seen_roles: set[str] = set()
  out: list[dict[str, Any]] = []
  for idx, entry in enumerate(raw):
    item_label = f"{label}[{idx}]"
    if not isinstance(entry, dict):
      raise ProjectError(f"{item_label} must be an object.")
    role = entry.get("role")
    title = entry.get("title")
    if not isinstance(role, str) or not _SLUG_RE.fullmatch(role.strip()):
      raise ProjectError(f"{item_label}.role must match {_SLUG_RE.pattern}.")
    role = role.strip()
    if role in seen_roles:
      raise ProjectError(f"Duplicate principal role in Sign-Off Deck spec: {role}")
    seen_roles.add(role)
    if not isinstance(title, str) or not title.strip():
      raise ProjectError(f"{item_label}.title must be a non-empty string.")
    required = entry.get("required", True)
    if type(required) is not bool:
      raise ProjectError(f"{item_label}.required must be a boolean.")
    fp = entry.get("expected_key_fingerprint")
    if fp is not None and (not isinstance(fp, str) or not _SHA256_RE.fullmatch(fp.strip())):
      raise ProjectError(f"{item_label}.expected_key_fingerprint must be 'sha256:<64 hex chars>'.")
    expected_principal = entry.get("expected_principal")
    if expected_principal is not None and (not isinstance(expected_principal, str) or not expected_principal.strip()):
      raise ProjectError(f"{item_label}.expected_principal must be a non-empty string when provided.")
    org = entry.get("organization")
    disc = entry.get("discipline")
    out.append(
      {
        "role": role,
        "title": title.strip(),
        "organization": org.strip() if isinstance(org, str) and org.strip() else None,
        "discipline": disc.strip() if isinstance(disc, str) and disc.strip() else None,
        "required": required,
        "expected_principal": expected_principal.strip() if isinstance(expected_principal, str) else None,
        "expected_key_fingerprint": fp.strip() if isinstance(fp, str) else None,
      }
    )
  return out


def _validate_deck_spec(doc: Any, rel_path: str) -> dict[str, Any]:
  if not isinstance(doc, dict):
    raise ProjectError(f"Sign-Off Deck spec {rel_path} must contain a JSON object.")
  forbidden_runtime_keys = {"deck_digest", "verification_and_reports", "attestations", "created_at", "run_id"} & set(doc)
  if forbidden_runtime_keys:
    joined = ", ".join(sorted(forbidden_runtime_keys))
    raise ProjectError(
      f"Sign-Off Deck spec {rel_path} cannot contain runtime/attestation fields ({joined}); keep src/ declarative."
    )
  if doc.get("schema_version") != SIGNOFF_SPEC_SCHEMA_VERSION:
    raise ProjectError(f"{rel_path} must declare schema_version = {SIGNOFF_SPEC_SCHEMA_VERSION}.")
  deck_id = doc.get("deck_id")
  if not isinstance(deck_id, str) or not _SLUG_RE.fullmatch(deck_id.strip()):
    raise ProjectError(f"{rel_path}: deck_id must match {_SLUG_RE.pattern}.")
  title = doc.get("title")
  milestone = doc.get("milestone")
  if not isinstance(title, str) or not title.strip():
    raise ProjectError(f"{rel_path}: title must be a non-empty string.")
  if not isinstance(milestone, str) or not milestone.strip():
    raise ProjectError(f"{rel_path}: milestone must be a non-empty string.")

  prev_digest = doc.get("previous_deck_digest")
  if prev_digest is not None and (not isinstance(prev_digest, str) or not _SHA256_RE.fullmatch(prev_digest.strip())):
    raise ProjectError(f"{rel_path}: previous_deck_digest must be 'sha256:<64 hex chars>'.")

  raw_scope = doc.get("scope")
  if not isinstance(raw_scope, dict) or not isinstance(raw_scope.get("summary"), str) or not raw_scope["summary"].strip():
    raise ProjectError(f"{rel_path}: scope.summary must be a non-empty string.")
  boundaries = raw_scope.get("boundaries", {})
  if not isinstance(boundaries, dict):
    raise ProjectError(f"{rel_path}: scope.boundaries must be a JSON object.")
  scope = {
    "summary": raw_scope["summary"].strip(),
    "boundaries": boundaries,
    "operating_corners": _normalize_str_list(raw_scope.get("operating_corners"), f"{rel_path}#/scope/operating_corners"),
    "exclusions": _normalize_str_list(raw_scope.get("exclusions"), f"{rel_path}#/scope/exclusions"),
    "approved_open_items": _normalize_str_list(
      raw_scope.get("approved_open_items"), f"{rel_path}#/scope/approved_open_items"
    ),
  }

  raw_plan = doc.get("verification_plan")
  if not isinstance(raw_plan, dict):
    raise ProjectError(f"{rel_path}: verification_plan must be a JSON object.")
  formal_check = raw_plan.get("formal_check", True)
  if type(formal_check) is not bool:
    raise ProjectError(f"{rel_path}: verification_plan.formal_check must be a boolean.")
  req_profile = raw_plan.get("requirements_profile")
  if req_profile is not None and (not isinstance(req_profile, str) or not req_profile.strip()):
    raise ProjectError(f"{rel_path}: verification_plan.requirements_profile must be a non-empty string.")
  raw_scenarios = raw_plan.get("scenarios", [])
  if not isinstance(raw_scenarios, list):
    raise ProjectError(f"{rel_path}: verification_plan.scenarios must be an array.")
  scenarios: list[dict[str, str]] = []
  for idx, sc in enumerate(raw_scenarios):
    if not isinstance(sc, dict) or not isinstance(sc.get("scenario"), str):
      raise ProjectError(f"{rel_path}#/verification_plan/scenarios/{idx} must specify 'scenario'.")
    backend = sc.get("backend", "scipy")
    if backend not in {"scipy", "openmodelica"}:
      raise ProjectError(f"{rel_path}#/verification_plan/scenarios/{idx}.backend must be 'scipy' or 'openmodelica'.")
    scenarios.append(
      {
        "scenario": _safe_rel_posix(sc["scenario"], f"{rel_path}#/verification_plan/scenarios/{idx}/scenario"),
        "backend": backend,
      }
    )
  rule_reports = [
    _safe_rel_posix(p, f"{rel_path}#/verification_plan/rule_reports")
    for p in _normalize_str_list(raw_plan.get("rule_reports"), f"{rel_path}#/verification_plan/rule_reports")
  ]
  verification_plan = {
    "formal_check": formal_check,
    "build_targets": _normalize_str_list(raw_plan.get("build_targets"), f"{rel_path}#/verification_plan/build_targets"),
    "engineering_adapters": _normalize_str_list(
      raw_plan.get("engineering_adapters"), f"{rel_path}#/verification_plan/engineering_adapters"
    ),
    "requirements_profile": req_profile.strip() if isinstance(req_profile, str) else None,
    "scenarios": scenarios,
    "rule_reports": rule_reports,
  }

  raw_bindings = doc.get("interface_bindings", [])
  if not isinstance(raw_bindings, list):
    raise ProjectError(f"{rel_path}: interface_bindings must be an array.")
  interface_bindings: list[dict[str, Any]] = []
  for idx, item in enumerate(raw_bindings):
    blabel = f"{rel_path}#/interface_bindings/{idx}"
    if not isinstance(item, dict):
      raise ProjectError(f"{blabel} must be an object.")
    for key in ("contract", "provider_discipline", "consumer_discipline", "artifact"):
      if not isinstance(item.get(key), str) or not item[key].strip():
        raise ProjectError(f"{blabel}.{key} must be a non-empty string.")
    interface_bindings.append(
      {
        "contract": item["contract"].strip(),
        "provider_discipline": item["provider_discipline"].strip(),
        "consumer_discipline": item["consumer_discipline"].strip(),
        "artifact": _safe_rel_posix(item["artifact"], f"{blabel}.artifact"),
        "description": item["description"].strip() if isinstance(item.get("description"), str) else "",
      }
    )

  deliverables = [
    _safe_rel_posix(p, f"{rel_path}#/deliverables")
    for p in _normalize_str_list(doc.get("deliverables"), f"{rel_path}#/deliverables")
  ]
  raw_policy = doc.get("policy", {})
  if not isinstance(raw_policy, dict):
    raise ProjectError(f"{rel_path}: policy must be an object.")
  require_clean_git = raw_policy.get("require_clean_git", False)
  allow_assumed = raw_policy.get("allow_assumed_parameters", True)
  if type(require_clean_git) is not bool or type(allow_assumed) is not bool:
    raise ProjectError(f"{rel_path}: policy flags must be booleans.")

  commitment_level = doc.get("commitment_level")
  if commitment_level is not None and (not isinstance(commitment_level, str) or not commitment_level.strip()):
    raise ProjectError(f"{rel_path}: commitment_level must be a non-empty string when provided.")

  return {
    "schema_version": SIGNOFF_SPEC_SCHEMA_VERSION,
    "deck_id": deck_id.strip(),
    "title": title.strip(),
    "milestone": milestone.strip(),
    "commitment_level": commitment_level.strip() if isinstance(commitment_level, str) else None,
    "previous_deck_digest": prev_digest.strip() if isinstance(prev_digest, str) else None,
    "source_file": rel_path,
    "scope": scope,
    "disciplines": _normalize_disciplines(doc.get("disciplines"), f"{rel_path}#/disciplines"),
    "principals": _normalize_principals(doc.get("principals"), f"{rel_path}#/principals"),
    "verification_plan": verification_plan,
    "interface_bindings": interface_bindings,
    "deliverables": deliverables,
    "policy": {
      "require_clean_git": require_clean_git,
      "allow_assumed_parameters": allow_assumed,
    },
  }


def load_signoff_decks(path: Path) -> tuple[dict[str, Any], ...]:
  """Load and validate all declarative Sign-Off Deck specs in a project."""
  root = Path(path).expanduser().resolve()
  project = inspect_project(root)
  if project is None:
    raise ProjectError(f"Project is not initialized: {root}")
  files = discover_signoff_deck_files(root, project.source)
  if not files:
    raise ProjectError(
      f"No Sign-Off Deck specs found under {project.source}/ (expected signoff.deck.json or *.deck.json)."
    )
  decks: list[dict[str, Any]] = []
  seen_ids: set[str] = set()
  for file_path in files:
    rel = file_path.relative_to(root).as_posix()
    try:
      raw = _load_json(file_path.read_text(encoding="utf-8"))
    except (OSError, DuplicateKeyError, ValueError) as error:
      raise ProjectError(f"Invalid Sign-Off Deck spec {rel}: {error}") from error
    spec = _validate_deck_spec(raw, rel)
    spec["spec_digest"] = file_digest(file_path)
    if spec["deck_id"] in seen_ids:
      raise ProjectError(f"Duplicate Sign-Off Deck id: {spec['deck_id']}")
    seen_ids.add(spec["deck_id"])
    decks.append(spec)
  return tuple(decks)


def init_signoff_deck_spec(
  path: Path,
  *,
  deck_id: str | None = None,
  milestone: str = "engineering-baseline",
  output_rel: str | None = None,
  force: bool = False,
) -> Path:
  """Initialize a declarative `src/signoff.deck.json` template from project metadata."""
  root = Path(path).expanduser().resolve()
  project = inspect_project(root)
  if project is None:
    raise ProjectError(f"Project is not initialized: {root}")
  manifest = tomllib.loads((root / MANIFEST_NAME).read_text(encoding="utf-8"))
  build_cfg = manifest.get("build", {}) if isinstance(manifest.get("build"), dict) else {}
  default_targets = [
    t for t in (build_cfg.get("default_targets") or []) if isinstance(t, str) and t.strip()
  ]
  disciplines_cfg: dict[str, Any] = {}
  raw_disc = manifest.get("disciplines")
  if isinstance(raw_disc, dict):
    for d_id, d_val in sorted(raw_disc.items()):
      stage = d_val.get("current_stage") if isinstance(d_val, dict) else None
      disciplines_cfg[d_id] = {
        "name": d_id,
        "current_stage": stage if isinstance(stage, str) else f"{d_id}:engineering",
        "required_artifacts": [],
        "open_items": [],
      }
  if not disciplines_cfg:
    disciplines_cfg["system"] = {
      "name": "系统总体",
      "current_stage": "sysda:engineering",
      "required_artifacts": [],
      "open_items": [],
    }

  adapter_ids: list[str] = []
  try:
    _, found_adapters = discover_engineering_adapters(root)
    adapter_ids = sorted(found_adapters.keys())
  except Exception:
    adapter_ids = []

  has_reqs = bool(discover_requirements_files(root, project.source))
  resolved_id = deck_id or f"{_slugify(project.name)}-{_slugify(milestone)}"
  if not _SLUG_RE.fullmatch(resolved_id):
    raise ProjectError(f"Invalid deck_id: {resolved_id!r}")

  rel_dest = output_rel or f"{project.source}/signoff.deck.json"
  safe_rel = _safe_rel_posix(rel_dest, "output")
  dest = root / safe_rel
  if not dest.is_relative_to(root / project.source):
    raise ProjectError(f"Sign-Off Deck spec must reside inside {project.source}/: {safe_rel}")
  if dest.exists() and not force:
    raise ProjectError(f"Sign-Off Deck spec already exists: {safe_rel} (pass --force to overwrite).")

  template: dict[str, Any] = {
    "$schema": "https://indenscale.github.io/texsys/schemas/signoff-deck.schema.json",
    "schema_version": 1,
    "deck_id": resolved_id,
    "title": f"{project.name} ({milestone}) 工程签核卷宗",
    "milestone": milestone,
    "commitment_level": "engineering",
    "scope": {
      "summary": f"{project.name} 当前声明范围内的模型、规则检查、物理求解与同源交付产物基线签核。",
      "boundaries": {"project": project.name},
      "operating_corners": ["nominal"],
      "exclusions": ["现场实测勘察与竣工调试记录按独立阶段卷宗另行签核"],
      "approved_open_items": [],
    },
    "disciplines": disciplines_cfg,
    "principals": [
      {"role": "discipline-lead", "title": "专业负责人", "required": True},
      {"role": "chief-engineer", "title": "项目总工程师", "required": True},
    ],
    "verification_plan": {
      "formal_check": True,
      "build_targets": default_targets,
      "engineering_adapters": adapter_ids,
      "requirements_profile": "pr" if has_reqs else None,
      "scenarios": [],
      "rule_reports": [],
    },
    "interface_bindings": [],
    "deliverables": [],
    "policy": {
      "require_clean_git": False,
      "allow_assumed_parameters": True,
    },
  }
  if template["verification_plan"]["requirements_profile"] is None:
    del template["verification_plan"]["requirements_profile"]
  write_json(dest, template)
  return dest


def _git_metadata(root: Path) -> dict[str, Any]:
  def _run_git(*args: str) -> str | None:
    try:
      proc = subprocess.run(
        ["git", *args],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
      )
    except OSError:
      return None
    if proc.returncode != 0:
      return None
    return proc.stdout.strip()

  commit = _run_git("rev-parse", "HEAD")
  if not commit:
    return {"available": False, "commit": None, "branch": None, "tags": [], "dirty": None}
  branch = _run_git("rev-parse", "--abbrev-ref", "HEAD")
  tags_out = _run_git("tag", "--points-at", "HEAD") or ""
  tags = sorted([line.strip() for line in tags_out.splitlines() if line.strip()])
  status_out = _run_git("status", "--porcelain", "--", ".")
  dirty = bool(status_out) if status_out is not None else None
  return {
    "available": True,
    "commit": commit,
    "branch": branch,
    "tags": tags,
    "dirty": dirty,
  }


def _collect_epistemic_census(root: Path, source_dir: str) -> dict[str, Any]:
  counts = {state: 0 for state in sorted(VALUE_STATES)}
  locations: dict[str, list[str]] = {state: [] for state in sorted(VALUE_STATES)}
  src_root = root / source_dir

  def _walk(node: Any, rel_file: str, pointer: str) -> None:
    if isinstance(node, dict):
      state_val = node.get("state")
      if (
        isinstance(state_val, str)
        and state_val in VALUE_STATES
        and any(k in node for k in ("value", "unit", "reference", "source", "kind", "model"))
      ):
        counts[state_val] += 1
        if len(locations[state_val]) < 50:
          locations[state_val].append(f"{rel_file}#{pointer or '/'}")
      for k, v in node.items():
        escaped = str(k).replace("~", "~0").replace("/", "~1")
        _walk(v, rel_file, f"{pointer}/{escaped}")
    elif isinstance(node, list):
      for idx, item in enumerate(node):
        _walk(item, rel_file, f"{pointer}/{idx}")

  if src_root.is_dir():
    for file_path in sorted(src_root.rglob("*.json")):
      rel = file_path.relative_to(root).as_posix()
      if rel.endswith(".deck.json") or rel.endswith(".requirements.json") or file_path.name == "requirements.json":
        continue
      try:
        doc = json.loads(file_path.read_text(encoding="utf-8"))
      except (OSError, ValueError):
        continue
      _walk(doc, rel, "")

  return {
    "total_tagged_parameters": sum(counts.values()),
    "by_state": counts,
    "locations": {k: v for k, v in locations.items() if v},
  }


def _collect_pdk_and_packages(root: Path, project_assets: str, project_source: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
  manifest = tomllib.loads((root / MANIFEST_NAME).read_text(encoding="utf-8"))
  packages_info: list[dict[str, Any]] = []
  pdk_assets: list[dict[str, Any]] = []

  def _scan_pdk_dir(owner: str, base_dir: Path) -> None:
    if not base_dir.is_dir():
      return
    for candidate in sorted(base_dir.rglob("*")):
      if not candidate.is_file() or candidate.is_symlink():
        continue
      name_lower = candidate.name.lower()
      if name_lower == "module.toml" or any(name_lower.endswith(sfx) for sfx in _PDK_SUFFIXES):
        pdk_assets.append(
          {
            "owner": owner,
            "path": candidate.relative_to(base_dir).as_posix(),
            "digest": file_digest(candidate),
            "size_bytes": candidate.stat().st_size,
          }
        )

  _scan_pdk_dir("@project/assets", root / project_assets)
  _scan_pdk_dir("@project/library", root / project_source / "library")

  if manifest.get("dependencies") or (root / LOCK_NAME).is_file():
    locked = lock_project(root, check=True)
    for pkg in locked.packages:
      pkg_meta: dict[str, Any] = {}
      pkg_toml = pkg.root / MANIFEST_NAME
      if pkg_toml.is_file():
        try:
          parsed_pkg = tomllib.loads(pkg_toml.read_text(encoding="utf-8"))
          p_sec = parsed_pkg.get("package", {}) if isinstance(parsed_pkg.get("package"), dict) else {}
          if isinstance(p_sec.get("kind"), str):
            pkg_meta["kind"] = p_sec["kind"]
          if isinstance(p_sec.get("capabilities"), list):
            pkg_meta["capabilities"] = list(p_sec["capabilities"])
          if isinstance(p_sec.get("description"), str):
            pkg_meta["description"] = p_sec["description"]
          rt_sec = p_sec.get("runtime", {}) if isinstance(p_sec.get("runtime"), dict) else {}
          if isinstance(rt_sec.get("requires"), list):
            pkg_meta["runtime_requires"] = list(rt_sec["requires"])
        except (OSError, tomllib.TOMLDecodeError):
          pass
      packages_info.append(
        {
          "name": pkg.name,
          "version": pkg.version,
          "source": pkg.source,
          "direct": pkg.direct,
          "digest": pkg.digest,
          "archive_digest": pkg.archive_digest,
          "dependencies": list(pkg.dependencies),
          **pkg_meta,
        }
      )
      _scan_pdk_dir(f"{pkg.name}@{pkg.version}", pkg.root)

  return packages_info, pdk_assets


def _normalize_rule_status(raw_status: Any, severity: str = "MANDATORY") -> tuple[str, str]:
  raw_st = str(raw_status or "").strip().lower()
  sev = str(severity or "MANDATORY").strip().upper()
  if raw_st == "error":
    return "error", "error"
  if raw_st in {"pass", "passed", "ok"}:
    return "pass", "pass"
  if raw_st in {"warn", "warning", "advisory_degraded"}:
    return "warning", "warning"
  if raw_st in {"fail", "failed", "blocked"}:
    bucket = "fail" if sev in {"MANDATORY", "ERROR", "CRITICAL"} else "warning"
    return "fail", bucket
  return "indeterminate", "indeterminate"


def _has_evaluated_items(val: Any) -> bool:
  if isinstance(val, dict):
    return any(_has_evaluated_items(v) for v in val.values()) if val else False
  if isinstance(val, list):
    return len(val) > 0
  return val is not None


def _parse_rule_report(root: Path, rel_path: str) -> dict[str, Any]:
  target = root / rel_path
  empty_summary = {"total_rules": 0, "passed": 0, "failed": 0, "warnings": 0, "indeterminate": 0}
  if not target.is_file() or target.is_symlink():
    return {
      "path": rel_path,
      "status": "indeterminate",
      "digest": None,
      "message": f"Declared rule report is missing: {rel_path}",
      "summary": empty_summary,
      "rules": [],
    }
  digest = file_digest(target)
  try:
    doc = json.loads(target.read_text(encoding="utf-8"))
  except (OSError, ValueError) as error:
    return {
      "path": rel_path,
      "status": "error",
      "digest": digest,
      "message": f"Invalid JSON in rule report {rel_path}: {error}",
      "summary": empty_summary,
      "rules": [],
    }
  if not isinstance(doc, dict):
    return {
      "path": rel_path,
      "status": "error",
      "digest": digest,
      "message": f"Unsupported non-object rule report in {rel_path}.",
      "summary": empty_summary,
      "rules": [],
    }

  def _error_result(msg: str) -> dict[str, Any]:
    return {
      "path": rel_path,
      "status": "error",
      "producer_status": producer_status,
      "digest": digest,
      "message": msg,
      "summary": empty_summary,
      "rules": [],
    }

  rules_out: list[dict[str, Any]] = []
  passed = failed = warnings = indeterminate = errors = 0
  producer_status: str | None = None
  raw_top_status = doc.get("status")
  if isinstance(raw_top_status, str) and raw_top_status.strip():
    norm_top = raw_top_status.strip().lower()
    if norm_top in {"pass", "fail", "indeterminate", "error"}:
      producer_status = norm_top
    else:
      return _error_result(f"Unsupported top-level rule report status {raw_top_status!r} in {rel_path}.")
  elif raw_top_status is not None:
    return _error_result(f"Non-string top-level rule report status in {rel_path}.")

  # 1. OCP Standards compliance report (`standard_package == "ocp-standards"` or `findings` list)
  if doc.get("standard_package") == "ocp-standards" or "findings" in doc:
    findings = doc.get("findings")
    if not isinstance(findings, list):
      return _error_result(f"Malformed OCP findings in {rel_path}.")
    for idx, entry in enumerate(findings):
      if not isinstance(entry, dict):
        return _error_result(f"Malformed non-object finding at index {idx} in {rel_path}.")
      r_id = str(entry.get("rule_id") or entry.get("clause") or "OCP-RULE")
      severity = str(entry.get("severity") or "MANDATORY").strip().upper()
      norm_st, bucket = _normalize_rule_status(entry.get("status"), severity)
      if bucket == "error":
        errors += 1
      elif bucket == "pass":
        passed += 1
      elif bucket == "fail":
        failed += 1
      elif bucket == "warning":
        warnings += 1
      else:
        indeterminate += 1
      rules_out.append(
        {
          "rule_id": r_id,
          "category": str(entry.get("spec") or entry.get("domain") or "ocp"),
          "severity": severity,
          "status": norm_st,
          "summary": str(entry.get("message") or entry.get("title") or ""),
        }
      )
    derived = (
      "error" if errors > 0
      else ("fail" if failed > 0 else ("indeterminate" if indeterminate > 0 else "pass"))
    )
    overall = _combined_status({derived, producer_status} if producer_status else {derived})
    if not rules_out and overall == "pass":
      overall = "indeterminate"
    return {
      "path": rel_path,
      "status": overall,
      "producer_status": producer_status,
      "digest": digest,
      "summary": {
        "total_rules": len(rules_out),
        "passed": passed,
        "failed": failed,
        "warnings": warnings,
        "indeterminate": indeterminate,
      },
      "rules": rules_out,
    }

  # 2. domain-rc study reports (`violations` / `unresolved` lists with `kind` or `status`)
  if "violations" in doc or "unresolved" in doc:
    viols = doc.get("violations")
    unres = doc.get("unresolved")
    if not isinstance(viols, list) or not isinstance(unres, list):
      return _error_result(f"Malformed domain-rc violations/unresolved arrays in {rel_path}.")
    for idx, entry in enumerate(viols):
      if not isinstance(entry, dict):
        return _error_result(f"Malformed non-object violation at index {idx} in {rel_path}.")
      failed += 1
      rules_out.append(
        {
          "rule_id": str(entry.get("rule") or entry.get("rule_id") or "VIOLATION"),
          "category": str(entry.get("domain") or doc.get("domain") or ""),
          "severity": "MANDATORY",
          "status": "fail",
          "summary": str(entry.get("message") or entry.get("target") or ""),
        }
      )
    for idx, entry in enumerate(unres):
      if not isinstance(entry, dict):
        return _error_result(f"Malformed non-object unresolved entry at index {idx} in {rel_path}.")
      indeterminate += 1
      rules_out.append(
        {
          "rule_id": str(entry.get("reason") or entry.get("id") or "UNRESOLVED"),
          "category": str(doc.get("domain") or ""),
          "severity": "MANDATORY",
          "status": "indeterminate",
          "summary": str(entry.get("message") or entry.get("target") or ""),
        }
      )
    if producer_status is None:
      return _error_result(f"Domain-rc study report missing valid status in {rel_path}.")

    checks_obj = doc.get("checks")
    if checks_obj is not None and not isinstance(checks_obj, dict):
      return _error_result(f"Malformed non-object 'checks' container in {rel_path}.")

    if producer_status == "pass" and not rules_out:
      if isinstance(checks_obj, dict):
        for check_key, check_val in sorted(checks_obj.items()):
          if isinstance(check_val, dict) and check_val:
            passed += 1
            rules_out.append(
              {
                "rule_id": str(check_key),
                "category": str(doc.get("domain") or ""),
                "severity": "MANDATORY",
                "status": "pass",
                "summary": f"{doc.get('kind', 'study')} {check_key} passed ({len(check_val)} item(s))",
              }
            )
      else:
        for section_key in ("links", "cold_start", "genset_steps", "fault_recovery", "operations"):
          section_val = doc.get(section_key)
          if isinstance(section_val, dict) and _has_evaluated_items(section_val):
            passed += 1
            rules_out.append(
              {
                "rule_id": f"{doc.get('kind', 'study')}:{section_key}",
                "category": str(doc.get("domain") or ""),
                "severity": "MANDATORY",
                "status": "pass",
                "summary": f"{doc.get('kind', 'study')} {section_key} passed",
              }
            )
    derived = "fail" if failed > 0 else ("indeterminate" if indeterminate > 0 else "pass")
    overall = _combined_status({derived, producer_status})
    if not rules_out and overall == "pass":
      overall = "indeterminate"
    return {
      "path": rel_path,
      "status": overall,
      "producer_status": producer_status,
      "digest": digest,
      "summary": {
        "total_rules": len(rules_out),
        "passed": passed,
        "failed": failed,
        "warnings": warnings,
        "indeterminate": indeterminate,
      },
      "rules": rules_out,
    }

  # 3. Generic list-valued rule reports (`rules` / `pv_rules` / `checks`)
  raw_rules = doc.get("rules")
  if not isinstance(raw_rules, list):
    raw_rules = doc.get("pv_rules")
  if not isinstance(raw_rules, list):
    raw_rules = doc.get("checks")
  if not isinstance(raw_rules, list):
    return _error_result(f"Unsupported rule report schema in {rel_path}: missing recognized rules/findings/violations.")
  for idx, entry in enumerate(raw_rules):
    if not isinstance(entry, dict):
      return _error_result(f"Malformed non-object rule entry at index {idx} in {rel_path}.")
    r_id = str(entry.get("rule_id") or entry.get("id") or "RULE")
    severity = str(entry.get("severity") or "MANDATORY").strip().upper()
    norm_st, bucket = _normalize_rule_status(entry.get("status"), severity)
    if bucket == "error":
      errors += 1
    elif bucket == "pass":
      passed += 1
    elif bucket == "fail":
      failed += 1
    elif bucket == "warning":
      warnings += 1
    else:
      indeterminate += 1
    rules_out.append(
      {
        "rule_id": r_id,
        "category": str(entry.get("category") or ""),
        "severity": severity,
        "status": norm_st,
        "summary": str(entry.get("summary") or entry.get("message") or ""),
      }
    )
  derived = (
    "error" if errors > 0
    else ("fail" if failed > 0 else ("indeterminate" if indeterminate > 0 else "pass"))
  )
  overall = _combined_status({derived, producer_status} if producer_status else {derived})
  if not rules_out and overall == "pass":
    overall = "indeterminate"
  return {
    "path": rel_path,
    "status": overall,
    "producer_status": producer_status,
    "digest": digest,
    "summary": {
      "total_rules": len(rules_out),
      "passed": passed,
      "failed": failed,
      "warnings": warnings,
      "indeterminate": indeterminate,
    },
    "rules": rules_out,
  }


def _copy_into_bundle(src: Path, bundle_root: Path, bundle_rel: str, bundled_index: dict[str, dict[str, Any]]) -> str:
  safe_rel = _safe_rel_posix(bundle_rel, "bundle file")
  dest = bundle_root / safe_rel
  dest.parent.mkdir(parents=True, exist_ok=True)
  data = src.read_bytes()
  digest = "sha256:" + hashlib.sha256(data).hexdigest()
  dest.write_bytes(data)
  bundled_index[safe_rel] = {"path": safe_rel, "size_bytes": len(data), "digest": digest}
  return safe_rel


def _write_json_into_bundle(
  payload: Any,
  bundle_root: Path,
  bundle_rel: str,
  bundled_index: dict[str, dict[str, Any]],
) -> tuple[str, str]:
  safe_rel = _safe_rel_posix(bundle_rel, "bundle json")
  dest = bundle_root / safe_rel
  write_json(dest, payload)
  data = dest.read_bytes()
  digest = "sha256:" + hashlib.sha256(data).hexdigest()
  bundled_index[safe_rel] = {"path": safe_rel, "size_bytes": len(data), "digest": digest}
  return safe_rel, digest


def _create_deterministic_tar_gz(source_dir: Path, archive_path: Path) -> Path:
  """Create a deterministic, reproducible `.tar.gz` archive from `source_dir`."""
  archive_path.parent.mkdir(parents=True, exist_ok=True)
  top_name = source_dir.name
  fd, tmp_name = tempfile.mkstemp(prefix=f".{archive_path.name}.", dir=archive_path.parent)
  tmp_path = Path(tmp_name)
  try:
    with os.fdopen(fd, "wb") as raw_stream:
      with gzip.GzipFile(filename="", mode="wb", fileobj=raw_stream, mtime=0) as gz_stream:
        with tarfile.open(mode="w", fileobj=gz_stream, format=tarfile.PAX_FORMAT) as tf:
          root_info = tarfile.TarInfo(name=top_name)
          root_info.type = tarfile.DIRTYPE
          root_info.mode = 0o755
          root_info.uid = 0
          root_info.gid = 0
          root_info.uname = ""
          root_info.gname = ""
          root_info.mtime = 0
          tf.addfile(root_info)

          all_entries = sorted(source_dir.rglob("*"), key=lambda p: p.relative_to(source_dir).as_posix())
          for item in all_entries:
            if item.is_symlink():
              raise ProjectError(f"Cannot archive symbolic link in Sign-Off Deck: {item}")
            arcname = f"{top_name}/{item.relative_to(source_dir).as_posix()}"
            info = tarfile.TarInfo(name=arcname)
            info.uid = 0
            info.gid = 0
            info.uname = ""
            info.gname = ""
            info.mtime = 0
            if item.is_dir():
              info.type = tarfile.DIRTYPE
              info.mode = 0o755
              tf.addfile(info)
            elif item.is_file():
              data = item.read_bytes()
              info.type = tarfile.REGTYPE
              info.mode = 0o644
              info.size = len(data)
              tf.addfile(info, io.BytesIO(data))
    os.replace(tmp_path, archive_path)
  finally:
    tmp_path.unlink(missing_ok=True)
  return archive_path


def _render_deck_summary_markdown(deck: dict[str, Any], attestations: list[dict[str, Any]] | None = None) -> str:
  baseline = deck["baseline"]
  scope = deck["scope"]
  verif = deck["verification_and_reports"]
  tooling = deck["tooling_and_rules"]
  git_info = baseline["git"]
  git_line = (
    f"`{git_info['commit'][:12]}` (branch `{git_info['branch']}`, dirty=`{git_info['dirty']}`, tags={git_info['tags']})"
    if git_info.get("available")
    else "`unavailable`"
  )
  lines = [
    f"# {deck['title']}",
    "",
    f"- **Deck ID**: `{deck['deck_id']}`",
    f"- **Milestone / Commitment**: `{deck['milestone']}` / `{deck.get('commitment_level') or 'unspecified'}`",
    f"- **Release State / Gate Status**: `{deck['release_state']}` / `{verif['overall_status']}`",
    f"- **Deck Digest**: `{deck['deck_digest']}`",
    f"- **Pack Mode**: `{deck['pack_mode']}`",
    f"- **Input Digest**: `{baseline['input_digest']}`",
    f"- **Git Baseline**: {git_line}",
    "",
    "## 1. 范围、工况角与开放项（Scope & Envelope）",
    "",
    f"{scope['summary']}",
    "",
    f"- **验证工况角**: {', '.join(f'`{c}`' for c in scope['operating_corners']) if scope['operating_corners'] else '未声明'}",
    f"- **认识论参数普查**: 总计 `{baseline['epistemic_census']['total_tagged_parameters']}` 项 — "
    + ", ".join(f"`{k}={v}`" for k, v in baseline["epistemic_census"]["by_state"].items() if v > 0),
  ]
  if scope["exclusions"]:
    lines.append("- **显式排除边界**:")
    for ex in scope["exclusions"]:
      lines.append(f"  - {ex}")
  if scope["open_items"]:
    lines.append("- **获批保留开放项**:")
    for oi in scope["open_items"]:
      lines.append(f"  - {oi}")

  lines.extend(["", "## 2. 参检专业与接口对账（Disciplines & Interfaces）", ""])
  if deck["disciplines"]:
    lines.extend(["| 专业标识 | 名称 | 当前阶段 | 交付物数 | 状态 |", "| :--- | :--- | :--- | ---: | :--- |"])
    for disc in deck["disciplines"]:
      lines.append(
        f"| `{disc['id']}` | {disc['name']} | `{disc.get('current_stage') or '-'}` | "
        f"{len(disc['artifacts'])} | `{disc['status']}` |"
      )
  else:
    lines.append("未声明分专业条目。")

  lines.extend(["", "## 3. 规则集与检查求解工具链（Rule Sets & Solvers）", ""])
  lines.append(
    f"- **TexSys / Python / Platform**: `texsys@{tooling['texsys_version']}` · `Python {tooling['python_version']}` · `{tooling['platform']}`"
  )
  if tooling["packages"]:
    lines.extend(["", "| 能力/规则包 | 版本 | 来源 | 内容摘要 |", "| :--- | :--- | :--- | :--- |"])
    for pkg in tooling["packages"]:
      lines.append(f"| `{pkg['name']}` | `{pkg['version']}` | `{pkg['source']}` | `{pkg['digest'][:23]}...` |")

  lines.extend(["", "## 4. 检查结果与受控豁免（Verification & Waivers）", ""])
  lines.append(f"- **形式与静态检查 (`texsys check`)**: `{verif['formal_check']['status']}`")
  if verif["build"]["targets"]:
    lines.append(
      f"- **构建目标 (`texsys build`)**: `{verif['build']['status']}` (`{len(verif['build']['targets'])}` targets, freshness=`{verif['build']['freshness']}`)"
    )
  for eng in verif["engineering_checks"]:
    lines.append(
      f"- **工程求解检查 (`{eng['adapter_id']}`)**: `{eng['status']}` (solver=`{eng['solver_execution']}`, freshness=`{eng['freshness']}`)"
    )
  if verif["requirements_trace"] is not None:
    rt = verif["requirements_trace"]
    s = rt["summary"]
    lines.append(
      f"- **需求与性能预算 (`{rt['profile']}`)**: `{rt['status']}` "
      f"(pass={s.get('passed', 0)}, waived={s.get('waived', 0)}, fail={s.get('failed', 0)}, indeterminate={s.get('indeterminate', 0)})"
    )
    for w in rt.get("waivers", []):
      lines.append(
        f"  - 豁免 `{w['waiver_id']}` -> `{w['requirement_id']}` (原始状态 `{w['raw_status']}`, 批准人 `{w['approved_by']}`): {w['reason']}"
      )
  for rr in verif["rule_reports"]:
    rs = rr["summary"]
    lines.append(
      f"- **规则报告 (`{rr['path']}`)**: `{rr['status']}` "
      f"(total={rs['total_rules']}, pass={rs['passed']}, fail={rs['failed']}, warn={rs['warnings']})"
    )

  lines.extend(["", "## 5. 同源交付产物封条（Deliverables Seal）", ""])
  if deck["deliverables"]:
    lines.extend(["| 交付物路径 | 目标来源 | 字节数 | SHA-256 摘要 |", "| :--- | :--- | ---: | :--- |"])
    for deliv in deck["deliverables"]:
      lines.append(
        f"| `{deliv['path']}` | `{deliv.get('target') or '-'}` | {deliv['size_bytes']} | `{deliv['digest'][:23]}...` |"
      )
  else:
    lines.append("无关联交付产物。")

  lines.extend(["", "## 6. 责任与签核主体槽位（Principals & Attestations）", ""])
  if deck["principals"]:
    lines.extend(["| 角色标识 | 职责名称 | 必需 | 签章状态 |", "| :--- | :--- | :---: | :--- |"])
    by_role = {}
    for att in attestations or []:
      by_role[att.get("role")] = att
    for p in deck["principals"]:
      att = by_role.get(p["role"])
      att_str = (
        f"`{att['decision']}` by `{att['principal']}` (`{att['verification_level']}`)"
        if att
        else "`pending`"
      )
      lines.append(f"| `{p['role']}` | {p['title']} | `{'yes' if p['required'] else 'no'}` | {att_str} |")
  else:
    lines.append("未声明必需签核角色。")

  return "\n".join(lines) + "\n"


def pack_signoff_deck(
  path: Path,
  *,
  deck_id: str | None = None,
  output: Path | None = None,
  archive: bool = False,
  mode: str = "full",
  execute: bool = True,
  allow_draft: bool = False,
  require_clean_git: bool | None = None,
) -> dict[str, Any]:
  """Execute or verify a declarative Sign-Off Deck plan and seal an immutable `.txdeck` bundle."""
  if mode not in PACK_MODES:
    raise ProjectError(f"Unsupported pack mode {mode!r}; expected one of {PACK_MODES}.")
  root = Path(path).expanduser().resolve()
  project = inspect_project(root)
  if project is None:
    raise ProjectError(f"Project is not initialized: {root}")

  specs = load_signoff_decks(root)
  if deck_id is not None:
    matched = [s for s in specs if s["deck_id"] == deck_id]
    if not matched:
      available = ", ".join(s["deck_id"] for s in specs)
      raise ProjectError(f"Unknown Sign-Off Deck id {deck_id!r}; available: {available}")
    spec = matched[0]
  else:
    if len(specs) > 1:
      available = ", ".join(s["deck_id"] for s in specs)
      raise ProjectError(f"Multiple Sign-Off Deck specs exist ({available}); pass --deck.")
    spec = specs[0]

  initial_inputs = input_records(root, project.source, project.assets)
  initial_input_digest = canonical_digest(initial_inputs)
  manifest_digest = file_digest(root / MANIFEST_NAME)
  lock_path = root / LOCK_NAME
  manifest_data = tomllib.loads((root / MANIFEST_NAME).read_text(encoding="utf-8"))
  if manifest_data.get("dependencies") or lock_path.exists():
    lock_project(root, check=True)
  lock_digest = file_digest(lock_path) if lock_path.is_file() else None

  plan = spec["verification_plan"]
  gate_statuses: set[str] = set()
  gate_reasons: list[str] = []

  # 1. Execute or verify formal check
  formal_summary: dict[str, Any] = {"enabled": plan["formal_check"], "status": "pass", "diagnostics_count": 0}
  if plan["formal_check"]:
    chk = check_project(root)
    formal_summary = {
      "enabled": True,
      "status": chk.status,
      "diagnostics_count": len(chk.diagnostics),
    }
    gate_statuses.add(chk.status)
    if chk.status != "pass":
      gate_reasons.append(f"formal_check={chk.status}")

  # 2. Execute or verify build targets
  build_summary: dict[str, Any] = {
    "status": "pass",
    "freshness": "not-requested",
    "run_id": None,
    "record_digest": None,
    "targets": [],
  }
  build_report_doc: dict[str, Any] | None = None
  build_json_path = root / project.build / "build.json"
  requested_targets = tuple(plan["build_targets"])
  if requested_targets:
    if execute:
      build_project(root, targets=requested_targets)
    if build_json_path.is_file():
      try:
        build_report_doc = json.loads(build_json_path.read_text(encoding="utf-8"))
      except (OSError, ValueError):
        build_report_doc = None
    if build_report_doc is None:
      build_summary = {
        "status": "indeterminate",
        "freshness": "missing",
        "run_id": None,
        "record_digest": None,
        "targets": [],
      }
      gate_statuses.add("indeterminate")
      gate_reasons.append("build_report=missing")
    else:
      fresh = build_freshness(root, build_report_doc)
      by_target = {t["id"]: t for t in build_report_doc.get("targets", []) if isinstance(t, dict) and "id" in t}
      target_entries: list[dict[str, Any]] = []
      t_statuses: set[str] = set()
      for tid in requested_targets:
        t_rec = by_target.get(tid)
        if t_rec is None:
          target_entries.append({"id": tid, "status": "indeterminate", "execution": "missing", "cache_key": None, "open_items": []})
          t_statuses.add("indeterminate")
        else:
          st = str(t_rec.get("status", "indeterminate"))
          if not fresh["current"]:
            st = "indeterminate"
          target_entries.append(
            {
              "id": tid,
              "status": st,
              "raw_status": t_rec.get("status"),
              "execution": t_rec.get("execution"),
              "cache_key": t_rec.get("cache_key"),
              "package": t_rec.get("package"),
              "details": t_rec.get("details", {}),
              "open_items": t_rec.get("open_items", []),
            }
          )
          t_statuses.add(st)
      b_status = _combined_status(t_statuses) if fresh["current"] else "indeterminate"
      build_summary = {
        "status": b_status,
        "freshness": fresh["freshness"],
        "run_id": build_report_doc.get("run_id"),
        "record_digest": build_report_doc.get("record_digest"),
        "toolchain_digest": build_report_doc.get("toolchain_digest"),
        "targets": target_entries,
      }
      gate_statuses.add(b_status)
      if b_status != "pass":
        gate_reasons.append(f"build_targets={b_status}({fresh['freshness']})")

  # 3. Execute or inspect engineering adapters
  engineering_summaries: list[dict[str, Any]] = []
  engineering_raw_runs: list[tuple[str, dict[str, Any]]] = []
  for adapter_id in plan["engineering_adapters"]:
    if execute:
      latest = run_engineering(root, adapter_id)
      adapter_meta = latest.get("adapter")
    else:
      info = inspect_engineering(root, adapter_id)
      latest = info.get("latest_run")
      adapter_meta = info.get("selected")
    if latest is None:
      engineering_summaries.append(
        {
          "adapter_id": adapter_id,
          "status": "indeterminate",
          "freshness": "missing",
          "solver_execution": "not-run",
          "checks_count": 0,
          "evidence_digest": None,
        }
      )
      gate_statuses.add("indeterminate")
      gate_reasons.append(f"engineering:{adapter_id}=missing")
      continue
    is_current = bool(latest.get("current"))
    freshness_label = str(latest.get("freshness") or ("current" if is_current else "stale"))
    res_block = latest.get("result") or {}
    raw_assessment = str(res_block.get("assessment") or "indeterminate")
    eff_status = "error" if latest.get("execution") != "completed" else (raw_assessment if is_current else "indeterminate")
    checks_list = res_block.get("checks") if isinstance(res_block.get("checks"), list) else []
    engineering_summaries.append(
      {
        "adapter_id": adapter_id,
        "adapter": adapter_meta,
        "run_id": latest.get("run_id"),
        "status": eff_status,
        "raw_assessment": raw_assessment,
        "freshness": freshness_label,
        "solver_execution": res_block.get("solver_execution", "unknown"),
        "checks_count": len(checks_list),
        "evidence_digest": latest.get("evidence_digest"),
        "toolchain_digest": latest.get("toolchain_digest"),
      }
    )
    engineering_raw_runs.append((adapter_id, latest))
    gate_statuses.add(eff_status)
    if eff_status != "pass":
      gate_reasons.append(f"engineering:{adapter_id}={eff_status}")

  # 4. Execute or trace scenarios
  scenario_summaries: list[dict[str, Any]] = []
  for sc in plan["scenarios"]:
    sc_rel = sc["scenario"]
    backend = sc["backend"]
    if execute:
      sc_res = evaluate_project(root, sc_rel, backend=backend)
      sc_digest = file_digest(sc_res.report) if sc_res.report.is_file() else None
      sc_status = sc_res.status
      sc_report_rel = sc_res.report.relative_to(root).as_posix() if sc_res.report.is_relative_to(root) else None
    else:
      sc_status = "indeterminate"
      sc_digest = None
      sc_report_rel = None
    scenario_summaries.append(
      {
        "scenario": sc_rel,
        "backend": backend,
        "status": sc_status,
        "report_path": sc_report_rel,
        "report_digest": sc_digest,
      }
    )
    gate_statuses.add(sc_status)
    if sc_status != "pass":
      gate_reasons.append(f"scenario:{sc_rel}={sc_status}")

  # 5. Execute or trace requirements & budgets & waivers
  req_summary: dict[str, Any] | None = None
  req_full_report: dict[str, Any] | None = None
  if plan["requirements_profile"]:
    req_profile = plan["requirements_profile"]
    req_full_report = (
      verify_requirements(root, profile=req_profile, execute=True)
      if execute
      else trace_requirements(root, profile=req_profile)
    )
    req_status = str(req_full_report.get("status", "indeterminate"))
    budgets_out = []
    waivers_out = []
    for req_item in req_full_report.get("requirements", []):
      if isinstance(req_item.get("budget"), dict):
        b = req_item["budget"]
        budgets_out.append(
          {
            "requirement_id": req_item["id"],
            "budget_id": b.get("id"),
            "operator": b.get("operator"),
            "limit": b.get("limit"),
            "actual": b.get("actual"),
            "unit": b.get("unit", ""),
            "margin": b.get("margin"),
            "margin_pct": b.get("margin_pct"),
            "budget_status": b.get("budget_status"),
          }
        )
      if isinstance(req_item.get("waiver"), dict):
        w = req_item["waiver"]
        waivers_out.append(
          {
            "requirement_id": req_item["id"],
            "waiver_id": w.get("id"),
            "raw_status": req_item.get("raw_status"),
            "effective_status": req_item.get("effective_status"),
            "valid": w.get("valid"),
            "reason": w.get("reason"),
            "approved_by": w.get("approved_by"),
            "expires_at": w.get("expires_at"),
            "alternative_evidence": w.get("alternative_evidence"),
            "alternative_evidence_digest": w.get("alternative_evidence_digest"),
          }
        )
    req_summary = {
      "profile": req_profile,
      "status": req_status,
      "summary": req_full_report.get("summary", {}),
      "budgets": budgets_out,
      "waivers": waivers_out,
    }
    gate_statuses.add(req_status)
    if req_status != "pass":
      gate_reasons.append(f"requirements:{req_profile}={req_status}")

  # 6. Parse declared structured rule reports
  rule_reports_out: list[dict[str, Any]] = []
  for rr_rel in plan["rule_reports"]:
    parsed_rr = _parse_rule_report(root, rr_rel)
    rule_reports_out.append(parsed_rr)
    gate_statuses.add(parsed_rr["status"])
    if parsed_rr["status"] != "pass":
      gate_reasons.append(f"rule_report:{rr_rel}={parsed_rr['status']}")

  # 7. Epistemic parameter census & policy checks
  epistemic = _collect_epistemic_census(root, project.source)
  by_state = epistemic["by_state"]
  if by_state.get("missing", 0) > 0 or by_state.get("failed", 0) > 0:
    gate_statuses.add("fail")
    gate_reasons.append("epistemic_parameters=missing_or_failed")
  if by_state.get("unknown", 0) > 0:
    gate_statuses.add("indeterminate")
    gate_reasons.append("epistemic_parameters=unknown")
  if not spec["policy"]["allow_assumed_parameters"] and by_state.get("assumed", 0) > 0:
    gate_statuses.add("indeterminate")
    gate_reasons.append("epistemic_parameters=assumed_disallowed_by_policy")

  git_info = _git_metadata(root)
  enforce_clean_git = spec["policy"]["require_clean_git"] if require_clean_git is None else require_clean_git
  if enforce_clean_git:
    if not git_info.get("available") or git_info.get("dirty") is not False:
      gate_statuses.add("indeterminate")
      gate_reasons.append("git_worktree=dirty_or_unavailable")

  # Verify input consistency across the entire pack run
  final_inputs = input_records(root, project.source, project.assets)
  inputs_consistent = final_inputs == initial_inputs and file_digest(root / MANIFEST_NAME) == manifest_digest
  if not inputs_consistent:
    gate_statuses.add("error")
    gate_reasons.append("inputs_changed_during_pack")

  # 8. Discipline artifacts & cross-discipline interface bindings
  disciplines_out: list[dict[str, Any]] = []
  discipline_artifact_owner: dict[str, str] = {}
  all_open_items: list[str] = list(spec["scope"]["approved_open_items"])
  for t_entry in build_summary["targets"]:
    for oi in t_entry.get("open_items", []):
      text = oi.get("message") if isinstance(oi, dict) else str(oi)
      if text and text not in all_open_items:
        all_open_items.append(text)

  for disc in spec["disciplines"]:
    d_artifacts: list[dict[str, Any]] = []
    d_statuses: set[str] = set()
    for req_rel in disc["required_artifacts"]:
      discipline_artifact_owner[req_rel] = disc["id"]
      f_cand = root / req_rel
      if not f_cand.is_file() or f_cand.is_symlink():
        d_artifacts.append({"path": req_rel, "exists": False, "digest": None, "size_bytes": 0})
        d_statuses.add("indeterminate")
      else:
        d_artifacts.append(
          {
            "path": req_rel,
            "exists": True,
            "digest": file_digest(f_cand),
            "size_bytes": f_cand.stat().st_size,
          }
        )
        d_statuses.add("pass")
    for oi in disc["open_items"]:
      formatted_oi = f"[{disc['id']}] {oi}"
      if formatted_oi not in all_open_items:
        all_open_items.append(formatted_oi)
    d_status = _combined_status(d_statuses, empty="pass")
    if d_status != "pass":
      gate_statuses.add(d_status)
      gate_reasons.append(f"discipline:{disc['id']}={d_status}")
    disciplines_out.append(
      {
        "id": disc["id"],
        "name": disc["name"],
        "current_stage": disc["current_stage"],
        "lead_role": disc["lead_role"],
        "status": d_status,
        "artifacts": d_artifacts,
        "open_items": disc["open_items"],
      }
    )

  interface_records: list[dict[str, Any]] = []
  known_disc_ids = {d["id"] for d in disciplines_out}
  for binding in spec["interface_bindings"]:
    art_rel = binding["artifact"]
    art_file = root / art_rel
    prov_ok = not known_disc_ids or binding["provider_discipline"] in known_disc_ids
    cons_ok = not known_disc_ids or binding["consumer_discipline"] in known_disc_ids
    if not prov_ok or not cons_ok:
      b_status = "fail"
      b_digest = None
    elif not art_file.is_file() or art_file.is_symlink():
      b_status = "indeterminate"
      b_digest = None
    else:
      b_status = "pass"
      b_digest = file_digest(art_file)
    if b_status != "pass":
      gate_statuses.add(b_status)
      gate_reasons.append(f"interface:{binding['contract']}={b_status}")
    interface_records.append(
      {
        **binding,
        "status": b_status,
        "digest": b_digest,
      }
    )

  # 9. Collect unified diagnostics & SARIF
  diags = collect_project_diagnostics(root)
  sarif_doc = diagnostics_to_sarif(diags)
  diag_by_severity: dict[str, int] = {}
  diag_by_tier: dict[str, int] = {}
  for d in diags:
    diag_by_severity[d.severity] = diag_by_severity.get(d.severity, 0) + 1
    diag_by_tier[d.tier] = diag_by_tier.get(d.tier, 0) + 1

  overall_status = _combined_status(gate_statuses, empty="pass")
  if overall_status != "pass" and not allow_draft:
    reasons = ", ".join(gate_reasons) or overall_status
    raise SignoffGateError(
      overall_status,
      f"Sign-Off Deck {spec['deck_id']!r} gate did not pass ({reasons}); fix violations, add a controlled waiver, or pass --allow-draft.",
    )
  release_state = "sealed" if overall_status == "pass" else "diagnostic-draft"

  # 10. Collect tooling, rule packages, PDK assets & deliverables
  packages_info, pdk_assets = _collect_pdk_and_packages(root, project.assets, project.source)
  toolchain_sources = (
    build_report_doc.get("toolchain", {}).get("sources", [])
    if isinstance(build_report_doc, dict)
    else []
  )
  # Ensure zero absolute paths ever enter provenance
  sanitized_sources = [
    {
      "module": str(item.get("module") or "unknown"),
      "path": Path(str(item["path"])).name if str(item.get("path", "")).startswith("/") else str(item.get("path", "")),
      "digest": str(item["digest"]),
    }
    for item in toolchain_sources
    if isinstance(item, dict) and "digest" in item
  ]

  deliverables_map: dict[str, dict[str, Any]] = {}
  if isinstance(build_report_doc, dict):
    allowed_targets = set(requested_targets)
    if build_report_doc.get("resolved_targets"):
      for rt in build_report_doc["resolved_targets"]:
        if isinstance(rt, dict) and isinstance(rt.get("id"), str):
          allowed_targets.add(rt["id"])
    for art in build_report_doc.get("artifacts", []):
      if not isinstance(art, dict) or not art.get("published"):
        continue
      if requested_targets and art.get("target") not in allowed_targets:
        continue
      rel_p = _safe_rel_posix(art["path"], "published artifact")
      disk_p = root / rel_p
      if not disk_p.is_file() or disk_p.is_symlink():
        continue
      actual_digest = file_digest(disk_p)
      if actual_digest != art.get("digest"):
        raise SignoffGateError("indeterminate", f"Published deliverable {rel_p} drifted from build.json digest.")
      deliverables_map[rel_p] = {
        "path": rel_p,
        "artifact_id": art.get("id"),
        "target": art.get("target"),
        "discipline": discipline_artifact_owner.get(rel_p),
        "kind": art.get("kind", "authoritative"),
        "complete": bool(art.get("complete", True)),
        "size_bytes": disk_p.stat().st_size,
        "digest": actual_digest,
      }

  for extra_rel in [*spec["deliverables"], *discipline_artifact_owner.keys()]:
    if extra_rel in deliverables_map:
      continue
    disk_p = root / extra_rel
    if disk_p.is_file() and not disk_p.is_symlink():
      deliverables_map[extra_rel] = {
        "path": extra_rel,
        "artifact_id": Path(extra_rel).stem,
        "target": None,
        "discipline": discipline_artifact_owner.get(extra_rel),
        "kind": "authoritative",
        "complete": True,
        "size_bytes": disk_p.stat().st_size,
        "digest": file_digest(disk_p),
      }

  # Resolve output destination (directory vs .tar.gz archive)
  default_dir = root / project.build / "signoff" / f"{spec['deck_id']}.txdeck"
  archive_only = False
  if output is None:
    target_dir = default_dir
    archive_target = Path(f"{target_dir}.tar.gz") if archive else None
  else:
    resolved_out = output.expanduser().resolve() if output.is_absolute() else (root / output).resolve()
    out_name = resolved_out.name.lower()
    if out_name.endswith(".tar.gz") or out_name.endswith(".tgz"):
      archive_only = True
      archive_target = resolved_out
      stem = resolved_out.name[:-7] if out_name.endswith(".tar.gz") else resolved_out.name[:-4]
      if not stem.endswith(".txdeck"):
        stem = f"{stem}.txdeck"
      target_dir = resolved_out.parent / stem
    else:
      target_dir = resolved_out
      archive_target = Path(f"{target_dir}.tar.gz") if archive else None

  parent_dir = (archive_target.parent if archive_only and archive_target else target_dir.parent)
  parent_dir.mkdir(parents=True, exist_ok=True)
  staging_parent = Path(tempfile.mkdtemp(prefix=".txdeck-pack-", dir=parent_dir))
  try:
    bundle_dir = staging_parent / target_dir.name
    bundle_dir.mkdir(parents=True, exist_ok=True)
    (bundle_dir / "attestations").mkdir(exist_ok=True)
    bundled_index: dict[str, dict[str, Any]] = {}

    # Baseline files
    _copy_into_bundle(root / MANIFEST_NAME, bundle_dir, f"baseline/{MANIFEST_NAME}", bundled_index)
    if lock_path.is_file():
      _copy_into_bundle(lock_path, bundle_dir, f"baseline/{LOCK_NAME}", bundled_index)
    _copy_into_bundle(root / spec["source_file"], bundle_dir, f"baseline/{spec['source_file']}", bundled_index)
    if mode == "full":
      for rec in initial_inputs:
        rel_in = rec["path"]
        if f"baseline/{rel_in}" not in bundled_index:
          _copy_into_bundle(root / rel_in, bundle_dir, f"baseline/{rel_in}", bundled_index)

    # Provenance files
    provenance_doc = {
      "schema_version": 1,
      "texsys_version": _texsys_version(),
      "python_version": platform.python_version(),
      "platform": platform.platform(),
      "packages": packages_info,
      "pdk_and_fmu_assets": pdk_assets,
      "toolchain_sources": sanitized_sources,
      "python_distributions": distribution_versions(),
    }
    _write_json_into_bundle(provenance_doc, bundle_dir, "provenance/toolchain.json", bundled_index)

    # Check & report files
    diag_payload = {
      "schema_version": 1,
      "total": len(diags),
      "by_severity": diag_by_severity,
      "by_tier": diag_by_tier,
      "diagnostics": [d.as_dict() for d in diags],
    }
    diag_rel, diag_digest = _write_json_into_bundle(diag_payload, bundle_dir, "checks/diagnostics.json", bundled_index)
    sarif_rel, sarif_digest = _write_json_into_bundle(sarif_doc, bundle_dir, "checks/diagnostics.sarif", bundled_index)
    if build_report_doc is not None:
      # Write sanitized copy of build.json without any host paths
      sanitized_build = dict(build_report_doc)
      if isinstance(sanitized_build.get("toolchain"), dict):
        sanitized_build["toolchain"] = {
          **sanitized_build["toolchain"],
          "sources": sanitized_sources,
        }
      _write_json_into_bundle(sanitized_build, bundle_dir, "checks/build-summary.json", bundled_index)
    for adapter_id, eng_run in engineering_raw_runs:
      safe_ad = adapter_id.replace(":", "_")
      _write_json_into_bundle(eng_run, bundle_dir, f"checks/engineering-{safe_ad}.json", bundled_index)
    if req_full_report is not None:
      _write_json_into_bundle(req_full_report, bundle_dir, "checks/requirements-trace.json", bundled_index)
    for rr_entry in rule_reports_out:
      rr_disk = root / rr_entry["path"]
      if rr_disk.is_file() and not rr_disk.is_symlink():
        _copy_into_bundle(rr_disk, bundle_dir, f"checks/rules/{Path(rr_entry['path']).name}", bundled_index)

    # Deliverables
    deliverables_list: list[dict[str, Any]] = []
    for rel_p in sorted(deliverables_map):
      entry = dict(deliverables_map[rel_p])
      if mode == "full":
        bundled_rel = _copy_into_bundle(root / rel_p, bundle_dir, f"deliverables/{rel_p}", bundled_index)
        entry["bundled_path"] = bundled_rel
      else:
        entry["bundled_path"] = None
      deliverables_list.append(entry)

    deck_payload: dict[str, Any] = {
      "schema_version": SIGNOFF_DECK_SCHEMA_VERSION,
      "deck_id": spec["deck_id"],
      "title": spec["title"],
      "milestone": spec["milestone"],
      "commitment_level": spec["commitment_level"],
      "pack_mode": mode,
      "release_state": release_state,
      "spec_source": {"path": spec["source_file"], "digest": spec["spec_digest"]},
      "baseline": {
        "project_name": project.name,
        "git": git_info,
        "previous_deck_digest": spec["previous_deck_digest"],
        "manifest_digest": manifest_digest,
        "lock_digest": lock_digest,
        "input_digest": initial_input_digest,
        "inputs_consistent": inputs_consistent,
        "inputs": initial_inputs,
        "epistemic_census": epistemic,
      },
      "scope": {
        "summary": spec["scope"]["summary"],
        "boundaries": spec["scope"]["boundaries"],
        "operating_corners": spec["scope"]["operating_corners"],
        "exclusions": spec["scope"]["exclusions"],
        "open_items": all_open_items,
      },
      "disciplines": disciplines_out,
      "interface_bindings": interface_records,
      "principals": spec["principals"],
      "tooling_and_rules": {
        "texsys_version": _texsys_version(),
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "packages": packages_info,
        "pdk_and_fmu_assets": pdk_assets,
        "engineering_adapters": [
          {
            "id": e["adapter_id"],
            "adapter": e.get("adapter"),
            "toolchain_digest": e.get("toolchain_digest"),
          }
          for e in engineering_summaries
        ],
        "toolchain_sources_count": len(sanitized_sources),
        "toolchain_digest": canonical_digest(sanitized_sources),
        "python_distributions": distribution_versions(),
      },
      "verification_and_reports": {
        "overall_status": overall_status,
        "gate_reasons": gate_reasons,
        "formal_check": formal_summary,
        "build": build_summary,
        "engineering_checks": engineering_summaries,
        "scenarios": scenario_summaries,
        "requirements_trace": req_summary,
        "rule_reports": rule_reports_out,
        "diagnostics": {
          "total": len(diags),
          "by_severity": diag_by_severity,
          "by_tier": diag_by_tier,
          "diagnostics_file": diag_rel,
          "diagnostics_digest": diag_digest,
          "sarif_file": sarif_rel,
          "sarif_digest": sarif_digest,
        },
      },
      "deliverables": deliverables_list,
      "policy": {
        "require_clean_git": enforce_clean_git,
        "allow_assumed_parameters": spec["policy"]["allow_assumed_parameters"],
      },
      "bundled_files": [bundled_index[k] for k in sorted(bundled_index)],
    }
    deck_payload["deck_digest"] = canonical_digest(deck_payload)
    write_json(bundle_dir / "deck.json", deck_payload)

    # Preserve existing valid attestations if re-packing an identical deck_digest
    preserved_attestations: list[dict[str, Any]] = []
    if not archive_only and (target_dir / "deck.json").is_file() and (target_dir / "attestations").is_dir():
      try:
        prev_doc = json.loads((target_dir / "deck.json").read_text(encoding="utf-8"))
        if prev_doc.get("deck_digest") == deck_payload["deck_digest"]:
          for sig_file in sorted((target_dir / "attestations").glob("*.sig.json")):
            if sig_file.is_file() and not sig_file.is_symlink():
              shutil.copy2(sig_file, bundle_dir / "attestations" / sig_file.name)
              preserved_attestations.append(json.loads(sig_file.read_text(encoding="utf-8")))
      except (OSError, ValueError):
        preserved_attestations = []

    (bundle_dir / "SUMMARY.md").write_text(
      _render_deck_summary_markdown(deck_payload, preserved_attestations),
      encoding="utf-8",
    )

    written_archive: str | None = None
    if archive_target is not None:
      _create_deterministic_tar_gz(bundle_dir, archive_target)
      written_archive = str(archive_target)

    if not archive_only:
      if target_dir.exists():
        shutil.rmtree(target_dir)
      shutil.move(str(bundle_dir), str(target_dir))
      primary_path = str(target_dir)
    else:
      primary_path = str(archive_target)
  finally:
    shutil.rmtree(staging_parent, ignore_errors=True)

  return {
    "status": overall_status,
    "release_state": release_state,
    "deck_id": deck_payload["deck_id"],
    "deck_digest": deck_payload["deck_digest"],
    "pack_mode": mode,
    "bundle_path": None if archive_only else primary_path,
    "archive_path": written_archive,
    "deliverables_count": len(deliverables_list),
    "bundled_files_count": len(deck_payload["bundled_files"]),
    "deck": deck_payload,
  }


class SignoffGateError(ProjectError):
  """Raised when a Sign-Off Deck fails or is indeterminate at seal time."""

  def __init__(self, status: str, message: str) -> None:
    super().__init__(message)
    self.status = status


def _openssl_bin() -> str:
  binary = shutil.which("openssl")
  if not binary:
    raise ProjectError("OpenSSL CLI ('openssl') is required for asymmetric cryptographic signing and verification.")
  return binary


def _public_key_fingerprint_from_pem(public_pem: str) -> str:
  openssl = _openssl_bin()
  proc = subprocess.run(
    [openssl, "pkey", "-pubin", "-outform", "DER"],
    input=public_pem.encode("utf-8"),
    capture_output=True,
    timeout=10,
    check=False,
  )
  if proc.returncode != 0 or not proc.stdout:
    raise ProjectError(f"Invalid public key PEM: {proc.stderr.decode('utf-8', errors='replace').strip()}")
  return "sha256:" + hashlib.sha256(proc.stdout).hexdigest()


def generate_signoff_keypair(output_dir: Path, *, name: str = "signoff-ed25519", force: bool = False) -> dict[str, str]:
  """Generate an Ed25519 PEM keypair and SPKI SHA-256 fingerprint using OpenSSL."""
  if not _SLUG_RE.fullmatch(name):
    raise ProjectError(f"Key name must match {_SLUG_RE.pattern}: {name!r}")
  openssl = _openssl_bin()
  dest_dir = Path(output_dir).expanduser().resolve()
  dest_dir.mkdir(parents=True, exist_ok=True)
  priv_path = dest_dir / f"{name}.key.pem"
  pub_path = dest_dir / f"{name}.pub.pem"
  if (priv_path.exists() or pub_path.exists()) and not force:
    raise ProjectError(f"Keypair files already exist under {dest_dir}; pass --force to overwrite.")

  gen = subprocess.run(
    [openssl, "genpkey", "-algorithm", "ED25519", "-out", str(priv_path)],
    capture_output=True,
    text=True,
    timeout=10,
    check=False,
  )
  if gen.returncode != 0:
    raise ProjectError(f"Failed to generate Ed25519 private key: {gen.stderr.strip()}")
  os.chmod(priv_path, 0o600)

  pub = subprocess.run(
    [openssl, "pkey", "-in", str(priv_path), "-pubout", "-out", str(pub_path)],
    capture_output=True,
    text=True,
    timeout=10,
    check=False,
  )
  if pub.returncode != 0:
    raise ProjectError(f"Failed to derive Ed25519 public key: {pub.stderr.strip()}")
  pub_pem = pub_path.read_text(encoding="utf-8")
  fingerprint = _public_key_fingerprint_from_pem(pub_pem)
  return {
    "algorithm": "ed25519",
    "private_key": str(priv_path),
    "public_key": str(pub_path),
    "key_fingerprint": fingerprint,
  }


def _sign_with_private_key(private_key_path: Path, message_bytes: bytes) -> tuple[str, str, str, str]:
  openssl = _openssl_bin()
  key_file = Path(private_key_path).expanduser().resolve()
  if not key_file.is_file():
    raise ProjectError(f"Private key file does not exist: {key_file}")

  pub_proc = subprocess.run(
    [openssl, "pkey", "-in", str(key_file), "-pubout"],
    capture_output=True,
    text=True,
    timeout=10,
    check=False,
  )
  if pub_proc.returncode != 0:
    raise ProjectError(f"Cannot read private key {key_file.name}: {pub_proc.stderr.strip()}")
  pub_pem = pub_proc.stdout.strip() + "\n"
  fingerprint = _public_key_fingerprint_from_pem(pub_pem)

  text_proc = subprocess.run(
    [openssl, "pkey", "-pubin", "-text", "-noout"],
    input=pub_pem,
    capture_output=True,
    text=True,
    timeout=10,
    check=False,
  )
  alg = "ed25519" if "ED25519" in text_proc.stdout.upper() else "openssl-pkey"

  with tempfile.TemporaryDirectory(prefix=".txsig-") as tmp:
    msg_file = Path(tmp) / "msg.bin"
    sig_file = Path(tmp) / "sig.bin"
    msg_file.write_bytes(message_bytes)
    sig_proc = subprocess.run(
      [openssl, "pkeyutl", "-sign", "-inkey", str(key_file), "-rawin", "-in", str(msg_file), "-out", str(sig_file)],
      capture_output=True,
      text=True,
      timeout=10,
      check=False,
    )
    if sig_proc.returncode != 0:
      raise ProjectError(f"Cryptographic signing failed: {sig_proc.stderr.strip()}")
    sig_b64 = base64.b64encode(sig_file.read_bytes()).decode("ascii")
  return alg, pub_pem, fingerprint, sig_b64


def _verify_asymmetric_signature(public_key_pem: str, message_bytes: bytes, signature_b64: str) -> tuple[bool, str | None]:
  try:
    openssl = _openssl_bin()
    sig_bytes = base64.b64decode(signature_b64.encode("ascii"), validate=True)
  except Exception as error:
    return False, f"Malformed signature encoding: {error}"

  with tempfile.TemporaryDirectory(prefix=".txver-") as tmp:
    pub_file = Path(tmp) / "pub.pem"
    msg_file = Path(tmp) / "msg.bin"
    sig_file = Path(tmp) / "sig.bin"
    pub_file.write_text(public_key_pem, encoding="utf-8")
    msg_file.write_bytes(message_bytes)
    sig_file.write_bytes(sig_bytes)
    proc = subprocess.run(
      [openssl, "pkeyutl", "-verify", "-pubin", "-inkey", str(pub_file), "-rawin", "-in", str(msg_file), "-sigfile", str(sig_file)],
      capture_output=True,
      text=True,
      timeout=10,
      check=False,
    )
    if proc.returncode != 0:
      return False, proc.stderr.strip() or "OpenSSL signature verification failed."
  return True, None


def _safe_extract_tar_gz(archive_path: Path, extract_parent: Path) -> Path:
  try:
    with tarfile.open(archive_path, mode="r:gz") as tf:
      top_dirs: set[str] = set()
      for member in tf.getmembers():
        if member.issym() or member.islnk() or member.ischr() or member.isblk() or member.isfifo():
          raise ProjectError(f"Unsafe special/symlink entry in Sign-Off Deck archive: {member.name}")
        rel = PurePosixPath(member.name)
        if rel.is_absolute() or ".." in rel.parts or not rel.parts:
          raise ProjectError(f"Archive path traversal rejected: {member.name}")
        top_dirs.add(rel.parts[0])
      if len(top_dirs) != 1:
        raise ProjectError("Sign-Off Deck archive must contain a single top-level .txdeck directory.")
      tf.extractall(extract_parent, filter="data")
      top_dir = extract_parent / next(iter(top_dirs))
      if not top_dir.is_dir():
        raise ProjectError("Extracted Sign-Off Deck archive root is not a directory.")
      return top_dir
  except (OSError, tarfile.TarError) as error:
    raise ProjectError(f"Cannot read Sign-Off Deck archive {archive_path}: {error}") from error


@contextmanager
def _open_deck_location(deck_path: Path, *, writable: bool = False) -> Iterator[Path]:
  resolved = Path(deck_path).expanduser().resolve()
  if not resolved.exists():
    raise ProjectError(f"Sign-Off Deck path does not exist: {resolved}")
  if resolved.is_symlink():
    raise ProjectError(f"Sign-Off Deck path cannot be a symlink: {resolved}")

  if resolved.is_dir():
    yield resolved
    return

  name_lower = resolved.name.lower()
  if not (name_lower.endswith(".tar.gz") or name_lower.endswith(".tgz")):
    raise ProjectError(f"Sign-Off Deck must be a .txdeck directory or .tar.gz archive: {resolved}")

  with tempfile.TemporaryDirectory(prefix=".txdeck-open-", dir=resolved.parent if writable else None) as tmp:
    extracted = _safe_extract_tar_gz(resolved, Path(tmp))
    yield extracted
    if writable:
      _create_deterministic_tar_gz(extracted, resolved)


def _canonical_statement_bytes(statement: dict[str, Any]) -> bytes:
  return json.dumps(statement, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8")


def verify_signoff_deck(
  deck_path: Path,
  *,
  require_attestations: bool = False,
  require_crypto: bool = False,
  artifact_path: Path | None = None,
  hmac_secret_env: str | None = None,
) -> dict[str, Any]:
  """Verify a `.txdeck` directory or `.txdeck.tar.gz` archive completely offline."""
  issues: list[dict[str, str]] = []
  statuses: set[str] = {"pass"}

  def _fail(code: str, msg: str, st: str = "fail") -> None:
    issues.append({"code": code, "status": st, "message": msg})
    statuses.add(st)

  try:
    with _open_deck_location(deck_path, writable=False) as bundle_dir:
      deck_file = bundle_dir / "deck.json"
      if not deck_file.is_file() or deck_file.is_symlink():
        return {
          "status": "fail",
          "valid": False,
          "deck_id": None,
          "deck_digest": None,
          "issues": [{"code": "E_MISSING_MANIFEST", "status": "fail", "message": "deck.json is missing."}],
          "attestations": [],
          "artifact_match": None,
        }

      try:
        deck = _load_json(deck_file.read_text(encoding="utf-8"))
      except (OSError, DuplicateKeyError, ValueError) as error:
        return {
          "status": "fail",
          "valid": False,
          "deck_id": None,
          "deck_digest": None,
          "issues": [{"code": "E_CORRUPT_MANIFEST", "status": "fail", "message": f"Invalid deck.json: {error}"}],
          "attestations": [],
          "artifact_match": None,
        }

      if not isinstance(deck, dict) or deck.get("schema_version") != SIGNOFF_DECK_SCHEMA_VERSION:
        _fail("E_SCHEMA_VERSION", "Unsupported Sign-Off Deck schema_version.")

      recorded_digest = deck.get("deck_digest")
      expected_digest = canonical_digest({k: v for k, v in deck.items() if k != "deck_digest"})
      if not isinstance(recorded_digest, str) or recorded_digest != expected_digest:
        _fail("E_DECK_DIGEST_MISMATCH", f"deck.json digest mismatch: recorded={recorded_digest!r}, computed={expected_digest!r}")

      # Check gate & release_state consistency
      verif_sec = deck.get("verification_and_reports") or {}
      overall_gate = verif_sec.get("overall_status")
      release_state = deck.get("release_state")
      if release_state == "sealed" and overall_gate != "pass":
        _fail("E_INVALID_SEAL_STATE", f"Deck claims release_state='sealed' while overall_status={overall_gate!r}.")
      elif release_state != "sealed":
        _fail("W_DIAGNOSTIC_DRAFT", f"Deck is in {release_state!r} state (overall_status={overall_gate!r}).", st="indeterminate")

      # Check all bundled files against tamper/deletion/unlisted injection
      declared_files = deck.get("bundled_files")
      expected_rel_set: set[str] = set()
      if not isinstance(declared_files, list):
        _fail("E_BUNDLED_FILES", "bundled_files list is missing in deck.json.")
      else:
        for entry in declared_files:
          if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            _fail("E_BUNDLED_ENTRY", "Malformed entry in bundled_files.")
            continue
          rel_p = entry["path"]
          expected_rel_set.add(rel_p)
          cand = bundle_dir / rel_p
          if cand.is_symlink() or not cand.is_relative_to(bundle_dir) or not cand.is_file():
            _fail("E_MISSING_BUNDLED_FILE", f"Bundled file is missing or unsafe: {rel_p}")
            continue
          actual_size = cand.stat().st_size
          actual_hash = file_digest(cand)
          if actual_size != entry.get("size_bytes") or actual_hash != entry.get("digest"):
            _fail("E_FILE_TAMPERED", f"Bundled file content tampered: {rel_p}")

      for subdir_name in ("baseline", "provenance", "checks", "deliverables"):
        subdir = bundle_dir / subdir_name
        if subdir.exists():
          for disk_item in sorted(subdir.rglob("*")):
            if disk_item.is_symlink():
              _fail("E_SYMLINK_INJECTED", f"Symbolic link injected into bundle: {disk_item.relative_to(bundle_dir)}")
            elif disk_item.is_file():
              rel_disk = disk_item.relative_to(bundle_dir).as_posix()
              if rel_disk not in expected_rel_set:
                _fail("E_UNLISTED_FILE_INJECTED", f"Unlisted file injected into sealed directory: {rel_disk}")

      # Check deliverables consistency in full mode
      pack_mode = deck.get("pack_mode")
      for deliv in deck.get("deliverables") or []:
        if not isinstance(deliv, dict):
          continue
        if any(part.startswith(".stage-") for part in PurePosixPath(str(deliv.get("path", ""))).parts):
          _fail("E_STAGE_PATH_LEAK", f"Deliverable contains internal staging path: {deliv.get('path')}")
        if pack_mode == "full":
          b_path = deliv.get("bundled_path")
          if not isinstance(b_path, str) or b_path not in expected_rel_set:
            _fail("E_UNBUNDLED_DELIVERABLE", f"Full-mode deliverable missing bundled copy: {deliv.get('path')}")
          else:
            cand = bundle_dir / b_path
            if cand.is_file() and file_digest(cand) != deliv.get("digest"):
              _fail("E_DELIVERABLE_DIGEST_MISMATCH", f"Deliverable digest mismatch: {deliv.get('path')}")

      # Verify detached attestations
      principals_by_role = {
        p["role"]: p for p in (deck.get("principals") or []) if isinstance(p, dict) and isinstance(p.get("role"), str)
      }
      attestations_out: list[dict[str, Any]] = []
      att_dir = bundle_dir / "attestations"
      if att_dir.exists():
        for sig_file in sorted(att_dir.glob("*.sig.json")):
          if sig_file.is_symlink() or not sig_file.is_file():
            _fail("E_UNSAFE_ATTESTATION", f"Unsafe attestation entry: {sig_file.name}")
            continue
          try:
            att = _load_json(sig_file.read_text(encoding="utf-8"))
          except (OSError, DuplicateKeyError, ValueError) as error:
            _fail("E_CORRUPT_ATTESTATION", f"Corrupt attestation {sig_file.name}: {error}")
            continue
          if not isinstance(att, dict) or att.get("schema_version") != SIGNOFF_ATTESTATION_SCHEMA_VERSION:
            _fail("E_ATTESTATION_SCHEMA", f"Unsupported attestation schema in {sig_file.name}")
            continue
          att_digest = att.get("attestation_digest")
          computed_att_digest = canonical_digest({k: v for k, v in att.items() if k != "attestation_digest"})
          if att_digest != computed_att_digest:
            _fail("E_ATTESTATION_TAMPERED", f"Attestation digest mismatch in {sig_file.name}")
            continue
          statement = att.get("statement")
          if not isinstance(statement, dict) or statement.get("deck_digest") != recorded_digest:
            _fail("E_ATTESTATION_WRONG_DECK", f"Attestation {sig_file.name} does not match deck_digest.")
            continue

          level = att.get("verification_level")
          sig_valid = False
          sig_note = ""
          msg_bytes = _canonical_statement_bytes(statement)
          if level == "cryptographic-signature":
            pub_pem = att.get("public_key_pem")
            sig_b64 = att.get("signature")
            rec_fp = att.get("key_fingerprint")
            if not isinstance(pub_pem, str) or not isinstance(sig_b64, str) or not isinstance(rec_fp, str):
              _fail("E_MISSING_CRYPTO_FIELDS", f"Missing cryptographic fields in {sig_file.name}")
              continue
            actual_fp = _public_key_fingerprint_from_pem(pub_pem)
            if actual_fp != rec_fp:
              _fail("E_KEY_FINGERPRINT_MISMATCH", f"Public key fingerprint mismatch in {sig_file.name}")
              continue
            ok, err_msg = _verify_asymmetric_signature(pub_pem, msg_bytes, sig_b64)
            if not ok:
              _fail("E_INVALID_SIGNATURE", f"Cryptographic signature verification failed for {sig_file.name}: {err_msg}")
              continue
            sig_valid = True
            sig_note = f"Verified {att.get('algorithm')} ({actual_fp[:19]}...)"
          elif level == "hmac-signature":
            if hmac_secret_env:
              secret_val = os.environ.get(hmac_secret_env)
              if not secret_val:
                _fail("E_MISSING_HMAC_SECRET", f"Environment variable {hmac_secret_env} is empty.", st="indeterminate")
              else:
                expected_mac = hmac.new(secret_val.encode("utf-8"), msg_bytes, hashlib.sha256).hexdigest()
                if not hmac.compare_digest(expected_mac, str(att.get("hmac_sha256") or "")):
                  _fail("E_INVALID_HMAC", f"HMAC verification failed for {sig_file.name}")
                  continue
                sig_valid = True
                sig_note = f"Verified HMAC via ${hmac_secret_env}"
            else:
              sig_valid = True
              sig_note = "HMAC present (pass --hmac-secret-env to verify MAC secret)"
          elif level == "declared-statement":
            sig_valid = True
            sig_note = "Structured statement digest verified (no asymmetric key)"
          else:
            _fail("E_UNKNOWN_VERIFICATION_LEVEL", f"Unknown verification_level in {sig_file.name}: {level!r}")
            continue

          # Check optional timestamp token file in attestations/
          ts_token = statement.get("timestamp_token")
          if isinstance(ts_token, dict) and isinstance(ts_token.get("file"), str):
            ts_path = bundle_dir / _safe_rel_posix(ts_token["file"], "timestamp_token.file")
            if not ts_path.is_file() or file_digest(ts_path) != ts_token.get("digest"):
              _fail("E_TIMESTAMP_TOKEN_MISMATCH", f"RFC 3161 timestamp token missing or tampered for {sig_file.name}")
              continue

          role = str(statement.get("role") or "")
          principal_name = str(statement.get("principal") or "")
          decision = str(statement.get("decision") or "")
          slot = principals_by_role.get(role)
          if slot is not None:
            if slot.get("expected_principal") and slot["expected_principal"] != principal_name:
              _fail(
                "E_PRINCIPAL_IDENTITY_MISMATCH",
                f"Role {role!r} expected principal {slot['expected_principal']!r}, got {principal_name!r}.",
              )
              continue
            if slot.get("expected_key_fingerprint"):
              if level != "cryptographic-signature" or att.get("key_fingerprint") != slot["expected_key_fingerprint"]:
                _fail(
                  "E_EXPECTED_KEY_MISMATCH",
                  f"Role {role!r} requires cryptographic key {slot['expected_key_fingerprint']}.",
                )
                continue

          if decision == "rejected":
            _fail("E_SIGNOFF_REJECTED", f"Principal {principal_name!r} ({role}) rejected this Sign-Off Deck.")

          attestations_out.append(
            {
              "file": f"attestations/{sig_file.name}",
              "role": role,
              "principal": principal_name,
              "organization": statement.get("organization"),
              "discipline": statement.get("discipline"),
              "qualification_id": statement.get("qualification_id"),
              "decision": decision,
              "verification_level": level,
              "key_fingerprint": att.get("key_fingerprint"),
              "created_at": statement.get("created_at"),
              "valid": sig_valid,
              "note": sig_note,
            }
          )

      if require_attestations:
        approved_by_role: dict[str, list[dict[str, Any]]] = {}
        for att_item in attestations_out:
          if att_item["valid"] and att_item["decision"] in {"approved", "approved-with-waivers"}:
            if require_crypto and att_item["verification_level"] != "cryptographic-signature":
              continue
            approved_by_role.setdefault(att_item["role"], []).append(att_item)
        for role_id, slot in principals_by_role.items():
          if slot.get("required", True) and role_id not in approved_by_role:
            req_kind = "cryptographic attestation" if require_crypto else "attestation"
            _fail(
              "E_MISSING_REQUIRED_ATTESTATION",
              f"Required principal role {role_id!r} ({slot.get('title')}) has no valid {req_kind}.",
              st="indeterminate",
            )

      # Optional reverse lookup of an external deliverable file
      artifact_match: dict[str, Any] | None = None
      if artifact_path is not None:
        ext_file = Path(artifact_path).expanduser().resolve()
        if not ext_file.is_file():
          _fail("E_ARTIFACT_NOT_FOUND", f"External file to verify does not exist: {ext_file}")
          artifact_match = {"matched": False, "digest": None, "deliverables": []}
        else:
          ext_digest = file_digest(ext_file)
          matches = [
            d for d in (deck.get("deliverables") or []) if isinstance(d, dict) and d.get("digest") == ext_digest
          ]
          if not matches:
            _fail(
              "E_ARTIFACT_NOT_IN_DECK",
              f"External file {ext_file.name} ({ext_digest[:19]}...) does not match any sealed deliverable in {deck.get('deck_id')}.",
            )
          artifact_match = {
            "file": str(ext_file),
            "digest": ext_digest,
            "matched": bool(matches),
            "deliverables": matches,
          }

      final_status = _combined_status(statuses)
      return {
        "status": final_status,
        "valid": final_status == "pass",
        "deck_id": deck.get("deck_id"),
        "title": deck.get("title"),
        "milestone": deck.get("milestone"),
        "release_state": release_state,
        "pack_mode": pack_mode,
        "deck_digest": recorded_digest,
        "input_digest": (deck.get("baseline") or {}).get("input_digest"),
        "bundled_files_verified": len(expected_rel_set),
        "deliverables_count": len(deck.get("deliverables") or []),
        "attestations": attestations_out,
        "artifact_match": artifact_match,
        "issues": issues,
      }
  except ProjectError as error:
    return {
      "status": "error",
      "valid": False,
      "deck_id": None,
      "deck_digest": None,
      "issues": [{"code": "E_ARCHIVE_ERROR", "status": "error", "message": str(error)}],
      "attestations": [],
      "artifact_match": None,
    }


def attest_signoff_deck(
  deck_path: Path,
  *,
  role: str,
  principal: str,
  decision: str = "approved",
  organization: str | None = None,
  discipline: str | None = None,
  qualification_id: str | None = None,
  comment: str = "",
  private_key_path: Path | None = None,
  secret_env: str | None = None,
  timestamp_token_path: Path | None = None,
) -> dict[str, Any]:
  """Attach a detached attestation (`attestations/<role>-<slug>.sig.json`) without mutating `deck_digest`."""
  if not _SLUG_RE.fullmatch(role.strip()):
    raise ProjectError(f"Role must match {_SLUG_RE.pattern}: {role!r}")
  if not principal.strip():
    raise ProjectError("Principal name must be non-empty.")
  if decision not in ATTESTATION_DECISIONS:
    raise ProjectError(f"Decision must be one of {ATTESTATION_DECISIONS}, got {decision!r}.")
  if private_key_path is not None and secret_env is not None:
    raise ProjectError("Specify at most one of private_key_path or secret_env.")

  precheck = verify_signoff_deck(deck_path)
  blocking_issues = [i for i in precheck["issues"] if i["code"] != "W_DIAGNOSTIC_DRAFT" and i["code"] != "E_SIGNOFF_REJECTED"]
  if blocking_issues:
    msgs = "; ".join(i["message"] for i in blocking_issues)
    raise ProjectError(f"Refusing to attest a tampered or invalid Sign-Off Deck: {msgs}")

  role_clean = role.strip()
  principal_clean = principal.strip()

  with _open_deck_location(deck_path, writable=True) as bundle_dir:
    deck = json.loads((bundle_dir / "deck.json").read_text(encoding="utf-8"))
    deck_digest = deck["deck_digest"]
    principals_by_role = {p["role"]: p for p in deck.get("principals", []) if isinstance(p, dict)}
    slot = principals_by_role.get(role_clean)
    if slot is not None:
      if slot.get("expected_principal") and slot["expected_principal"] != principal_clean:
        raise ProjectError(
          f"Role {role_clean!r} is restricted to principal {slot['expected_principal']!r}, got {principal_clean!r}."
        )
      if slot.get("expected_key_fingerprint") and private_key_path is None:
        raise ProjectError(
          f"Role {role_clean!r} requires asymmetric key {slot['expected_key_fingerprint']}; pass --key."
        )

    att_dir = bundle_dir / "attestations"
    att_dir.mkdir(exist_ok=True)
    file_stem = f"{role_clean}-{_slugify(principal_clean)}"

    ts_meta: dict[str, str] | None = None
    if timestamp_token_path is not None:
      ts_src = Path(timestamp_token_path).expanduser().resolve()
      if not ts_src.is_file():
        raise ProjectError(f"Timestamp token file does not exist: {ts_src}")
      ts_dest_rel = f"attestations/{file_stem}.tsr"
      shutil.copyfile(ts_src, bundle_dir / ts_dest_rel)
      ts_meta = {"file": ts_dest_rel, "digest": file_digest(bundle_dir / ts_dest_rel)}

    statement: dict[str, Any] = {
      "schema_version": SIGNOFF_ATTESTATION_SCHEMA_VERSION,
      "deck_id": deck["deck_id"],
      "deck_digest": deck_digest,
      "role": role_clean,
      "principal": principal_clean,
      "organization": organization.strip() if isinstance(organization, str) and organization.strip() else None,
      "discipline": discipline.strip() if isinstance(discipline, str) and discipline.strip() else None,
      "qualification_id": qualification_id.strip() if isinstance(qualification_id, str) and qualification_id.strip() else None,
      "decision": decision,
      "comment": comment.strip(),
      "created_at": timestamp(),
      **({"timestamp_token": ts_meta} if ts_meta else {}),
    }
    msg_bytes = _canonical_statement_bytes(statement)
    envelope: dict[str, Any] = {
      "schema_version": SIGNOFF_ATTESTATION_SCHEMA_VERSION,
      "statement": statement,
      "statement_digest": "sha256:" + hashlib.sha256(msg_bytes).hexdigest(),
    }

    if private_key_path is not None:
      alg, pub_pem, fp, sig_b64 = _sign_with_private_key(private_key_path, msg_bytes)
      if slot is not None and slot.get("expected_key_fingerprint") and slot["expected_key_fingerprint"] != fp:
        raise ProjectError(
          f"Signing key fingerprint {fp} does not match expected {slot['expected_key_fingerprint']} for role {role_clean!r}."
        )
      envelope.update(
        verification_level="cryptographic-signature",
        algorithm=alg,
        key_fingerprint=fp,
        public_key_pem=pub_pem,
        signature=sig_b64,
      )
    elif secret_env is not None:
      secret_val = os.environ.get(secret_env)
      if not secret_val:
        raise ProjectError(f"HMAC secret environment variable {secret_env!r} is unset or empty.")
      mac = hmac.new(secret_val.encode("utf-8"), msg_bytes, hashlib.sha256).hexdigest()
      envelope.update(
        verification_level="hmac-signature",
        algorithm="hmac-sha256",
        secret_hint=secret_env,
        hmac_sha256=mac,
      )
    else:
      envelope.update(
        verification_level="declared-statement",
        algorithm="sha256-statement",
      )

    envelope["attestation_digest"] = canonical_digest(envelope)
    sig_rel = f"attestations/{file_stem}.sig.json"
    write_json(bundle_dir / sig_rel, envelope)

    # Refresh human-readable SUMMARY.md without touching deck.json or deck_digest!
    all_atts = []
    for existing in sorted(att_dir.glob("*.sig.json")):
      try:
        loaded_att = json.loads(existing.read_text(encoding="utf-8"))
        st = loaded_att.get("statement") or {}
        all_atts.append(
          {
            "role": st.get("role"),
            "principal": st.get("principal"),
            "decision": st.get("decision"),
            "verification_level": loaded_att.get("verification_level"),
          }
        )
      except (OSError, ValueError):
        pass
    (bundle_dir / "SUMMARY.md").write_text(_render_deck_summary_markdown(deck, all_atts), encoding="utf-8")

  return {
    "deck_id": deck["deck_id"],
    "deck_digest": deck_digest,
    "attestation_file": sig_rel,
    "attestation_digest": envelope["attestation_digest"],
    "verification_level": envelope["verification_level"],
    "key_fingerprint": envelope.get("key_fingerprint"),
    "role": role_clean,
    "principal": principal_clean,
    "decision": decision,
  }


def _read_deck_json(deck_path: Path) -> dict[str, Any]:
  with _open_deck_location(deck_path, writable=False) as bundle_dir:
    deck_file = bundle_dir / "deck.json"
    if not deck_file.is_file():
      raise ProjectError(f"deck.json not found in {deck_path}")
    return json.loads(deck_file.read_text(encoding="utf-8"))


def diff_signoff_decks(base_deck_path: Path, target_deck_path: Path) -> dict[str, Any]:
  """Compute structured baseline, epistemic, tooling, budget, waiver, and deliverable ECN diff between two decks."""
  base = _read_deck_json(base_deck_path)
  target = _read_deck_json(target_deck_path)

  def _map_diff(old_items: list[dict[str, Any]], new_items: list[dict[str, Any]], key: str, val_key: str) -> dict[str, Any]:
    old_map = {item[key]: item for item in old_items if isinstance(item, dict) and key in item}
    new_map = {item[key]: item for item in new_items if isinstance(item, dict) and key in item}
    added = sorted(set(new_map) - set(old_map))
    removed = sorted(set(old_map) - set(new_map))
    modified = [
      {
        key: k,
        "before": old_map[k].get(val_key),
        "after": new_map[k].get(val_key),
      }
      for k in sorted(set(old_map) & set(new_map))
      if old_map[k].get(val_key) != new_map[k].get(val_key)
    ]
    return {"added": added, "removed": removed, "modified": modified}

  base_inputs = (base.get("baseline") or {}).get("inputs") or []
  target_inputs = (target.get("baseline") or {}).get("inputs") or []
  inputs_delta = _map_diff(base_inputs, target_inputs, "path", "digest")

  base_ep = ((base.get("baseline") or {}).get("epistemic_census") or {}).get("by_state") or {}
  target_ep = ((target.get("baseline") or {}).get("epistemic_census") or {}).get("by_state") or {}
  epistemic_delta = {
    st: {"before": base_ep.get(st, 0), "after": target_ep.get(st, 0), "delta": target_ep.get(st, 0) - base_ep.get(st, 0)}
    for st in sorted(set(base_ep) | set(target_ep))
    if base_ep.get(st, 0) != target_ep.get(st, 0)
  }

  base_pkgs = [
    {"name": p["name"], "version_digest": f"{p.get('version')}@{p.get('digest')}"}
    for p in ((base.get("tooling_and_rules") or {}).get("packages") or [])
  ]
  target_pkgs = [
    {"name": p["name"], "version_digest": f"{p.get('version')}@{p.get('digest')}"}
    for p in ((target.get("tooling_and_rules") or {}).get("packages") or [])
  ]
  packages_delta = _map_diff(base_pkgs, target_pkgs, "name", "version_digest")

  base_rt = ((base.get("verification_and_reports") or {}).get("requirements_trace")) or {}
  target_rt = ((target.get("verification_and_reports") or {}).get("requirements_trace")) or {}
  base_budgets = {b["requirement_id"]: b for b in (base_rt.get("budgets") or []) if "requirement_id" in b}
  target_budgets = {b["requirement_id"]: b for b in (target_rt.get("budgets") or []) if "requirement_id" in b}
  budget_deltas = []
  for req_id in sorted(set(base_budgets) & set(target_budgets)):
    b0, b1 = base_budgets[req_id], target_budgets[req_id]
    if b0.get("actual") != b1.get("actual") or b0.get("limit") != b1.get("limit"):
      budget_deltas.append(
        {
          "requirement_id": req_id,
          "unit": b1.get("unit") or b0.get("unit", ""),
          "actual_before": b0.get("actual"),
          "actual_after": b1.get("actual"),
          "limit_before": b0.get("limit"),
          "limit_after": b1.get("limit"),
          "margin_before": b0.get("margin"),
          "margin_after": b1.get("margin"),
        }
      )

  base_waivers = {w["waiver_id"]: w for w in (base_rt.get("waivers") or []) if w.get("waiver_id")}
  target_waivers = {w["waiver_id"]: w for w in (target_rt.get("waivers") or []) if w.get("waiver_id")}
  waivers_delta = {
    "added": [target_waivers[k] for k in sorted(set(target_waivers) - set(base_waivers))],
    "removed": [base_waivers[k] for k in sorted(set(base_waivers) - set(target_waivers))],
  }

  deliverables_delta = _map_diff(
    base.get("deliverables") or [],
    target.get("deliverables") or [],
    "path",
    "digest",
  )

  return {
    "schema_version": SIGNOFF_DIFF_SCHEMA_VERSION,
    "identical_digest": base.get("deck_digest") == target.get("deck_digest"),
    "base": {
      "deck_id": base.get("deck_id"),
      "milestone": base.get("milestone"),
      "deck_digest": base.get("deck_digest"),
      "input_digest": (base.get("baseline") or {}).get("input_digest"),
      "git_commit": ((base.get("baseline") or {}).get("git") or {}).get("commit"),
      "overall_status": (base.get("verification_and_reports") or {}).get("overall_status"),
    },
    "target": {
      "deck_id": target.get("deck_id"),
      "milestone": target.get("milestone"),
      "deck_digest": target.get("deck_digest"),
      "input_digest": (target.get("baseline") or {}).get("input_digest"),
      "git_commit": ((target.get("baseline") or {}).get("git") or {}).get("commit"),
      "overall_status": (target.get("verification_and_reports") or {}).get("overall_status"),
    },
    "inputs_delta": inputs_delta,
    "epistemic_delta": epistemic_delta,
    "packages_delta": packages_delta,
    "toolchain_changed": (base.get("tooling_and_rules") or {}).get("toolchain_digest")
    != (target.get("tooling_and_rules") or {}).get("toolchain_digest"),
    "budget_deltas": budget_deltas,
    "waivers_delta": waivers_delta,
    "deliverables_delta": deliverables_delta,
  }


def format_signoff_diff_markdown(diff: dict[str, Any]) -> str:
  base = diff["base"]
  target = diff["target"]
  lines = [
    "# Sign-Off Deck ECN / Baseline Diff",
    "",
    f"- **Base Deck**: `{base['deck_id']}` (`{base['milestone']}`) · `{str(base['deck_digest'])[:23]}...` · status=`{base['overall_status']}`",
    f"- **Target Deck**: `{target['deck_id']}` (`{target['milestone']}`) · `{str(target['deck_digest'])[:23]}...` · status=`{target['overall_status']}`",
    f"- **Identical Root Digest**: `{diff['identical_digest']}`",
    "",
    "## 1. 源输入基线变更（Source Baseline Delta）",
  ]
  inp = diff["inputs_delta"]
  lines.append(
    f"- 新增 `{len(inp['added'])}` · 删除 `{len(inp['removed'])}` · 修改 `{len(inp['modified'])}`"
  )
  for item in inp["modified"]:
    lines.append(f"  - 修改 `{item['path']}`: `{str(item['before'])[:16]}` -> `{str(item['after'])[:16]}`")
  for p in inp["added"]:
    lines.append(f"  - 新增 `{p}`")
  for p in inp["removed"]:
    lines.append(f"  - 删除 `{p}`")

  if diff["epistemic_delta"]:
    lines.extend(["", "## 2. 参数认识论状态演进（Epistemic State Delta）"])
    for st, change in diff["epistemic_delta"].items():
      lines.append(f"- `{st}`: `{change['before']}` -> `{change['after']}` (`{change['delta']:+d}`)")

  pkg = diff["packages_delta"]
  if pkg["added"] or pkg["removed"] or pkg["modified"] or diff["toolchain_changed"]:
    lines.extend(["", "## 3. 规则集与求解工具链变更（Rules & Toolchain Delta）"])
    lines.append(f"- 内核/算子源码摘要变化: `{diff['toolchain_changed']}`")
    for m in pkg["modified"]:
      lines.append(f"- 包 `{m['name']}`: `{m['before']}` -> `{m['after']}`")

  if diff["budget_deltas"] or diff["waivers_delta"]["added"] or diff["waivers_delta"]["removed"]:
    lines.extend(["", "## 4. 性能预算裕量与豁免变化（Budgets & Waivers Delta）"])
    for b in diff["budget_deltas"]:
      lines.append(
        f"- `{b['requirement_id']}`: actual `{b['actual_before']}` -> `{b['actual_after']}` {b['unit']} "
        f"(margin `{b['margin_before']}` -> `{b['margin_after']}`)"
      )
    for w in diff["waivers_delta"]["added"]:
      lines.append(f"- 新增豁免 `{w['waiver_id']}` (`{w['requirement_id']}`, 批准人 `{w['approved_by']}`)")
    for w in diff["waivers_delta"]["removed"]:
      lines.append(f"- 移除豁免 `{w['waiver_id']}` (`{w['requirement_id']}`)")

  deliv = diff["deliverables_delta"]
  lines.extend(["", "## 5. 受影响需重发的交付产物（Re-issued Deliverables）"])
  lines.append(
    f"- 新增 `{len(deliv['added'])}` · 作废 `{len(deliv['removed'])}` · 重发 `{len(deliv['modified'])}`"
  )
  for m in deliv["modified"]:
    lines.append(f"  - 重发 `{m['path']}`: `{str(m['before'])[:16]}` -> `{str(m['after'])[:16]}`")
  for p in deliv["added"]:
    lines.append(f"  - 新增 `{p}`")
  for p in deliv["removed"]:
    lines.append(f"  - 作废 `{p}`")

  return "\n".join(lines) + "\n"
