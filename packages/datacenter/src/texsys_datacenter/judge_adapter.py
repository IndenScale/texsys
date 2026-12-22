"""Datacenter / AIDC judge provider bridging derived 6-domain verification and 5D valuation."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from texsys.evidence import canonical_digest
from texsys.formal import _load_json
from texsys.overlays import OverlayBundle
from texsys.locked_assets import locked_package_roots
from texsys.project import ProjectError, inspect_project
from texsys.status import combine_statuses

from .valuation_aidc import (
  AIDC_WEIGHT_PROFILES,
  DEFAULT_AIDC_COST_QUOTA,
  evaluate_aidc_5d_valuation,
  parse_epw_weather,
)


def _get_compile_and_verify(root: Path):
  if "domain-rc" not in locked_package_roots(root):
    raise ProjectError("JUDGE-PROVIDER-MISSING: domain-rc is not in the verified project closure.")
  from texsys_domain_rc.derived_pipeline import compile_and_verify_derived_design
  return compile_and_verify_derived_design


DEFAULT_AIDC_RULE_THRESHOLDS: dict[str, dict[str, Any]] = {
  "max_tcs_supply_c": {"value": 40.0, "direction": "max", "severity": "MANDATORY", "clause": "ASHRAE TC 9.9 / GB 50174"},
  "max_tcs_dp_kpa": {"value": 180.0, "direction": "max", "severity": "MANDATORY", "clause": "FRC-TCS-DP"},
  "max_busway_vdrop_pct": {"value": 2.5, "direction": "max", "severity": "MANDATORY", "clause": "GB 50174 §8.1"},
  "max_floor_load_kpa": {"value": 16.0, "direction": "max", "severity": "MANDATORY", "clause": "GB 50174 §6.3"},
  "min_3d_clearance_m": {"value": 0.0, "direction": "min", "severity": "MANDATORY", "clause": "GRC-BVH-3D"},
  "max_annual_pue": {"value": 1.35, "direction": "max", "severity": "RECOMMENDED", "clause": "AIDC-PUE-TARGET"},
  "min_copper_ratio": {"value": 0.0, "direction": "min", "severity": "RECOMMENDED", "clause": "EEO-COPPER-REACH"},
}


@dataclass(frozen=True)
class DesignDocumentSource:
  """Selected design input plus explicit authority/provenance metadata."""

  path: Path
  document: dict[str, Any]
  metadata: dict[str, Any]


class DatacenterJudgeProvider:
  """Domain judge adapter registered via DatacenterPackage.judge_provider()."""

  domain = "aidc"

  def base_rules(self) -> dict[str, dict[str, Any]]:
    return {k: dict(v) for k, v in DEFAULT_AIDC_RULE_THRESHOLDS.items()}

  def default_cost_quota(self) -> dict[str, Any]:
    return {**DEFAULT_AIDC_COST_QUOTA, "unit_prices": dict(DEFAULT_AIDC_COST_QUOTA["unit_prices"])}

  def preset_weight_profiles(self) -> dict[str, dict[str, float]]:
    return {k: dict(v) for k, v in AIDC_WEIGHT_PROFILES.items()}

  def find_design_document(self, root: Path, source_dir: str) -> DesignDocumentSource | None:
    """Select by explicit priority; intent is never relabeled as derived evidence."""
    src = root / source_dir
    candidates = (
      ("derived-design.json", 1, "derived-design"),
      ("aidc.design.json", 2, "derived-design"),
      ("aidc.intent.json", 3, "design-intent"),
    )
    present = [name for name, _, _ in candidates if (src / name).is_file()]
    for name, priority, source_kind in candidates:
      cand = src / name
      if not cand.is_file():
        continue
      if cand.is_symlink() or src.is_symlink() or not cand.resolve().is_relative_to(root.resolve()):
        raise ProjectError(f"Design input must be a regular project source: {name}")
      document = _load_json(cand.read_text(encoding="utf-8"))
      if not isinstance(document, dict):
        raise ValueError(f"Judge design input must be a JSON object: {cand}")
      authoritative = source_kind == "derived-design" and document.get("kind") == "aidc-derived-design"
      metadata = {
        "path": cand.relative_to(root).as_posix(),
        "filename": name,
        "priority": priority,
        "source_kind": source_kind,
        "authority": "authoritative-derived-input" if authoritative else "non-authoritative-design-input",
        "document_digest": canonical_digest(document),
        "selected_by_priority": True,
        "lower_priority_inputs_present": present[present.index(name) + 1:],
      }
      if source_kind == "design-intent":
        metadata["diagnostic"] = (
          "aidc.intent.json expresses design intent only; it is not derived physics evidence."
        )
      elif not authoritative:
        metadata["diagnostic"] = (
          f"{name} does not declare kind='aidc-derived-design'; strict derivation rejects it."
        )
      return DesignDocumentSource(cand, document, metadata)
    return None

  def assess_design_source(self, root: Path, design_doc: dict, metadata: dict) -> dict:
    """Re-select from project sources. A supplied authority flag is never sufficient."""
    project = inspect_project(root)
    source_dir = project.source if project else "src"
    selected = self.find_design_document(root, source_dir)
    target = selected.metadata["path"] if selected else source_dir
    digest = canonical_digest(design_doc)
    result = {"status": "pass", "design_digest": digest, "violations": [], "unresolved": []}
    required = {"path", "filename", "priority", "source_kind", "authority", "document_digest",
                "selected_by_priority", "lower_priority_inputs_present"}
    if not selected or not required <= metadata.keys():
      reason = "missing-source-metadata" if selected else "missing-design-source"
      result["status"] = "indeterminate"
      result["unresolved"].append({
        "rule": "JUDGE-SOURCE-AUTHORITY-001", "domain": "TRUST", "target": target, "reason": reason,
        "message": "The selected source or its identity evidence is missing.",
        "missing": sorted(required - metadata.keys()),
      })
    elif canonical_digest(metadata) != canonical_digest(selected.metadata) or digest != selected.metadata["document_digest"]:
      result["status"] = "fail"
      result["violations"].append({
        "rule": "JUDGE-SOURCE-AUTHORITY-001", "domain": "TRUST", "target": target, "reason": "source-mismatch",
        "message": "Submitted design or provenance differs from the current project selection.",
        "selected_digest": selected.metadata["document_digest"], "supplied_digest": digest,
        "mismatched_fields": sorted(k for k in metadata.keys() | selected.metadata.keys()
                                    if k not in metadata or k not in selected.metadata or
                                    canonical_digest(metadata[k]) != canonical_digest(selected.metadata[k])),
      })
    return result

  def verify(
    self,
    root: Path,
    design_doc: dict[str, Any],
    overlays: OverlayBundle,
    *,
    mode: str = "strict-derived",
    external_solver_bundles: dict[str, dict[str, Any]] | None = None,
    design_source: dict[str, Any] | None = None,
  ) -> dict[str, Any]:
    if mode not in {"fast", "full", "strict-derived"}:
      raise ProjectError(f"Unsupported AIDC verification mode: {mode!r}")
    strict = mode == "strict-derived"
    source_metadata = dict(design_source or {})
    if design_source is not None:
      identity = self.assess_design_source(root, design_doc, source_metadata)
      if identity["status"] != "pass":
        return {
          **identity, "schema_version": 1, "kind": "derived-6domain-verification",
          "strict_derived": strict, "raw_status": identity["status"], "derivation_manifest": None,
          "domain_results": {}, "design_source": source_metadata, "policy_warnings": [],
        }
    authoritative = source_metadata.get("authority") == "authoritative-derived-input"
    if design_source is None:
      authoritative = design_doc.get("kind") == "aidc-derived-design"
      source_metadata = {
        "source_kind": "derived-design" if authoritative else "unclassified-design-input",
        "authority": "authoritative-derived-input" if authoritative else "non-authoritative-design-input",
        "document_digest": canonical_digest(design_doc),
      }
    compatibility_warnings: list[dict[str, Any]] = []
    if strict and not authoritative:
      diagnostic = source_metadata.get("diagnostic", "No authoritative derived-design source chain.")
      return {
        "schema_version": 1,
        "kind": "derived-6domain-verification",
        "raw_status": "indeterminate",
        "status": "indeterminate",
        "strict_derived": True,
        "design_digest": source_metadata.get("document_digest", canonical_digest(design_doc)),
        "derivation_manifest": None,
        "domain_results": {},
        "violations": [],
        "unresolved": [{
          "reason": "MISSING-AUTHORITATIVE-DERIVED-SOURCE",
          "target": source_metadata.get("path", "design_document"),
          "message": diagnostic,
        }],
        "design_source": source_metadata,
        "policy_warnings": [{
          "rule": "JUDGE-SOURCE-AUTHORITY-001", "domain": "TRUST",
          "target": source_metadata.get("path", "design_document"), "message": diagnostic,
        }],
      }

    # Non-strict compatibility may normalize intent, but the report retains the
    # original source and labels the result as intent-derived rather than evidence.
    original_document_digest = canonical_digest(design_doc)
    if not authoritative:
      compatibility_warnings.append({
        "rule": "JUDGE-SOURCE-AUTHORITY-001", "domain": "TRUST",
        "target": source_metadata.get("path", "design_document"),
        "message": "Non-strict compatibility input is not authoritative derived evidence.",
      })
    if design_doc.get("kind") != "aidc-derived-design" and "liquid_rack_count" in design_doc and "racks" not in design_doc:
      n_liq = int(design_doc.get("liquid_rack_count", 16))
      p_kw = float(design_doc.get("rack_power_kw", 120.0))
      liq_frac = float(design_doc.get("liquid_cooling_fraction", 0.90))
      design_doc = {
        "schema_version": 1,
        "kind": "aidc-derived-design",
        "project_name": design_doc.get("project_name", root.name),
        "pdk_refs": design_doc.get("pdk", {}),
        "site_conditions": design_doc.get("site", {}),
        "racks": [
          {
            "id": f"RACK-{i + 1:03d}",
            "power_kw": p_kw,
            "liquid_cooling_fraction": liq_frac,
            "coupler_family": "orv3-bmqc",
            "branch_count": 18,
          }
          for i in range(n_liq)
        ],
        "obstacles": (design_doc.get("site") or {}).get("obstacles") or [],
        "placements": design_doc.get("placements") or [],
        "pipe_segments_3d": design_doc.get("pipe_segments_3d") or [],
        "hydraulic_network": design_doc.get("hydraulic_network"),
        "electrical_network": design_doc.get("electrical_network"),
      }

    rules = overlays.rule_thresholds or self.base_rules()
    if "min_3d_clearance_m" in rules and "min_3d_clearance_m" not in design_doc:
      design_doc = {**design_doc, "min_3d_clearance_m": float(rules["min_3d_clearance_m"]["value"])}

    source_metadata = {
      **source_metadata,
      "document_digest": original_document_digest,
      "normalized_document_digest": canonical_digest(design_doc),
      "compatibility_mode": "intent-normalized-legacy" if not authoritative else "authoritative-derived-input",
    }
    compile_and_verify_derived_design = _get_compile_and_verify(root)
    res = compile_and_verify_derived_design(
      design_doc,
      pdk_overlays=overlays.pdk_overlays,
      base_dir=root,
      external_solver_bundles=external_solver_bundles,
      strict_derived=strict,
    )

    # Apply enterprise threshold overrides & controlled waivers (preserving raw_status)
    violations = list(res.get("violations") or [])
    unresolved = list(res.get("unresolved") or [])
    extra_rule_warnings: list[dict[str, Any]] = []

    site = design_doc.get("site_conditions") or design_doc.get("site") or {}
    domain_res = res.get("domain_results") or {}
    hyd_pipes = ((domain_res.get("hydraulic_network") or {}).get("pipes") or {}).values()
    max_dp = max((float(p.get("dp_kpa", 0.0)) for p in hyd_pipes), default=None)
    elec_buses = ((domain_res.get("electrical_network") or {}).get("buses") or {}).values()
    max_vdrop = max((float(b.get("v_drop_pct", 0.0)) for b in elec_buses), default=None)

    threshold_observations: list[tuple[str, str, str, float | None, str]] = [
      ("max_tcs_supply_c", "TRC", "site_conditions.tcs_supply_c",
       float(site["tcs_supply_c"]) if "tcs_supply_c" in site else None, "degC"),
      ("max_floor_load_kpa", "SRC", "site_conditions.floor_load_kpa",
       float(site["floor_load_kpa"]) if "floor_load_kpa" in site else None, "kPa"),
      ("max_tcs_dp_kpa", "FRC", "hydraulic_network.max_dp_kpa", max_dp, "kPa"),
      ("max_busway_vdrop_pct", "EEO", "electrical_network.max_vdrop_pct", max_vdrop, "%"),
    ]
    for rule_key, domain_name, target_name, observed, unit in threshold_observations:
      if observed is None or rule_key not in rules:
        continue
      spec = rules[rule_key]
      limit = float(spec["value"])
      if observed > limit + 1e-9:
        severity = str(spec.get("severity") or "MANDATORY").upper()
        rule_id = f"RULE-PROFILE-{rule_key.upper()}"
        entry = {
          "rule": rule_id,
          "domain": domain_name,
          "target": target_name,
          "observed": round(observed, 4),
          "limit": round(limit, 4),
          "unit": unit,
          "severity": severity,
          "message": f"Enterprise rule {rule_key} exceeded: observed {observed:.3f} {unit} > limit {limit:.3f} {unit}.",
        }
        if severity == "MANDATORY":
          violations.append(entry)
        else:
          extra_rule_warnings.append(entry)

    waiver_map = {w["rule_id"]: w for w in overlays.waivers}
    active_violations = []
    waived_violations = []

    for v in violations:
      rid = str(v.get("rule") or "")
      if rid in waiver_map:
        waived_violations.append({**v, "waiver": waiver_map[rid]})
      else:
        active_violations.append(v)

    raw_status = res["status"]
    # A waiver is a review record. It cannot erase the solver's error, missing basis or physical breach.
    final_status = combine_statuses([raw_status, "fail" if violations else "pass",
                                     "indeterminate" if unresolved else "pass"])
    return {
      **res,
      "raw_status": raw_status,
      "status": final_status,
      "violations": active_violations,
      "waived_violations": waived_violations,
      "applied_rules": rules,
      "overlay_digest": overlays.digest(),
      "design_source": source_metadata,
      "policy_warnings": compatibility_warnings + extra_rule_warnings + list(res.get("policy_warnings") or []),
    }

  def valuate(
    self,
    root: Path,
    design_doc: dict[str, Any],
    verification_result: dict[str, Any],
    overlays: OverlayBundle,
    *,
    weather_epw: Path | None = None,
    climate_profile: str = "temperate",
  ) -> dict[str, Any]:
    source = verification_result.get("design_source") or {}
    stale = (source.get("document_digest") != canonical_digest(design_doc)
             or verification_result.get("design_digest") != source.get("normalized_document_digest")
             or verification_result.get("overlay_digest") != overlays.digest())
    if not stale and "path" in source:
      selected = {k: v for k, v in source.items() if k not in {"normalized_document_digest", "compatibility_mode"}}
      stale = self.assess_design_source(root, design_doc, selected)["status"] != "pass"
    if stale or verification_result.get("status") in {"indeterminate", "error"}:
      return {"hard_gate": False, "total_score_100": 0.0, "diagnostic_score_100": 0.0,
              "policy_warnings": [{"rule": "VALUATION-STALE-INPUT" if stale else "VALUATION-MISSING-BASIS",
                                   "target": "verification", "message": "No current verified design for valuation."}]}
    racks = design_doc.get("racks") or []
    if racks:
      it_kw = sum(float(r.get("power_kw", 120.0)) for r in racks)
      liq_racks = len(racks)
      avg_liq_frac = sum(float(r.get("liquid_cooling_fraction", 0.90)) for r in racks) / len(racks)
    else:
      liq_racks = int(design_doc.get("liquid_rack_count", 32))
      it_kw = liq_racks * float(design_doc.get("rack_power_kw", 120.0))
      avg_liq_frac = float(design_doc.get("liquid_cooling_fraction", 0.90))

    site = design_doc.get("site_conditions") or design_doc.get("site") or {}
    domain_res = verification_result.get("domain_results") or {}
    hyd_sol = domain_res.get("hydraulic_network") or {}
    pipes = (hyd_sol.get("pipes") or {}).values()
    elec_sol = domain_res.get("electrical_network") or {}
    if (not hyd_sol.get("converged") or not pipes or verification_result.get("unresolved")
        or not elec_sol.get("converged") or not elec_sol.get("buses")):
      return {"hard_gate": False, "total_score_100": 0.0, "diagnostic_score_100": 0.0,
              "policy_warnings": [{"rule": "VALUATION-MISSING-BASIS", "target": "verification",
                                   "message": "No valuation without the required physical evidence."}]}
    max_dp = max(float(p["dp_kpa"]) for p in pipes)
    max_vdrop = max(float(b["v_drop_pct"]) for b in elec_sol["buses"].values())

    ic = design_doc.get("interconnect_summary") or {}
    val_input = {
      "it_power_kw": it_kw,
      "liquid_cooling_fraction": avg_liq_frac,
      "total_racks": liq_racks + int(design_doc.get("air_rack_count", 0)),
      "liquid_racks": liq_racks,
      "air_racks": int(design_doc.get("air_rack_count", 0)),
      "tcs_supply_c": float(site.get("tcs_supply_c", 32.0)),
      "fws_supply_c": float(site.get("fws_supply_c", 22.0)),
      "tcs_dp_kpa": max_dp,
      "busway_vdrop_pct": max_vdrop,
      "floor_load_kpa": float(site.get("floor_load_kpa", 12.0)),
      "copper_links": int(ic.get("copper_links", liq_racks * 16)),
      "aoc_links": int(ic.get("aoc_links", 0)),
      "optical_links": int(ic.get("optical_links", 0)),
      "power_redundancy": str(design_doc.get("power_redundancy", "2N")),
      "cdu_redundancy": str(design_doc.get("cdu_redundancy", "N+1")),
      "prefabrication_ratio": float(design_doc.get("prefabrication_ratio", 0.55)),
      "second_source_coverage": float(design_doc.get("second_source_coverage", 0.80)),
      **{
        k: float(v["value"])
        for k, v in (overlays.rule_thresholds or {}).items()
        if k in {"max_tcs_supply_c", "max_tcs_dp_kpa", "max_busway_vdrop_pct", "max_floor_load_kpa"}
      },
    }

    weather_series = parse_epw_weather(weather_epw) if weather_epw is not None else None
    hard_gate = (verification_result.get("status") == verification_result.get("raw_status") == "pass"
                 and not verification_result.get("violations") and not verification_result.get("waived_violations"))
    val_res = evaluate_aidc_5d_valuation(
      val_input,
      hard_gate=hard_gate,
      violations=verification_result.get("violations") or [],
      weather_series=weather_series,
      climate_profile=str(site.get("climate_profile") or climate_profile),
      cost_quota=overlays.cost_quota,
      objective_weights=overlays.objective_weights,
    )

    # Check enterprise recommended rules (like max_annual_pue, min_copper_ratio)
    rules = overlays.rule_thresholds or {}
    extra_warnings: list[dict[str, Any]] = []
    if "max_annual_pue" in rules:
      ann_pue = float(val_res["dimensions"]["annual_energy_water"]["raw_metrics"]["annual_pue"])
      lim = float(rules["max_annual_pue"]["value"])
      if ann_pue > lim + 1e-9:
        extra_warnings.append({
          "rule": "AIDC-PUE-TARGET",
          "domain": "VALUATION",
          "target": "annual_pue",
          "severity": rules["max_annual_pue"].get("severity", "RECOMMENDED"),
          "message": f"8760h Annual PUE {ann_pue:.4f} > threshold {lim:.4f}.",
        })
    val_res["policy_warnings"] = extra_warnings
    val_res["derived_bom"] = self._derive_structured_bom(design_doc, overlays, val_input)
    return val_res

  def _derive_structured_bom(
    self,
    design_doc: dict[str, Any],
    overlays: OverlayBundle,
    val_input: dict[str, Any],
  ) -> list[dict[str, Any]]:
    """Derive itemized, provenance-backed BOM lines for downstream quota binding & costing."""
    import math

    pdk_refs = design_doc.get("pdk_refs") or {}
    pdk_overlays = overlays.pdk_overlays or {}

    def _pdk_meta(role: str, default_slug: str) -> tuple[str, str]:
      raw = str(pdk_refs.get(role) or "")
      ref_slug = Path(raw).name if raw else default_slug
      if ref_slug in pdk_overlays:
        return pdk_overlays[ref_slug].name, "novel_overlay"
      if role in pdk_overlays:
        return pdk_overlays[role].name, "novel_overlay"
      if raw and ("pdk-overlays" in raw or "novel" in ref_slug):
        return ref_slug, "novel_overlay"
      return ref_slug, "registry"

    it_kw = float(val_input["it_power_kw"])
    liq_frac = float(val_input["liquid_cooling_fraction"])
    liq_racks = int(val_input["liquid_racks"])
    air_racks = int(val_input["air_racks"])
    total_racks = int(val_input["total_racks"])
    rack_slug, rack_src = _pdk_meta("rack", "nvidia-gb300-nvl72-rack")
    cdu_slug, cdu_src = _pdk_meta("cdu", "vertiv-liebert-xdu1350-cdu")
    chiller_slug, chiller_src = _pdk_meta("chiller", "york-yz-600rt-chiller")
    tower_slug, tower_src = _pdk_meta("cooling_tower", "bac-fxv-1218-cooling-tower")
    ups_slug, ups_src = _pdk_meta("ups", "schneider-galaxy-vl-500kw-ups")
    genset_slug, genset_src = _pdk_meta("genset", "cummins-c2750d5-genset")
    busway_slug, busway_src = _pdk_meta("busway", "schneider-canalis-ktc1600-busway")

    placements = design_doc.get("placements") or []
    explicit_cdus = [p for p in placements if str(p.get("category") or "").lower() == "cdu"]
    cdu_rated_kw = float((design_doc.get("thermal") or {}).get("cdu_rated_kw", 1350.0))
    if cdu_slug in pdk_overlays or "cdu" in pdk_overlays:
      cdu_dir = pdk_overlays.get(cdu_slug) or pdk_overlays.get("cdu")
      if cdu_dir is not None and (cdu_dir / "assets" / "specification.json").is_file():
        spec = _load_json((cdu_dir / "assets" / "specification.json").read_text(encoding="utf-8"))
        cdu_rated_kw = float((spec.get("properties") or {}).get("rated_capacity_kw", cdu_rated_kw))
    cdu_count = len(explicit_cdus) if explicit_cdus else max(2, math.ceil((it_kw * liq_frac) / max(cdu_rated_kw, 1.0)) + 1)

    hyd_pipes = (design_doc.get("hydraulic_network") or {}).get("pipes") or []
    pipe_len_m = sum(float(p.get("length_m", 0.0)) for p in hyd_pipes)
    if pipe_len_m <= 0.0:
      for seg in design_doc.get("pipe_segments_3d") or []:
        p0 = seg.get("p0_m") or [0.0, 0.0, 0.0]
        p1 = seg.get("p1_m") or [0.0, 0.0, 0.0]
        pipe_len_m += math.sqrt(sum((float(a) - float(b)) ** 2 for a, b in zip(p0, p1)))
    if pipe_len_m <= 0.0:
      pipe_len_m = round(max(40.0, total_racks * 3.5), 2)

    busway_len_m = round(max(18.0, total_racks * 1.8), 2)
    pwr_factor = 2.0 if str(val_input.get("power_redundancy", "2N")) == "2N" else 1.25

    bom: list[dict[str, Any]] = [
      {
        "item_id": "BOM-RACK-LIQ",
        "category": "liquid_rack",
        "name": f"液冷高密算力机柜 ({rack_slug})",
        "pdk_slug": rack_slug,
        "pdk_source": rack_src,
        "quantity": liq_racks,
        "unit": "台",
        "rated_power_kw": round(it_kw / max(liq_racks, 1), 2),
        "source_locator": "derived-design.json#racks",
      },
      {
        "item_id": "BOM-CDU",
        "category": "cdu_unit",
        "name": f"液冷冷却分配单元 CDU ({cdu_slug})",
        "pdk_slug": cdu_slug,
        "pdk_source": cdu_src,
        "quantity": cdu_count,
        "unit": "台",
        "rated_power_kw": round(cdu_rated_kw, 2),
        "source_locator": "derived-design.json#placements[category=cdu]",
      },
      {
        "item_id": "BOM-CHILLER",
        "category": "chiller_plant",
        "name": f"磁悬浮变频冷水机组 ({chiller_slug})",
        "pdk_slug": chiller_slug,
        "pdk_source": chiller_src,
        "quantity": round(it_kw * 1.15, 2),
        "unit": "kW",
        "source_locator": "derived-design.json#racks(total_it_kw*1.15)",
      },
      {
        "item_id": "BOM-TOWER",
        "category": "cooling_tower",
        "name": f"闭式冷却塔 ({tower_slug})",
        "pdk_slug": tower_slug,
        "pdk_source": tower_src,
        "quantity": round(it_kw * 1.25, 2),
        "unit": "kW",
        "source_locator": "derived-design.json#racks(total_it_kw*1.25)",
      },
      {
        "item_id": "BOM-UPS",
        "category": "ups_system",
        "name": f"模块化 UPS / 直流供电系统 ({ups_slug})",
        "pdk_slug": ups_slug,
        "pdk_source": ups_src,
        "quantity": round(it_kw * pwr_factor, 2),
        "unit": "kW",
        "source_locator": "derived-design.json#electrical_network",
      },
      {
        "item_id": "BOM-GENSET",
        "category": "genset_backup",
        "name": f"备用柴油发电机组 ({genset_slug})",
        "pdk_slug": genset_slug,
        "pdk_source": genset_src,
        "quantity": round(it_kw * 1.35, 2),
        "unit": "kW",
        "source_locator": "derived-design.json#racks(total_it_kw*1.35)",
      },
      {
        "item_id": "BOM-PIPE-TCS",
        "category": "pipe_dn200",
        "name": "TCS 液冷环网主管道 (DN200/DN125)",
        "pdk_slug": "tcs-stainless-piping",
        "pdk_source": "registry",
        "quantity": round(pipe_len_m, 2),
        "unit": "m",
        "source_locator": "derived-design.json#hydraulic_network.pipes",
      },
      {
        "item_id": "BOM-BUSWAY",
        "category": "busway_distribution",
        "name": f"铜导体密集型母线槽 ({busway_slug})",
        "pdk_slug": busway_slug,
        "pdk_source": busway_src,
        "quantity": busway_len_m,
        "unit": "m",
        "source_locator": "derived-design.json#electrical_network.branches",
      },
    ]
    if air_racks > 0:
      bom.append({
        "item_id": "BOM-RACK-AIR",
        "category": "air_rack",
        "name": "风冷通用/网络机柜",
        "pdk_slug": "standard-air-rack",
        "pdk_source": "registry",
        "quantity": air_racks,
        "unit": "台",
        "source_locator": "derived-design.json#air_rack_count",
      })
    for key, cat, label in (
      ("copper_links", "copper_link", "高速铜缆直连 DAC"),
      ("aoc_links", "aoc_link", "有源光缆 AOC"),
      ("optical_links", "optical_link", "高速光模块/光纤链路"),
    ):
      qty = int(val_input.get(key, 0))
      if qty > 0:
        bom.append({
          "item_id": f"BOM-IC-{cat.upper()}",
          "category": cat,
          "name": label,
          "pdk_slug": cat,
          "pdk_source": "registry",
          "quantity": qty,
          "unit": "条",
          "source_locator": f"derived-design.json#interconnect_summary.{key}",
        })
    return bom
