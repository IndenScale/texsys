"""Single-entry SSOT derivation compiler & 6-domain strict verifier (anti-self-report)."""

from __future__ import annotations

from collections import Counter
import json
import math
from pathlib import Path
from typing import Any

from texsys.derivation import DerivationManifest, DerivationRecord, MissingSolverEvidence, external_solver_attestation_record
from texsys.evidence import canonical_digest, file_digest
from texsys.geometry import native_geometry_issue
from texsys.status import combine_statuses
from texsys.locked_assets import local_module, locked_module, locked_package_roots
from texsys.project import ProjectError
from texsys.pdk import load_pdk_module
from texsys.spatial_bvh import MissingGeometryProvenance, BvhIndex, CylinderSegmentPrimitive, ObbPrimitive, SweptPolygonPrimitive, extract_usd_primitives

from .aidc_safety_rc import aidc_safety_study
from .eeo_interconnect import eeo_interconnect_study
from .eeo_power_integrity import eeo_power_integrity_study
from .frc_liquid_cooling import COUPLER_LIMITS, frc_liquid_cooling_study
from .grc_extended import grc_routing_and_service_study
from .network_solvers import solve_electrical_network, solve_hydraulic_network
from .signoff_checks import signoff_readiness_study
from .src_dynamics_and_piping import src_dynamics_and_piping_study
from .trc_thermal_envelope import trc_thermal_envelope_study
from .tsrc_sequence import tsrc_sequence_study


def review_attestation(field_path, unit, design_digest, attestation, base_dir):
  """Admit only the scalar in the project-local solver result. No fallback on rejection."""
  result = {"status": "pass", "violations": [], "unresolved": [], "record": None}
  try:
    if not isinstance(attestation, dict):
      raise ValueError("External solver attestation must be an object.")
    record = external_solver_attestation_record(
      field_path, attestation.get("value"), attestation, expected_input_digest=design_digest, unit=unit, base_dir=base_dir,
    )
    result["record"] = record.as_dict()
  except (ValueError, OverflowError) as error:
    missing = isinstance(error, MissingSolverEvidence)
    result["status"] = "indeterminate" if missing else "fail"
    result["unresolved" if missing else "violations"].append({
      "rule": "TRUST-EXTERNAL-ATTESTATION-001", "domain": "TRUST", "target": field_path,
      "message": str(error), "source": attestation.get("source") if isinstance(attestation, dict) else None,
      "reason": "missing-external-solver-source" if missing else "invalid-external-solver-result",
    })
  return result


def review_wetted_material(role: str, ref: str, module, record: dict | None) -> dict:
  """Check projected part evidence against a freshly resolved module. A match proves provenance only."""
  target = f"{role}.wetted_material"
  result = {"status": "pass", "target": target, "violations": [], "unresolved": [],
            "engineering_release": False, "scope": "single component, no fluid compatibility claim"}

  def issue(rule, reason, message, *, missing=False):
    result["status"] = "indeterminate" if missing else "fail"
    result["unresolved" if missing else "violations"].append({
      "rule": rule, "target": target, "reason": reason, "domain": "TRUST", "message": message,
    })
    return result

  spec = module.specification or {}
  material = (spec.get("properties") or {}).get("wetted_material")
  fields = {"ref", "version", "asset", "source_digest", "locator", "producer", "state", "value", "basis"}
  if not isinstance(record, dict) or not fields <= record.keys() or any(
      not isinstance(record[key], str) or not record[key].strip() for key in fields):
    return issue("MISSING-DERIVATION-CHAIN", "missing-material-evidence",
                 "A complete material claim with source, producer and state is required.", missing=True)
  if record["producer"] == "compatibility-default":
    return issue("TRUST-COMPATIBILITY-DEFAULT-001", "unqualified-compatibility-default",
                 "Compatibility default cannot establish a locked wetted material.")
  if record["producer"] == "design-input:explicit-override":
    return issue("TRUST-EXPLICIT-OVERRIDE-001", "unqualified-explicit-override",
                 "Explicit design override cannot establish a locked wetted material.")
  if record["producer"] != "pdk:specification":
    return issue("MISSING-DERIVATION-CHAIN", "unsupported-material-producer", "Unrecognized material producer.")
  if (record["state"] in {"uncalibrated-reference", "uncalibrated_reference", "external-simready-uncalibrated"}
      or module.strict_qualification_issues()):
    return issue("TRUST-SIMREADY-UNCALIBRATED-001", "uncalibrated-source",
                 "Uncalibrated component evidence cannot authorize a wetted material.")
  keys = [k for k, a in module.manifest["assets"].items() if a["kind"] == "specification"]
  if not isinstance(material, str) or not material.strip() or not spec.get("basis") or not spec.get("state") or len(keys) != 1:
    return issue("MISSING-DERIVATION-CHAIN", "missing-material-source",
                 "Locked module lacks a unique wetted material source.", missing=True)
  key, = keys
  asset = module.manifest["assets"][key]
  source = module.module_dir / asset["path"]
  actual = file_digest(source)
  if module.digests[key] != actual:
    raise ProjectError("Material source changed during evaluation.")
  if (record["ref"] != ref or record["version"] != module.version or record["asset"] != asset["path"]
      or record["locator"] != "/properties/wetted_material" or record["source_digest"] != actual):
    return issue("MISSING-DERIVATION-CHAIN", "broken-material-chain",
                 "Material claim does not resolve to the selected module, source digest and property.")
  if (record["value"] != material or record["basis"] != spec["basis"] or record["state"] != spec["state"]
      or record.get("conditions") != spec.get("limitations") or record.get("uncertainty") is not None
      or record.get("manufacturing_tolerance") is not None):
    return issue("TRUST-PDK-LOCK-001", "material-differs-from-source",
                 "Claimed material or qualification differs from the locked specification.")
  if spec["state"] not in ("calibrated-reference", "known"):
    return issue("MISSING-DERIVATION-CHAIN", "unqualified-material-state",
                 "Engineering material state is not established.", missing=True)
  # When both views declare the property, a stale simulation view must not inherit the BOM value.
  simulation = (module.simulation or {}).get("tiers", {})
  values = {k: v["metrics"]["wetted_material"] for k, v in simulation.items()
            if "wetted_material" in (v.get("metrics") or {})}
  result.update(source_digest=actual, value=material, state=spec["state"], simulation_values=values)
  if any(v != material for v in values.values()):
    return issue("TRUST-PDK-LOCK-001", "conflicting-simulation-material",
                 "Simulation wetted material differs from the selected specification.")
  return result


def _load_pdk_registry(
  pdk_refs: dict[str, str],
  *,
  pdk_overlays: dict[str, Path] | None = None,
  base_dir: Path | None = None,
) -> dict[str, Any]:
  if not pdk_refs:
    return {}
  if base_dir is None:
    raise ProjectError("PDK references require a project root.")
  roots = locked_package_roots(base_dir)
  loaded = {}
  for role, ref in sorted(pdk_refs.items()):
    folder = local_module(base_dir, ref) if ref.startswith("pdk-overlays/") else locked_module(roots, ref)
    for key in (role, folder.name):
      if key in (pdk_overlays or {}) and pdk_overlays[key].resolve() != folder:
        raise ProjectError(f"PDK-SHADOW: {role} requires an explicit project source or a locked reference.")
    loaded[role] = load_pdk_module(folder)
  return loaded


def _check_placement_links(design, base_dir, missing, violations):
  aliases = {}
  if base_dir is not None:
    path = base_dir.resolve() / "assets/rack-placements.json"
    if path.exists():
      if path.resolve() != path.absolute():
        raise ProjectError("Rack placement bindings cannot use symlinks.")
      aliases = json.loads(path.read_text(encoding="utf-8"))
  racks = design.get("racks") or []
  placements = design.get("placements") or []
  counts = Counter(p["id"] for p in placements)
  valid = {p["id"] for p in placements if p.get("category") == "rack"
           and all(math.isfinite(v) and v > 0 for v in p["size_m"])}
  links = {}
  for rack in racks:
    rid = rack["id"]
    pid = rack.get("placement_id", aliases.get(rid, rid))
    if rid in links or pid in links.values() or counts[pid] > 1 or pid != aliases.get(rid, pid):
      violations.append({"rule": "GRC-RACK-PLACEMENT-001", "domain": "GRC", "target": rid,
                         "reason": "ambiguous-rack-placement", "message": f"Conflicting placement {pid!r}."})
    elif pid not in valid:
      missing.append({"rule": "GRC-RACK-PLACEMENT-001", "domain": "GRC", "target": rid,
                      "reason": "missing-rack-placement", "message": f"No rack envelope for {pid!r}."})
    links[rid] = pid
  return links


def _resolve_locked_material(
  design_doc: dict[str, Any],
  *,
  field: str,
  legacy_field: str,
  pdk_value: Any,
  default: list[str],
  strict: bool,
  manifest: DerivationManifest,
  design_digest: str,
  pdk_digest: str,
  violations: list[dict[str, Any]],
  unresolved: list[dict[str, Any]],
  policy_warnings: list[dict[str, Any]],
) -> list[str]:
  """Resolve materials without allowing design input to masquerade as PDK truth."""
  overrides = design_doc.get("design_input_overrides") or {}
  if not isinstance(overrides, dict):
    violations.append({
      "rule": "TRUST-DESIGN-INPUT-001", "domain": "TRUST", "target": "design_input_overrides",
      "message": "design_input_overrides must be an object.",
    })
    overrides = {}
  attempted = overrides.get(field)
  legacy = design_doc.get(legacy_field)
  source = ""
  if attempted is not None:
    source = "design-input:explicit-override"
    if not isinstance(attempted, dict) or not isinstance(attempted.get("value"), list) or not attempted["value"] or not all(
      isinstance(item, str) and item.strip() for item in attempted.get("value", [])
    ):
      violations.append({
        "rule": "TRUST-DESIGN-INPUT-001", "domain": "TRUST", "target": f"design_input_overrides.{field}",
        "message": "Explicit material override requires a non-empty string list in value.",
      })
      attempted = None
    elif not isinstance(attempted.get("source"), str) or not attempted["source"].strip():
      violations.append({
        "rule": "TRUST-DESIGN-INPUT-001", "domain": "TRUST", "target": f"design_input_overrides.{field}",
        "message": "Explicit material override requires a non-empty source.",
      })
      attempted = None
  elif legacy is not None:
    source = f"design-input:legacy-{legacy_field}"
    policy_warnings.append({
      "rule": "TRUST-LEGACY-OVERRIDE-001", "domain": "TRUST", "target": legacy_field,
      "message": f"Legacy {legacy_field} is compatibility-only and is never PDK-locked evidence.",
    })

  if attempted is not None or legacy is not None:
    raw_value = attempted["value"] if attempted is not None else legacy
    manifest.record(
      f"design_input_overrides.{field}", raw_value, producer=source,
      upstream_digests=[design_digest], trust_level="self-reported",
    )
    if strict:
      violations.append({
        "rule": "TRUST-PDK-LOCK-001", "domain": "TRUST", "target": field,
        "message": (
          f"Strict derivation prohibits overriding PDK-locked {field}; "
          f"use an explicit PDK overlay instead (attempted source={source})."
        ),
        "attempted_value": raw_value,
        "source": source,
      })
    else:
      if attempted is not None:
        policy_warnings.append({
          "rule": "TRUST-EXPLICIT-OVERRIDE-001", "domain": "TRUST", "target": field,
          "message": "Explicit design-input material override is compatibility-only and is not PDK-locked evidence.",
          "source": source,
        })
      if isinstance(raw_value, list) and raw_value and all(isinstance(item, str) and item.strip() for item in raw_value):
        return sorted(set(raw_value))
      violations.append({
        "rule": "TRUST-DESIGN-INPUT-001", "domain": "TRUST", "target": field,
        "message": "Compatibility material override must be a string list.",
      })

  if isinstance(pdk_value, list) and pdk_value and all(isinstance(item, str) and item.strip() for item in pdk_value):
    return sorted(set(pdk_value))
  if strict:
    unresolved.append({
      "reason": "MISSING-PDK-LOCKED-VALUE", "target": field,
      "message": f"Locked PDK does not declare {field}; compatibility defaults are not accepted as PDK evidence.",
    })
  else:
    policy_warnings.append({
      "rule": "TRUST-COMPATIBILITY-DEFAULT-001", "domain": "TRUST", "target": field,
      "message": f"Using compatibility default for {field}; it is self-reported, not PDK-locked.",
    })
  return [] if strict else sorted(default)


def _locked_pdk_scalar(
  properties: dict[str, Any], field: str, default: float, *, strict: bool,
  unresolved: list[dict[str, Any]], policy_warnings: list[dict[str, Any]],
) -> tuple[float | None, bool]:
  value = properties.get(field)
  if type(value) in (int, float) and math.isfinite(float(value)) and value > 0:
    return float(value), True
  if strict:
    unresolved.append({
      "reason": "MISSING-PDK-LOCKED-VALUE", "target": field,
      "message": f"Locked PDK does not declare finite {field}; compatibility defaults are not PDK evidence.",
    })
  else:
    policy_warnings.append({
      "rule": "TRUST-COMPATIBILITY-DEFAULT-001", "domain": "TRUST", "target": field,
      "message": f"Using compatibility default for {field}; it is self-reported, not PDK-locked.",
    })
  return (None if strict else default), False


def _engineering_geometry(design, base_dir):
  """Keep native dimensions. Exclude unsupported representations before BVH or placement binding."""
  accepted = dict(design)
  rejected, missing = [], []
  for section in ("placements", "obstacles", "pipe_segments_3d"):
    accepted[section] = []
    for item in design.get(section) or []:
      issue = native_geometry_issue(item)
      if issue:
        (rejected if issue["status"] == "fail" else missing).append(issue)
      else:
        accepted[section].append(item)
  primitives = _build_native_primitives(accepted)
  scene_digest = None
  if "usd_scene" in design:
    usd_rel = design["usd_scene"]
    try:
      if base_dir is None or not isinstance(usd_rel, str) or not usd_rel.strip():
        raise MissingGeometryProvenance("Missing project USD source.")
      usd_path = (base_dir / usd_rel).resolve()
      if not usd_path.is_relative_to(base_dir.resolve()) or usd_path != base_dir.resolve() / usd_rel:
        raise ProjectError("A USD engineering input must be a regular project source.")
      if not usd_path.is_file():
        raise MissingGeometryProvenance("Missing project USD source.")
      scene_digest = file_digest(usd_path)
      scene = extract_usd_primitives(usd_path, require_engineering=True)
      if not scene:
        raise MissingGeometryProvenance("No engineering primitives in USD source.")
      if scene_digest != file_digest(usd_path):
        raise ProjectError("USD source changed during extraction.")
      primitives.extend(scene)
    except MissingGeometryProvenance as exc:
      missing.append({"reason": "missing-geometry-provenance", "target": str(usd_rel or "usd_scene"),
                      "message": str(exc)})
    except ValueError as exc:
      if "BREP-PROVENANCE-MISMATCH" not in str(exc):
        raise
      rejected.append({"rule": "BREP-PROVENANCE-MISMATCH", "domain": "TRUST",
                       "target": str(usd_rel), "message": str(exc)})
  links = _check_placement_links(accepted, base_dir, missing, rejected)
  return primitives, links, rejected, missing, scene_digest


def _build_native_primitives(design_doc: dict[str, Any]) -> list[Any]:
  primitives: list[Any] = []
  for obs in design_doc.get("obstacles") or []:
    oid = str(obs["id"])
    ox, oy, oz = [float(v) for v in obs.get("origin_m", [obs.get("x", 0.0), obs.get("y", 0.0), 0.0])]
    sx, sy, sz = [float(v) for v in obs.get("size_m", [obs.get("width_m", 1.0), obs.get("depth_m", 1.0), obs.get("height_m", 4.0)])]
    primitives.append(
      ObbPrimitive(
        prim_id=oid,
        category=str(obs.get("kind", "obstacle")),
        center=(ox + 0.5 * sx, oy + 0.5 * sy, oz + 0.5 * sz),
        half_extents=(0.5 * sx, 0.5 * sy, 0.5 * sz),
      )
    )

  for unit in design_doc.get("placements") or []:
    uid = str(unit["id"])
    ox, oy, oz = [float(v) for v in unit["origin_m"]]
    sx, sy, sz = [float(v) for v in unit["size_m"]]
    yaw_rad = math.radians(float(unit.get("yaw_deg", 0.0)))
    c_y, s_y = math.cos(yaw_rad), math.sin(yaw_rad)
    axes = (
      (c_y, -s_y, 0.0),
      (s_y, c_y, 0.0),
      (0.0, 0.0, 1.0),
    )
    primitives.append(
      ObbPrimitive(
        prim_id=uid,
        category=str(unit.get("category", "equipment")),
        center=(ox + 0.5 * sx, oy + 0.5 * sy, oz + 0.5 * sz),
        half_extents=(0.5 * sx, 0.5 * sy, 0.5 * sz),
        axes_3x3=axes,
      )
    )
    if unit.get("door_swing_polygon"):
      pts = tuple((float(p[0]), float(p[1])) for p in unit["door_swing_polygon"])
      primitives.append(
        SweptPolygonPrimitive(
          prim_id=f"{uid}::swing",
          category="service-envelope",
          polygon_2d_pts=pts,
          z_min=oz,
          z_max=oz + sz,
        )
      )

  for seg in design_doc.get("pipe_segments_3d") or []:
    primitives.append(
      CylinderSegmentPrimitive(
        prim_id=str(seg["id"]),
        category=str(seg.get("category", "pipe")),
        p0=tuple(float(v) for v in seg["p0_m"]),
        p1=tuple(float(v) for v in seg["p1_m"]),
        radius_m=float(seg.get("outer_radius_m", 0.05)),
      )
    )
  return primitives


def compile_and_verify_derived_design(
  design_doc: dict[str, Any],
  *,
  pdk_overlays: dict[str, Path] | None = None,
  base_dir: Path | None = None,
  external_solver_bundles: dict[str, dict[str, Any]] | None = None,
  strict_derived: bool = True,
) -> dict[str, Any]:
  """Compile authoritative design-input into derived physics and run strict 6-domain verification.

  Model/engineer may ONLY provide design-input (`pdk_refs`, `placements`, `obstacles`,
  `pipe_segments_3d`, `hydraulic_network`, `electrical_network`, `racks`, `site_conditions`,
  `tsrc_design`, `signoff_design`). All physical observables are derived and bound via
  `DerivationManifest` so self-reporting attacks fail deterministically.
  """
  if not isinstance(design_doc, dict) or design_doc.get("schema_version") != 1:
    raise ValueError("Derived design document requires schema_version=1.")

  design_digest = canonical_digest(design_doc)
  frame = str(design_doc.get("frame") or "Hall1")
  baseline = str(design_doc.get("baseline") or "AIDC-DERIVED-R1")
  scope = str(design_doc.get("scope") or design_doc.get("project_name") or "aidc-derived")

  # 1. Load locked PDK modules (with optional enterprise PDK overlays)
  pdk_refs = design_doc.get("pdk_refs") or {}
  pdk_modules = _load_pdk_registry(pdk_refs, pdk_overlays=pdk_overlays, base_dir=base_dir)
  pdk_digest = canonical_digest({k: v.digests for k, v in sorted(pdk_modules.items())})

  manifest = DerivationManifest(
    design_digest=design_digest,
    upstream_digests={"design": design_digest, "pdk": pdk_digest},
  )
  trust_violations: list[dict[str, Any]] = []
  trust_unresolved: list[dict[str, Any]] = []
  policy_warnings: list[dict[str, Any]] = []
  attestations = external_solver_bundles or {}

  if design_doc.get("racks"):
    for role in ("rack", "cdu"):
      if role not in pdk_modules:
        trust_unresolved.append({"rule": "TRUST-PDK-REQUIRED-001", "domain": "TRUST", "target": f"pdk.{role}",
                                 "reason": "missing-locked-pdk-reference", "message": f"Missing {role} PDK."})

  for role, mod in sorted(pdk_modules.items()):
    qual_fn = getattr(mod, "strict_qualification_issues", None)
    qual_issues = qual_fn() if callable(qual_fn) else []
    if qual_issues:
      src_trust = getattr(mod, "source_trust", "external-simready-uncalibrated")
      manifest.record(
        f"pdk.{role}.qualification",
        "uncalibrated",
        producer=f"pdk-trust-audit:{src_trust}",
        upstream_digests=[pdk_digest],
        trust_level="self-reported",
      )
      for issue in qual_issues:
        entry = {
          "rule": "TRUST-SIMREADY-UNCALIBRATED-001",
          "domain": "TRUST",
          "target": f"pdk.{role}",
          "code": issue["code"],
          "message": issue["message"],
        }
        if strict_derived:
          trust_violations.append(entry)
        else:
          policy_warnings.append(entry)

  # 2. 3D BVH geometry extraction & collision audit
  primitives, placement_links, geometry_failures, geometry_missing, scene_digest = _engineering_geometry(design_doc, base_dir)
  bvh = BvhIndex(primitives)
  collisions_3d = bvh.query_collisions(
    min_clearance_m=float(design_doc.get("min_3d_clearance_m", 0.0)),
    ignore_same_category={"pipe", "conduit", "service-envelope"},
  )
  geom_digest = canonical_digest({"collisions": collisions_3d, "bindings": placement_links,
                                  "placements": design_doc.get("placements"), "usd_source": scene_digest,
                                  "obstacles": design_doc.get("obstacles"), "pipes": design_doc.get("pipe_segments_3d"),
                                  "excluded": geometry_failures + geometry_missing})
  manifest.upstream_digests["geometry_3d"] = geom_digest

  # 3. Solve hydraulic network (EPANET-style Newton + Colebrook-White)
  hyd_spec = design_doc.get("hydraulic_network")
  valid_valved_pipes = set()
  if isinstance(hyd_spec, dict) and hyd_spec.get("nodes") and hyd_spec.get("pipes"):
    valve_counts = Counter(
      p["valve"]["id"] for p in hyd_spec["pipes"]
      if isinstance(p.get("valve"), dict) and isinstance(p["valve"].get("id"), str)
    )
    invalid_valves = []
    for segment in hyd_spec["pipes"]:
      if "valve" not in segment and "kv_m3_h_bar" not in segment:
        continue
      valve = segment["valve"] if isinstance(segment.get("valve"), dict) else {}
      vid, family, kv = valve.get("id"), valve.get("family"), segment.get("kv_m3_h_bar")
      model = pdk_modules.get(family) if isinstance(family, str) else None
      behavior = model.behavior if model else None
      if (not isinstance(vid, str) or not vid.strip() or valve_counts[vid] != 1
          or valve.get("setting") != "kv_m3_h_bar" or type(kv) not in (int, float) or not math.isfinite(kv) or kv <= 0
          or not behavior or behavior.get("model") != "fixed-kv-liquid-v1"
          or behavior.get("reference_density_kg_m3") != 1000 or behavior.get("reference_pressure_kpa") != 100):
        invalid_valves.append(segment["id"])
        trust_unresolved.append({"rule": "FRC-VALVE-001", "domain": "FRC", "target": segment["id"],
                                 "reason": "invalid-valve-binding", "message": "Missing or ambiguous fixed-Kv valve."})
      else:
        valid_valved_pipes.add(segment["id"])
        manifest.record(f"valves[{valve['id']}].effective_kv", segment["kv_m3_h_bar"], unit="m3/h",
                        producer="input:synthetic-test-setting", upstream_digests=[pdk_digest, design_digest],
                        trust_level="self-reported")
        if strict_derived:
          trust_unresolved.append({"rule": "FRC-VALVE-001", "domain": "FRC", "target": valve["id"],
                                   "reason": "uncommissioned-valve", "message": "No field curve or measured setting."})
    if invalid_valves:
      # A changed resistance redistributes flow throughout a meshed network.
      hyd_sol = {"converged": False, "execution": "not-run", "nodes": {}, "pipes": {}, "pumps": {},
                 "dp_bottlenecks": [], "invalid_valves": invalid_valves}
    else:
      hyd_sol = solve_hydraulic_network(
        hyd_spec["nodes"], hyd_spec["pipes"], hyd_spec.get("pumps") or [], hyd_spec.get("fluid") or {},
      )
  else:
    hyd_sol = {"converged": False, "execution": "not-run", "nodes": {}, "pipes": {}, "pumps": {}, "dp_bottlenecks": []}
  if design_doc.get("racks") and not hyd_sol["converged"] and not hyd_sol.get("invalid_valves"):
    trust_unresolved.append({"domain": "FRC", "rule": "FRC-NETWORK-001", "target": "hydraulic_network",
                             "reason": "missing-hydraulic-network" if not hyd_sol["pipes"] else "hydraulic-nonconvergence",
                             "message": "A nonempty converged hydraulic network is required for rack supply."})
  for pid in hyd_sol.get("transition_pipes", []):
    (trust_unresolved if strict_derived else policy_warnings).append({
      "rule": "FRC-TRANSITION-001", "domain": "FRC", "target": pid, "reason": "transitional-friction-unqualified",
      "message": "Transition flow uses numerical pressure interpolation. Calibrated resistance is required for release.",
    })
  hyd_digest = canonical_digest(hyd_sol)
  manifest.upstream_digests["hydraulics"] = hyd_digest

  # 4. Solve electrical network (AC/DC power flow + IEC 60909 fault + GPU step droop)
  elec_spec = design_doc.get("electrical_network")
  synthesized_ac = isinstance(elec_spec, dict) and elec_spec.get("kind") == "ups-busway-radial"
  if synthesized_ac:
    from .feeder_trial import greenfield_feeders
    elec_spec = greenfield_feeders(elec_spec, design_doc["racks"], pdk_modules, pdk_refs)
  if isinstance(elec_spec, dict) and all(elec_spec.get(k) for k in ("buses", "sources", "branches", "loads")):
    elec_sol = solve_electrical_network(
      elec_spec.get("buses") or [],
      elec_spec.get("branches") or [],
      elec_spec.get("sources") or [],
      elec_spec.get("loads") or [],
    )
  else:
    elec_sol = {"converged": False, "execution": "not-run", "buses": {}, "branches": {}}
  if not elec_sol["converged"] and (elec_spec is not None or design_doc.get("racks")):
    trust_unresolved.append({"rule": "EEO-NETWORK-001", "domain": "EEO", "target": "electrical_network",
                             "reason": "electrical-nonconvergence" if elec_sol["buses"] else "missing-electrical-network",
                             "message": "No converged feeder solution."})
  for bid, branch in elec_sol["branches"].items():
    if branch["open"] or not elec_sol["converged"]:
      continue
    current, rating = branch["current_a"], branch["ampacity_a"]
    check = {"rule": "EEO-BRANCH-AMPACITY-001", "domain": "EEO", "target": bid,
             "observed": current, "unit": "A", "limit": rating}
    if rating is None:
      trust_unresolved.append({**check, "reason": "missing-or-invalid-ampacity",
                               "message": f"{bid} needs a positive finite rated current."})
    elif current > rating:
      trust_violations.append({**check, "reason": "branch-overload",
                               "message": f"{bid}: {current:.6f} A exceeds {rating} A."})
  if synthesized_ac and elec_sol["converged"]:
    elec_sol["derived_network"] = elec_spec
    for source, branch in zip(elec_spec["sources"], elec_spec["branches"], strict=True):
      amps = elec_sol["branches"][branch["id"]]["current_a"]
      output_kva = math.sqrt(3) * 0.4 * amps
      if output_kva > source["rated_kw"]:
        trust_violations.append({"rule": "EEO-UPS-CAPACITY-001", "domain": "EEO", "target": source["id"],
                                 "reason": "ups-overload", "observed": output_kva, "limit": source["rated_kw"],
                                 "message": "UPS terminal exceeds the selected unity-PF rating."})
  elec_digest = canonical_digest(elec_sol)
  manifest.upstream_digests["electrical"] = elec_digest

  # 5. Derive FRC liquid cooling inputs strictly from PDK + hydraulic solver
  rack_pdk = pdk_modules.get("rack")
  cdu_pdk = pdk_modules.get("cdu")
  site = design_doc.get("site_conditions") or {}
  tcs_supply_c = float(site.get("tcs_supply_c", 32.0))
  room_air_c = float(site.get("room_air_temp_c", 25.0))
  room_rh_pct = float(site.get("room_rh_pct", 55.0))
  elevation_m = float(site.get("elevation_m", 100.0))

  # Extract PDK-locked materials & thermal properties
  rack_spec_props = (rack_pdk.specification or {}).get("properties", {}) if rack_pdk else {}
  cdu_spec_props = (cdu_pdk.specification or {}).get("properties", {}) if cdu_pdk else {}
  # Resolve locked materials; explicit design-input overrides remain visible but
  # can never acquire pdk-locked trust. Strict mode only accepts the PDK/overlay.
  derived_metals = _resolve_locked_material(
    design_doc, field="pdk_wetted_metals", legacy_field="pdk_wetted_metals_override",
    pdk_value=rack_spec_props.get("wetted_metals"), default=["copper", "stainless_steel"],
    strict=strict_derived, manifest=manifest, design_digest=design_digest, pdk_digest=pdk_digest,
    violations=trust_violations, unresolved=trust_unresolved, policy_warnings=policy_warnings,
  )
  derived_elastomers = _resolve_locked_material(
    design_doc, field="pdk_elastomers", legacy_field="pdk_elastomers_override",
    pdk_value=rack_spec_props.get("elastomers"), default=["epdm"],
    strict=strict_derived, manifest=manifest, design_digest=design_digest, pdk_digest=pdk_digest,
    violations=trust_violations, unresolved=trust_unresolved, policy_warnings=policy_warnings,
  )
  fluid_kind = str((hyd_spec or {}).get("fluid", {}).get("kind", "pg25_water"))

  loop_id = "TCS-LOOP-1"
  explicit_overrides = design_doc.get("design_input_overrides") or {}
  if not isinstance(explicit_overrides, dict):
    explicit_overrides = {}
  for field_name, canonical, legacy, value in (
    ("wetted_metals", "pdk_wetted_metals", "pdk_wetted_metals_override", derived_metals),
    ("elastomers", "pdk_elastomers", "pdk_elastomers_override", derived_elastomers),
  ):
    is_override = canonical in explicit_overrides or legacy in design_doc
    pdk_material = rack_spec_props.get(field_name)
    has_pdk_material = isinstance(pdk_material, list) and bool(pdk_material) and all(
      isinstance(item, str) and item.strip() for item in pdk_material
    )
    trust_level = "pdk-locked" if has_pdk_material and not is_override else "self-reported"
    producer = "pdk:specification" if trust_level == "pdk-locked" else "design-input:compatibility-material"
    manifest.record(
      f"coolant_loops[{loop_id}].{field_name}", value, producer=producer,
      upstream_digests=[pdk_digest, design_digest] if trust_level != "pdk-locked" else [pdk_digest],
      trust_level=trust_level,
    )

  # Derive branch flows and pump NPSH from hydraulic solution
  racks_cfg = design_doc.get("racks") or []
  rack_supply = {}
  if not racks_cfg:
    trust_unresolved.append({"rule": "FRC-RACK-001", "reason": "missing-rack-inventory",
                             "target": "racks", "message": "No rack inventory."})
  fluid = (hyd_spec or {}).get("fluid") or {}
  cp = float(fluid.get("cp_kj_kg_k", 3.92))
  density = float(fluid.get("density_kg_m3", 1015.0)) / 1000
  coldplates_pumps = []
  branch_manifolds = []
  hotspot_devices = []
  energy_boundaries = []

  r_jc, r_jc_locked = _locked_pdk_scalar(
    rack_spec_props, "r_jc_k_w", 0.012, strict=strict_derived,
    unresolved=trust_unresolved, policy_warnings=policy_warnings,
  )
  r_tim, r_tim_locked = _locked_pdk_scalar(
    rack_spec_props, "r_tim_k_w", 0.005, strict=strict_derived,
    unresolved=trust_unresolved, policy_warnings=policy_warnings,
  )
  r_plate, r_plate_locked = _locked_pdk_scalar(
    rack_spec_props, "r_plate_k_w", 0.006, strict=strict_derived,
    unresolved=trust_unresolved, policy_warnings=policy_warnings,
  )
  tj_max_c, _ = _locked_pdk_scalar(
    rack_spec_props, "tj_max_c", 95.0, strict=strict_derived,
    unresolved=trust_unresolved, policy_warnings=policy_warnings,
  )

  # A prescribed head boundary has no pump inlet, rating or cavitation margin.
  nodes_hyd = hyd_sol.get("nodes") or {}
  pumps_cfg = (hyd_spec or {}).get("pumps") or []
  if hyd_sol["converged"] and racks_cfg and not pumps_cfg:
    (trust_unresolved if strict_derived else policy_warnings).append({
      "rule": "FRC-PUMP-BASIS-001", "target": "hydraulic_network", "reason": "missing-pump-model",
      "message": "Prescribed pressure boundaries cannot establish pump NPSH or a pump operating point.",
    })
  for pump in pumps_cfg if hyd_sol["converged"] else []:
    pump_id = pump["id"]
    suction = nodes_hyd[pump["from_node"]]["pressure_kpa_abs"]
    manifest.record(f"coldplates_and_pumps[{pump_id}].pump_suction_abs_kpa", suction, unit="kPa",
                    producer="solver:hydraulic", upstream_digests=[hyd_digest], trust_level="derived")
    if "pg" in fluid_kind.lower() and fluid.get("vapor_pressure_kpa") is None:
      trust_unresolved.append({"rule": "FRC-PUMP-BASIS-001", "target": pump_id, "reason": "missing-mixture-vapor-pressure",
                               "message": "PG vapor pressure at suction temperature is required."})
      continue
    coldplates_pumps.append({
      "id": pump_id, "pump_suction_abs_kpa": suction, "fluid_density_kg_m3": density * 1000,
      "pump_fluid_temp_c": pump.get("suction_temp_c"), "vapor_pressure_kpa": fluid.get("vapor_pressure_kpa"),
      "npsh_r_m": pump.get("npsh_required_m"), "npsh_margin_m": pump.get("npsh_margin_m"),
      "npsh_margin_ratio": pump.get("npsh_margin_ratio"),
    })

  segments = {p["id"]: p for p in (hyd_spec or {}).get("pipes", [])}
  terminal_ids = Counter(p.get("terminal_rack_id") for p in segments.values() if isinstance(p.get("terminal_rack_id"), str))
  pipe_rack_counts: dict[str, int] = {}
  for rk in racks_cfg:
    pid_key = str(rk.get("hydraulic_pipe_id") or "")
    if pid_key:
      pipe_rack_counts[pid_key] = pipe_rack_counts.get(pid_key, 0) + 1

  for rk in racks_cfg:
    rk_id = str(rk["id"])
    if any(type(rk.get(k)) not in (int, float) or not math.isfinite(rk[k]) for k in ("power_kw", "liquid_cooling_fraction")):
      trust_unresolved.append({"rule": "FRC-RACK-001", "reason": "missing-rack-duty", "target": rk_id,
                               "message": "Liquid fraction and rack power must be supplied."})
      continue
    q_it_kw = float(rk["power_kw"])
    liq_frac = float(rk["liquid_cooling_fraction"])
    q_liq_kw = q_it_kw * liq_frac
    q_air_kw = q_it_kw - q_liq_kw
    if strict_derived and rk.get("design_delta_t_k") is None:
      trust_unresolved.append({"rule": "FRC-RACK-001", "target": rk_id, "reason": "missing-design-temperature-rise",
                               "message": "A design temperature rise is required for the rack flow target."})
    demand_known = not strict_derived or all(x is not None for x in (
      rk.get("design_delta_t_k"), fluid.get("cp_kj_kg_k"), fluid.get("density_kg_m3"),
    ))
    design_dt_k = float(rk.get("design_delta_t_k", 12.0))
    if min(cp, density, design_dt_k, q_liq_kw) <= 0 or not 0 < liq_frac <= 1:
      raise ValueError(f"Invalid rack duty or fluid properties: {rk_id}")
    req_flow_lpm = q_liq_kw * 60 / (cp * design_dt_k * density) if demand_known else None
    pipe_id = rk.get("hydraulic_pipe_id")
    supply = {"pipe_id": pipe_id, "required_lpm": req_flow_lpm, "available_lpm": None,
              "delivered_lpm": None, "regulated_estimate_lpm": None, "outlet_temp_c": None, "model": "unresolved"}
    rack_supply[rk_id] = supply
    if not hyd_sol["converged"]:
      continue
    if not pipe_id or pipe_id not in hyd_sol["pipes"]:
      trust_unresolved.append({"rule": "FRC-RACK-PIPE-001", "domain": "FRC", "target": rk_id,
                               "reason": "unknown-hydraulic-pipe" if pipe_id else "missing-hydraulic-pipe-id",
                               "pipe_id": pipe_id, "message": f"{rk_id} cannot resolve hydraulic pipe {pipe_id!r}."})
      continue
    pipe = hyd_sol["pipes"][pipe_id]
    if pipe_rack_counts[pipe_id] != 1:
      supply["model"] = "unresolved-shared-path"
      trust_unresolved.append({"rule": "FRC-RACK-PIPE-001", "target": rk_id, "pipe_id": pipe_id,
                               "reason": "ambiguous-rack-flow", "message": "Shared pipe flow cannot resolve a terminal split."})
      continue
    available = max(0.0, pipe["flow_lpm"])
    supply["available_lpm"] = available
    if req_flow_lpm is not None and available < req_flow_lpm:
      trust_violations.append({"rule": "FRC-RACK-SUPPLY-001", "domain": "FRC", "target": pipe_id,
                               "reason": "insufficient-rack-flow", "rack_id": rk_id,
                               "observed": available, "limit": req_flow_lpm, "unit": "L/min",
                               "message": f"{pipe_id} cannot supply {rk_id} at the design temperature rise."})
    n_branches = rk.get("branch_count")
    n_isolated = rk.get("isolated_branches", 0)
    if type(n_branches) is not int or type(n_isolated) is not int or not 0 <= n_isolated < n_branches:
      trust_unresolved.append({"rule": "FRC-RACK-BRANCHES-001", "domain": "FRC", "target": rk_id,
                               "reason": "invalid-active-branches", "message": "Missing or invalid active branch count."})
      continue
    n_active = n_branches - n_isolated
    coupler = str(rk.get("coupler_family") or "").lower()
    flow_lpm = min(req_flow_lpm, available) if demand_known else None
    segment = segments[pipe_id]
    fixed_terminal = "terminal_rack_id" in segment
    if fixed_terminal and (segment.get("terminal_rack_id") != rk_id or terminal_ids[rk_id] != 1
                           or pipe_id in valid_valved_pipes or segment.get("roughness_mm") is None
                           or segment.get("k_minor") is None or segment["k_minor"] <= 0
                           or not pumps_cfg or not any(p["to_node"] == segment["from_node"] for p in segments.values())
                           or not any(p["from_node"] == segment["to_node"] for p in segments.values())):
      trust_unresolved.append({"rule": "FRC-RACK-PIPE-001", "target": rk_id, "pipe_id": pipe_id,
                               "reason": "invalid-terminal-binding", "message": "Expected a unique passive terminal between headers."})
      continue
    if coupler in COUPLER_LIMITS:
      limit = n_active * COUPLER_LIMITS[coupler]["max_flow_lpm"]
      if pipe_id in valid_valved_pipes or fixed_terminal:
        flow_lpm = available
        supply["model"] = "pressure-driven-fixed-resistance" if fixed_terminal else "pressure-driven-fixed-kv"
        supply["delivered_lpm"] = flow_lpm
        supply["mean_delivered_branch_flow_lpm"] = flow_lpm / n_active
        supply["individual_branch_flows_lpm"] = None
        if flow_lpm > limit:
          trust_violations.append({"rule": "FRC-COUPLER-FLOW-001", "domain": "FRC", "target": rk_id,
                                   "reason": "solved-flow-over-limit", "observed": flow_lpm, "limit": limit,
                                   "message": "Pressure-driven branch flow exceeds the active connector capacity."})
      else:
        flow_lpm = min(flow_lpm, limit) if demand_known else None
        supply["model"] = "ideal-regulator-screen-only"
        supply["regulated_estimate_lpm"] = flow_lpm
        (trust_unresolved if strict_derived else policy_warnings).append({
          "rule": "FRC-IDEAL-REGULATOR-001", "domain": "FRC", "target": rk_id, "reason": "missing-terminal-flow",
          "message": "Screening setpoint only. No solved terminal flow without valve data.",
        })
    endpoint_pressures = [nodes_hyd[pipe[key]]["pressure_kpa_abs"] for key in ("from_node", "to_node")]
    mf_id = f"{rk_id}-MANIFOLD"
    derived_br_flow = round(req_flow_lpm / n_active, 4) if demand_known else None
    if demand_known:
      manifest.record(f"branch_manifolds[{mf_id}].branch_flow_lpm", derived_br_flow, unit="L/min", producer="thermal:required-flow", upstream_digests=[hyd_digest, design_digest], trust_level="derived")
    branch_manifolds.append({
      "id": mf_id,
      "coupler_family": coupler,
      "mate_qualified": rk.get("mate_qualified", not strict_derived),
      "total_branches": n_branches,
      "isolated_branches": n_isolated,
      "liquid_heat_kw": round(q_liq_kw, 3),
      "cp_kj_kg_k": cp,
      "rho_kg_l": density,
      "delta_t_k": design_dt_k if demand_known else None,
      "available_lpm": available,
      "operating_pressure_kpa_g": round(max(endpoint_pressures) - float(fluid.get("atm_pressure_kpa", 101.325)), 2),
      **({"branch_flow_lpm": derived_br_flow} if demand_known else {}),
    })

    energy_boundaries.append({
      "id": f"{rk_id}-BAL",
      "frc_manifold_id": mf_id,
      "electrical_input_kw": round(q_it_kw, 3),
      "liquid_heat_kw": round(q_liq_kw, 3),
      "air_heat_kw": round(q_air_kw, 3),
      "exported_heat_kw": 0.0,
      "storage_rate_kw": 0.0,
      "tolerance_kw": 0.5,
    })

    gpu_id = f"{rk_id}-GPU"
    solved = supply["delivered_lpm"] is not None and flow_lpm > 0
    if strict_derived and any(x is None for x in (site.get("tcs_supply_c"), fluid.get("cp_kj_kg_k"), fluid.get("density_kg_m3"))):
      solved = False
    t_out_c = None
    if solved:
      t_out_c = round(tcs_supply_c + q_liq_kw * 60 / (flow_lpm * density * cp), 3)
      supply["outlet_temp_c"] = t_out_c
      coldplates_pumps.append({
        "id": rk_id, "plate_outlet_temp_c": t_out_c, "plate_abs_pressure_kpa": min(endpoint_pressures),
        "min_subcooling_k": rk.get("required_subcooling_k", None if strict_derived else 15.0),
        "pg_boiling_elevation_k": fluid.get("boiling_elevation_k", 0.0),
      })
      for field in (f"coldplates_and_pumps[{rk_id}].plate_outlet_temp_c", f"hotspot_devices[{gpu_id}].local_fluid_temp_c"):
        manifest.record(field, t_out_c, unit="degC", producer="solver:hydraulic+thermal",
                        upstream_digests=[hyd_digest, design_digest], trust_level="derived")
    for field_name, field_value, locked in (
      ("r_jc_k_w", r_jc, r_jc_locked),
      ("r_tim_k_w", r_tim, r_tim_locked),
      ("r_plate_k_w", r_plate, r_plate_locked),
    ):
      manifest.record(
        f"hotspot_devices[{gpu_id}].{field_name}", field_value, unit="K/W",
        producer="pdk:specification" if locked else "design-input:compatibility-default",
        upstream_digests=[pdk_digest] if locked else [design_digest],
        trust_level="pdk-locked" if locked else "self-reported",
      )

    pkg_w = rk.get("package_heat_w")
    if pkg_w is None:
      trust_unresolved.append({"rule": "TRC-LOAD-001", "reason": "missing-package-heat", "target": gpu_id,
                               "message": "No package heat for the junction temperature check."})
    if not solved or None in (r_jc, r_tim, r_plate, tj_max_c, pkg_w):
      continue
    hotspot_devices.append({
      "id": gpu_id,
      "kind": "silicon",
      "metric_kind": "r_theta_jc",
      "heat_load_w": pkg_w,
      "local_fluid_temp_c": t_out_c,
      "r_jc_k_w": r_jc,
      "r_tim_k_w": r_tim,
      "r_plate_k_w": r_plate,
      "tj_max_c": tj_max_c,
    })


  if strict_derived and racks_cfg:
    for key, source, fields in (
      ("hydraulic_network.fluid", fluid, ("kind", "cp_kj_kg_k", "density_kg_m3", "viscosity_pa_s", "atm_pressure_kpa")),
      ("site_conditions", site, ("tcs_supply_c", "room_air_temp_c", "room_rh_pct", "elevation_m", "it_inlet_air_c",
                                 "plume_recirculation_rise_c", "shi", "inlet_uncertainty_c", "ashrae_air_class",
                                 "ashrae_w_class", "fws_supply_c", "required_dew_margin_k")),
      ("site_conditions", site, ("filter_rating_um", "filter_rating_kind", "filter_beta_ratio", "microchannel_width_um")),
    ):
      absent = [k for k in fields if source.get(k) is None]
      if absent:
        trust_unresolved.append({"rule": "FRC-SITE-BASIS-001", "target": key, "reason": "missing-site-basis",
                                 "fields": absent, "message": "Screening assumptions do not establish project conditions."})

  def screen_option(source, name, fallback):
    return source.get(name, None if strict_derived else fallback)

  frc_input = {
    "schema_version": 1,
    "kind": "frc-liquid-cooling-input",
    "domain": "frc",
    "scope": scope,
    "baseline": baseline,
    "frame": frame,
    "complete": True,
    "coolant_loops": [
      {
        "id": loop_id,
        "fluid_kind": fluid_kind,
        "wetted_metals": derived_metals,
        "elastomers": derived_elastomers,
        "ph": screen_option(fluid, "ph", 8.8),
        "chloride_ppm": screen_option(fluid, "chloride_ppm", 4.5),
        "conductivity_us_cm": screen_option(fluid, "conductivity_us_cm", 1200.0),
        "pg_vol_pct": screen_option(fluid, "pg_vol_pct", 26.5),
        "reserve_alkalinity_ratio": screen_option(fluid, "reserve_alkalinity_ratio", 0.92),
        "filter_rating_um": screen_option(site, "filter_rating_um", 25),
        "filter_rating_kind": screen_option(site, "filter_rating_kind", "absolute"),
        "filter_beta_ratio": screen_option(site, "filter_beta_ratio", 1000.0),
        "microchannel_width_um": site.get("microchannel_width_um"),
      }
    ],
    "coldplates_and_pumps": coldplates_pumps,
    "branch_manifolds": branch_manifolds,
    "exposed_surfaces": [
      {
        "id": "TCS-SUPPLY-SURFACE",
        "surface_temp_c": tcs_supply_c,
        "room_air_temp_c": room_air_c,
        "room_rh_pct": room_rh_pct,
        "required_dew_margin_k": float(site.get("required_dew_margin_k", 2.0)),
      }
    ],
  }

  manifest_dict = manifest.to_dict()
  frc_result = frc_liquid_cooling_study(
    frc_input,
    derivation_manifest=manifest_dict,
    strict_derived=strict_derived,
  )

  # 6. Derive TRC inputs (with external CFD gate if ROM margin is tight)
  inlet_air_c = float(site.get("it_inlet_air_c", room_air_c))
  plume_rise_c = float(site.get("plume_recirculation_rise_c", 1.5))
  shi_val = float(site.get("shi", 0.12))
  rhi_val = round(1.0 - shi_val, 4)
  inlet_uncertainty_c = float(site.get("inlet_uncertainty_c", 1.0))

  zone_id = "HALL-ZONE-1"
  manifest.record(f"thermal_zones[{zone_id}].it_inlet_air_c", inlet_air_c, unit="degC", producer="solver:thermal-rom", upstream_digests=[design_digest], trust_level="derived")
  manifest.record(f"thermal_zones[{zone_id}].shi", shi_val, unit="1", producer="solver:thermal-rom", upstream_digests=[design_digest], trust_level="derived")
  manifest.record(f"thermal_zones[{zone_id}].rhi", rhi_val, unit="1", producer="solver:thermal-rom", upstream_digests=[design_digest], trust_level="derived")

  trc_input = {
    "schema_version": 1,
    "kind": "trc-thermal-envelope-input",
    "domain": "trc",
    "scope": scope,
    "baseline": baseline,
    "frame": frame,
    "complete": True,
    "hotspot_devices": hotspot_devices,
    "two_phase_plates": [],
    "thermal_zones": [
      {
        "id": zone_id,
        "ashrae_air_class": str(site.get("ashrae_air_class", "A1")),
        "ashrae_w_class": str(site.get("ashrae_w_class", "W32")),
        "elevation_m": elevation_m,
        "it_inlet_air_c": inlet_air_c,
        "plume_recirculation_rise_c": plume_rise_c,
        "fws_supply_c": float(site.get("fws_supply_c", 24.0)),
        "shi": shi_val,
        "rhi": rhi_val,
        "max_shi": 0.25,
        "inlet_uncertainty_c": inlet_uncertainty_c,
      }
    ],
    "energy_boundaries": energy_boundaries,
  }
  manifest_dict = manifest.to_dict()
  trc_result = trc_thermal_envelope_study(
    trc_input,
    frc_result,
    derivation_manifest=manifest_dict,
    strict_derived=strict_derived,
  )

  # 7. Optional sub-domain studies from design_doc if present (TSRC / EEO / SRC / Signoff)
  domain_results: dict[str, Any] = {
    "geometry_3d": {
      "status": "fail" if collisions_3d or geometry_failures else "indeterminate" if geometry_missing else "pass",
      "violations": geometry_failures,
      "unresolved": geometry_missing,
      "usd_source_digest": scene_digest,
      "rack_placements": placement_links,
      "primitive_count": len(primitives),
      "collisions": collisions_3d,
    },
    "rack_supply": rack_supply,
    "hydraulic_basis": (hyd_spec or {}).get("basis"),
    "hydraulic_network": hyd_sol,
    "electrical_network": elec_sol,
    "frc": frc_result,
    "trc": trc_result,
  }

  # EEO power integrity: only solver outputs or validated external attestations
  # may supply protected impedances. Legacy constants remain non-strict only.
  if isinstance(elec_spec, dict) and elec_sol.get("buses"):
    pi_buses = []
    pi_can_run = True
    for bid, b_res in elec_sol["buses"].items():
      base_v = float(b_res["base_kv"]) * 1000.0
      incident = [br for br in (elec_spec.get("branches") or []) if str(br.get("to_bus")) == str(bid)]
      branch = incident[0] if len(incident) == 1 else {}
      design_r = float(branch["r_ohm"]) if "r_ohm" in branch else None
      design_l = float(branch["l_h"]) if "l_h" in branch else None
      values: dict[str, float | None] = {}
      for field_name, unit, legacy_value in (
        ("v_nominal_v", "V", base_v),
        ("branch_resistance_ohm", "Ohm", design_r if design_r is not None else 0.002),
        ("branch_inductance_h", "H", design_l if design_l is not None else 1.0e-6),
      ):
        record_path = f"pi_buses[{bid}].{field_name}"
        attestation = attestations.get(record_path)
        if attestation is not None:
          check = review_attestation(record_path, unit, design_digest, attestation, base_dir)
          trust_violations.extend(check["violations"])
          trust_unresolved.extend(check["unresolved"])
          if check["status"] == "pass":
            record = DerivationRecord.from_dict(check["record"])
            manifest.records[record_path] = record
            value = record.value
          else:
            raw = attestation.get("value") if isinstance(attestation, dict) else None
            manifest.record(
              record_path, raw if type(raw) in (int, float) and math.isfinite(raw) else None, unit=unit,
              producer="external-solver:rejected-attestation", upstream_digests=[design_digest],
              trust_level="self-reported",
            )
            value = None
            pi_can_run = False
        elif field_name == "v_nominal_v":
          value = legacy_value
          manifest.record(
            record_path, value, unit=unit, producer="derived:voltage-unit-conversion",
            upstream_digests=[elec_digest, design_digest], trust_level="derived",
          )
        elif synthesized_ac and elec_sol["converged"]:
          # Zbus is formed exclusively from whole locked 50 Hz busway sections.
          value = b_res["thevenin_r_ohm"] if unit == "Ohm" else b_res["thevenin_x_ohm"] / (2 * math.pi * 50)
          manifest.record(record_path, value, unit=unit, producer="solver:ac-zbus-50hz",
                          upstream_digests=[pdk_digest, elec_digest, design_digest], trust_level="derived")
        elif strict_derived:
          value = None
          manifest.record(
            record_path, None, unit=unit, producer="unresolved:electrical-network",
            upstream_digests=[elec_digest, design_digest], trust_level="self-reported",
          )
          trust_unresolved.append({
            "reason": "MISSING-DERIVATION-CHAIN", "target": record_path,
            "message": (
              f"Electrical solver did not derive {field_name} for bus {bid}; "
              "provide a validated external solver attestation."
            ),
            "source": "electrical_network",
          })
          pi_can_run = False
        else:
          value = legacy_value
          manifest.record(
            record_path, value, unit=unit, producer="design-input:electrical-network",
            upstream_digests=[elec_digest, design_digest], trust_level="self-reported",
          )
          policy_warnings.append({
            "rule": "TRUST-COMPATIBILITY-INPUT-001", "domain": "TRUST", "target": record_path,
            "message": "Non-strict compatibility uses electrical network design input; it is not solver-derived evidence.",
          })
        values[field_name] = float(value) if type(value) in (int, float) else None
      if any(value is None for value in values.values()):
        pi_can_run = False
        continue
      pi_buses.append({
        "id": bid,
        "v_nominal_v": values["v_nominal_v"],
        "v_min_allowed_v": values["v_nominal_v"] * 0.90,
        "branch_resistance_ohm": values["branch_resistance_ohm"],
        "branch_inductance_h": values["branch_inductance_h"],
        "step_current_a": 120.0,
        "di_dt_a_per_s": 24000.0,
      })
    if pi_can_run and pi_buses:
      eeo_pi_input = {
        "schema_version": 1,
        "kind": "eeo-power-integrity-input",
        "domain": "eeo",
        "scope": scope,
        "baseline": baseline,
        "frame": frame,
        "complete": True,
        "pi_buses": pi_buses,
        "hvdc_800v_racks": [],
        "hpr_v2_shelves": [],
        "eol_bonding_grids": [],
      }
      manifest_dict = manifest.to_dict()
      domain_results["eeo_power_integrity"] = eeo_power_integrity_study(
        eeo_pi_input,
        derivation_manifest=manifest_dict,
        strict_derived=strict_derived,
      )
    else:
      domain_results["eeo_power_integrity"] = {
        "status": "indeterminate", "pi_buses": pi_buses, "violations": [],
        "unresolved": [],
      }

  # TSRC derived from PDK startup_s
  tsrc_design = design_doc.get("tsrc_design")
  if isinstance(tsrc_design, dict) and isinstance(tsrc_design.get("system"), dict) and isinstance(tsrc_design.get("procedures"), dict):
    import copy
    sys_doc = copy.deepcopy(tsrc_design["system"])
    proc_doc = copy.deepcopy(tsrc_design["procedures"])
    cdu_startup_s, cdu_startup_locked = _locked_pdk_scalar(
      cdu_spec_props, "startup_s", 15.0, strict=strict_derived,
      unresolved=trust_unresolved, policy_warnings=policy_warnings,
    )
    chiller_startup_s = screen_option(tsrc_design, "chiller_startup_s", 35.0)
    if not strict_derived:
      policy_warnings.append({
        "rule": "TRUST-COMPATIBILITY-INPUT-001", "domain": "TRUST", "target": "tsrc_design.chiller_startup_s",
        "message": "Chiller startup is a design input, not PDK-locked behavior.",
      })
    sequence_ready = True
    for nd in sys_doc.get("boot_nodes") or []:
      nid = str(nd["id"])
      is_cdu = "cdu" in nid.lower()
      st_val = cdu_startup_s if is_cdu else chiller_startup_s
      locked = is_cdu and cdu_startup_locked
      nd["startup_s"] = st_val
      record_path = f"boot_nodes[{nid}].startup_s"
      attestation = attestations.get(record_path)
      if attestation is not None:
        check = review_attestation(record_path, "s", design_digest, attestation, base_dir)
        trust_violations.extend(check["violations"])
        trust_unresolved.extend(check["unresolved"])
        if check["status"] == "pass":
          record = DerivationRecord.from_dict(check["record"])
          manifest.records[record_path] = record
          nd["startup_s"] = float(record.value)
        else:
          sequence_ready = False
          manifest.record(record_path, None, unit="s", producer="external-solver:rejected-attestation",
                          upstream_digests=[design_digest], trust_level="self-reported")
      else:
        if st_val is None:
          sequence_ready = False
          trust_unresolved.append({"rule": "TSRC-STARTUP-001", "target": nid, "reason": "missing-startup-time",
                                   "message": "No device startup evidence."})
        manifest.record(
          record_path, st_val, unit="s",
          producer="pdk:behavior" if locked else "design-input:tsrc",
          upstream_digests=[pdk_digest] if locked else [design_digest],
          trust_level="pdk-locked" if locked else "self-reported",
        )
    manifest_dict = manifest.to_dict()
    domain_results["tsrc"] = (
      tsrc_sequence_study(sys_doc, proc_doc, derivation_manifest=manifest_dict, strict_derived=strict_derived)
      if sequence_ready else {"status": "indeterminate", "execution": "not-run",
                              "reason": "startup-evidence-not-admitted"}
    )

  if isinstance(design_doc.get("grc_study"), dict):
    domain_results["grc"] = grc_routing_and_service_study(design_doc["grc_study"])

  # FRC(1D MOC) -> SRC FSI water-hammer thrust coupling
  moc_cfg = design_doc.get("moc_hotswap")
  moc_res: dict[str, Any] | None = None
  moc_digest: str | None = None
  if "moc_hotswap" in design_doc:
    moc_cfg = moc_cfg if isinstance(moc_cfg, dict) else {}
    target = "moc_hotswap"
    rule = "FRC-MOC-SURGE-001"
    diagnostics = []
    header_id = moc_cfg.get("header_pipe_id")
    matches = [p for p in (hyd_spec or {}).get("pipes", []) if header_id and p.get("id") == header_id]
    header = matches[0] if len(matches) == 1 else {}
    length, bore = header.get("length_m"), header.get("diameter_mm")

    def missing(reason, field):
      diagnostics.append({"rule": rule, "domain": "FRC", "target": target, "reason": reason,
                          "message": f"{target}: missing, conflicting or unsupported {field}."})

    def positive(x):
      return type(x) in (int, float) and math.isfinite(x) and x > 0

    if (not hyd_sol["converged"] or not header or header.get("closed") or not positive(length)
        or not positive(bore) or header_id not in hyd_sol["pipes"]
        or header.get("from_node") not in {n["id"] for n in (hyd_spec or {}).get("nodes", []) if n["kind"] == "reservoir"}
        or hyd_sol["pipes"][header_id]["flow_lpm"] <= 0
        or moc_cfg.get("header_length_m", length) != length or moc_cfg.get("header_dn_mm", bore) != bore):
      missing("missing-or-inconsistent-moc-header", "header_pipe_id")
    elif (not 2 <= 3.5 * length / 25 <= 18 or not 0.025 <= 0.038 * (bore / 200) ** 0.45 <= 0.075
          or not float(bore).is_integer()):
      missing("moc-header-out-of-range", "scaled reference hose")
    if type(moc_cfg.get("concurrency")) is not int or not 1 <= moc_cfg["concurrency"] <= 4:
      missing("invalid-moc-concurrency", "concurrency")
    if type(moc_cfg.get("dripless_uqd")) is not bool or type(moc_cfg.get("private_mode")) is not bool:
      missing("missing-moc-profile", "dripless_uqd/private_mode")
    if not positive(moc_cfg.get("tank_precharge_kpa")):
      missing("missing-moc-precharge", "tank_precharge_kpa")
    for key, upper in (("extract_valve_time_s", 1.2), ("insert_valve_time_s", 1.1)):
      if not positive(moc_cfg.get(key)) or not 0.015 <= moc_cfg[key] <= upper:
        missing("missing-or-invalid-moc-valve-time", key)
    if not diagnostics:
      roots = locked_package_roots(base_dir) if base_dir else {}
      if "datacenter" not in roots:
        raise ProjectError("MOC requires the project-locked datacenter solver.")
      from texsys_datacenter import moc_hotswap as solver

      if Path(solver.__file__).resolve() != roots["datacenter"] / "src/texsys_datacenter/moc_hotswap.py":
        raise ProjectError("MOC solver outside the project lock.")
      if moc_cfg.get("nominal_supply_pressure_kpa_g", solver.DEFAULT_RACK_GEOMETRY["cdu"]["nominal_supply_pressure_kpa_g"]) != solver.DEFAULT_RACK_GEOMETRY["cdu"]["nominal_supply_pressure_kpa_g"]:
        missing("inconsistent-moc-reference-pressure", "nominal_supply_pressure_kpa_g")
    if not diagnostics:
      moc_res = solver.run_hotswap_moc(
        concurrency=moc_cfg["concurrency"], dripless_uqd=moc_cfg["dripless_uqd"],
        tank_precharge_kpa=moc_cfg["tank_precharge_kpa"], header_length_m=length, header_dn_mm=int(bore),
        private_mode=moc_cfg["private_mode"], extract_valve_time_s=moc_cfg["extract_valve_time_s"],
        insert_valve_time_s=moc_cfg["insert_valve_time_s"],
      )
      moc_res["header"] = {"id": header_id, "length_m": length, "diameter_mm": bore}
      moc_digest = canonical_digest({"model": canonical_digest(solver.DEFAULT_RACK_GEOMETRY), "input": moc_cfg,
                                     "result": moc_res, "hydraulics": hyd_digest})
      manifest.upstream_digests["moc_hotswap"] = moc_digest
      if strict_derived:
        missing("uncalibrated-project-hotswap", "rack-specific tray map, precharge response and pressure ratings")
    failures = [] if moc_res is None else moc_res["failures"]
    domain_results["moc_hotswap"] = {
      **(moc_res or {}), "execution": "computed" if moc_res else "not-run",
      "status": "fail" if failures else "indeterminate" if diagnostics else "pass",
      "violations": [{"rule": rule, "domain": "FRC", "target": target, "message": str(f)} for f in failures],
      "unresolved": diagnostics,
    }

  src_doc = design_doc.get("src_study")
  if isinstance(src_doc, dict) or moc_res is not None:
    import copy

    src_doc = copy.deepcopy(src_doc) if isinstance(src_doc, dict) else {
      "schema_version": 1, "kind": "src-dynamics-piping-input", "domain": "src", "scope": scope,
      "baseline": baseline, "frame": frame, "complete": True,
      "water_hammer_events": [{"id": moc_cfg.get("event_id") or "TCS-HEADER-MOC-SURGE",
                               "support_dynamic_rating_kn": moc_cfg.get("support_dynamic_rating_kn"),
                               "elbow_factor": moc_cfg.get("elbow_factor")}],
    }
    bound = False
    for ev in src_doc.get("water_hammer_events") or []:
      if not isinstance(ev, dict) or not ev.get("derive_from_moc", "moc_hotswap" in design_doc):
        continue
      eid = str(ev.get("id") or "MOC-EVENT")
      # Never accept a reported surge or silently switch to a different model after a failed MOC run.
      for key in ("moc_peak_surge_kpa", "delta_v_m_s", "pipe_cross_area_m2"):
        ev.pop(key, None)
      if moc_res is None or moc_digest is None:
        continue
      if ev.get("header_pipe_id", header_id) != header_id or not positive(ev.get("elbow_factor")):
        trust_unresolved.append({"domain": "SRC", "target": eid, "reason": "missing-moc-support-binding",
                                 "message": "Supply the matching header and a justified change-of-direction factor."})
        continue
      bound = True
      surge = max(0.0, moc_res["max_pressure_kpa"] - moc_res["nominal_supply_pressure_kpa_g"])
      for key, value, unit in (("moc_peak_surge_kpa", surge, "kPa"), ("pipe_cross_area_m2", math.pi * (bore / 2000)**2, "m2")):
        ev[key] = value
        manifest.record(f"water_hammer_events[{eid}].{key}", value, unit=unit, producer="solver:1d-moc",
                        upstream_digests=[moc_digest, design_digest, hyd_digest], trust_level="derived")
    if moc_res is not None and not bound:
      trust_unresolved.append({"domain": "SRC", "target": "moc_hotswap", "reason": "no-derived-moc-support",
                               "message": "No support demand linked to the MOC run."})
    domain_results["src"] = src_dynamics_and_piping_study(
      src_doc, derivation_manifest=manifest.to_dict(), strict_derived=strict_derived,
    )
  if isinstance(design_doc.get("eeo_interconnect"), dict):
    ic = design_doc["eeo_interconnect"]
    domain_results["eeo_interconnect"] = eeo_interconnect_study(ic["catalog"], ic["topology"])
  if isinstance(design_doc.get("aidc_safety"), dict):
    domain_results["aidc_safety"] = aidc_safety_study(design_doc["aidc_safety"])
  if isinstance(design_doc.get("signoff_readiness"), dict):
    domain_results["signoff_readiness"] = signoff_readiness_study(
      design_doc["signoff_readiness"],
      derivation_manifest=manifest.to_dict(),
      strict_derived=strict_derived,
    )

  all_violations: list[dict[str, Any]] = list(trust_violations)
  all_unresolved: list[dict[str, Any]] = list(trust_unresolved)
  for col in collisions_3d:
    all_violations.append({
      "rule": "GRC-BVH-3D-CLASH",
      "domain": "GRC",
      "target": f"{col['prim_a']} <-> {col['prim_b']}",
      "message": f"3D {col['kind']}: clearance={col['clearance_mm']}mm, penetration={col['penetration_mm']}mm.",
    })
  for key, rep in domain_results.items():
    if isinstance(rep, dict):
      all_violations.extend(rep.get("violations") or [])
      all_unresolved.extend(rep.get("unresolved") or [])

  statuses = {
    rep.get("status", "pass")
    for rep in domain_results.values()
    if isinstance(rep, dict) and "status" in rep
  }
  overall = combine_statuses([*statuses, "fail" if all_violations else "indeterminate" if all_unresolved else "pass"])

  return {
    "schema_version": 1,
    "kind": "derived-6domain-verification",
    "status": overall,
    "strict_derived": strict_derived,
    "design_digest": design_digest,
    "derivation_manifest": manifest.to_dict(),
    "domain_results": domain_results,
    "violations": all_violations,
    "unresolved": all_unresolved,
    "policy_warnings": policy_warnings,
  }
