"""Three-tier asset contracts (Visual / Engineering Geometry & Tolerance / L0-L3 Simulation)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math
from pathlib import Path
from typing import Any

from pxr import Usd

from texsys.geometry import (
  BREP_ERR_PROVENANCE_MISMATCH,
  REPRESENTATION_ENGINEERING_BREP,
  REPRESENTATION_PROMO_MESH,
  VALID_STATUS4,
)
from texsys.pdk import PdkError, load_pdk_module
from texsys.usd_brep import ReferenceBrepBackend

VISUAL_PURPOSES = ("context", "callout", "walkthrough", "hero_render")
SIMULATION_TIERS = ("L0_planning", "L1_layout_code", "L2_coupled_system", "L3_continuum_fem")
VALID_EVIDENCE_STATES = frozenset({"known", "calibrated-reference", "assumed", "indeterminate"})


def _is_finite_number(value: Any) -> bool:
  return type(value) in (int, float) and math.isfinite(float(value))


@dataclass(frozen=True)
class VisualTierContract:
  """Contract metadata for visual/rendering USD scenes strictly isolated from engineering."""

  purpose_variants: tuple[str, ...]
  representation: str
  engineering_valid: bool
  source_path: Path


@dataclass(frozen=True)
class LayerThicknessSpec:
  """Physical thickness and fire/material properties for attached layers and fillers."""

  name: str
  role: str
  thickness_mm: float
  material: str
  combustible_class: str
  density_kg_m3: float | None = None


@dataclass(frozen=True)
class EngineeringGeometryContract:
  """Contract for B-rep geometry, datum frame, attached layers, and nominal tolerances."""

  representation: str
  envelope_m: tuple[float, float, float]
  datum_ref: str
  parts: tuple[dict[str, Any], ...]
  layers: tuple[LayerThicknessSpec, ...]
  tolerances: tuple[dict[str, Any], ...]
  source_path: Path | None = None


@dataclass(frozen=True)
class ToleranceContributor:
  """Single tolerance contributor in a 1D tolerance stack-up chain."""

  name: str
  nominal_mm: float
  plus_mm: float
  minus_mm: float
  category: str
  distribution: str = "normal"


@dataclass(frozen=True)
class ToleranceCompensation:
  """Adjustability or filler compensation mechanism absorbing accumulated tolerances."""

  mechanism: str
  plus_mm: float
  minus_mm: float


@dataclass(frozen=True)
class ToleranceChainSpec:
  """Complete tolerance stack-up chain with datum reference and compensation envelope."""

  chain_id: str
  description: str
  datum_ref: str
  contributors: tuple[ToleranceContributor, ...]
  compensation: ToleranceCompensation
  allowable_gap_min_mm: float | None = None
  allowable_gap_max_mm: float | None = None


@dataclass(frozen=True)
class SimulationTierContract:
  """Multi-fidelity simulation contract (L0-L3) including ancillaries and fire rating."""

  tiers: dict[str, dict[str, Any]]
  ancillaries: tuple[dict[str, Any], ...]
  fire_resistance: dict[str, Any]


def validate_visual_usd(path: Path) -> dict[str, Any]:
  """Validate a visual USD asset: 4 visualPurpose variants and explicit promo_mesh isolation."""
  target = path.expanduser().resolve()
  if not target.is_file():
    return {
      "status": "error",
      "representation": None,
      "engineering_valid": None,
      "variants": [],
      "issues": [f"Visual USD file not found: {path}"],
    }
  try:
    stage = Usd.Stage.Open(str(target))
  except Exception as exc:
    return {
      "status": "error",
      "representation": None,
      "engineering_valid": None,
      "variants": [],
      "issues": [f"Failed to open visual USD {path}: {exc}"],
    }
  root = stage.GetDefaultPrim()
  if not root or not root.IsValid():
    root = stage.GetPrimAtPath("/Module")
  if not root or not root.IsValid():
    root = stage.GetPrimAtPath("/World")
  if not root or not root.IsValid():
    return {
      "status": "error",
      "representation": None,
      "engineering_valid": None,
      "variants": [],
      "issues": ["Visual USD is missing a valid default/root prim."],
    }

  issues: list[str] = []
  rep = root.GetAttribute("texsys:representation").Get() if root.HasAttribute("texsys:representation") else None
  eng_valid = root.GetAttribute("texsys:engineeringValid").Get() if root.HasAttribute("texsys:engineeringValid") else None
  if rep != REPRESENTATION_PROMO_MESH:
    issues.append(f"Visual USD texsys:representation must be {REPRESENTATION_PROMO_MESH!r}, got {rep!r}.")
  if eng_valid is not False:
    issues.append(f"Visual USD texsys:engineeringValid must be False, got {eng_valid!r}.")

  vsets = root.GetVariantSets()
  variants: list[str] = []
  if not vsets.HasVariantSet("visualPurpose"):
    issues.append("Visual USD root prim is missing VariantSet 'visualPurpose'.")
  else:
    vs = vsets.GetVariantSet("visualPurpose")
    variants = list(vs.GetVariantNames())
    missing = [p for p in VISUAL_PURPOSES if p not in variants]
    if missing:
      issues.append(f"Visual USD VariantSet 'visualPurpose' missing required variants: {missing}.")

  return {
    "status": "pass" if not issues else "fail",
    "representation": rep,
    "engineering_valid": eng_valid,
    "variants": variants,
    "issues": issues,
  }


def validate_engineering_geometry(geom_json: dict[str, Any], usd_path: Path | None = None) -> dict[str, Any]:
  """Validate engineering geometry JSON and optional USD scene with strict B-rep provenance."""
  if not isinstance(geom_json, dict):
    return {
      "status": "error",
      "error_code": BREP_ERR_PROVENANCE_MISMATCH,
      "representation": None,
      "topology_valid": False,
      "issues": ["Engineering geometry payload must be a JSON object."],
    }
  rep = geom_json.get("representation")
  if rep == REPRESENTATION_PROMO_MESH:
    return {
      "status": "error",
      "error_code": BREP_ERR_PROVENANCE_MISMATCH,
      "representation": rep,
      "topology_valid": False,
      "issues": ["Promotional mesh (representation='promo_mesh') is forbidden on engineering geometry path."],
    }
  if rep != REPRESENTATION_ENGINEERING_BREP:
    return {
      "status": "indeterminate",
      "error_code": BREP_ERR_PROVENANCE_MISMATCH,
      "representation": rep,
      "topology_valid": False,
      "issues": [f"Expected representation='engineering_brep', got {rep!r}."],
    }

  issues: list[str] = []
  env = geom_json.get("envelope_m")
  if not isinstance(env, list) or len(env) != 3 or not all(_is_finite_number(x) and float(x) > 0 for x in env):
    issues.append("envelope_m must be a 3-element list of positive finite numbers.")

  datum = geom_json.get("datum_ref")
  if not isinstance(datum, str) or not datum.strip():
    issues.append("datum_ref must be a non-empty string.")

  parts = geom_json.get("parts")
  if not isinstance(parts, list) or not parts:
    issues.append("parts must be a non-empty list of engineering geometry solids.")
    parts = []

  layers = geom_json.get("layers")
  if not isinstance(layers, list):
    issues.append("layers must be a list (may be empty if no coatings/fillers).")
    layers = []

  layer_thickness_total_mm = 0.0
  for idx, layer in enumerate(layers):
    if not isinstance(layer, dict):
      issues.append(f"layers[{idx}] must be an object.")
      continue
    name = layer.get("name")
    role = layer.get("role")
    thk = layer.get("thickness_mm")
    mat = layer.get("material")
    comb = layer.get("combustible_class")
    if not all(isinstance(v, str) and v.strip() for v in (name, role, mat, comb)):
      issues.append(f"layers[{idx}] requires non-empty name, role, material, and combustible_class.")
    if not _is_finite_number(thk) or float(thk) <= 0.0:
      issues.append(f"layers[{idx}] thickness_mm must be positive and finite.")
    else:
      layer_thickness_total_mm += float(thk)

  backend = ReferenceBrepBackend()
  validated_solids = 0
  for idx, part in enumerate(parts):
    if not isinstance(part, dict):
      issues.append(f"parts[{idx}] must be an object.")
      continue
    pid = part.get("id")
    shape = part.get("shape", "box")
    if not isinstance(pid, str) or not pid.strip():
      issues.append(f"parts[{idx}] requires a non-empty id.")
      continue
    if shape == "box":
      origin = part.get("origin_m")
      size = part.get("size_m")
      if (
        not isinstance(origin, list)
        or not isinstance(size, list)
        or len(origin) != 3
        or len(size) != 3
        or not all(_is_finite_number(v) for v in origin + size)
      ):
        issues.append(f"parts[{idx}] ({pid}) box needs 3-element origin_m and size_m.")
        continue
      res = backend.create_box(
        pid,
        tuple(float(v) for v in origin),
        tuple(float(v) for v in size),
        representation=REPRESENTATION_ENGINEERING_BREP,
      )
      if res.status != "pass" or not res.topology_valid:
        issues.append(f"parts[{idx}] ({pid}) failed B-rep topology validation: {res.diagnostics}")
      else:
        validated_solids += 1
    elif shape == "cylinder":
      base_center = part.get("base_center_m")
      radius = part.get("radius_m")
      height = part.get("height_m")
      axis = part.get("axis", "Z")
      if (
        not isinstance(base_center, list)
        or len(base_center) != 3
        or not all(_is_finite_number(v) for v in (*base_center, radius, height))
      ):
        issues.append(f"parts[{idx}] ({pid}) cylinder needs base_center_m, radius_m, height_m.")
        continue
      res = backend.create_cylinder(
        pid,
        tuple(float(v) for v in base_center),
        float(radius),
        float(height),
        axis=str(axis),
        representation=REPRESENTATION_ENGINEERING_BREP,
      )
      if res.status != "pass" or not res.topology_valid:
        issues.append(f"parts[{idx}] ({pid}) failed B-rep topology validation: {res.diagnostics}")
      else:
        validated_solids += 1
    else:
      issues.append(f"parts[{idx}] ({pid}) has unsupported shape {shape!r}.")

  usd_rep: str | None = None
  if usd_path is not None:
    resolved = usd_path.expanduser().resolve()
    if not resolved.is_file():
      issues.append(f"Engineering geometry USD file not found: {usd_path}")
    else:
      try:
        stage = Usd.Stage.Open(str(resolved))
        root = stage.GetDefaultPrim()
        if not root or not root.IsValid():
          root = stage.GetPrimAtPath("/Module")
        if not root or not root.IsValid():
          issues.append("Engineering geometry USD missing root prim.")
        else:
          if root.HasAttribute("texsys:representation"):
            usd_rep = root.GetAttribute("texsys:representation").Get()
          if usd_rep != REPRESENTATION_ENGINEERING_BREP:
            issues.append(
              f"Engineering USD texsys:representation must be {REPRESENTATION_ENGINEERING_BREP!r}, got {usd_rep!r}."
            )
          geom_scope = stage.GetPrimAtPath(f"{root.GetPath()}/Geometry")
          if not geom_scope or not geom_scope.IsValid():
            issues.append("Engineering USD missing Geometry scope.")
      except Exception as exc:
        issues.append(f"Failed to open engineering USD {usd_path}: {exc}")

  status = "pass" if not issues and validated_solids > 0 else "fail"
  return {
    "status": status,
    "error_code": None if status == "pass" else "ENG-GEOMETRY-INVALID",
    "representation": rep,
    "usd_representation": usd_rep,
    "topology_valid": not issues and validated_solids > 0,
    "validated_solids": validated_solids,
    "layer_count": len(layers),
    "layer_thickness_total_mm": round(layer_thickness_total_mm, 3),
    "datum_ref": datum,
    "issues": issues,
  }


def _parse_tolerance_chain(raw: ToleranceChainSpec | dict[str, Any]) -> tuple[ToleranceChainSpec | None, str | None, str | None]:
  if isinstance(raw, ToleranceChainSpec):
    raw = asdict(raw)
    raw["contributors"] = list(raw["contributors"]) if isinstance(raw["contributors"], tuple) else raw["contributors"]
    for key in ("allowable_gap_min_mm", "allowable_gap_max_mm"):
      if raw[key] is None:
        del raw[key]
  if raw is None:
    return None, "indeterminate", "Tolerance chain missing."
  if not isinstance(raw, dict):
    return None, "error", "Tolerance chain must be a ToleranceChainSpec or dict."

  chain_id = raw.get("chain_id") or raw.get("id")
  description = raw.get("description", "")
  datum_ref = raw.get("datum_ref", "")
  raw_contribs = raw.get("contributors")
  raw_comp = raw.get("compensation")
  if not isinstance(chain_id, str) or not chain_id.strip():
    return None, "indeterminate", "Tolerance chain missing chain_id."
  if not isinstance(datum_ref, str) or not datum_ref.strip():
    return None, "indeterminate", f"{chain_id}: missing datum_ref."
  if raw_contribs is not None and not isinstance(raw_contribs, list):
    return None, "error", f"{chain_id}: contributors must be a list."
  if raw_comp is not None and not isinstance(raw_comp, dict):
    return None, "error", f"{chain_id}: compensation must be an object."
  if not raw_contribs:
    return None, "indeterminate", f"{chain_id}: missing tolerance contributors."
  if not isinstance(raw_comp, dict):
    return None, "indeterminate", f"{chain_id}: missing compensation specification."

  contribs: list[ToleranceContributor] = []
  for idx, item in enumerate(raw_contribs):
    if not isinstance(item, dict):
      return None, "error", f"{chain_id}: contributors[{idx}] must be an object."
    name = item.get("name")
    nom = item.get("nominal_mm")
    plus = item.get("plus_mm")
    minus = item.get("minus_mm")
    cat = item.get("category", "manufacturing")
    dist = item.get("distribution", "normal")
    if not isinstance(name, str) or not name.strip():
      return None, "error", f"{chain_id}: contributors[{idx}] missing name."
    if any(c.name == name for c in contribs):
      return None, "error", f"{chain_id}: duplicate contributor {name!r}."
    if any(v is None for v in (nom, plus, minus)):
      return None, "indeterminate", f"{chain_id}: contributor {name!r} missing nominal/plus/minus mm."
    if not all(_is_finite_number(v) for v in (nom, plus, minus)):
      return None, "error", f"{chain_id}: contributor {name!r} requires finite measurements."
    if float(plus) < 0.0 or float(minus) < 0.0:
      return None, "error", f"{chain_id}: contributor {name!r} plus_mm and minus_mm must be non-negative magnitudes."
    contribs.append(
      ToleranceContributor(
        name=name,
        nominal_mm=float(nom),
        plus_mm=float(plus),
        minus_mm=float(minus),
        category=str(cat),
        distribution=str(dist),
      )
    )

  mech = raw_comp.get("mechanism")
  c_plus = raw_comp.get("plus_mm")
  c_minus = raw_comp.get("minus_mm")
  if not isinstance(mech, str) or not mech.strip():
    return None, "indeterminate", f"{chain_id}: compensation missing mechanism."
  if c_plus is None or c_minus is None:
    return None, "indeterminate", f"{chain_id}: compensation missing plus_mm/minus_mm."
  if not (_is_finite_number(c_plus) and _is_finite_number(c_minus)):
    return None, "error", f"{chain_id}: compensation requires finite measurements."
  if float(c_plus) < 0.0 or float(c_minus) < 0.0:
    return None, "error", f"{chain_id}: compensation plus_mm/minus_mm must be non-negative."

  bounds = [raw[k] for k in ("allowable_gap_min_mm", "allowable_gap_max_mm") if k in raw]
  if any(bound is None for bound in bounds):
    return None, "indeterminate", f"{chain_id}: declared allowable gap bound missing."
  if not all(_is_finite_number(v) for v in bounds):
    return None, "error", f"{chain_id}: invalid allowable gap bounds."
  gap_max = raw.get("allowable_gap_max_mm")
  gap_min = raw.get("allowable_gap_min_mm", 0.0 if gap_max is not None else None)
  if gap_max is not None and gap_min > gap_max:
    return None, "error", f"{chain_id}: reversed allowable gap bounds."

  return (
    ToleranceChainSpec(
      chain_id=chain_id,
      description=str(description),
      datum_ref=datum_ref,
      contributors=tuple(contribs),
      compensation=ToleranceCompensation(
        mechanism=mech,
        plus_mm=float(c_plus),
        minus_mm=float(c_minus),
      ),
      allowable_gap_min_mm=float(gap_min) if gap_min is not None else None,
      allowable_gap_max_mm=float(gap_max) if gap_max is not None else None,
    ),
    None,
    None,
  )


def evaluate_tolerance_chain(chain: ToleranceChainSpec | dict[str, Any]) -> dict[str, Any]:
  """Evaluate worst-case and RSS tolerance stack-up against compensation mechanism limits."""
  chain_id = (chain.get("chain_id") or chain.get("id")) if isinstance(chain, dict) else getattr(chain, "chain_id", None)
  parsed, err_status, err_msg = _parse_tolerance_chain(chain)
  if parsed is None:
    return {
      "chain_id": chain_id,
      "status": err_status or "error",
      "reason": err_msg,
      "worst_case_closed": False,
      "rss_closed": False,
    }
  comp = parsed.compensation
  wc_plus = sum(c.plus_mm for c in parsed.contributors)
  wc_minus = sum(c.minus_mm for c in parsed.contributors)
  rss_plus = math.hypot(*(c.plus_mm for c in parsed.contributors))
  rss_minus = math.hypot(*(c.minus_mm for c in parsed.contributors))
  nominal_sum = sum(c.nominal_mm for c in parsed.contributors)
  low, high = nominal_sum - wc_minus, nominal_sum + wc_plus
  lower_margin = low - parsed.allowable_gap_min_mm if parsed.allowable_gap_min_mm is not None else None
  upper_margin = parsed.allowable_gap_max_mm - high if parsed.allowable_gap_max_mm is not None else None
  margins = [m for m in (lower_margin, upper_margin) if m is not None]
  if not all(math.isfinite(v) for v in (low, high, *margins)):
    return {"chain_id": chain_id, "status": "error", "reason": "Tolerance stack-up overflow.",
            "worst_case_closed": False, "rss_closed": False}

  margin_plus = comp.plus_mm - wc_plus
  margin_minus = comp.minus_mm - wc_minus
  wc_margin = min(margin_plus, margin_minus)
  rss_margin = min(comp.plus_mm - rss_plus, comp.minus_mm - rss_minus)

  wc_closed = wc_plus <= comp.plus_mm + 1e-9 and wc_minus <= comp.minus_mm + 1e-9
  rss_closed = rss_plus <= comp.plus_mm + 1e-9 and rss_minus <= comp.minus_mm + 1e-9

  gap_ok = all(m >= -1e-9 for m in margins)
  failures = []
  if not wc_closed:
    failures.append(f"Worst-case stackup (+{wc_plus:.6g}/-{wc_minus:.6g} mm) exceeds compensation "
                    f"(+{comp.plus_mm:.6g}/-{comp.minus_mm:.6g} mm).")
  if not gap_ok:
    failures.append(f"Gap [{low:.6g}, {high:.6g}] mm outside allowable gap "
                    f"[{parsed.allowable_gap_min_mm}, {parsed.allowable_gap_max_mm}] mm.")
  return {
    "chain_id": parsed.chain_id,
    "description": parsed.description,
    "datum_ref": parsed.datum_ref,
    "compensation_mechanism": comp.mechanism,
    "compensation_plus_mm": round(comp.plus_mm, 3),
    "compensation_minus_mm": round(comp.minus_mm, 3),
    "worst_case_plus_mm": round(wc_plus, 3),
    "worst_case_minus_mm": round(wc_minus, 3),
    "rss_plus_mm": round(rss_plus, 3),
    "rss_minus_mm": round(rss_minus, 3),
    "worst_case_margin_mm": round(wc_margin, 3),
    "rss_margin_mm": round(rss_margin, 3),
    "worst_case_closed": wc_closed,
    "rss_closed": rss_closed,
    "nominal_sum_mm": nominal_sum,
    "worst_case_interval_mm": [low, high],
    "compensation_margin_plus_mm": margin_plus,
    "compensation_margin_minus_mm": margin_minus,
    "gap_lower_margin_mm": lower_margin,
    "gap_upper_margin_mm": upper_margin,
    "gap_window_checked": bool(margins),
    "gap_window_ok": gap_ok if margins else None,
    "status": "fail" if failures else "pass",
    "reason": " ".join(failures) or None,
  }


def record_tolerance_assessment(
  chain: Any, owner: str, origin: str, rule: str, domain: str,
  reports: list[dict], violations: list[dict], unresolved: list[dict],
) -> None:
  """Preserve family checks independently of additional, instance-specific limits."""
  result = evaluate_tolerance_chain(chain)
  target = f"{owner}:{result.get('chain_id') or 'unspecified'}"
  reports.append({"id": target, "origin": origin, **result})
  if result["status"] == "pass":
    return
  finding = {"rule": rule, "domain": domain, "target": target, "message": result["reason"]}
  if result["status"] == "fail":
    violations.append(finding)
  else:
    reason = "invalid-tolerance-input" if result["status"] == "error" else "missing-tolerance-basis"
    unresolved.append({**finding, "reason": reason})


def validate_simulation_asset(sim_json: dict[str, Any]) -> dict[str, Any]:
  """Validate L0-L3 simulation tier declarations, ancillaries/fillers, and fire-resistance contracts."""
  if not isinstance(sim_json, dict):
    return {"status": "error", "issues": ["Simulation asset must be a JSON object."]}

  issues: list[str] = []
  tiers = sim_json.get("tiers")
  if not isinstance(tiers, dict):
    issues.append("Simulation asset missing 'tiers' dictionary.")
    tiers = {}

  tier_summary: dict[str, Any] = {}
  for tier_name in SIMULATION_TIERS:
    entry = tiers.get(tier_name)
    if not isinstance(entry, dict):
      issues.append(f"Missing required simulation tier: {tier_name}")
      continue
    st = entry.get("status")
    ev_state = entry.get("evidence_state")
    model = entry.get("model")
    assumptions = entry.get("assumptions")
    bounds = entry.get("validity_bounds")
    err_pct = entry.get("error_bound_pct")
    if st not in VALID_STATUS4:
      issues.append(f"{tier_name}.status must be in {sorted(VALID_STATUS4)}, got {st!r}.")
    if ev_state not in VALID_EVIDENCE_STATES:
      issues.append(f"{tier_name}.evidence_state must be in {sorted(VALID_EVIDENCE_STATES)}, got {ev_state!r}.")
    if not isinstance(model, str) or not model.strip():
      issues.append(f"{tier_name}.model must be a non-empty string.")
    if not isinstance(assumptions, list) or not assumptions:
      issues.append(f"{tier_name}.assumptions must be a non-empty list.")
    if not isinstance(bounds, dict):
      issues.append(f"{tier_name}.validity_bounds must be an object.")
    if err_pct is not None and (not _is_finite_number(err_pct) or float(err_pct) < 0.0):
      issues.append(f"{tier_name}.error_bound_pct must be None or a non-negative finite number.")
    if tier_name == "L3_continuum_fem" and st == "pass" and not entry.get("executed_solver"):
      issues.append("L3_continuum_fem cannot claim status='pass' without an executed_solver provenance.")
    tier_summary[tier_name] = {"status": st, "evidence_state": ev_state, "model": model}

  ancillaries = sim_json.get("ancillaries")
  if not isinstance(ancillaries, list) or not ancillaries:
    issues.append("Simulation asset must declare non-empty 'ancillaries' (fillers, coatings, fasteners, etc.).")
    ancillaries = []
  else:
    for idx, anc in enumerate(ancillaries):
      if not isinstance(anc, dict):
        issues.append(f"ancillaries[{idx}] must be an object.")
        continue
      if not all(isinstance(anc.get(k), str) and str(anc.get(k)).strip() for k in ("name", "role", "material")):
        issues.append(f"ancillaries[{idx}] requires non-empty name, role, and material.")
      if not isinstance(anc.get("physical_params"), dict) or not anc.get("physical_params"):
        issues.append(f"ancillaries[{idx}] requires non-empty physical_params.")

  fire = sim_json.get("fire_resistance")
  if not isinstance(fire, dict):
    issues.append("Simulation asset must declare 'fire_resistance' contract.")
    fire = {}
  else:
    rating = fire.get("rating_hours")
    comb = fire.get("combustible_class")
    std = fire.get("standard")
    if rating is not None and (not _is_finite_number(rating) or float(rating) < 0.0):
      issues.append("fire_resistance.rating_hours must be non-negative or null.")
    if not isinstance(comb, str) or not comb.strip():
      issues.append("fire_resistance.combustible_class must be non-empty.")
    if not isinstance(std, str) or not std.strip():
      issues.append("fire_resistance.standard must be non-empty.")

  return {
    "status": "pass" if not issues else "fail",
    "tiers": tier_summary,
    "ancillary_count": len(ancillaries),
    "fire_resistance": fire,
    "issues": issues,
  }


def inspect_three_tier_module(module_dir: Path) -> dict[str, Any]:
  """Load a PDK module and validate all three asset tiers (Visual / Engineering Geometry / Simulation)."""
  folder = module_dir.expanduser().resolve()
  try:
    mod = load_pdk_module(folder)
  except PdkError as exc:
    return {
      "module_dir": str(folder),
      "status": "error",
      "three_tier_complete": False,
      "issues": [str(exc)],
    }

  assets = mod.manifest.get("assets", {})
  geom_usd: Path | None = None
  for asset in assets.values():
    if asset.get("kind") == "geometry":
      geom_usd = (folder / asset["path"]).resolve()
      break

  issues: list[str] = []
  visual_res = (
    validate_visual_usd(mod.visual_path)
    if mod.visual_path is not None
    else {"status": "indeterminate", "issues": ["Missing 'visual' asset in module.toml."]}
  )
  if visual_res["status"] != "pass":
    issues.extend(visual_res.get("issues", []))

  geom_res = (
    validate_engineering_geometry(mod.engineering_geometry, geom_usd)
    if mod.engineering_geometry is not None
    else {"status": "indeterminate", "issues": ["Missing 'engineering-geometry' asset in module.toml."]}
  )
  if geom_res["status"] != "pass":
    issues.extend(geom_res.get("issues", []))

  sim_res = (
    validate_simulation_asset(mod.simulation)
    if mod.simulation is not None
    else {"status": "indeterminate", "issues": ["Missing 'simulation' asset in module.toml."]}
  )
  if sim_res["status"] != "pass":
    issues.extend(sim_res.get("issues", []))

  three_tier_complete = (
    visual_res["status"] == "pass"
    and geom_res["status"] == "pass"
    and sim_res["status"] == "pass"
  )
  if any(r["status"] == "error" for r in (visual_res, geom_res, sim_res)):
    overall = "error"
  elif any(r["status"] == "fail" for r in (visual_res, geom_res, sim_res)):
    overall = "fail"
  elif any(r["status"] == "indeterminate" for r in (visual_res, geom_res, sim_res)):
    overall = "indeterminate"
  else:
    overall = "pass"

  return {
    "name": mod.name,
    "version": mod.version,
    "entry": mod.entry,
    "module_dir": str(mod.module_dir),
    "status": overall,
    "three_tier_complete": three_tier_complete,
    "views": mod.views,
    "visual": visual_res,
    "engineering_geometry": geom_res,
    "simulation": sim_res,
    "fire_resistance": (mod.simulation or {}).get("fire_resistance"),
    "ancillaries": (mod.simulation or {}).get("ancillaries", []),
    "issues": issues,
  }
