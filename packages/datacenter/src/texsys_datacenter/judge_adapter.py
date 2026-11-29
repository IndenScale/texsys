"""Datacenter / AIDC judge provider bridging derived 6-domain verification and 5D valuation."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from texsys.evidence import canonical_digest
from texsys.formal import _load_json
from texsys.overlays import OverlayBundle

from .valuation_aidc import (
  AIDC_WEIGHT_PROFILES,
  DEFAULT_AIDC_COST_QUOTA,
  evaluate_aidc_5d_valuation,
  parse_epw_weather,
)


def _get_compile_and_verify():
  try:
    from texsys_domain_rc.derived_pipeline import compile_and_verify_derived_design
    return compile_and_verify_derived_design
  except ModuleNotFoundError:
    import sys
    cand = Path(__file__).resolve().parents[3] / "domain-rc" / "src"
    if cand.is_dir() and str(cand) not in sys.path:
      sys.path.insert(0, str(cand))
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
    strict = mode == "strict-derived"
    source_metadata = dict(design_source or {})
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
    compile_and_verify_derived_design = _get_compile_and_verify()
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
    final_status = "fail" if active_violations else ("indeterminate" if unresolved else "pass")
    return {
      **res,
      "raw_status": raw_status,
      "status": final_status,
      "violations": active_violations,
      "waived_violations": waived_violations,
      "applied_rules": rules,
      "design_source": source_metadata,
      "policy_warnings": compatibility_warnings + list(res.get("policy_warnings") or []),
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
    max_dp = max((float(p.get("dp_kpa", 0.0)) for p in pipes), default=float(site.get("tcs_dp_kpa", 95.0)))
    elec_sol = domain_res.get("electrical_network") or {}
    buses = (elec_sol.get("buses") or {}).values()
    max_vdrop = max((float(b.get("v_drop_pct", 0.0)) for b in buses), default=1.1)

    ic = design_doc.get("interconnect_summary") or {}
    val_input = {
      "it_power_kw": it_kw,
      "liquid_cooling_fraction": avg_liq_frac,
      "total_racks": liq_racks + int(design_doc.get("air_rack_count", 0)),
      "liquid_racks": liq_racks,
      "air_racks": int(design_doc.get("air_rack_count", 0)),
      "tcs_supply_c": float(site.get("tcs_supply_c", 32.0)),
      "fws_supply_c": float(site.get("fws_supply_c", 22.0)),
      "tcs_dp_kpa": max_dp if max_dp > 0 else 95.0,
      "busway_vdrop_pct": max_vdrop if max_vdrop > 0 else 1.1,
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
    hard_gate = verification_result.get("status") == "pass"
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
    return val_res
