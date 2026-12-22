"""Domain-neutral multi-objective valuation, constraint margin diagnostics, sensitivity gradients, and UNSAT core."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Callable

import numpy as np


@dataclass(frozen=True)
class ValuationDimension:
  name: str
  score_100: float
  raw_metrics: dict[str, Any]
  summary: str


@dataclass(frozen=True)
class ValuationReport:
  hard_gate: bool
  total_score_100: float
  diagnostic_score_100: float
  weights: dict[str, float]
  dimensions: dict[str, ValuationDimension]
  top_bottlenecks: tuple[dict[str, Any], ...]
  sensitivity_hints: tuple[dict[str, Any], ...]
  unsat_core: dict[str, Any]

  def as_dict(self) -> dict[str, Any]:
    return {
      "hard_gate": self.hard_gate,
      "total_score_100": round(self.total_score_100, 3),
      "diagnostic_score_100": round(self.diagnostic_score_100, 3),
      "weights": dict(self.weights),
      "dimensions": {
        k: {
          "score_100": round(v.score_100, 3),
          "raw_metrics": dict(v.raw_metrics),
          "summary": v.summary,
        }
        for k, v in self.dimensions.items()
      },
      "top_bottlenecks": list(self.top_bottlenecks),
      "sensitivity_hints": list(self.sensitivity_hints),
      "unsat_core": dict(self.unsat_core),
    }


def normalize_weights(weights: dict[str, float], required_keys: tuple[str, ...] | None = None) -> dict[str, float]:
  """Validate non-negative weights and normalize them to sum to 1.0."""
  if not isinstance(weights, dict) or not weights:
    raise ValueError("Objective weights must be a non-empty mapping.")
  clean: dict[str, float] = {}
  for k, v in weights.items():
    if type(v) not in (int, float) or not math.isfinite(float(v)) or float(v) < 0.0:
      raise ValueError(f"Weight {k!r} must be a finite non-negative number, got {v!r}.")
    clean[str(k)] = float(v)
  if required_keys:
    missing = [k for k in required_keys if k not in clean]
    if missing:
      raise ValueError(f"Missing required objective weight keys: {missing}")
  total = sum(clean.values())
  if total <= 1e-12:
    raise ValueError("Sum of objective weights must be > 0.")
  return {k: v / total for k, v in clean.items()}


def evaluate_multi_objective(
  dimensions: list[ValuationDimension] | tuple[ValuationDimension, ...],
  weights: dict[str, float],
  *,
  hard_gate: bool,
  top_bottlenecks: tuple[dict[str, Any], ...] = (),
  sensitivity_hints: tuple[dict[str, Any], ...] = (),
  unsat_core: dict[str, Any] | None = None,
) -> ValuationReport:
  """Lexicographically combine hard gate with weighted quality score across dimensions."""
  dim_map = {d.name: d for d in dimensions}
  norm_w = normalize_weights(weights, tuple(dim_map.keys()))
  diag_score = sum(norm_w[name] * max(0.0, min(100.0, dim.score_100)) for name, dim in dim_map.items())
  total_score = diag_score if hard_gate else 0.0
  return ValuationReport(
    hard_gate=hard_gate,
    total_score_100=total_score,
    diagnostic_score_100=diag_score,
    weights=norm_w,
    dimensions=dim_map,
    top_bottlenecks=top_bottlenecks,
    sensitivity_hints=sensitivity_hints,
    unsat_core=unsat_core or {"conflict_count": 0, "rules": [], "coupled_variables": [], "minimal_relaxation_hints": []},
  )


def rank_constraint_margins(margins: list[dict[str, Any]]) -> tuple[dict[str, Any], ...]:
  """Sort constraints from tightest/violated margin to healthiest margin."""
  normalized: list[dict[str, Any]] = []
  for item in margins:
    val = float(item["observed"])
    lim = float(item["limit"])
    kind = str(item.get("kind", "upper"))  # "upper" (observed <= limit) | "lower" (observed >= limit)
    denom = max(abs(lim), 1e-9)
    if kind == "lower":
      margin_pct = ((val - lim) / denom) * 100.0
    else:
      margin_pct = ((lim - val) / denom) * 100.0
    normalized.append({
      "constraint_id": str(item["constraint_id"]),
      "domain": str(item.get("domain", "")),
      "observed": round(val, 4),
      "limit": round(lim, 4),
      "unit": str(item.get("unit", "")),
      "kind": kind,
      "margin_pct": round(margin_pct, 3),
      "status": "FAIL" if margin_pct < -1e-9 else ("TIGHT" if margin_pct < 5.0 else "OK"),
    })
  normalized.sort(key=lambda x: x["margin_pct"])
  return tuple(normalized)


def compute_margin_and_sensitivity(
  design_vars: dict[str, float],
  eval_fn: Callable[[dict[str, float]], dict[str, Any]],
  perturbation_specs: dict[str, tuple[float, float]] | None = None,
  *,
  n_robust_samples: int = 24,
  seed: int = 20261127,
) -> dict[str, Any]:
  """Compute baseline margins, finite-difference sensitivity gradients, and deterministic corner robustness.

  eval_fn(vars) must return:
    {
      "passed": bool,
      "score": float,
      "margins": list[dict] (each with constraint_id, observed, limit, kind, unit, domain)
    }
  """
  base_res = eval_fn(dict(design_vars))
  base_score = float(base_res.get("score", 0.0))
  ranked_margins = rank_constraint_margins(base_res.get("margins") or [])
  worst_margin_pct = ranked_margins[0]["margin_pct"] if ranked_margins else 100.0

  # Finite-difference sensitivity hints for Model + Harness guidance
  hints: list[dict[str, Any]] = []
  for var_name, base_val in sorted(design_vars.items()):
    step = max(1e-3, abs(base_val) * 0.05)
    perturbed = dict(design_vars)
    perturbed[var_name] = base_val + step
    pert_res = eval_fn(perturbed)
    pert_score = float(pert_res.get("score", 0.0))
    pert_margins = rank_constraint_margins(pert_res.get("margins") or [])
    pert_worst = pert_margins[0]["margin_pct"] if pert_margins else 100.0
    d_score = (pert_score - base_score) / step
    d_margin = (pert_worst - worst_margin_pct) / step
    direction = "increase" if (d_score > 1e-6 or d_margin > 1e-6) else ("decrease" if (d_score < -1e-6 or d_margin < -1e-6) else "neutral")
    hints.append({
      "variable": var_name,
      "current_value": round(base_val, 4),
      "step_tested": round(step, 4),
      "score_sensitivity": round(d_score, 4),
      "worst_margin_sensitivity": round(d_margin, 4),
      "recommended_direction": direction,
    })
  hints.sort(key=lambda h: abs(h["score_sensitivity"]) + abs(h["worst_margin_sensitivity"]), reverse=True)

  # Deterministic Latin-Hypercube style corner robustness sampling
  robust_passed = 0
  worst_corner_margin = worst_margin_pct
  specs = perturbation_specs or {k: (-0.05 * max(1.0, abs(v)), 0.05 * max(1.0, abs(v))) for k, v in design_vars.items()}
  if specs and n_robust_samples > 0:
    rng = np.random.default_rng(seed)
    keys = sorted(specs.keys())
    k_dim = len(keys)
    # Stratified Latin Hypercube in [0, 1]^k_dim
    lhs = np.zeros((n_robust_samples, k_dim), dtype=float)
    for d in range(k_dim):
      perm = rng.permutation(n_robust_samples)
      lhs[:, d] = (perm + rng.uniform(0.1, 0.9, size=n_robust_samples)) / n_robust_samples
    for s_idx in range(n_robust_samples):
      sample_vars = dict(design_vars)
      for d, key in enumerate(keys):
        lo_delta, hi_delta = specs[key]
        sample_vars[key] = design_vars.get(key, 0.0) + lo_delta + lhs[s_idx, d] * (hi_delta - lo_delta)
      s_res = eval_fn(sample_vars)
      if bool(s_res.get("passed", False)):
        robust_passed += 1
      s_margins = rank_constraint_margins(s_res.get("margins") or [])
      if s_margins:
        worst_corner_margin = min(worst_corner_margin, s_margins[0]["margin_pct"])
    robust_pass_rate = robust_passed / n_robust_samples
  else:
    robust_pass_rate = 1.0 if bool(base_res.get("passed", False)) else 0.0

  return {
    "top_bottlenecks": ranked_margins[:8],
    "sensitivity_hints": tuple(hints),
    "robust_pass_rate": round(robust_pass_rate, 4),
    "worst_corner_margin_pct": round(worst_corner_margin, 3),
  }


def extract_unsat_core(
  violations: list[dict[str, Any]],
  var_dependency_map: dict[str, tuple[str, ...]] | None = None,
) -> dict[str, Any]:
  """Group observed violations and dependency hints. No minimality or infeasibility proof is performed."""
  if not violations:
    return {
      "conflict_count": 0,
      "rules": [],
      "coupled_variables": [],
      "minimal_relaxation_hints": [],
    }
  dep_map = var_dependency_map or {}
  seen_rules: dict[str, dict[str, Any]] = {}
  coupled_vars: set[str] = set()
  relax_hints: list[str] = []

  for v in violations:
    rule = str(v.get("rule") or v.get("rule_id") or "UNKNOWN")
    domain = str(v.get("domain") or v.get("pv_domain") or "")
    target = str(v.get("target") or "")
    msg = str(v.get("message") or v.get("summary") or "")
    key = f"{rule}::{target}"
    if key not in seen_rules:
      seen_rules[key] = {"rule": rule, "domain": domain, "target": target, "message": msg}
    for prefix, vars_tuple in dep_map.items():
      if rule.startswith(prefix) or domain == prefix:
        coupled_vars.update(vars_tuple)
    if v.get("suggested_fix"):
      relax_hints.append(str(v["suggested_fix"]))
    elif msg:
      relax_hints.append(f"Resolve {rule} on {target}: {msg}")

  return {
    "conflict_count": len(seen_rules),
    "rules": list(seen_rules.values()),
    "coupled_variables": sorted(coupled_vars),
    "minimal_relaxation_hints": list(dict.fromkeys(relax_hints))[:10],
  }
