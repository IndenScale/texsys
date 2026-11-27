"""Domain-neutral zero-code overlay slots: PDK overrides, monotonic rule profiles, cost quotas, and weights."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from texsys.evidence import canonical_digest
from texsys.formal import _load_json
from texsys.valuation import normalize_weights

OVERLAY_SCHEMA_VERSION = 1

DEFAULT_COST_QUOTA: dict[str, Any] = {
  "schema_version": 1,
  "kind": "cost-quota-profile",
  "currency": "CNY",
  "discount_rate": 0.08,
  "project_horizon_years": 10,
  "electricity_price_per_kwh": 0.65,
  "water_price_per_m3": 6.5,
  "installation_factor": 1.18,
  "civil_mep_overhead_rate": 0.12,
  "monthly_revenue_per_kw": 3200.0,
  "unit_prices": {},
}


class OverlayError(ValueError):
  """Raised when an overlay configuration is malformed or violates monotonic mandatory guards."""


@dataclass(frozen=True)
class OverlayBundle:
  pdk_overlays: dict[str, Path] = field(default_factory=dict)
  rule_thresholds: dict[str, dict[str, Any]] = field(default_factory=dict)
  waivers: tuple[dict[str, Any], ...] = ()
  cost_quota: dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_COST_QUOTA))
  objective_weights: dict[str, float] = field(default_factory=dict)
  weight_profile_name: str = "default"
  overlay_digests: dict[str, str] = field(default_factory=dict)

  def digest(self) -> str:
    return canonical_digest({
      "pdk_overlays": {k: str(v) for k, v in sorted(self.pdk_overlays.items())},
      "rule_thresholds": self.rule_thresholds,
      "waivers": list(self.waivers),
      "cost_quota": self.cost_quota,
      "objective_weights": self.objective_weights,
      "overlay_digests": self.overlay_digests,
    })


def merge_rule_profile(
  base_rules: dict[str, dict[str, Any]],
  overlay_profile: dict[str, Any],
) -> tuple[dict[str, dict[str, Any]], tuple[dict[str, Any], ...]]:
  """Merge an enterprise rule profile onto base rules with strict monotonic tightening on MANDATORY rules."""
  if not isinstance(overlay_profile, dict) or overlay_profile.get("schema_version") != 1:
    raise OverlayError("rule_profile must be a JSON object with schema_version=1.")

  merged: dict[str, dict[str, Any]] = {k: dict(v) for k, v in base_rules.items()}
  overrides = overlay_profile.get("thresholds") or {}
  if not isinstance(overrides, dict):
    raise OverlayError("rule_profile.thresholds must be an object.")

  for rule_key, raw_override in overrides.items():
    new_val = float(raw_override["value"] if isinstance(raw_override, dict) else raw_override)
    if rule_key not in merged:
      direction = str(raw_override.get("direction", "max")) if isinstance(raw_override, dict) else "max"
      severity = str(raw_override.get("severity", "RECOMMENDED")) if isinstance(raw_override, dict) else "RECOMMENDED"
      merged[rule_key] = {
        "value": new_val,
        "direction": direction,
        "severity": severity,
        "clause": str(raw_override.get("clause", "ENTERPRISE-OVERLAY")) if isinstance(raw_override, dict) else "ENTERPRISE-OVERLAY",
        "source": "enterprise-overlay",
      }
      continue

    base = merged[rule_key]
    base_val = float(base["value"])
    direction = str(base.get("direction", "max")).lower()
    severity = str(base.get("severity", "MANDATORY")).upper()

    is_relaxed = (direction == "min" and new_val < base_val - 1e-9) or (
      direction == "max" and new_val > base_val + 1e-9
    )
    if severity == "MANDATORY" and is_relaxed:
      raise OverlayError(
        f"OVERLAY-MANDATORY-RELAXATION: rule {rule_key!r} is MANDATORY ({direction}={base_val}) "
        f"and cannot be relaxed to {new_val} via rule_profile; use controlled waivers instead."
      )
    merged[rule_key] = {**base, "value": new_val, "source": "enterprise-overlay"}

  waivers_raw = overlay_profile.get("waivers") or []
  waivers: list[dict[str, Any]] = []
  for idx, w in enumerate(waivers_raw):
    if not isinstance(w, dict):
      raise OverlayError(f"rule_profile.waivers[{idx}] must be an object.")
    rule_id = str(w.get("rule_id") or "").strip()
    approver = str(w.get("approver") or "").strip()
    reason = str(w.get("reason") or "").strip()
    if not rule_id or not approver or not reason:
      raise OverlayError(
        f"rule_profile.waivers[{idx}] requires non-empty rule_id, approver, and reason."
      )
    waivers.append({"rule_id": rule_id, "approver": approver, "reason": reason, "scope": str(w.get("scope") or "all")})

  return merged, tuple(waivers)


def merge_cost_quota(
  overlay_cost: dict[str, Any] | None,
  *,
  base_cost_quota: dict[str, Any] | None = None,
) -> dict[str, Any]:
  """Overlay private enterprise cost quota onto a domain/default base cost quota."""
  base = base_cost_quota or DEFAULT_COST_QUOTA
  merged = {
    **DEFAULT_COST_QUOTA,
    **base,
    "unit_prices": dict(base.get("unit_prices") or {}),
  }
  if not overlay_cost:
    return merged
  if not isinstance(overlay_cost, dict) or overlay_cost.get("schema_version") != 1:
    raise OverlayError("cost_quota must be a JSON object with schema_version=1.")
  for key, val in overlay_cost.items():
    if key in {"schema_version", "kind", "unit_prices"} or val is None:
      continue
    merged[key] = val
  if isinstance(overlay_cost.get("unit_prices"), dict):
    for uk, uv in overlay_cost["unit_prices"].items():
      if float(uv) < 0.0:
        raise OverlayError(f"cost_quota.unit_prices[{uk!r}] must be non-negative.")
      merged["unit_prices"][str(uk)] = float(uv)
  return merged


def resolve_objective_weights(
  weights_arg: str | Path | dict[str, Any] | None,
  *,
  preset_profiles: dict[str, dict[str, float]] | None = None,
) -> tuple[str, dict[str, float]]:
  """Resolve preset weight profile name, JSON file path, or raw weight mapping."""
  presets = preset_profiles or {}
  if weights_arg is None:
    if presets:
      first_name = next(iter(presets))
      return first_name, dict(presets[first_name])
    return "default", {}
  if isinstance(weights_arg, dict):
    w_map = weights_arg.get("weights") if "weights" in weights_arg else weights_arg
    name = str(weights_arg.get("name") or "custom")
    return name, normalize_weights(w_map)
  raw_str = str(weights_arg).strip()
  if raw_str in presets:
    return raw_str, dict(presets[raw_str])
  path = Path(raw_str)
  if not path.is_file():
    raise OverlayError(f"Objective weights preset or file not found: {raw_str!r}")
  doc = _load_json(path.read_text(encoding="utf-8"))
  w_map = doc.get("weights") if isinstance(doc, dict) and "weights" in doc else doc
  name = str(doc.get("name") or path.stem) if isinstance(doc, dict) else path.stem
  return name, normalize_weights(w_map)


def load_overlay_bundle(
  *,
  base_rules: dict[str, dict[str, Any]] | None = None,
  base_cost_quota: dict[str, Any] | None = None,
  preset_weight_profiles: dict[str, dict[str, float]] | None = None,
  pdk_overlay_dir: Path | None = None,
  rule_profile_path: Path | None = None,
  cost_quota_path: Path | None = None,
  weights_spec: str | Path | dict[str, Any] | None = None,
) -> OverlayBundle:
  """Load and validate all four zero-code enterprise overlay slots."""
  digests: dict[str, str] = {}
  pdk_overlays: dict[str, Path] = {}
  if pdk_overlay_dir is not None:
    resolved = pdk_overlay_dir.expanduser().resolve()
    if not resolved.is_dir():
      raise OverlayError(f"PDK overlay directory not found: {pdk_overlay_dir}")
    if (resolved / "library" / "modules").is_dir():
      candidates = sorted((resolved / "library" / "modules").iterdir())
    elif (resolved / "src" / "library" / "modules").is_dir():
      candidates = sorted((resolved / "src" / "library" / "modules").iterdir())
    else:
      candidates = sorted(resolved.iterdir())
    for mod_dir in candidates:
      if mod_dir.is_dir() and (mod_dir / "module.toml").is_file():
        pdk_overlays[mod_dir.name] = mod_dir
    digests["pdk_overlay"] = canonical_digest({k: str(v.name) for k, v in sorted(pdk_overlays.items())})

  merged_rules = dict(base_rules or {})
  waivers: tuple[dict[str, Any], ...] = ()
  if rule_profile_path is not None:
    if not rule_profile_path.is_file():
      raise OverlayError(f"Rule profile file not found: {rule_profile_path}")
    rp_doc = _load_json(rule_profile_path.read_text(encoding="utf-8"))
    digests["rule_profile"] = canonical_digest(rp_doc)
    merged_rules, waivers = merge_rule_profile(merged_rules, rp_doc)

  cost_doc = None
  if cost_quota_path is not None:
    if not cost_quota_path.is_file():
      raise OverlayError(f"Cost quota file not found: {cost_quota_path}")
    cost_doc = _load_json(cost_quota_path.read_text(encoding="utf-8"))
    digests["cost_quota"] = canonical_digest(cost_doc)
  merged_cost = merge_cost_quota(cost_doc, base_cost_quota=base_cost_quota)

  weight_name, norm_weights = resolve_objective_weights(
    weights_spec,
    preset_profiles=preset_weight_profiles,
  )
  digests["objective_weights"] = canonical_digest({"name": weight_name, "weights": norm_weights})

  return OverlayBundle(
    pdk_overlays=pdk_overlays,
    rule_thresholds=merged_rules,
    waivers=waivers,
    cost_quota=merged_cost,
    objective_weights=norm_weights,
    weight_profile_name=weight_name,
    overlay_digests=digests,
  )
