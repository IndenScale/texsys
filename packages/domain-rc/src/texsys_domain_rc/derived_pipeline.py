"""Single-entry SSOT derivation compiler & 6-domain strict verifier (anti-self-report)."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from texsys.derivation import DerivationManifest, external_solver_attestation_record
from texsys.evidence import canonical_digest
from texsys.pdk import load_pdk_module
from texsys.spatial_bvh import BvhIndex, CylinderSegmentPrimitive, ObbPrimitive, SweptPolygonPrimitive, extract_usd_primitives

from .aidc_safety_rc import aidc_safety_study
from .eeo_interconnect import eeo_interconnect_study
from .eeo_power_integrity import eeo_power_integrity_study
from .frc_liquid_cooling import frc_liquid_cooling_study
from .grc_extended import grc_routing_and_service_study
from .network_solvers import solve_electrical_network, solve_hydraulic_network
from .signoff_checks import signoff_readiness_study
from .src_dynamics_and_piping import src_dynamics_and_piping_study
from .trc_thermal_envelope import trc_thermal_envelope_study
from .tsrc_sequence import tsrc_sequence_study


def _resolve_pdk_path(raw_path: str, base_dir: Path | None) -> Path:
  """Resolve a PDK ref (local path, @package/slug, or packages/<pkg>/...) deterministically."""
  builtin_packages = Path(__file__).resolve().parents[3]

  if raw_path.startswith("@") and "/" in raw_path:
    pkg_name, remainder = raw_path[1:].split("/", 1)
    candidates: list[Path] = []
    if base_dir is not None:
      for pkg_root in (
        base_dir / ".texsys" / "packages" / pkg_name,
        base_dir / "packages" / pkg_name,
      ):
        candidates.append(pkg_root / "src" / "library" / "modules" / remainder)
        candidates.append(pkg_root / remainder)
    candidates.append(builtin_packages / pkg_name / "src" / "library" / "modules" / remainder)
    candidates.append(builtin_packages / pkg_name / remainder)
    for cand in candidates:
      if cand.is_dir():
        return cand.resolve()

  cand = Path(raw_path)
  if cand.is_absolute():
    return cand

  if base_dir is not None:
    rel_cand = (base_dir / cand).resolve()
    if rel_cand.exists():
      return rel_cand
    for parent in [base_dir, *base_dir.parents]:
      probe = (parent / cand).resolve()
      if probe.exists():
        return probe

  # Support portable packages/<pkg>/... refs even when project is outside the TexSys repo
  parts = cand.parts
  if len(parts) >= 2 and parts[0] == "packages":
    pkg_name = parts[1]
    sub_rel = Path(*parts[2:]) if len(parts) > 2 else Path()
    if base_dir is not None:
      locked_probe = (base_dir / ".texsys" / "packages" / pkg_name / sub_rel).resolve()
      if locked_probe.exists():
        return locked_probe
    builtin_probe = (builtin_packages / pkg_name / sub_rel).resolve()
    if builtin_probe.exists():
      return builtin_probe

  return cand


def _load_pdk_registry(
  pdk_refs: dict[str, str],
  *,
  pdk_overlays: dict[str, Path] | None = None,
  base_dir: Path | None = None,
) -> dict[str, Any]:
  """Load locked PDK modules, applying enterprise PDK overlays by module slug or role."""
  overlays = pdk_overlays or {}
  loaded: dict[str, Any] = {}
  for role, raw_path in sorted(pdk_refs.items()):
    slug = Path(raw_path).name
    if slug in overlays:
      mod_dir = overlays[slug]
    elif role in overlays:
      mod_dir = overlays[role]
    else:
      mod_dir = _resolve_pdk_path(raw_path, base_dir)
    loaded[role] = load_pdk_module(mod_dir)
  return loaded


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
    if not isinstance(attempted, dict) or not isinstance(attempted.get("value"), list) or not all(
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
      if isinstance(raw_value, list) and all(isinstance(item, str) and item.strip() for item in raw_value):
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
  return sorted(default)


def _locked_pdk_scalar(
  properties: dict[str, Any], field: str, default: float, *, strict: bool,
  unresolved: list[dict[str, Any]], policy_warnings: list[dict[str, Any]],
) -> tuple[float, bool]:
  value = properties.get(field)
  if type(value) in (int, float) and math.isfinite(float(value)):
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
  return default, False


def _build_primitives_from_design(design_doc: dict[str, Any], base_dir: Path | None = None) -> list[Any]:
  primitives: list[Any] = []
  usd_rel = design_doc.get("usd_scene")
  if isinstance(usd_rel, str) and usd_rel.strip() and base_dir is not None:
    usd_path = (base_dir / usd_rel).resolve()
    if usd_path.is_file():
      primitives.extend(extract_usd_primitives(usd_path))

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
  try:
    primitives = _build_primitives_from_design(design_doc, base_dir=base_dir)
  except ValueError as exc:
    if "BREP-PROVENANCE-MISMATCH" in str(exc):
      trust_violations.append({
        "rule": "BREP-PROVENANCE-MISMATCH",
        "domain": "TRUST",
        "target": str(design_doc.get("usd_scene") or "geometry_3d"),
        "message": str(exc),
      })
      primitives = []
    else:
      raise
  bvh = BvhIndex(primitives)
  collisions_3d = bvh.query_collisions(
    min_clearance_m=float(design_doc.get("min_3d_clearance_m", 0.0)),
    ignore_same_category={"pipe", "conduit", "service-envelope"},
  )
  geom_digest = canonical_digest(collisions_3d)
  manifest.upstream_digests["geometry_3d"] = geom_digest

  # 3. Solve hydraulic network (EPANET-style Newton + Colebrook-White)
  hyd_spec = design_doc.get("hydraulic_network")
  if isinstance(hyd_spec, dict):
    hyd_sol = solve_hydraulic_network(
      hyd_spec.get("nodes") or [],
      hyd_spec.get("pipes") or [],
      hyd_spec.get("pumps") or [],
      hyd_spec.get("fluid") or {},
    )
  else:
    hyd_sol = {"converged": True, "nodes": {}, "pipes": {}, "pumps": {}, "dp_bottlenecks": []}
  hyd_digest = canonical_digest(hyd_sol)
  manifest.upstream_digests["hydraulics"] = hyd_digest

  # 4. Solve electrical network (AC/DC power flow + IEC 60909 fault + GPU step droop)
  elec_spec = design_doc.get("electrical_network")
  if isinstance(elec_spec, dict):
    elec_sol = solve_electrical_network(
      elec_spec.get("buses") or [],
      elec_spec.get("branches") or [],
      elec_spec.get("sources") or [],
      elec_spec.get("loads") or [],
    )
  else:
    elec_sol = {"converged": True, "min_voltage_pu": 1.0, "max_fault_ik_ka": 0.0, "buses": {}, "branches": {}}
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

  # Compute pump suction & NPSH from hydraulic solution
  pumps_hyd = hyd_sol.get("pumps") or {}
  nodes_hyd = hyd_sol.get("nodes") or {}
  first_pump = next(iter(pumps_hyd.values()), None)
  npshr_m = float(first_pump["npsh_required_m"]) if first_pump else 3.0
  min_node_abs_kpa = min(
    (float(n.get("pressure_kpa_abs", 220.0)) for n in nodes_hyd.values()),
    default=float(site.get("pump_suction_abs_kpa", 220.0)),
  )

  pipe_rack_counts: dict[str, int] = {}
  for rk in racks_cfg:
    pid_key = str(rk.get("hydraulic_pipe_id") or "")
    if pid_key:
      pipe_rack_counts[pid_key] = pipe_rack_counts.get(pid_key, 0) + 1

  for rk in racks_cfg:
    rk_id = str(rk["id"])
    q_it_kw = float(rk.get("power_kw", 120.0))
    liq_frac = float(rk.get("liquid_cooling_fraction", 0.90))
    q_liq_kw = q_it_kw * liq_frac
    q_air_kw = q_it_kw - q_liq_kw
    design_dt_k = float(rk.get("design_delta_t_k", 12.0))
    req_flow_lpm = max(1.0, (q_liq_kw / (3.92 * design_dt_k)) * 60.0 / 1.015)

    pipe_id = rk.get("hydraulic_pipe_id")
    if pipe_id and pipe_id in (hyd_sol.get("pipes") or {}):
      avail_flow_lpm = max(0.1, float(hyd_sol["pipes"][pipe_id]["flow_lpm"]) / max(1, pipe_rack_counts.get(str(pipe_id), 1)))
      # Balancing valve throttles to design flow when header capacity is sufficient; starves if insufficient
      flow_lpm = min(req_flow_lpm, avail_flow_lpm)
    else:
      flow_lpm = req_flow_lpm

    m_dot_kg_s = (flow_lpm / 60.0) * 1.015
    dt_k = q_liq_kw / max(m_dot_kg_s * 3.92, 1e-6)
    t_out_c = round(tcs_supply_c + dt_k, 3)
    p_plate_abs = float(rk.get("local_abs_pressure_kpa", max(180.0, min_node_abs_kpa)))
    p_suc_abs = max(160.0, min_node_abs_kpa)

    manifest.record(f"coldplates_and_pumps[{rk_id}].plate_outlet_temp_c", t_out_c, unit="degC", producer="solver:hydraulic+thermal", upstream_digests=[hyd_digest, design_digest], trust_level="derived")
    manifest.record(f"coldplates_and_pumps[{rk_id}].pump_suction_abs_kpa", p_suc_abs, unit="kPa", producer="solver:hydraulic", upstream_digests=[hyd_digest], trust_level="derived")

    coldplates_pumps.append({
      "id": rk_id,
      "plate_outlet_temp_c": t_out_c,
      "plate_abs_pressure_kpa": p_plate_abs,
      "min_subcooling_k": float(rk.get("required_subcooling_k", 15.0)),
      "pg_boiling_elevation_k": 1.8 if "pg" in fluid_kind.lower() else 0.0,
      "pump_suction_abs_kpa": p_suc_abs,
      "pump_fluid_temp_c": tcs_supply_c,
      "fluid_density_kg_m3": 1015.0,
      "npsh_r_m": npshr_m,
      "npsh_margin_m": 1.5,
    })

    n_branches = int(rk.get("branch_count", 18))
    n_isolated = int(rk.get("isolated_branches", 0))
    n_active = max(1, n_branches - n_isolated)
    coupler = str(rk.get("coupler_family", "orv3-bmqc"))
    mf_id = f"{rk_id}-MANIFOLD"
    # Derived branch flow computed by _check_branch_couplers = (q_liq_kw / (cp * dt_k) / rho_kg_l) * 60 / n_active
    derived_br_flow = round(((q_liq_kw / (3.92 * dt_k)) / 1.015) * 60.0 / n_active, 4)
    manifest.record(f"branch_manifolds[{mf_id}].branch_flow_lpm", derived_br_flow, unit="L/min", producer="solver:hydraulic", upstream_digests=[hyd_digest, design_digest], trust_level="derived")
    branch_manifolds.append({
      "id": mf_id,
      "coupler_family": coupler,
      "mate_qualified": True,
      "total_branches": n_branches,
      "isolated_branches": n_isolated,
      "liquid_heat_kw": round(q_liq_kw, 3),
      "cp_kj_kg_k": 3.92,
      "rho_kg_l": 1.015,
      "delta_t_k": round(dt_k, 3),
      "operating_pressure_kpa_g": round(max(100.0, p_plate_abs - 101.325), 2),
      "branch_flow_lpm": derived_br_flow,
    })

    gpu_id = f"{rk_id}-GPU"
    pkg_w = float(rk.get("package_heat_w", 1400.0))
    manifest.record(f"hotspot_devices[{gpu_id}].local_fluid_temp_c", t_out_c, unit="degC", producer="solver:thermal", upstream_digests=[hyd_digest, design_digest], trust_level="derived")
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

  fluid_cfg = (hyd_spec or {}).get("fluid") or {}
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
        "ph": float(fluid_cfg.get("ph", 8.8)),
        "chloride_ppm": float(fluid_cfg.get("chloride_ppm", 4.5)),
        "conductivity_us_cm": float(fluid_cfg.get("conductivity_us_cm", 1200.0)),
        "pg_vol_pct": float(fluid_cfg.get("pg_vol_pct", 26.5)),
        "reserve_alkalinity_ratio": float(fluid_cfg.get("reserve_alkalinity_ratio", 0.92)),
        "filter_rating_um": int(site.get("filter_rating_um", 25)),
        "filter_rating_kind": "absolute",
        "filter_beta_ratio": float(site.get("filter_beta_ratio", 1000.0)),
        "max_allowed_filter_um": 50,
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
  cfd_attached = bool(external_solver_bundles and "openfoam-cfd" in external_solver_bundles)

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
        "cfd_surface_field_attached": cfd_attached,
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
      "status": "fail" if collisions_3d else "pass",
      "primitive_count": len(primitives),
      "collisions": collisions_3d,
    },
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
          attestation_document = attestation if isinstance(attestation, dict) else {}
          try:
            if not isinstance(attestation, dict):
              raise ValueError("External solver attestation must be an object.")
            record = external_solver_attestation_record(
              record_path, attestation.get("value"), attestation,
              expected_input_digest=design_digest, unit=unit, base_dir=base_dir,
            )
          except ValueError as error:
            trust_violations.append({
              "rule": "TRUST-EXTERNAL-ATTESTATION-001", "domain": "TRUST", "target": record_path,
              "message": str(error), "source": attestation_document.get("source"),
            })
            value = attestation_document.get("value")
            if type(value) not in (int, float):
              value = None
            manifest.record(
              record_path, value, unit=unit,
              producer="external-solver:rejected-attestation", upstream_digests=[design_digest],
              trust_level="self-reported",
            )
            value = None
            # A rejected attestation never supplies a protected impedance, even
            # when its unverified numeric value happens to look plausible.
            pi_can_run = False
          else:
            manifest.records[record_path] = record
            value = record.value
        elif field_name == "v_nominal_v":
          value = legacy_value
          manifest.record(
            record_path, value, unit=unit, producer="derived:voltage-unit-conversion",
            upstream_digests=[elec_digest, design_digest], trust_level="derived",
          )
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
    chiller_startup_s = float(tsrc_design.get("chiller_startup_s", 35.0))
    if not strict_derived:
      policy_warnings.append({
        "rule": "TRUST-COMPATIBILITY-INPUT-001", "domain": "TRUST", "target": "tsrc_design.chiller_startup_s",
        "message": "Chiller startup is a design input, not PDK-locked behavior.",
      })
    for nd in sys_doc.get("boot_nodes") or []:
      nid = str(nd["id"])
      is_cdu = "cdu" in nid.lower()
      st_val = cdu_startup_s if is_cdu else chiller_startup_s
      locked = is_cdu and cdu_startup_locked
      nd["startup_s"] = st_val
      record_path = f"boot_nodes[{nid}].startup_s"
      attestation = attestations.get(record_path)
      if attestation is not None:
        try:
          if not isinstance(attestation, dict):
            raise ValueError("External solver attestation must be an object.")
          record = external_solver_attestation_record(
            record_path, attestation.get("value"), attestation,
            expected_input_digest=design_digest, unit="s", base_dir=base_dir,
          )
        except ValueError as error:
          trust_violations.append({
            "rule": "TRUST-EXTERNAL-ATTESTATION-001", "domain": "TRUST", "target": record_path,
            "message": str(error), "source": attestation.get("source") if isinstance(attestation, dict) else None,
          })
          manifest.record(
            record_path, st_val, unit="s", producer="external-solver:rejected-attestation",
            upstream_digests=[design_digest], trust_level="self-reported",
          )
        else:
          manifest.records[record_path] = record
          st_val = float(record.value)
          nd["startup_s"] = st_val
      else:
        manifest.record(
          record_path, st_val, unit="s",
          producer="pdk:behavior" if locked else "design-input:tsrc",
          upstream_digests=[pdk_digest] if locked else [design_digest],
          trust_level="pdk-locked" if locked else "self-reported",
        )
    manifest_dict = manifest.to_dict()
    domain_results["tsrc"] = tsrc_sequence_study(
      sys_doc,
      proc_doc,
      derivation_manifest=manifest_dict,
      strict_derived=strict_derived,
    )

  if isinstance(design_doc.get("grc_study"), dict):
    domain_results["grc"] = grc_routing_and_service_study(design_doc["grc_study"])

  # FRC(1D MOC) -> SRC FSI water-hammer thrust coupling
  moc_cfg = design_doc.get("moc_hotswap")
  moc_res: dict[str, Any] | None = None
  moc_digest: str | None = None
  if isinstance(moc_cfg, dict):
    from texsys_datacenter.moc_hotswap import run_hotswap_moc

    moc_res = run_hotswap_moc(
      concurrency=int(moc_cfg.get("concurrency", 1)),
      dripless_uqd=bool(moc_cfg.get("dripless_uqd", True)),
      tank_precharge_kpa=float(moc_cfg.get("tank_precharge_kpa", 185.0)),
      header_length_m=float(moc_cfg["header_length_m"]) if moc_cfg.get("header_length_m") is not None else None,
      header_dn_mm=int(moc_cfg["header_dn_mm"]) if moc_cfg.get("header_dn_mm") is not None else None,
      private_mode=bool(moc_cfg.get("private_mode", False)),
    )
    moc_digest = canonical_digest(moc_res)
    manifest.upstream_digests["moc_hotswap"] = moc_digest
    domain_results["moc_hotswap"] = {
      "status": "pass" if moc_res["passed"] else "fail",
      **moc_res,
      "violations": [
        {"rule": "FRC-MOC-SURGE-001", "domain": "FRC", "target": "moc_hotswap", "message": str(f)}
        for f in (moc_res.get("failures") or [])
      ],
      "unresolved": [],
    }

  if isinstance(design_doc.get("src_study"), dict):
    import copy

    src_doc = copy.deepcopy(design_doc["src_study"])
    src_strict = False
    if moc_res is not None and moc_digest is not None:
      nominal_kpa = float((moc_cfg or {}).get("nominal_supply_pressure_kpa_g", 220.0))
      surge_kpa = round(max(0.0, float(moc_res["max_pressure_kpa"]) - nominal_kpa), 3)
      for ev in src_doc.get("water_hammer_events") or []:
        if isinstance(ev, dict) and ev.get("derive_from_moc", True):
          eid = str(ev.get("id") or "MOC-EVENT")
          ev["moc_peak_surge_kpa"] = surge_kpa
          manifest.record(
            f"water_hammer_events[{eid}].moc_peak_surge_kpa",
            surge_kpa,
            unit="kPa",
            producer="solver:1d-moc",
            upstream_digests=[moc_digest, design_digest],
            trust_level="derived",
          )
          src_strict = strict_derived
    manifest_dict = manifest.to_dict()
    domain_results["src"] = src_dynamics_and_piping_study(
      src_doc,
      derivation_manifest=manifest_dict if src_strict else None,
      strict_derived=src_strict,
    )
  elif moc_res is not None and moc_digest is not None and isinstance(moc_cfg, dict) and moc_cfg.get("support_dynamic_rating_kn") is not None:
    nominal_kpa = float(moc_cfg.get("nominal_supply_pressure_kpa_g", 220.0))
    surge_kpa = round(max(0.0, float(moc_res["max_pressure_kpa"]) - nominal_kpa), 3)
    dn_m = float(moc_cfg.get("header_dn_mm", 200)) / 1000.0
    area_m2 = round(math.pi * (0.5 * dn_m) ** 2, 6)
    eid = str(moc_cfg.get("event_id") or "TCS-HEADER-MOC-SURGE")
    manifest.record(
      f"water_hammer_events[{eid}].moc_peak_surge_kpa",
      surge_kpa,
      unit="kPa",
      producer="solver:1d-moc",
      upstream_digests=[moc_digest, design_digest],
      trust_level="derived",
    )
    src_auto = {
      "schema_version": 1,
      "kind": "src-dynamics-piping-input",
      "domain": "src",
      "scope": scope,
      "baseline": baseline,
      "frame": frame,
      "complete": True,
      "water_hammer_events": [
        {
          "id": eid,
          "moc_peak_surge_kpa": surge_kpa,
          "pipe_cross_area_m2": area_m2,
          "support_dynamic_rating_kn": float(moc_cfg["support_dynamic_rating_kn"]),
          "elbow_factor": float(moc_cfg.get("elbow_factor", 1.414)),
        }
      ],
    }
    manifest_dict = manifest.to_dict()
    domain_results["src"] = src_dynamics_and_piping_study(
      src_auto,
      derivation_manifest=manifest_dict,
      strict_derived=strict_derived,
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
  overall = "fail" if (all_violations or "fail" in statuses) else ("indeterminate" if (all_unresolved or "indeterminate" in statuses) else "pass")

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
