"""Domain-neutral external solver artifact verification and ROM uncertainty gate."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from texsys.evidence import canonical_digest

SUPPORTED_EXTERNAL_SOLVERS = frozenset({
  "openfoam-cfd",
  "openmodelica-fmu",
  "opendss-power",
  "epanet-hydraulic",
  "calculix-fea",
})


@dataclass(frozen=True)
class ExternalSolverVerification:
  status: str  # "pass" | "fail" | "indeterminate"
  solver_kind: str
  solver_version: str
  attested_digest: str
  violations: tuple[dict[str, Any], ...]
  unresolved: tuple[dict[str, Any], ...]
  metrics: dict[str, Any]

  def as_dict(self) -> dict[str, Any]:
    return {
      "status": self.status,
      "solver_kind": self.solver_kind,
      "solver_version": self.solver_version,
      "attested_digest": self.attested_digest,
      "violations": list(self.violations),
      "unresolved": list(self.unresolved),
      "metrics": dict(self.metrics),
    }


def verify_external_solver_bundle(
  bundle: dict[str, Any] | None,
  *,
  expected_input_digest: str,
  max_residual: float = 1e-3,
) -> ExternalSolverVerification:
  """Verify integrity, freshness, convergence, and residual gates of an external open-source solver bundle."""
  if bundle is None:
    return ExternalSolverVerification(
      status="indeterminate",
      solver_kind="",
      solver_version="",
      attested_digest="",
      violations=(),
      unresolved=(
        {
          "reason": "MISSING-EXTERNAL-SOLVER-EVIDENCE",
          "target": "external_solver_bundle",
          "message": "No external solver evidence bundle provided.",
        },
      ),
      metrics={},
    )

  if not isinstance(bundle, dict) or bundle.get("schema_version") != 1:
    return ExternalSolverVerification(
      status="fail",
      solver_kind=str((bundle or {}).get("solver_kind") or ""),
      solver_version=str((bundle or {}).get("solver_version") or ""),
      attested_digest="",
      violations=(
        {
          "rule": "SOLVER-BUNDLE-SCHEMA-001",
          "domain": "SOLVER",
          "target": "external_solver_bundle",
          "message": "External solver bundle must be a dict with schema_version=1.",
        },
      ),
      unresolved=(),
      metrics={},
    )

  solver_kind = str(bundle.get("solver_kind") or "").strip()
  solver_version = str(bundle.get("solver_version") or "").strip()
  input_digest = str(bundle.get("input_digest") or "").strip()
  converged = bundle.get("converged")
  residual = bundle.get("max_residual")
  violations: list[dict[str, Any]] = []
  unresolved: list[dict[str, Any]] = []

  if solver_kind not in SUPPORTED_EXTERNAL_SOLVERS:
    violations.append({
      "rule": "SOLVER-UNSUPPORTED-001",
      "domain": "SOLVER",
      "target": solver_kind or "unknown",
      "message": f"Unsupported external solver kind: {solver_kind!r}.",
    })
  if not solver_version:
    unresolved.append({
      "reason": "MISSING-SOLVER-VERSION",
      "target": solver_kind,
      "message": "External solver bundle missing solver_version.",
    })
  if not input_digest or input_digest != expected_input_digest:
    violations.append({
      "rule": "SOLVER-STALE-EVIDENCE-001",
      "domain": "SOLVER",
      "target": solver_kind,
      "message": (
        f"Stale or mismatched external solver input_digest: bundle={input_digest!r}, "
        f"expected={expected_input_digest!r}."
      ),
      "bundle_input_digest": input_digest,
      "expected_input_digest": expected_input_digest,
    })

  if converged is not True:
    violations.append({
      "rule": "SOLVER-NONCONVERGENT-001",
      "domain": "SOLVER",
      "target": solver_kind,
      "message": f"External solver {solver_kind!r} did not report converged=true (got {converged!r}).",
    })

  if residual is None or type(residual) not in (int, float):
    unresolved.append({
      "reason": "MISSING-SOLVER-RESIDUAL",
      "target": solver_kind,
      "message": "External solver bundle missing numeric max_residual.",
    })
  elif float(residual) > max_residual:
    violations.append({
      "rule": "SOLVER-RESIDUAL-EXCEEDED-001",
      "domain": "SOLVER",
      "target": solver_kind,
      "message": f"External solver residual {float(residual):.3e} exceeds limit {max_residual:.3e}.",
    })

  metrics = dict(bundle.get("metrics") or {}) if isinstance(bundle.get("metrics"), dict) else {}
  attested_digest = canonical_digest(bundle)
  status = "fail" if violations else ("indeterminate" if unresolved else "pass")
  return ExternalSolverVerification(
    status=status,
    solver_kind=solver_kind,
    solver_version=solver_version,
    attested_digest=attested_digest,
    violations=tuple(violations),
    unresolved=tuple(unresolved),
    metrics=metrics,
  )


def enforce_rom_uncertainty_gate(
  *,
  margin_value: float,
  uncertainty_threshold: float,
  external_bundle: dict[str, Any] | None,
  expected_input_digest: str,
  target_id: str,
  metric_name: str,
) -> dict[str, Any]:
  """Enforce SOLVER-ROM-UNCERTAIN-001 when a ROM margin falls inside the uncertain boundary."""
  if margin_value >= uncertainty_threshold:
    return {
      "status": "pass",
      "rom_uncertain": False,
      "violations": [],
      "unresolved": [],
      "external_verification": None,
    }

  if external_bundle is None:
    return {
      "status": "indeterminate",
      "rom_uncertain": True,
      "violations": [],
      "unresolved": [
        {
          "reason": "SOLVER-ROM-UNCERTAIN-001",
          "target": target_id,
          "message": (
            f"{target_id}: ROM margin for {metric_name} ({margin_value:.3f}) < uncertainty threshold "
            f"{uncertainty_threshold:.3f}; requires attested external high-fidelity solver evidence."
          ),
          "margin_value": margin_value,
          "uncertainty_threshold": uncertainty_threshold,
        }
      ],
      "external_verification": None,
    }

  ver = verify_external_solver_bundle(external_bundle, expected_input_digest=expected_input_digest)
  return {
    "status": ver.status,
    "rom_uncertain": True,
    "violations": list(ver.violations),
    "unresolved": list(ver.unresolved),
    "external_verification": ver.as_dict(),
  }
