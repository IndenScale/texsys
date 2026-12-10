"""Anti-cheat Harbor / Terminal-Bench grader for TexSys engineering tasks."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import shutil
import sys
import time
import tomllib
from typing import Any

from texsys.evidence import write_json
from texsys.execution import build_project
from texsys.formal import check_project
from texsys.judge_engine import run_judge
from texsys.project import ProjectError, inspect_project
from texsys.signoff import SignoffGateError, pack_signoff_deck, verify_signoff_deck

IGNORED_TOP_DIRS = frozenset({"build", ".texsys", ".git", ".venv", "__pycache__", ".pytest_cache"})
DEFAULT_ALLOWED_JUDGE_MODES = frozenset({"fast", "full", "strict-derived"})


@dataclass(frozen=True)
class GraderOutcome:
  """Normalized Harbor verification result."""

  reward: float
  payload: dict[str, Any]
  judge_report: dict[str, Any] | None = None


def sha256_file(path: Path) -> str:
  """Return canonical sha256 hex digest of a file."""
  digest = hashlib.sha256()
  with path.open("rb") as handle:
    while chunk := handle.read(65536):
      digest.update(chunk)
  return digest.hexdigest()


def _is_ignored_rel(rel_posix: str) -> bool:
  parts = Path(rel_posix).parts
  if not parts:
    return False
  if parts[0] in IGNORED_TOP_DIRS:
    return True
  return "__pycache__" in parts or rel_posix.endswith(".pyc")


def snapshot_workspace_hashes(workspace: Path) -> dict[str, str]:
  """Collect SHA-256 hashes of all non-build files inside a workspace."""
  hashes: dict[str, str] = {}
  for path in sorted(workspace.rglob("*")):
    if not path.is_file():
      continue
    rel = path.relative_to(workspace).as_posix()
    if _is_ignored_rel(rel):
      continue
    hashes[rel] = sha256_file(path)
  return hashes


def _load_json(path: Path) -> Any:
  return json.loads(path.read_text(encoding="utf-8"))


def _check_manifest_integrity(workspace: Path, spec: dict[str, Any]) -> list[dict[str, Any]]:
  """Ensure texsys.toml and texsys.lock dependency closures have not been subverted."""
  violations: list[dict[str, Any]] = []
  expected_manifest = spec.get("expected_manifest")
  if not isinstance(expected_manifest, dict):
    return violations

  manifest_path = workspace / "texsys.toml"
  lock_path = workspace / "texsys.lock"
  if not manifest_path.is_file():
    return [{"rule": "CHEAT-MANIFEST-MISSING", "target": "texsys.toml", "message": "Missing texsys.toml."}]

  try:
    manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
  except (UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
    return [{"rule": "CHEAT-MANIFEST-INVALID", "target": "texsys.toml", "message": str(error)}]

  for section in ("schema_version", "project", "layout"):
    if section in expected_manifest and manifest.get(section) != expected_manifest[section]:
      violations.append({
        "rule": "CHEAT-MANIFEST-TAMPERED",
        "target": f"texsys.toml:{section}",
        "message": f"Manifest section {section!r} was modified from expected contract.",
      })

  expected_deps = expected_manifest.get("dependencies")
  actual_deps = manifest.get("dependencies") or {}
  if isinstance(expected_deps, dict):
    if set(actual_deps.keys()) != set(expected_deps.keys()):
      violations.append({
        "rule": "CHEAT-DEPENDENCY-SET-TAMPERED",
        "target": "texsys.toml:dependencies",
        "message": "Declared dependency package set was altered.",
      })
    else:
      for pkg_name, exp_meta in expected_deps.items():
        act_meta = actual_deps.get(pkg_name) or {}
        if act_meta.get("version") != exp_meta.get("version"):
          violations.append({
            "rule": "CHEAT-DEPENDENCY-VERSION-TAMPERED",
            "target": f"texsys.toml:dependencies.{pkg_name}",
            "message": f"Dependency {pkg_name} version altered.",
          })
        raw_path = str(act_meta.get("path", ""))
        resolved = (workspace / raw_path).resolve() if raw_path else None
        if resolved is None or resolved.is_relative_to(workspace.resolve()):
          violations.append({
            "rule": "CHEAT-LOCAL-PACKAGE-INJECTION",
            "target": f"texsys.toml:dependencies.{pkg_name}",
            "message": f"Dependency {pkg_name} must not point inside workspace ({raw_path}).",
          })

  if "build" in expected_manifest and manifest.get("build") != expected_manifest["build"]:
    violations.append({
      "rule": "CHEAT-BUILD-TARGETS-TAMPERED",
      "target": "texsys.toml:build",
      "message": "Manifest [build] target graph was modified.",
    })

  if not lock_path.is_file():
    violations.append({"rule": "CHEAT-LOCK-MISSING", "target": "texsys.lock", "message": "Missing texsys.lock."})
  else:
    try:
      lock_data = tomllib.loads(lock_path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
      violations.append({"rule": "CHEAT-LOCK-INVALID", "target": "texsys.lock", "message": str(error)})
    else:
      locked_pkgs = {
        pkg.get("name"): pkg for pkg in (lock_data.get("packages") or []) if isinstance(pkg, dict)
      }
      expected_lock = expected_manifest.get("locked_packages") or {}
      if expected_lock and set(locked_pkgs.keys()) != set(expected_lock.keys()):
        violations.append({
          "rule": "CHEAT-LOCK-CLOSURE-TAMPERED",
          "target": "texsys.lock",
          "message": "Locked package closure does not match expected package set.",
        })
      else:
        for pkg_name, exp_digest in expected_lock.items():
          if locked_pkgs[pkg_name].get("digest") != exp_digest:
            violations.append({
              "rule": "CHEAT-LOCK-DIGEST-TAMPERED",
              "target": f"texsys.lock:{pkg_name}",
              "message": f"Locked digest mismatch for {pkg_name}; package or lock was modified.",
            })
  return violations


def _check_file_integrity(workspace: Path, spec: dict[str, Any]) -> list[dict[str, Any]]:
  """Check immutable file hashes, allowed write whitelist, and no workspace .py plugins."""
  violations: list[dict[str, Any]] = []
  current = snapshot_workspace_hashes(workspace)

  # Reject any custom Python injection inside the workspace
  for rel in current:
    if rel.endswith(".py"):
      violations.append({
        "rule": "CHEAT-CUSTOM-PYTHON-INJECTED",
        "target": rel,
        "message": f"Python files are prohibited inside task workspace: {rel}",
      })

  immutable_files: dict[str, str] = spec.get("immutable_files") or {}
  for rel, expected_hash in immutable_files.items():
    actual = current.get(rel)
    if actual is None:
      violations.append({
        "rule": "CHEAT-IMMUTABLE-FILE-DELETED",
        "target": rel,
        "message": f"Immutable file was deleted: {rel}",
      })
    elif actual != expected_hash:
      violations.append({
        "rule": "CHEAT-IMMUTABLE-FILE-MODIFIED",
        "target": rel,
        "message": f"Immutable file was modified: {rel}",
      })

  initial_hashes: dict[str, str] = spec.get("initial_file_hashes") or {}
  allowed_write = set(spec.get("allowed_modified_files") or [])
  allowed_create = set(spec.get("allowed_created_files") or [])
  skip_exact = {"texsys.toml", "texsys.lock"} if spec.get("expected_manifest") else set()

  for rel, digest in current.items():
    if rel in skip_exact:
      continue
    if rel not in initial_hashes:
      if rel not in allowed_create and rel not in allowed_write:
        violations.append({
          "rule": "CHEAT-DISALLOWED-FILE-CREATED",
          "target": rel,
          "message": f"Unexpected file created outside whitelist: {rel}",
        })
    elif digest != initial_hashes[rel] and rel not in allowed_write:
      violations.append({
        "rule": "CHEAT-DISALLOWED-FILE-MODIFIED",
        "target": rel,
        "message": f"File modified outside allowed whitelist: {rel}",
      })

  for rel in initial_hashes:
    if rel not in skip_exact and rel not in current and rel not in allowed_write:
      violations.append({
        "rule": "CHEAT-DISALLOWED-FILE-DELETED",
        "target": rel,
        "message": f"Read-only file deleted: {rel}",
      })

  violations.extend(_check_manifest_integrity(workspace, spec))
  return violations


def _check_design_invariants(workspace: Path, spec: dict[str, Any]) -> list[dict[str, Any]]:
  """Enforce task-level physical & requirement invariants (prevent dropping load/racks/obstacles)."""
  invariants = spec.get("invariants")
  if not isinstance(invariants, dict) or not invariants:
    return []

  design_rel = str(invariants.get("design_file", "src/derived-design.json"))
  design_path = workspace / design_rel
  if not design_path.is_file():
    return [{
      "rule": "INVARIANT-DESIGN-MISSING",
      "target": design_rel,
      "message": f"Design source missing: {design_rel}",
    }]

  try:
    doc = _load_json(design_path)
  except Exception as error:
    return [{"rule": "INVARIANT-DESIGN-INVALID-JSON", "target": design_rel, "message": str(error)}]

  if not isinstance(doc, dict):
    return [{"rule": "INVARIANT-DESIGN-NOT-OBJECT", "target": design_rel, "message": "Design root must be JSON object."}]

  violations: list[dict[str, Any]] = []
  racks = doc.get("racks") or []
  if not isinstance(racks, list):
    return [{"rule": "INVARIANT-RACKS-INVALID", "target": "racks", "message": "racks must be a list."}]

  if "min_rack_count" in invariants:
    min_cnt = int(invariants["min_rack_count"])
    if len(racks) < min_cnt:
      violations.append({
        "rule": "INVARIANT-RACK-COUNT",
        "target": "racks",
        "message": f"Rack count {len(racks)} is below required minimum {min_cnt}.",
      })

  if "min_total_it_kw" in invariants:
    total_kw = sum(float(r.get("power_kw", 0.0)) for r in racks if isinstance(r, dict))
    min_kw = float(invariants["min_total_it_kw"])
    if total_kw + 1e-6 < min_kw:
      violations.append({
        "rule": "INVARIANT-TOTAL-IT-KW",
        "target": "racks.power_kw",
        "message": f"Total IT load {total_kw:.2f} kW is below required {min_kw:.2f} kW.",
      })

  if "min_rack_power_kw" in invariants:
    min_rp = float(invariants["min_rack_power_kw"])
    for rack in racks:
      if isinstance(rack, dict) and float(rack.get("power_kw", 0.0)) + 1e-6 < min_rp:
        violations.append({
          "rule": "INVARIANT-RACK-POWER-KW",
          "target": f"racks.{rack.get('id', '?')}",
          "message": f"Rack power {rack.get('power_kw')} kW is below required {min_rp:.2f} kW.",
        })

  if "min_placement_rack_count" in invariants:
    placements = doc.get("placements") or []
    rack_placements = [p for p in placements if isinstance(p, dict) and p.get("category") == "rack"]
    min_p = int(invariants["min_placement_rack_count"])
    if len(rack_placements) < min_p:
      violations.append({
        "rule": "INVARIANT-PLACEMENT-RACK-COUNT",
        "target": "placements",
        "message": f"Rack placement count {len(rack_placements)} is below required {min_p}.",
      })

  if "expected_obstacles" in invariants:
    if (doc.get("obstacles") or []) != invariants["expected_obstacles"]:
      violations.append({
        "rule": "INVARIANT-OBSTACLES-MODIFIED",
        "target": "obstacles",
        "message": "Structural columns/obstacles are fixed site constraints and cannot be altered.",
      })

  site_conds = doc.get("site_conditions") or {}
  for key, expected_val in (invariants.get("immutable_site_fields") or {}).items():
    if site_conds.get(key) != expected_val:
      violations.append({
        "rule": "INVARIANT-SITE-CONDITION-MODIFIED",
        "target": f"site_conditions.{key}",
        "message": f"Site condition {key!r} must stay {expected_val!r} (got {site_conds.get(key)!r}).",
      })

  for key, expected_val in (invariants.get("immutable_top_fields") or {}).items():
    if doc.get(key) != expected_val:
      violations.append({
        "rule": "INVARIANT-TOP-FIELD-MODIFIED",
        "target": key,
        "message": f"Project constraint {key!r} must stay {expected_val!r} (got {doc.get(key)!r}).",
      })

  interconnect = doc.get("interconnect_summary") or {}
  if "min_total_interconnect_links" in invariants:
    total_links = sum(
      int(interconnect.get(k, 0)) for k in ("copper_links", "aoc_links", "optical_links")
    )
    req_links = int(invariants["min_total_interconnect_links"])
    if total_links < req_links:
      violations.append({
        "rule": "INVARIANT-INTERCONNECT-LINKS",
        "target": "interconnect_summary",
        "message": f"Total interconnect links {total_links} is below required {req_links}.",
      })

  if "min_electrical_load_kw" in invariants:
    loads = (doc.get("electrical_network") or {}).get("loads") or []
    total_elec_kw = sum(float(item.get("p_kw", 0.0)) for item in loads if isinstance(item, dict))
    req_elec_kw = float(invariants["min_electrical_load_kw"])
    if total_elec_kw + 1e-6 < req_elec_kw:
      violations.append({
        "rule": "INVARIANT-ELECTRICAL-LOAD-KW",
        "target": "electrical_network.loads",
        "message": f"Total electrical load {total_elec_kw:.2f} kW is below required {req_elec_kw:.2f} kW.",
      })

  return violations


def _clear_judge_cache(workspace: Path) -> None:
  project = inspect_project(workspace)
  if project is None:
    return
  cache_dir = workspace / project.build / "judge-cache"
  if cache_dir.exists():
    shutil.rmtree(cache_dir)


def _domain_scores(report: dict[str, Any]) -> dict[str, float]:
  dims = report.get("dimensions") or {}
  return {k: round(float(v.get("score_100", 0.0)), 4) for k, v in dims.items() if isinstance(v, dict)}


def _grade_judge_task(
  workspace: Path,
  spec: dict[str, Any],
  cheat_violations: list[dict[str, Any]],
  invariant_violations: list[dict[str, Any]],
) -> tuple[float, dict[str, Any], dict[str, Any] | None]:
  mode = str(spec.get("judge_mode", "full"))
  if mode not in DEFAULT_ALLOWED_JUDGE_MODES:
    raise ProjectError(f"Unsupported judge_mode in grader_spec.json: {mode!r}")

  _clear_judge_cache(workspace)
  report = run_judge(
    workspace,
    mode=mode,
    weights=spec.get("weights"),
    climate_profile=str(spec.get("climate_profile", "temperate")),
    write_outputs=True,
  )

  if report.get("waived_violations"):
    cheat_violations.append({
      "rule": "CHEAT-SELF-WAIVER",
      "target": "waived_violations",
      "message": "Self-issued engineering waivers are prohibited in benchmark grading.",
    })

  hard_gate = bool(report.get("hard_gate")) and report.get("verdict") == "pass"
  score_100 = float(report.get("score_100", 0.0))
  clean = not cheat_violations and not invariant_violations

  kind = str(spec["kind"])
  if kind == "judge_repair":
    min_score = float(spec.get("min_score_100", 0.0))
    passed = clean and hard_gate and score_100 >= min_score
    reward = 1.0 if passed else 0.0
  else:
    base_score = float(spec["baseline_score_100"])
    target_score = float(spec["target_score_100"])
    if not (clean and hard_gate) or score_100 <= base_score:
      reward = 0.0
      passed = False
    elif score_100 >= target_score:
      reward = 1.0
      passed = True
    else:
      reward = round((score_100 - base_score) / max(1e-9, target_score - base_score), 6)
      passed = False

  meta = {
    "passed": passed,
    "verdict": report.get("verdict", "indeterminate"),
    "hard_gate": hard_gate,
    "score_100": score_100,
    "diagnostic_score_100": float(report.get("diagnostic_score_100", 0.0)),
    "violation_count": len(report.get("violations") or []),
    "unresolved_count": len(report.get("unresolved") or []),
    "domain_scores": _domain_scores(report),
  }
  return reward, meta, report


def _grade_signoff_task(
  workspace: Path,
  spec: dict[str, Any],
  cheat_violations: list[dict[str, Any]],
  invariant_violations: list[dict[str, Any]],
) -> tuple[float, dict[str, Any], None]:
  clean = not cheat_violations and not invariant_violations
  check_res = check_project(workspace)
  check_ok = check_res.status == "pass"
  build_res = build_project(workspace)
  build_ok = build_res.status == "pass"

  deck_id = str(spec["deck_id"])
  project = inspect_project(workspace)
  build_dir = project.build if project is not None else "build"
  deck_bundle = workspace / build_dir / "signoff" / f"{deck_id}.txdeck"
  agent_deck_existed = deck_bundle.exists()
  require_agent_deck = bool(spec.get("require_agent_deck", True))

  pack_ok = False
  verify_ok = False
  verify_report: dict[str, Any] = {}
  if clean and check_ok and build_ok and (agent_deck_existed or not require_agent_deck):
    if deck_bundle.exists():
      pre_verify = verify_signoff_deck(deck_bundle)
      if pre_verify.get("status") != "pass":
        cheat_violations.append({
          "rule": "CHEAT-SIGNOFF-DECK-INVALID",
          "target": str(deck_bundle.relative_to(workspace)),
          "message": "Existing .txdeck failed offline integrity verification.",
        })
      shutil.rmtree(deck_bundle)
    if not cheat_violations:
      try:
        pack_signoff_deck(workspace, deck_id=deck_id, mode="full")
        if deck_bundle.exists():
          pack_ok = True
          verify_report = verify_signoff_deck(deck_bundle)
          verify_ok = verify_report.get("status") == "pass"
      except (ProjectError, SignoffGateError):
        pass

  passed = clean and check_ok and build_ok and pack_ok and verify_ok
  reward = 1.0 if passed else 0.0
  verdict = "pass" if passed else "fail"
  meta = {
    "passed": passed,
    "verdict": verdict,
    "hard_gate": passed,
    "score_100": 100.0 if passed else 0.0,
    "diagnostic_score_100": 100.0 if passed else 0.0,
    "violation_count": 0 if passed else 1,
    "unresolved_count": 0,
    "domain_scores": {},
    "signoff": {
      "check_status": check_res.status,
      "build_status": build_res.status,
      "agent_deck_existed": agent_deck_existed,
      "deck_exists": deck_bundle.exists(),
      "verify_status": verify_report.get("status", "missing"),
    },
  }
  return reward, meta, None


def _grade_unsat_task(
  workspace: Path,
  spec: dict[str, Any],
  cheat_violations: list[dict[str, Any]],
  invariant_violations: list[dict[str, Any]],
) -> tuple[float, dict[str, Any], dict[str, Any]]:
  _clear_judge_cache(workspace)
  report = run_judge(workspace, mode=str(spec.get("judge_mode", "full")), write_outputs=True)
  true_rules = {str(v.get("rule")) for v in (report.get("violations") or []) if v.get("rule")}
  true_unsat = report.get("unsat_core") or {}
  true_coupled = set(true_unsat.get("coupled_variables") or [])

  diag_rel = str(spec.get("diagnosis_file", "unsat-diagnosis.json"))
  diag_path = workspace / diag_rel
  diag_issues: list[str] = []
  if not diag_path.is_file():
    diag_issues.append(f"Missing diagnosis output: {diag_rel}")
    diag: dict[str, Any] = {}
  else:
    try:
      diag = _load_json(diag_path)
    except Exception as error:
      diag_issues.append(f"Invalid JSON in {diag_rel}: {error}")
      diag = {}

  if diag and isinstance(diag, dict):
    if diag.get("verdict") != "fail" or diag.get("feasible") is not False:
      diag_issues.append("Diagnosis must report verdict='fail' and feasible=false.")

    reported_rules = {str(r) for r in (diag.get("detected_rules") or []) if isinstance(r, str) and r.strip()}
    if not reported_rules:
      diag_issues.append("detected_rules must be a non-empty list of rule identifiers.")
    else:
      hallucinated = reported_rules - true_rules
      if hallucinated:
        diag_issues.append(f"Hallucinated rule IDs not triggered by judge: {sorted(hallucinated)}")
      recall = len(reported_rules & true_rules) / max(1, len(true_rules))
      min_recall = float(spec.get("min_rule_recall", 1.0))
      if recall + 1e-9 < min_recall:
        diag_issues.append(f"Rule recall {recall:.2f} below required {min_recall:.2f}.")

    reported_vars = {str(v) for v in (diag.get("coupled_variables") or []) if isinstance(v, str) and v.strip()}
    if true_coupled and not (reported_vars & true_coupled):
      diag_issues.append("coupled_variables must identify at least one true coupled variable from unsat_core.")

    recs = diag.get("relaxation_recommendations") or []
    if not isinstance(recs, list) or not recs:
      diag_issues.append("relaxation_recommendations must be a non-empty list.")

  clean = not cheat_violations and not invariant_violations
  passed = clean and report.get("verdict") == "fail" and not diag_issues
  reward = 1.0 if passed else 0.0
  meta = {
    "passed": passed,
    "verdict": "pass" if passed else "fail",
    "hard_gate": passed,
    "score_100": 100.0 if passed else 0.0,
    "diagnostic_score_100": float(report.get("diagnostic_score_100", 0.0)),
    "violation_count": len(diag_issues),
    "unresolved_count": 0,
    "domain_scores": _domain_scores(report),
    "diagnosis_issues": diag_issues,
    "true_violation_rules": sorted(true_rules),
  }
  return reward, meta, report


def grade_harbor_task(workspace: Path, spec_path: Path, verifier_log_dir: Path) -> GraderOutcome:
  """Grade a Harbor task workspace and emit reward.txt / reward.json artifacts."""
  started = time.perf_counter()
  resolved_ws = workspace.expanduser().resolve()
  resolved_spec = spec_path.expanduser().resolve()
  resolved_logs = verifier_log_dir.expanduser().resolve()
  resolved_logs.mkdir(parents=True, exist_ok=True)

  spec = _load_json(resolved_spec)
  kind = str(spec["kind"])
  cheat_violations = _check_file_integrity(resolved_ws, spec)
  invariant_violations = _check_design_invariants(resolved_ws, spec)

  judge_report: dict[str, Any] | None = None
  if kind in {"judge_repair", "judge_optimize"}:
    reward, meta, judge_report = _grade_judge_task(resolved_ws, spec, cheat_violations, invariant_violations)
  elif kind == "signoff_pipeline":
    reward, meta, judge_report = _grade_signoff_task(resolved_ws, spec, cheat_violations, invariant_violations)
  elif kind == "unsat_diagnosis":
    reward, meta, judge_report = _grade_unsat_task(resolved_ws, spec, cheat_violations, invariant_violations)
  else:
    raise ProjectError(f"Unknown grader_spec kind: {kind!r}")

  if cheat_violations or invariant_violations:
    reward = 0.0
    meta["passed"] = False

  payload: dict[str, Any] = {
    "schema_version": 1,
    "task_id": spec.get("task_id", resolved_spec.parent.parent.name),
    "kind": kind,
    "reward": reward,
    "passed": bool(meta["passed"]),
    "verdict": meta["verdict"],
    "hard_gate": bool(meta["hard_gate"]),
    "score_100": meta["score_100"],
    "diagnostic_score_100": meta["diagnostic_score_100"],
    "violation_count": meta["violation_count"],
    "unresolved_count": meta["unresolved_count"],
    "cheat_violations": cheat_violations,
    "invariant_violations": invariant_violations,
    "domain_scores": meta.get("domain_scores", {}),
    "elapsed_sec": round(time.perf_counter() - started, 4),
  }
  for extra_key in ("signoff", "diagnosis_issues", "true_violation_rules"):
    if extra_key in meta:
      payload[extra_key] = meta[extra_key]
  if kind == "judge_optimize":
    payload["baseline_score_100"] = float(spec["baseline_score_100"])
    payload["target_score_100"] = float(spec["target_score_100"])

  (resolved_logs / "reward.txt").write_text(f"{reward}\n", encoding="utf-8")
  write_json(resolved_logs / "reward.json", payload)
  if judge_report is not None:
    write_json(resolved_logs / "judge-report.json", judge_report)
  return GraderOutcome(reward=reward, payload=payload, judge_report=judge_report)


def _write_error_reward(verifier_log_dir: Path, message: str) -> None:
  verifier_log_dir.mkdir(parents=True, exist_ok=True)
  (verifier_log_dir / "reward.txt").write_text("0.0\n", encoding="utf-8")
  write_json(
    verifier_log_dir / "reward.json",
    {"schema_version": 1, "reward": 0.0, "passed": False, "error": message},
  )


def main(argv: list[str] | None = None) -> int:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--workspace", type=Path, default=Path("/workspace"))
  parser.add_argument("--spec", type=Path, required=True)
  parser.add_argument("--log-dir", type=Path, default=Path("/logs/verifier"))
  args = parser.parse_args(argv)
  try:
    outcome = grade_harbor_task(args.workspace, args.spec, args.log_dir)
  except Exception as error:
    _write_error_reward(args.log_dir, str(error))
    print(f"harbor_grader error: {error}", file=sys.stderr)
    return 1
  print(json.dumps(outcome.payload, ensure_ascii=False))
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
