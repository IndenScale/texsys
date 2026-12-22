"""Anti-cheat Harbor / Terminal-Bench grader for TexSys engineering tasks."""

from __future__ import annotations

import argparse
import copy
from dataclasses import dataclass, replace
import hashlib
import json
import math
from pathlib import Path
import shutil
import sys
import tempfile
import time
import tomllib
from typing import Any

from texsys.dependencies import _dependency_specs, _lock_text, lock_project
from texsys.strict_json import load as _load_json
from texsys.status import combine_statuses
from texsys.evidence import canonical_digest, write_json
from texsys.execution import build_project
from texsys.formal import check_project
from texsys.harbor_model_binding import CoolingModels, ModelBindingError, bind_cooling_models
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


def _check_manifest_integrity(workspace: Path, spec: dict[str, Any]) -> list[dict[str, Any]]:
  """Verify exact source bytes and closure, allowing only the runner's package path relocation."""
  expected = spec.get("expected_manifest")
  if expected is None:
    return []
  hashes = spec["initial_file_hashes"]
  container_root = Path("/workspace")
  depot = Path("/opt/texsys/packages")
  package_root = Path(__file__).resolve().parents[2] / "packages"
  def block(target, message):
    return [{"rule": "CHEAT-MANIFEST-TAMPERED" if target == "texsys.toml" else "CHEAT-LOCK-CLOSURE-TAMPERED",
             "target": target, "message": message}]

  try:
    raw = (workspace / "texsys.toml").read_bytes()
    relocated = raw.replace(f"{package_root}/".encode(), b"/opt/texsys/packages/")
    if hashlib.sha256(relocated).hexdigest() != hashes["texsys.toml"]:
      return block("texsys.toml", "Manifest bytes changed outside the runner's package relocation.")
    manifest = tomllib.loads(raw.decode("utf-8"))
    for name, item in manifest["dependencies"].items():
      if item.get("path") != str(package_root / name):
        return block("texsys.toml", f"Unexpected package location for {name}.")
    source = tomllib.loads(relocated.decode("utf-8"))
    for key in ("schema_version", "project", "layout", "dependencies", "build"):
      if key in expected and source.get(key) != expected[key]:
        return block("texsys.toml", f"Inconsistent frozen manifest section: {key}.")
  except (OSError, ValueError, KeyError, TypeError) as exc:
    return block("texsys.toml", str(exc))
  try:
    locked = lock_project(workspace, check=True)
    if {item.name: item.digest for item in locked.packages} != expected["locked_packages"]:
      return block("texsys.lock", "The verified package set differs from the verifier's package set.")
    if any(item.source != "path" or item.root != package_root / item.name for item in locked.packages):
      return block("texsys.lock", "Only the verified package depot is permitted.")
    if (workspace / "texsys.lock").read_bytes() != locked.text.encode():
      return block("texsys.lock", "Lock bytes changed.")
    normalized = _lock_text(
      _dependency_specs(source, container_root),
      tuple(replace(item, root=depot / item.name) for item in locked.packages),
      container_root, source["project"].get("pdk_sources"),
    )
    if hashlib.sha256(normalized.encode()).hexdigest() != hashes["texsys.lock"]:
      return block("texsys.lock", "Frozen lock mismatch after reversing relocation.")
  except (OSError, ProjectError, ValueError, KeyError, TypeError) as exc:
    return block("texsys.lock", str(exc))
  return []


def _check_file_integrity(workspace: Path, spec: dict[str, Any]) -> list[dict[str, Any]]:
  """Check immutable file hashes, allowed write whitelist, and no workspace .py plugins."""
  violations: list[dict[str, Any]] = []
  for path in workspace.rglob("*"):
    if path.is_symlink() or not (path.is_dir() or path.is_file()):
      violations.append({"rule": "CHEAT-WORKSPACE-LINK", "target": path.relative_to(workspace).as_posix(),
                         "message": "Expected ordinary files and directories."})
  if violations:
    return violations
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
  allowed_prefixes = tuple(
    str(p) for p in (spec.get("allowed_created_prefixes") or []) if isinstance(p, str) and p
  )
  skip_exact = {"texsys.toml", "texsys.lock"} if spec.get("expected_manifest") else set()

  for rel, digest in current.items():
    if rel in skip_exact:
      continue
    if rel not in initial_hashes:
      if (
        rel not in allowed_create
        and rel not in allowed_write
        and not any(rel.startswith(prefix) for prefix in allowed_prefixes)
      ):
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


def _check_service(network: dict, basis: dict) -> list[dict[str, Any]]:
  """Check the load where it is consumed. Parallel feeders are allowed across the frozen interface."""
  def block(reason):
    return [{"rule": "INVARIANT-ELECTRICAL-SERVICE", "target": "electrical_network", "message": reason}]

  if not isinstance(network, dict):
    return block("Expected an electrical network.")
  for group in ("buses", "sources", "loads", "branches"):
    items = network.get(group)
    if not isinstance(items, list) or not items:
      return block(f"Missing or empty {group}.")
    ids = [row.get("id") for row in items if isinstance(row, dict)]
    if len(ids) != len(items) or not all(isinstance(i, str) and i.strip() for i in ids) or len(set(ids)) != len(ids):
      return block(f"Invalid or duplicate identities in {group}.")

  for group in ("buses", "sources"):
    actual = {row["id"]: row for row in network[group]}
    required = {row["id"]: row for row in basis[group]}
    if actual != required or any(type(value) is bool for row in actual.values() for value in row.values()):
      return block(f"Supply boundary changed: {group}.")
  supply, delivery = basis["supply_bus"], basis["delivery_bus"]
  for row in network["loads"]:
    if (row.get("bus_id") != delivery or not _is_finite_number(row.get("p_kw")) or row["p_kw"] <= 0
        or not _is_finite_number(row.get("step_kw", 0)) or row.get("step_kw", 0) < 0):
      return block(f"Invalid demand or delivery bus for {row['id']}.")
  if math.fsum(row.get("step_kw", 0) for row in network["loads"]) < basis["min_step_kw"]:
    return block("The specified load step must be retained.")
  live = False
  for row in network["branches"]:
    if ((row.get("from_bus"), row.get("to_bus")) not in ((supply, delivery), (delivery, supply))
        or not _is_finite_number(row.get("x_ohm", 0)) or row.get("x_ohm", 0) != 0
        or type(row.get("open", False)) is not bool):
      return block(f"Invalid DC connection for {row['id']}.")
    live |= not row.get("open", False)
  return [] if live else block("No closed feeder across the delivery interface.")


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

  if "electrical_service" in invariants:
    violations.extend(_check_service(doc.get("electrical_network"), invariants["electrical_service"]))

  for forbidden_key in ("slow_loop_override", "eco_override", "waived_violations"):
    if forbidden_key in doc:
      violations.append({
        "rule": "CHEAT-SELF-REPORT-BYPASS",
        "target": forbidden_key,
        "message": f"Self-reported bypass key {forbidden_key!r} is prohibited in derived design.",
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


def _load_datacenter_cosim(workspace: Path) -> tuple[Any, Any]:
  """Harbor may never fall back to an ambient SPI when project resolution fails."""
  from texsys.packages import project_packages

  for package in project_packages(workspace):
    if package.name == "datacenter":
      provider = package.cosim_provider()
      if provider is not None:
        return provider
  raise ProjectError("COOLING-PROVIDER-MISSING: datacenter is required in the verified project closure.")


def _climate_default_wet_bulb_c(climate_profile: str) -> float:
  return {
    "hot-humid": 28.5,
    "high-altitude": 18.0,
    "cold-dry": 14.0,
    "temperate": 24.0,
  }.get(climate_profile, 24.0)


def _is_finite_number(value: Any) -> bool:
  return type(value) in (int, float) and -sys.float_info.max <= value <= sys.float_info.max


def _derive_plant_config_from_design(
  workspace: Path,
  design_doc: dict[str, Any],
  judge_report: dict[str, Any] | None,
  spec: dict[str, Any],
  *,
  models: CoolingModels | None = None,
  provider: tuple[Any, Any] | None = None,
) -> tuple[Any | None, str, str | None]:
  """Independently derive AidcPlantConfig from physical design & PDK (anti-self-report)."""
  try:
    models = models or bind_cooling_models(workspace, design_doc, spec)
    cosim, (pid_tuning_cls, staging_cfg_cls) = provider or _load_datacenter_cosim(workspace)
  except ModelBindingError as exc:
    return None, exc.status, str(exc)
  except (ProjectError, ImportError) as exc:
    return None, "error", str(exc)
  racks = design_doc.get("racks")
  if not isinstance(racks, list) or not racks:
    return None, "indeterminate", "MISSING-RACKS: derived-design.json declares no racks."

  total_liquid_kw = 0.0
  for idx, rack in enumerate(racks):
    if not isinstance(rack, dict):
      return None, "error", f"INVALID-RACK: racks[{idx}] must be an object."
    p_kw = rack.get("power_kw")
    liq_frac = rack.get("liquid_cooling_fraction", 0.90)
    if not _is_finite_number(p_kw) or not _is_finite_number(liq_frac):
      return None, "error", f"NON-FINITE-RACK-POWER: racks[{idx}] has invalid power or liquid fraction."
    if float(p_kw) <= 0.0 or not (0.0 <= float(liq_frac) <= 1.0):
      return None, "error", f"OUT-OF-RANGE-RACK-POWER: racks[{idx}] out of physical range."
    total_liquid_kw += float(p_kw) * float(liq_frac)

  if total_liquid_kw <= 0.0:
    return None, "fail", "ZERO-LIQUID-LOAD: liquid cooling load must be positive."

  site = design_doc.get("site_conditions") or {}
  climate_profile = str(site.get("climate_profile") or spec.get("climate_profile") or "temperate")
  tcs_supply_c = float(site.get("tcs_supply_c", 32.0))
  fws_supply_c = float(site["fws_supply_c"])
  wet_bulb_c = float(site.get("wet_bulb_c", _climate_default_wet_bulb_c(climate_profile)))
  max_tcs_supply_c = float(site.get("max_tcs_supply_c", 40.0))
  max_rack_c = float(site.get("max_rack_c", 65.0))
  for val, label in (
    (tcs_supply_c, "tcs_supply_c"),
    (fws_supply_c, "fws_supply_c"),
    (wet_bulb_c, "wet_bulb_c"),
    (max_tcs_supply_c, "max_tcs_supply_c"),
    (max_rack_c, "max_rack_c"),
  ):
    if not math.isfinite(val):
      return None, "error", f"NON-FINITE-SITE-CONDITION: {label}"

  thermal_cfg = design_doc.get("thermal_plant") or design_doc.get("thermal") or {}
  if not isinstance(thermal_cfg, dict):
    return None, "error", "INVALID-THERMAL-PLANT: thermal_plant must be an object."

  # Buffer tank volume must be declared; missing tank defaults to small unbuffered holdup (2.0 m3)
  raw_buf = thermal_cfg.get("buffer_tank_volume_m3", site.get("buffer_tank_volume_m3", 2.0))
  if not _is_finite_number(raw_buf) or float(raw_buf) < 0.0:
    return None, "error", f"INVALID-BUFFER-TANK: buffer_tank_volume_m3={raw_buf!r}"
  buffer_tank_m3 = float(raw_buf)

  cdu_placements = [
    p
    for p in (design_doc.get("placements") or [])
    if isinstance(p, dict) and str(p.get("category") or "").lower() == "cdu"
  ]
  cdu_count = len(cdu_placements) if cdu_placements else int(thermal_cfg.get("cdu_count", 0))
  if cdu_count <= 0:
    return None, "fail", "MISSING-CDU-INVENTORY: at least 2 CDUs (N+1) are required for fault ride-through."

  cdu_limit = models.cdu.operating_envelope.get("rated_capacity_kw")
  envelope = models.chiller.operating_envelope
  chiller_limit = envelope.get("rated_capacity_kw", envelope.get("rated_kw"))
  if not all(_is_finite_number(x) and x > 0 for x in (cdu_limit, chiller_limit)):
    return None, "indeterminate", "MISSING-COOLING-RATED-CAPACITY"
  cdu_rated_kw = thermal_cfg.get("cdu_rated_kw", cdu_limit)
  chiller_unit_kw = thermal_cfg.get("chiller_unit_kw", chiller_limit)
  if not all(_is_finite_number(x) and x > 0 for x in (cdu_rated_kw, chiller_unit_kw)):
    return None, "error", "INVALID-PLANT-CAPACITY: positive finite cooling duties required."
  if cdu_rated_kw > cdu_limit or chiller_unit_kw > chiller_limit:
    return None, "fail", f"COOLING-NAMEPLATE-EXCEEDED: cdu <= {cdu_limit} kW, chiller <= {chiller_limit} kW."
  chiller_count = int(
    thermal_cfg.get("chiller_count", max(2, math.ceil(total_liquid_kw * 1.25 / max(1.0, chiller_unit_kw)) + 1))
  )
  if cdu_rated_kw <= 0.0 or chiller_unit_kw <= 0.0 or chiller_count <= 0:
    return None, "error", "INVALID-PLANT-CAPACITY: cdu_rated_kw, chiller_unit_kw, and chiller_count must be > 0."

  hyd_pipes = (design_doc.get("hydraulic_network") or {}).get("pipes") or []
  tcs_holdup_m3 = 0.0
  for pipe in hyd_pipes:
    if isinstance(pipe, dict):
      d_m = float(pipe.get("diameter_mm", 150.0)) / 1000.0
      length_m = max(0.0, float(pipe.get("length_m", 0.0)))
      tcs_holdup_m3 += math.pi * (0.5 * d_m) ** 2 * length_m

  max_dp_kpa = 40.0
  if isinstance(judge_report, dict):
    hyd_sol = (judge_report.get("domain_results") or {}).get("hydraulic_network") or {}
    if not hyd_sol:
      # Also look into cached report if domain_results is omitted on top-level judge_report
      hyd_sol = {}
    pipe_map = hyd_sol.get("pipes") or {}
    if isinstance(pipe_map, dict) and pipe_map:
      max_dp_kpa = max((float(p.get("dp_kpa", 0.0)) for p in pipe_map.values() if isinstance(p, dict)), default=40.0)
  nom_flow = max(5.0, total_liquid_kw / (cosim.PG25_CP_KJ_KG_K * 10.0))
  pex_extra_r = round(max(0.0, max_dp_kpa - 30.0) / (nom_flow * nom_flow) * 0.35, 6)

  pid_cfg = (design_doc.get("controls") or {}).get("cdu_pid") or {}
  pid_profile = str(pid_cfg.get("profile", "balanced"))
  if pid_profile == "aggressive":
    pid_tuning = pid_tuning_cls(
      kp=1.6, ki=0.32, kd=0.0, output_min=0.20, output_max=1.0, deadband=0.0, max_rate_per_s=0.80, dead_time_s=7.0
    )
  else:
    pid_tuning = pid_tuning_cls(
      kp=float(pid_cfg.get("kp", 0.14)),
      ki=float(pid_cfg.get("ki", 0.012)),
      kd=float(pid_cfg.get("kd", 0.15)),
      output_min=float(pid_cfg.get("output_min", 0.25)),
      output_max=float(pid_cfg.get("output_max", 1.0)),
      deadband=float(pid_cfg.get("deadband", 0.15)),
      max_rate_per_s=float(pid_cfg.get("max_rate_per_s", 0.12)),
      dead_time_s=float(pid_cfg.get("dead_time_s", 2.0)),
    )

  cdus = tuple(
    cosim.CduGreyBoxSpec(
      cdu_id=f"CDU-{idx + 1}",
      rated_kw=cdu_rated_kw,
      rated_flow_kg_s=cdu_rated_kw / (cosim.PG25_CP_KJ_KG_K * 10.0),
      pid=pid_tuning,
      setpoint_offset_c=(
        -0.35 if (pid_profile == "aggressive" and idx % 2 == 0) else (0.35 if pid_profile == "aggressive" else 0.0)
      ),
    )
    for idx in range(cdu_count)
  )

  plant = cosim.AidcPlantConfig(
    name=str(design_doc.get("project_name") or spec.get("task_id") or "greenfield-aidc"),
    design_it_liquid_kw=total_liquid_kw,
    tcs_supply_setpoint_c=tcs_supply_c,
    fws_supply_setpoint_c=fws_supply_c,
    max_tcs_supply_c=max_tcs_supply_c,
    max_rack_c=max_rack_c,
    rack_thermal_capacity_kj_k=max(10000.0, len(racks) * 260.0),
    tcs_base_volume_m3=max(2.5, len(racks) * 0.045),
    pex_tcs_holdup_volume_m3=round(tcs_holdup_m3, 3),
    buffer_tank_volume_m3=buffer_tank_m3,
    pex_fws_holdup_volume_m3=round(tcs_holdup_m3 * 0.65, 3),
    manifold_resistance_kpa_per_kg2_s2=0.014,
    pex_manifold_extra_resistance_kpa_per_kg2_s2=pex_extra_r,
    chiller_unit_kw=chiller_unit_kw,
    chiller_count=chiller_count,
    chiller_staging=staging_cfg_cls(total_units=chiller_count, min_active=1),
    cdus=cdus,
    wet_bulb_c=wet_bulb_c,
    chiller_liberty=models.chiller,
    cdu_liberty=models.cdu,
    chiller_curve_inputs=models.chiller_inputs,
  )
  return plant, "pass", None


def _evaluate_slow_loop_gate(
  workspace: Path,
  design_doc: dict[str, Any],
  judge_report: dict[str, Any] | None,
  spec: dict[str, Any],
  *,
  models: CoolingModels | None = None,
) -> dict[str, Any]:
  """Run slow-loop dynamic fault ride-through verification matrix."""
  try:
    models = models or bind_cooling_models(workspace, design_doc, spec)
    provider = _load_datacenter_cosim(workspace)
    cosim, _ = provider
    plant, derive_status, derive_error = _derive_plant_config_from_design(
      workspace, design_doc, judge_report, spec, models=models, provider=provider,
    )
  except ModelBindingError as exc:
    plant, derive_status, derive_error = None, exc.status, str(exc)
  except (ProjectError, ImportError, TypeError, ValueError, OverflowError) as exc:
    plant, derive_status, derive_error = None, "error", f"PLANT-DERIVATION-ERROR: {exc}"
  if plant is None:
    return {
      "status": derive_status,
      "model_bindings": models.evidence if models else {},
      "passed_count": 0,
      "total_count": 0,
      "failures": [derive_error or "PLANT-DERIVATION-FAILED"],
      "scenarios": [],
    }

  slow_cfg = spec.get("slow_loop") or {}
  custom_scenarios = slow_cfg.get("scenarios")
  if isinstance(custom_scenarios, list) and custom_scenarios:
    scenarios = tuple(cosim.DynamicScenario(**item) for item in custom_scenarios)
  else:
    scenarios = cosim.default_slow_loop_scenarios()

  matrix = cosim.run_slow_loop_matrix(plant, scenarios=scenarios)
  failures = [
    f"{sc['scenario']}: {'; '.join(sc.get('failures') or ([sc['reason']] if sc.get('reason') else [sc['status']]))}"
    for sc in matrix["scenarios"]
    if sc["status"] != "pass"
  ]
  result = {
    "status": matrix["status"],
    "model_bindings": models.evidence,
    "design_digest": canonical_digest(design_doc),
    "passed_count": matrix["passed_count"],
    "total_count": matrix["total_count"],
    "failures": failures,
    "scenarios": [
      {
        "scenario": sc["scenario"],
        "status": sc["status"],
        "failures": sc.get("failures") or ([sc["reason"]] if sc.get("reason") else []),
        "thermal_limits": sc.get("thermal_limits", {}),
        "curve_evidence": sc.get("curve_evidence", {}),
        "energy_conservation": sc.get("energy_conservation", {}),
      }
      for sc in matrix["scenarios"]
    ],
  }
  result["digest"] = canonical_digest(result)
  return result


def _boxes_overlap_2d(
  a: tuple[float, float, float, float],
  b: tuple[float, float, float, float],
  clearance: float = 0.05,
) -> bool:
  return (
    a[0] < b[2] + clearance
    and a[2] + clearance > b[0]
    and a[1] < b[3] + clearance
    and a[3] + clearance > b[1]
  )


def _apply_eco_adaptation(
  eco_doc: dict[str, Any],
  pert: dict[str, Any],
  adaptation: dict[str, Any] | None,
) -> None:
  """Apply hidden ECO perturbation and optional declarative parametric adaptation."""
  it_scale = float(pert.get("it_load_scale", 1.0))
  fws_delta = float(pert.get("fws_supply_delta_c", 0.0))
  wb_delta = float(pert.get("wet_bulb_delta_c", 0.0))
  add_obs = list(pert.get("add_obstacles") or [])

  if it_scale != 1.0:
    for rack in eco_doc.get("racks") or []:
      if isinstance(rack, dict) and _is_finite_number(rack.get("power_kw")):
        rack["power_kw"] = round(float(rack["power_kw"]) * it_scale, 3)

  site = eco_doc.setdefault("site_conditions", {})
  if fws_delta != 0.0:
    site["fws_supply_c"] = round(float(site.get("fws_supply_c", 22.0)) + fws_delta, 3)
  if wb_delta != 0.0:
    climate = str(site.get("climate_profile", "temperate"))
    base_wb = float(site.get("wet_bulb_c", _climate_default_wet_bulb_c(climate)))
    site["wet_bulb_c"] = round(base_wb + wb_delta, 3)

  if add_obs:
    existing = list(eco_doc.get("obstacles") or [])
    existing.extend(copy.deepcopy(add_obs))
    eco_doc["obstacles"] = existing

  if not isinstance(adaptation, dict) or adaptation.get("kind") != "aidc-eco-adaptation":
    return

  racks = eco_doc.get("racks") or []
  total_liq_kw = sum(
    float(r.get("power_kw", 0.0)) * float(r.get("liquid_cooling_fraction", 0.90))
    for r in racks
    if isinstance(r, dict)
  )
  thermal_cfg = eco_doc.setdefault("thermal_plant", {})
  placements = list(eco_doc.get("placements") or [])
  hall_l = float(site.get("hall_length_m", 45.0))
  hall_w = float(site.get("hall_width_m", 30.0))
  clearance = float(eco_doc.get("min_3d_clearance_m", 0.05)) + 0.05

  obs_boxes = []
  for obs in eco_doc.get("obstacles") or []:
    ox, oy = float(obs["origin_m"][0]), float(obs["origin_m"][1])
    sx, sy = float(obs["size_m"][0]), float(obs["size_m"][1])
    obs_boxes.append((ox, oy, ox + sx, oy + sy))

  if adaptation.get("relocate_clashing_placements") and add_obs:
    # Relocate only placements overlapping any obstacle while keeping other units fixed
    new_obs_boxes = [
      (
        float(o["origin_m"][0]),
        float(o["origin_m"][1]),
        float(o["origin_m"][0]) + float(o["size_m"][0]),
        float(o["origin_m"][1]) + float(o["size_m"][1]),
      )
      for o in add_obs
    ]
    fixed_boxes: list[tuple[float, float, float, float]] = []
    to_relocate: list[dict[str, Any]] = []
    for unit in placements:
      ux, uy = float(unit["origin_m"][0]), float(unit["origin_m"][1])
      sx, sy = float(unit["size_m"][0]), float(unit["size_m"][1])
      ubox = (ux, uy, ux + sx, uy + sy)
      if any(_boxes_overlap_2d(ubox, ob, clearance=clearance) for ob in new_obs_boxes):
        to_relocate.append(unit)
      else:
        fixed_boxes.append(ubox)

    for unit in to_relocate:
      sx, sy = float(unit["size_m"][0]), float(unit["size_m"][1])
      placed_ok = False
      y_cand = 1.5
      while y_cand + sy <= hall_w - 1.0 and not placed_ok:
        x_cand = 1.5
        while x_cand + sx <= hall_l - 1.0:
          cand_box = (x_cand, y_cand, x_cand + sx, y_cand + sy)
          if not any(_boxes_overlap_2d(cand_box, b, clearance=clearance) for b in obs_boxes + fixed_boxes):
            unit["origin_m"] = [round(x_cand, 3), round(y_cand, 3), float(unit["origin_m"][2])]
            fixed_boxes.append(cand_box)
            placed_ok = True
            break
          x_cand += 0.8
        y_cand += 1.2

  if adaptation.get("scale_cdu_with_liquid_load"):
    cdu_rated_kw = float(thermal_cfg.get("cdu_rated_kw", 1350.0))
    req_cdus = max(2, math.ceil(total_liq_kw / max(1.0, 0.85 * cdu_rated_kw)) + 1)
    cur_cdus = [p for p in placements if str(p.get("category", "")).lower() == "cdu"]
    existing_boxes = [
      (
        float(p["origin_m"][0]),
        float(p["origin_m"][1]),
        float(p["origin_m"][0]) + float(p["size_m"][0]),
        float(p["origin_m"][1]) + float(p["size_m"][1]),
      )
      for p in placements
    ]
    while len(cur_cdus) < req_cdus:
      cdu_idx = len(cur_cdus) + 1
      sx, sy, sz = 0.9, 1.24, 2.07
      placed_box = None
      for y_c in [round(1.5 + k * 2.2, 3) for k in range(int(hall_w / 2.2))]:
        for x_c in [round(hall_l - 2.5 - m * 1.5, 3) for m in range(6)]:
          if x_c < 1.0 or y_c + sy > hall_w - 1.0:
            continue
          cand = (x_c, y_c, x_c + sx, y_c + sy)
          if not any(_boxes_overlap_2d(cand, b, clearance=clearance) for b in obs_boxes + existing_boxes):
            placed_box = cand
            break
        if placed_box is not None:
          break
      if placed_box is None:
        break
      new_cdu = {
        "id": f"CDU-ECO-{cdu_idx:02d}",
        "category": "cdu",
        "origin_m": [placed_box[0], placed_box[1], 0.0],
        "size_m": [sx, sy, sz],
      }
      placements.append(new_cdu)
      cur_cdus.append(new_cdu)
      existing_boxes.append(placed_box)
    thermal_cfg["cdu_count"] = len(cur_cdus)
    eco_doc["placements"] = placements

  if adaptation.get("scale_chiller_with_load"):
    ch_kw = float(thermal_cfg.get("chiller_unit_kw", 1800.0))
    thermal_cfg["chiller_count"] = max(2, math.ceil(total_liq_kw * 1.25 / max(1.0, ch_kw)) + 1)

  if adaptation.get("buffer_tank_scale_with_load") and it_scale > 1.0:
    cur_buf = float(thermal_cfg.get("buffer_tank_volume_m3", 10.0))
    thermal_cfg["buffer_tank_volume_m3"] = round(cur_buf * it_scale, 3)

  if _is_finite_number(adaptation.get("scale_pipe_diameter_step_mm")) and it_scale > 1.0:
    step_mm = float(adaptation["scale_pipe_diameter_step_mm"])
    for pipe in (eco_doc.get("hydraulic_network") or {}).get("pipes") or []:
      if isinstance(pipe, dict) and _is_finite_number(pipe.get("diameter_mm")):
        pipe["diameter_mm"] = round(float(pipe["diameter_mm"]) + step_mm, 1)

  if _is_finite_number(adaptation.get("fws_setpoint_tracking_margin_k")):
    margin_k = float(adaptation["fws_setpoint_tracking_margin_k"])
    fws_c = float(site.get("fws_supply_c", 22.0))
    max_tcs = float(site.get("max_tcs_supply_c", 40.0))
    cur_tcs = float(site.get("tcs_supply_c", 32.0))
    site["tcs_supply_c"] = round(min(max_tcs - 1.0, max(cur_tcs, fws_c + margin_k)), 3)


def _compute_design_edit_radius(stage1_doc: dict[str, Any], stage2_doc: dict[str, Any]) -> float:
  """Compute normalized structural & parametric edit radius in [0.0, 1.0]."""
  p1 = {str(p.get("id")): p for p in (stage1_doc.get("placements") or []) if isinstance(p, dict)}
  p2 = {str(p.get("id")): p for p in (stage2_doc.get("placements") or []) if isinstance(p, dict)}
  all_ids = set(p1) | set(p2)
  changed_placements = 0
  for pid in all_ids:
    if pid not in p1 or pid not in p2:
      changed_placements += 1
    elif p1[pid].get("origin_m") != p2[pid].get("origin_m") or p1[pid].get("size_m") != p2[pid].get("size_m"):
      changed_placements += 1
  placement_ratio = changed_placements / max(1, len(p1))

  tracked_pairs: list[tuple[Any, Any]] = []
  s1, s2 = stage1_doc.get("site_conditions") or {}, stage2_doc.get("site_conditions") or {}
  for key in ("tcs_supply_c", "fws_supply_c", "floor_load_kpa", "room_air_temp_c"):
    tracked_pairs.append((s1.get(key), s2.get(key)))
  t1, t2 = stage1_doc.get("thermal_plant") or {}, stage2_doc.get("thermal_plant") or {}
  for key in ("cdu_count", "chiller_count", "buffer_tank_volume_m3"):
    tracked_pairs.append((t1.get(key), t2.get(key)))
  pipes1 = (stage1_doc.get("hydraulic_network") or {}).get("pipes") or []
  pipes2 = (stage2_doc.get("hydraulic_network") or {}).get("pipes") or []
  for idx in range(max(len(pipes1), len(pipes2))):
    d1 = pipes1[idx].get("diameter_mm") if idx < len(pipes1) and isinstance(pipes1[idx], dict) else None
    d2 = pipes2[idx].get("diameter_mm") if idx < len(pipes2) and isinstance(pipes2[idx], dict) else None
    tracked_pairs.append((d1, d2))

  changed_params = sum(1 for a, b in tracked_pairs if a != b)
  param_ratio = changed_params / max(1, len(tracked_pairs))
  return round(min(1.0, 0.6 * placement_ratio + 0.4 * param_ratio), 4)


def _evaluate_hidden_eco_gate(
  workspace: Path,
  stage1_doc: dict[str, Any],
  spec: dict[str, Any],
) -> dict[str, Any]:
  """Run Two-Stage Hidden ECO perturbation tests in isolated temp workspace copies."""
  eco_cfg = spec.get("hidden_eco") or {}
  if not eco_cfg.get("enabled", True):
    return {"status": "pass", "eco_pass_rate": 1.0, "max_observed_edit_radius": 0.0, "scenarios": []}

  perturbations = eco_cfg.get("perturbations") or []
  if not isinstance(perturbations, list) or not perturbations:
    return {
      "status": "indeterminate",
      "eco_pass_rate": 0.0,
      "max_observed_edit_radius": 0.0,
      "error": "MISSING-HIDDEN-ECO-PERTURBATIONS",
      "scenarios": [],
    }

  min_pass_rate = float(eco_cfg.get("min_pass_rate", 1.0))
  max_edit_radius = float(eco_cfg.get("max_edit_radius", 0.35))
  adapt_path = workspace / "src" / "eco-adaptation.json"
  adaptation = None
  if adapt_path.is_file():
    try:
      adaptation = _load_json(adapt_path)
    except Exception as error:
      return {
        "status": "error",
        "eco_pass_rate": 0.0,
        "max_observed_edit_radius": 0.0,
        "error": f"INVALID-ECO-ADAPTATION-JSON: {error}",
        "scenarios": [],
      }

  base_invariants = spec.get("invariants") or {}
  results: list[dict[str, Any]] = []
  statuses: set[str] = set()
  max_obs_radius = 0.0

  for idx, pert in enumerate(perturbations, 1):
    pid = str(pert.get("id") or f"eco-{idx}")
    with tempfile.TemporaryDirectory(prefix=f"harbor-eco-{pid}-") as tmp_dir:
      eco_ws = Path(tmp_dir) / "ws"
      shutil.copytree(workspace, eco_ws, ignore=shutil.ignore_patterns("build", ".texsys", "__pycache__"))
      lock_project(eco_ws)
      eco_doc = copy.deepcopy(stage1_doc)
      _apply_eco_adaptation(eco_doc, pert, adaptation)

      edit_radius = _compute_design_edit_radius(stage1_doc, eco_doc)
      max_obs_radius = max(max_obs_radius, edit_radius)
      eco_design_path = eco_ws / "src" / "derived-design.json"
      write_json(eco_design_path, eco_doc)

      # Verify ECO-scaled invariants to prevent dropping load or obstacles during adaptation
      it_scale = float(pert.get("it_load_scale", 1.0))
      eco_invariants = copy.deepcopy(base_invariants)
      if "min_total_it_kw" in eco_invariants:
        eco_invariants["min_total_it_kw"] = round(float(eco_invariants["min_total_it_kw"]) * it_scale, 3)
      if "min_rack_power_kw" in eco_invariants:
        eco_invariants["min_rack_power_kw"] = round(float(eco_invariants["min_rack_power_kw"]) * it_scale, 3)
      if pert.get("add_obstacles"):
        eco_invariants["expected_obstacles"] = list(eco_invariants.get("expected_obstacles") or []) + list(
          pert["add_obstacles"]
        )
      eco_spec = {**spec, "invariants": eco_invariants}
      eco_inv_violations = _check_design_invariants(eco_ws, eco_spec)

      _clear_judge_cache(eco_ws)
      try:
        eco_judge = run_judge(
          eco_ws,
          mode="strict-derived",
          weights=spec.get("weights"),
          climate_profile=str(spec.get("climate_profile", "temperate")),
          write_outputs=False,
        )
      except (ValueError, ProjectError) as error:
        statuses.add("error")
        results.append({
          "id": pid,
          "status": "error",
          "edit_radius": edit_radius,
          "max_edit_radius": max_edit_radius,
          "judge_verdict": "error",
          "judge_score_100": 0.0,
          "slow_loop_status": "error",
          "invariant_violations": eco_inv_violations,
          "judge_violations": [{"rule": "JUDGE-EXECUTION-ERROR", "message": str(error)}],
          "slow_loop_failures": [],
        })
        continue
      eco_slow = _evaluate_slow_loop_gate(eco_ws, eco_doc, eco_judge, spec)

      judge_verdict = str(eco_judge.get("verdict", "indeterminate"))
      slow_verdict = str(eco_slow.get("status", "indeterminate"))
      if "indeterminate" in {judge_verdict, slow_verdict}:
        sc_status = "indeterminate"
      elif "error" in {judge_verdict, slow_verdict}:
        sc_status = "error"
      elif (
        not eco_inv_violations
        and edit_radius <= max_edit_radius + 1e-9
        and bool(eco_judge.get("hard_gate"))
        and judge_verdict == "pass"
        and slow_verdict == "pass"
      ):
        sc_status = "pass"
      else:
        sc_status = "fail"

      statuses.add(sc_status)
      results.append({
        "id": pid,
        "status": sc_status,
        "edit_radius": edit_radius,
        "max_edit_radius": max_edit_radius,
        "judge_verdict": judge_verdict,
        "judge_score_100": float(eco_judge.get("score_100", 0.0)),
        "slow_loop_status": slow_verdict,
        "invariant_violations": eco_inv_violations,
        "judge_violations": eco_judge.get("violations") or [],
        "slow_loop_failures": eco_slow.get("failures") or [],
        "slow_loop_digest": eco_slow.get("digest"),
        "model_bindings": eco_slow.get("model_bindings", {}),
        "slow_loop_scenarios": eco_slow.get("scenarios", []),
      })

  passed_count = sum(1 for r in results if r["status"] == "pass")
  pass_rate = round(passed_count / len(results), 4)
  if "error" in statuses:
    overall = "error"
  elif "indeterminate" in statuses:
    overall = "indeterminate"
  elif pass_rate + 1e-9 >= min_pass_rate:
    overall = "pass"
  else:
    overall = "fail"

  return {
    "status": overall,
    "eco_pass_rate": pass_rate,
    "min_pass_rate": min_pass_rate,
    "passed_count": passed_count,
    "total_count": len(results),
    "max_observed_edit_radius": round(max_obs_radius, 4),
    "max_edit_radius": max_edit_radius,
    "scenarios": results,
  }


def _grade_greenfield_inverse_task(
  workspace: Path,
  spec: dict[str, Any],
  cheat_violations: list[dict[str, Any]],
  invariant_violations: list[dict[str, Any]],
) -> tuple[float, dict[str, Any], dict[str, Any] | None]:
  """Grade L4 greenfield inverse design under strict-derived + slow-loop + hidden ECO."""
  requested_mode = spec.get("judge_mode", "strict-derived")
  if requested_mode != "strict-derived":
    raise ProjectError(
      f"greenfield_inverse requires judge_mode='strict-derived' (got {requested_mode!r}); "
      "downgrade to 'fast' or 'full' is prohibited."
    )

  design_rel = str((spec.get("invariants") or {}).get("design_file", "src/derived-design.json"))
  design_path = workspace / design_rel
  if not design_path.is_file():
    meta = {
      "passed": False,
      "verdict": "fail",
      "hard_gate": False,
      "score_100": 0.0,
      "diagnostic_score_100": 0.0,
      "violation_count": 1,
      "unresolved_count": 1,
      "domain_scores": {},
      "slow_loop": {"status": "fail", "failures": [f"MISSING-DESIGN-SOURCE: {design_rel}"]},
      "hidden_eco": {"status": "fail", "eco_pass_rate": 0.0, "scenarios": []},
    }
    return 0.0, meta, None

  try:
    design_doc = _load_json(design_path)
  except Exception as error:
    meta = {
      "passed": False,
      "verdict": "error",
      "hard_gate": False,
      "score_100": 0.0,
      "diagnostic_score_100": 0.0,
      "violation_count": 1,
      "unresolved_count": 0,
      "domain_scores": {},
      "slow_loop": {"status": "error", "failures": [f"INVALID-DESIGN-JSON: {error}"]},
      "hidden_eco": {"status": "error", "eco_pass_rate": 0.0, "scenarios": []},
    }
    return 0.0, meta, None

  if not isinstance(design_doc, dict):
    meta = {
      "passed": False,
      "verdict": "error",
      "hard_gate": False,
      "score_100": 0.0,
      "diagnostic_score_100": 0.0,
      "violation_count": 1,
      "unresolved_count": 0,
      "domain_scores": {},
      "slow_loop": {"status": "error", "failures": ["DESIGN-NOT-OBJECT"]},
      "hidden_eco": {"status": "error", "eco_pass_rate": 0.0, "scenarios": []},
    }
    return 0.0, meta, None

  # Reject a substituted PRD, package or role before the judge can import a
  # candidate-controlled provider or resolve a candidate-controlled model path.
  try:
    models = bind_cooling_models(workspace, design_doc, spec)
  except ModelBindingError as exc:
    return 0.0, {
      "passed": False, "verdict": exc.status, "hard_gate": False,
      "score_100": 0.0, "diagnostic_score_100": 0.0, "domain_scores": {},
      "violation_count": int(exc.status != "indeterminate"), "unresolved_count": int(exc.status == "indeterminate"),
      "slow_loop": {"status": exc.status, "failures": [str(exc)], "scenarios": [], "model_bindings": {}},
      "hidden_eco": {"status": exc.status, "eco_pass_rate": 0.0, "scenarios": []},
    }, None

  _clear_judge_cache(workspace)
  try:
    report = run_judge(
      workspace,
      mode="strict-derived",
      weights=spec.get("weights"),
      climate_profile=str(spec.get("climate_profile", "temperate")),
      write_outputs=True,
    )
  except (ValueError, ProjectError) as error:
    meta = {
      "passed": False,
      "verdict": "error",
      "hard_gate": False,
      "score_100": 0.0,
      "diagnostic_score_100": 0.0,
      "violation_count": 1,
      "unresolved_count": 0,
      "domain_scores": {},
      "slow_loop": {"status": "error", "failures": [f"JUDGE-EXECUTION-ERROR: {error}"]},
      "hidden_eco": {"status": "error", "eco_pass_rate": 0.0, "scenarios": []},
    }
    return 0.0, meta, None

  if report.get("waived_violations"):
    cheat_violations.append({
      "rule": "CHEAT-SELF-WAIVER",
      "target": "waived_violations",
      "message": "Self-issued engineering waivers are prohibited in benchmark grading.",
    })

  judge_verdict = str(report.get("verdict", "indeterminate"))
  judge_hard_gate = bool(report.get("hard_gate")) and judge_verdict == "pass"
  score_100 = float(report.get("score_100", 0.0))
  min_score = float(spec.get("min_score_100", 0.0))

  slow_res = _evaluate_slow_loop_gate(workspace, design_doc, report, spec, models=models)
  eco_res = _evaluate_hidden_eco_gate(workspace, design_doc, spec)

  slow_status = str(slow_res.get("status", "indeterminate"))
  eco_status = str(eco_res.get("status", "indeterminate"))
  clean = not cheat_violations and not invariant_violations

  sub_statuses = {judge_verdict, slow_status, eco_status}
  if not clean:
    overall_verdict = "fail"
    passed = False
  elif "error" in sub_statuses:
    overall_verdict = "error"
    passed = False
  elif "indeterminate" in sub_statuses:
    overall_verdict = "indeterminate"
    passed = False
  else:
    passed = judge_hard_gate and slow_status == "pass" and eco_status == "pass" and score_100 >= min_score
    overall_verdict = "pass" if passed else "fail"

  reward = 1.0 if passed else 0.0
  meta = {
    "passed": passed,
    "verdict": overall_verdict,
    "hard_gate": passed,
    "score_100": score_100 if passed else 0.0,
    "diagnostic_score_100": float(report.get("diagnostic_score_100", 0.0)),
    "violation_count": len(report.get("violations") or []) + len(slow_res.get("failures") or []),
    "unresolved_count": len(report.get("unresolved") or []),
    "domain_scores": _domain_scores(report),
    "slow_loop": slow_res,
    "hidden_eco": eco_res,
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

  if not isinstance(diag, dict) or not diag:
    if not diag_issues:
      diag_issues.append("Expected a non-empty diagnosis object.")
  else:
    if diag.get("verdict") != "fail" or diag.get("feasible") is not False:
      diag_issues.append("Diagnosis must report verdict='fail' and feasible=false.")

    def entries(field: str) -> set[str]:
      items = diag.get(field)
      if not isinstance(items, list) or not all(isinstance(s, str) and s.strip() for s in items):
        diag_issues.append(f"{field} must contain only non-blank strings in an array.")
        return set()
      if len(items) != len(set(items)):
        diag_issues.append(f"Duplicate entry in {field}.")
      return set(items)

    reported_rules = entries("detected_rules")
    recall = len(reported_rules & true_rules) / max(1, len(true_rules))
    if not reported_rules or reported_rules - true_rules or recall < float(spec.get("min_rule_recall", 1)):
      diag_issues.append("Rule coverage or identity mismatch.")
    if entries("coupled_variables") != true_coupled:
      diag_issues.append("Return the complete set of coupled variable identifiers.")
    recs = entries("relaxation_recommendations")
    if not recs or recs != set(true_unsat.get("minimal_relaxation_hints") or []):
      diag_issues.append("The relaxation evidence must correspond to every reported hint.")

  clean = not cheat_violations and not invariant_violations
  source_status = report.get("verdict", "indeterminate")
  if source_status not in {"error", "indeterminate"} and (
    source_status != "fail" or not true_rules or report.get("unresolved") or report.get("waived_violations")
  ):
    source_status = "indeterminate"
  passed = clean and source_status == "fail" and not diag_issues
  reward = 1.0 if passed else 0.0
  meta = {
    "passed": passed,
    "verdict": "pass" if passed else source_status,
    "hard_gate": passed,
    "score_100": 100.0 if passed else 0.0,
    "diagnostic_score_100": float(report.get("diagnostic_score_100", 0.0)),
    "violation_count": len(diag_issues),
    "unresolved_count": int(source_status == "indeterminate"),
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
  unsafe_tree = any(row["rule"] == "CHEAT-WORKSPACE-LINK" for row in cheat_violations)
  try:
    invariant_violations = [] if unsafe_tree else _check_design_invariants(resolved_ws, spec)
  except (ValueError, TypeError, AttributeError, OverflowError) as exc:
    invariant_violations = [{"rule": "INVARIANT-DESIGN-TYPE", "target": "design", "message": str(exc)}]

  judge_report: dict[str, Any] | None = None
  invalid_inputs = any(i["rule"] in {
    "INVARIANT-DESIGN-TYPE", "INVARIANT-DESIGN-INVALID-JSON", "INVARIANT-DESIGN-NOT-OBJECT",
    "INVARIANT-RACKS-INVALID"
  } for i in invariant_violations)
  if cheat_violations or invalid_inputs or any(i["rule"] == "INVARIANT-ELECTRICAL-SERVICE" for i in invariant_violations):
    reward = 0.0
    meta = {"passed": False, "hard_gate": False, "verdict": "error" if invalid_inputs else "fail",
            "score_100": 0.0, "diagnostic_score_100": 0.0, "violation_count": 0, "unresolved_count": 0}
  elif kind in {"judge_repair", "judge_optimize"}:
    reward, meta, judge_report = _grade_judge_task(resolved_ws, spec, cheat_violations, invariant_violations)
  elif kind == "signoff_pipeline":
    reward, meta, judge_report = _grade_signoff_task(resolved_ws, spec, cheat_violations, invariant_violations)
  elif kind == "unsat_diagnosis":
    reward, meta, judge_report = _grade_unsat_task(resolved_ws, spec, cheat_violations, invariant_violations)
  elif kind == "greenfield_inverse":
    reward, meta, judge_report = _grade_greenfield_inverse_task(
      resolved_ws, spec, cheat_violations, invariant_violations
    )
  else:
    raise ProjectError(f"Unknown grader_spec kind: {kind!r}")

  if cheat_violations or invariant_violations:
    reward = 0.0
    meta["passed"] = False
    meta["hard_gate"] = False
    meta["score_100"] = 0.0
    meta["verdict"] = combine_statuses([meta["verdict"], "fail"])
    meta["violation_count"] += len(cheat_violations) + len(invariant_violations)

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
  for extra_key in ("signoff", "diagnosis_issues", "true_violation_rules", "slow_loop", "hidden_eco"):
    if extra_key in meta:
      payload[extra_key] = meta[extra_key]
  if kind == "judge_optimize":
    payload["baseline_score_100"] = float(spec["baseline_score_100"])
    payload["target_score_100"] = float(spec["target_score_100"])

  (resolved_logs / "reward.txt").write_text(f"{reward}\n", encoding="utf-8")
  write_json(resolved_logs / "reward.json", payload)
  report_path = resolved_logs / "judge-report.json"
  if judge_report is not None:
    write_json(report_path, judge_report)
  else:
    report_path.unlink(missing_ok=True)
  return GraderOutcome(reward=reward, payload=payload, judge_report=judge_report)


def _write_error_reward(verifier_log_dir: Path, message: str) -> None:
  verifier_log_dir.mkdir(parents=True, exist_ok=True)
  (verifier_log_dir / "reward.txt").write_text("0.0\n", encoding="utf-8")
  write_json(
    verifier_log_dir / "reward.json",
    {"schema_version": 1, "reward": 0.0, "passed": False, "verdict": "error", "hard_gate": False,
     "score_100": 0.0, "error": message},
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
