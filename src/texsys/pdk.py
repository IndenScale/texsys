"""Multi-view PDK (Standard Cell) loader and N-dimensional Liberty (.lib) performance table evaluator.

A SysDA PDK module unifies three complementary views under ``module.toml``:
- Physical & interface view (LEF): geometry envelope, ports, clearances, mass, and support points.
- Steady-state performance view (Liberty / .lib): N-dimensional nonlinear operating curves with
  explicit calibration provenance, uncertainty bounds, and strict out-of-range rejection.
- Behavioral / state-machine view (FMU / behavior contract): executable grey-box transient models.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import itertools
import math
from pathlib import Path
from typing import Any

from texsys.evidence import canonical_digest, file_digest
from texsys.formal import _load_json
from texsys.module_package import MODULE_MANIFEST, read_module_manifest


LIBERTY_SCHEMA_VERSION = 1
VALID_LIBERTY_STATES = {"known", "calibrated-reference", "assumed", "uncalibrated-reference"}


class PdkError(ValueError):
  """Raised when a PDK module, Liberty table, or asset contract is malformed."""


def _is_finite_number(value: Any) -> bool:
  return type(value) in (int, float) and math.isfinite(float(value))


@dataclass(frozen=True)
class LibertyAxis:
  name: str
  unit: str
  values: tuple[float, ...]

  @property
  def minimum(self) -> float:
    return self.values[0]

  @property
  def maximum(self) -> float:
    return self.values[-1]


@dataclass(frozen=True)
class LibertyOutputSpec:
  name: str
  unit: str
  flat_values: tuple[float, ...]
  shape: tuple[int, ...]
  min_bound: float | None = None
  max_bound: float | None = None


@dataclass(frozen=True)
class LibertyEvaluation:
  status: str  # "known" | "calibrated-reference" | "assumed" | "indeterminate"
  model: str
  table_digest: str
  source: str
  uncertainty_pct: float
  inputs: dict[str, float]
  outputs: dict[str, dict[str, Any]] = field(default_factory=dict)
  out_of_range_axes: dict[str, dict[str, float]] = field(default_factory=dict)
  clamped_axes: tuple[str, ...] = ()
  missing_axes: tuple[str, ...] = ()
  extrapolated: bool = False
  reason: str | None = None

  def value(self, output_name: str) -> float:
    if self.status == "indeterminate" or output_name not in self.outputs:
      raise PdkError(
        f"Liberty output {output_name!r} is unavailable (status={self.status}, reason={self.reason})."
      )
    return float(self.outputs[output_name]["value"])

  def as_dict(self) -> dict[str, Any]:
    return {
      "status": self.status,
      "model": self.model,
      "table_digest": self.table_digest,
      "source": self.source,
      "uncertainty_pct": self.uncertainty_pct,
      "inputs": dict(self.inputs),
      "outputs": dict(self.outputs),
      "out_of_range_axes": dict(self.out_of_range_axes),
      "clamped_axes": list(self.clamped_axes),
      "missing_axes": list(self.missing_axes),
      "extrapolated": self.extrapolated,
      "reason": self.reason,
    }


def _flatten_grid(raw: Any, shape: tuple[int, ...], label: str) -> list[float]:
  if not shape:
    if not _is_finite_number(raw):
      raise PdkError(f"Liberty grid entry must be a finite number: {label}")
    return [float(raw)]
  if not isinstance(raw, list) or len(raw) != shape[0]:
    raise PdkError(f"Liberty grid shape mismatch at {label}: expected length {shape[0]}.")
  flat: list[float] = []
  for idx, item in enumerate(raw):
    flat.extend(_flatten_grid(item, shape[1:], f"{label}[{idx}]"))
  return flat


class LibertyTable:
  """N-dimensional multilinear lookup table with explicit provenance and bounds enforcement."""

  def __init__(
    self,
    *,
    model: str,
    state: str,
    source: str,
    uncertainty_pct: float,
    axes: tuple[LibertyAxis, ...],
    outputs: dict[str, LibertyOutputSpec],
    digest: str,
    operating_envelope: dict[str, Any] | None = None,
    limitations: str = "",
  ) -> None:
    self.model = model
    self.state = state
    self.source = source
    self.uncertainty_pct = uncertainty_pct
    self.axes = axes
    self.outputs = outputs
    self.digest = digest
    self.operating_envelope = dict(operating_envelope or {})
    self.limitations = limitations
    self._strides = self._compute_strides(tuple(len(a.values) for a in axes))

  @staticmethod
  def _compute_strides(shape: tuple[int, ...]) -> tuple[int, ...]:
    strides = [1] * len(shape)
    for i in range(len(shape) - 2, -1, -1):
      strides[i] = strides[i + 1] * shape[i + 1]
    return tuple(strides)

  @property
  def axis_names(self) -> tuple[str, ...]:
    return tuple(axis.name for axis in self.axes)

  def invert_increasing_output(self, axis: str, output: str, target: float, fixed: dict[str, float]) -> dict:
    """Invert one increasing table column at fixed coordinates, rejecting ambiguity and extrapolation."""
    if axis not in self.axis_names or output not in self.outputs or not _is_finite_number(target):
      return {"status": "indeterminate", "reason": "missing-inverse-basis"}
    values = self.axes[self.axis_names.index(axis)].values
    knots = [self.evaluate({**fixed, axis: x}) for x in values]
    if any(point.status == "indeterminate" for point in knots):
      return {"status": "indeterminate", "reason": "fixed-coordinate-outside-table"}
    samples = [point.value(output) for point in knots]
    if any(a >= b for a, b in zip(samples, samples[1:])):
      return {"status": "indeterminate", "reason": "ambiguous-output-inverse"}
    for i, (a, b) in enumerate(zip(samples, samples[1:])):
      if a <= target <= b:
        x = values[i] + (values[i + 1] - values[i]) * (target - a) / (b - a)
        return self.evaluate({**fixed, axis: x}).as_dict()
    return {"status": "indeterminate", "reason": "output-outside-table", "range": [samples[0], samples[-1]]}

  def _locate_axis(self, axis: LibertyAxis, x: float) -> tuple[int, int, float]:
    vals = axis.values
    if x <= vals[0]:
      return 0, 1, 0.0
    if x >= vals[-1]:
      return len(vals) - 2, len(vals) - 1, 1.0
    lo = 0
    hi = len(vals) - 1
    while hi - lo > 1:
      mid = (lo + hi) // 2
      if vals[mid] <= x:
        lo = mid
      else:
        hi = mid
    span = vals[hi] - vals[lo]
    t = (x - vals[lo]) / span if span > 0 else 0.0
    return lo, hi, t

  def evaluate(
    self,
    inputs: dict[str, float],
    *,
    allow_clamp: bool = False,
  ) -> LibertyEvaluation:
    """Evaluate all table outputs at the given operating point.

    Out-of-range queries never extrapolate silently; by default they return
    ``status="indeterminate"`` with explicit ``out_of_range_axes`` evidence.
    """
    missing: list[str] = []
    clean_inputs: dict[str, float] = {}
    for axis in self.axes:
      if axis.name not in inputs or not _is_finite_number(inputs[axis.name]):
        missing.append(axis.name)
      else:
        clean_inputs[axis.name] = float(inputs[axis.name])

    if missing:
      return LibertyEvaluation(
        status="indeterminate",
        model=self.model,
        table_digest=self.digest,
        source=self.source,
        uncertainty_pct=self.uncertainty_pct,
        inputs=clean_inputs,
        missing_axes=tuple(missing),
        reason=f"missing-or-invalid-axes:{','.join(missing)}",
      )

    out_of_range: dict[str, dict[str, float]] = {}
    clamped: list[str] = []
    effective: list[float] = []
    eps = 1e-9
    for axis in self.axes:
      val = clean_inputs[axis.name]
      if val < axis.minimum - eps or val > axis.maximum + eps:
        out_of_range[axis.name] = {
          "value": val,
          "min": axis.minimum,
          "max": axis.maximum,
        }
        if allow_clamp:
          clamped.append(axis.name)
          effective.append(min(axis.maximum, max(axis.minimum, val)))
        else:
          effective.append(val)
      else:
        effective.append(min(axis.maximum, max(axis.minimum, val)))

    if out_of_range and not allow_clamp:
      return LibertyEvaluation(
        status="indeterminate",
        model=self.model,
        table_digest=self.digest,
        source=self.source,
        uncertainty_pct=self.uncertainty_pct,
        inputs=clean_inputs,
        out_of_range_axes=out_of_range,
        reason=f"out-of-range:{','.join(sorted(out_of_range))}",
      )

    brackets = [
      self._locate_axis(axis, x)
      for axis, x in zip(self.axes, effective, strict=True)
    ]
    # Compute N-dimensional multilinear interpolation across the 2^N bracketing hypercube corners.
    corner_specs = [((lo, 1.0 - t), (hi, t)) for lo, hi, t in brackets]
    corners: list[tuple[int, float]] = []
    for choice in itertools.product(*corner_specs):
      flat_idx = 0
      weight = 1.0
      for dim, (idx, w) in enumerate(choice):
        flat_idx += idx * self._strides[dim]
        weight *= w
      corners.append((flat_idx, weight))

    rel_u = self.uncertainty_pct / 100.0
    evaluated_outputs: dict[str, dict[str, Any]] = {}
    for out_name, spec in self.outputs.items():
      val = sum(spec.flat_values[idx] * w for idx, w in corners)
      lower = val * (1.0 - rel_u)
      upper = val * (1.0 + rel_u)
      if spec.min_bound is not None:
        lower = max(spec.min_bound, lower)
      if spec.max_bound is not None:
        upper = min(spec.max_bound, upper)
      evaluated_outputs[out_name] = {
        "value": round(val, 8),
        "lower": round(lower, 8),
        "upper": round(upper, 8),
        "unit": spec.unit,
      }

    return LibertyEvaluation(
      status=self.state,
      model=self.model,
      table_digest=self.digest,
      source=self.source,
      uncertainty_pct=self.uncertainty_pct,
      inputs=clean_inputs,
      outputs=evaluated_outputs,
      out_of_range_axes=out_of_range,
      clamped_axes=tuple(clamped),
      extrapolated=bool(clamped),
      reason="clamped-to-envelope" if clamped else None,
    )


def parse_liberty_table(payload: dict[str, Any]) -> LibertyTable:
  """Validate and construct a ``LibertyTable`` from a decoded JSON dictionary."""
  if not isinstance(payload, dict):
    raise PdkError("Liberty payload must be a JSON object.")
  if type(payload.get("schema_version")) is not int or payload["schema_version"] != LIBERTY_SCHEMA_VERSION:
    raise PdkError(f"Liberty schema_version must be {LIBERTY_SCHEMA_VERSION}.")
  if payload.get("kind") != "liberty-table":
    raise PdkError("Liberty table kind must be 'liberty-table'.")
  model = payload.get("model")
  if not isinstance(model, str) or not model.strip():
    raise PdkError("Liberty table requires a non-empty model identifier.")
  state = payload.get("state")
  if state not in VALID_LIBERTY_STATES:
    raise PdkError(f"Liberty table state must be one of {sorted(VALID_LIBERTY_STATES)}.")
  source = payload.get("source")
  if not isinstance(source, str) or not source.strip():
    raise PdkError("Liberty table requires an explicit calibration/data source.")
  uncertainty = payload.get("uncertainty_pct")
  if not _is_finite_number(uncertainty) or float(uncertainty) < 0.0:
    raise PdkError("Liberty table uncertainty_pct must be a finite non-negative number.")

  raw_axes = payload.get("axes")
  if not isinstance(raw_axes, list) or not raw_axes:
    raise PdkError("Liberty table requires at least one axis.")
  axes: list[LibertyAxis] = []
  seen_axes: set[str] = set()
  for idx, item in enumerate(raw_axes):
    if not isinstance(item, dict):
      raise PdkError(f"Liberty axis[{idx}] must be an object.")
    name = item.get("name")
    unit = item.get("unit")
    values = item.get("values")
    if not isinstance(name, str) or not name.strip() or name in seen_axes:
      raise PdkError(f"Liberty axis[{idx}] requires a unique non-empty name.")
    if not isinstance(unit, str) or not unit.strip():
      raise PdkError(f"Liberty axis {name!r} requires a non-empty unit.")
    if not isinstance(values, list) or len(values) < 2 or not all(_is_finite_number(v) for v in values):
      raise PdkError(f"Liberty axis {name!r} must have at least 2 finite numeric points.")
    nums = tuple(float(v) for v in values)
    if any(b <= a for a, b in zip(nums, nums[1:])):
      raise PdkError(f"Liberty axis {name!r} values must be strictly ascending.")
    seen_axes.add(name)
    axes.append(LibertyAxis(name=name, unit=unit, values=nums))

  shape = tuple(len(a.values) for a in axes)
  raw_outputs = payload.get("outputs")
  if not isinstance(raw_outputs, dict) or not raw_outputs:
    raise PdkError("Liberty table requires at least one output table.")

  outputs: dict[str, LibertyOutputSpec] = {}
  for out_name, spec in raw_outputs.items():
    if not isinstance(out_name, str) or not out_name.strip() or not isinstance(spec, dict):
      raise PdkError(f"Invalid Liberty output entry: {out_name!r}")
    unit = spec.get("unit")
    if not isinstance(unit, str) or not unit.strip():
      raise PdkError(f"Liberty output {out_name!r} requires a non-empty unit.")
    flat = _flatten_grid(spec.get("values"), shape, f"outputs.{out_name}")
    min_b = spec.get("min_bound")
    max_b = spec.get("max_bound")
    if min_b is not None and not _is_finite_number(min_b):
      raise PdkError(f"Liberty output {out_name!r} min_bound must be finite.")
    if max_b is not None and not _is_finite_number(max_b):
      raise PdkError(f"Liberty output {out_name!r} max_bound must be finite.")
    outputs[out_name] = LibertyOutputSpec(
      name=out_name,
      unit=unit,
      flat_values=tuple(flat),
      shape=shape,
      min_bound=float(min_b) if min_b is not None else None,
      max_bound=float(max_b) if max_b is not None else None,
    )

  return LibertyTable(
    model=model,
    state=state,
    source=source,
    uncertainty_pct=float(uncertainty),
    axes=tuple(axes),
    outputs=outputs,
    digest=canonical_digest(payload),
    operating_envelope=payload.get("operating_envelope") if isinstance(payload.get("operating_envelope"), dict) else {},
    limitations=str(payload.get("limitations", "")),
  )


def load_liberty_table(path: Path) -> LibertyTable:
  """Read and parse a Liberty JSON file from disk."""
  file = path.expanduser().resolve()
  if not file.is_file():
    raise PdkError(f"Liberty table file not found: {path}")
  return parse_liberty_table(_load_json(file.read_text(encoding="utf-8")))


@dataclass(frozen=True)
class PdkModule:
  """Loaded multi-view representation of a SysDA standard cell module."""

  module_dir: Path
  name: str
  version: str
  entry: str
  manifest: dict[str, Any]
  sdl: dict[str, Any]
  specification: dict[str, Any] | None
  behavior: dict[str, Any] | None
  liberty: LibertyTable | None
  fmu_path: Path | None
  digests: dict[str, str]
  fsm: Any | None = None
  control_graph: dict[str, Any] | None = None
  mpc: Any | None = None
  visual_path: Path | None = None
  engineering_geometry: dict[str, Any] | None = None
  simulation: dict[str, Any] | None = None

  @property
  def source_trust(self) -> str:
    spec = self.specification or {}
    if isinstance(spec.get("source_trust"), str) and spec["source_trust"].strip():
      return str(spec["source_trust"]).strip()
    if spec.get("state") == "uncalibrated-reference" or spec.get("calibration_status") == "uncalibrated_reference":
      return "external-simready-uncalibrated"
    return "pdk-calibrated"

  def strict_qualification_issues(self) -> list[dict[str, str]]:
    """Return missing engineering_brep / calibration blockers preventing strict-derived admission."""
    issues: list[dict[str, str]] = []
    spec = self.specification or {}
    assets = self.manifest.get("assets", {})

    geom_asset = assets.get("geometry")
    if isinstance(geom_asset, dict):
      geom_file = (self.module_dir / geom_asset["path"]).resolve()
      if geom_file.is_file():
        try:
          from pxr import Usd
          stage = Usd.Stage.Open(str(geom_file))
          root = stage.GetDefaultPrim()
          if not root or not root.IsValid():
            root = stage.GetPrimAtPath("/Module")
          if root and root.IsValid():
            rep_attr = root.GetAttribute("texsys:representation")
            eng_attr = root.GetAttribute("texsys:engineeringValid")
            cal_attr = root.GetAttribute("texsys:calibrationStatus")
            rep_val = rep_attr.Get() if rep_attr and rep_attr.IsValid() else None
            eng_val = eng_attr.Get() if eng_attr and eng_attr.IsValid() else None
            cal_val = cal_attr.Get() if cal_attr and cal_attr.IsValid() else None
            if rep_val == "promo_mesh" or eng_val is False or cal_val == "uncalibrated_reference":
              issues.append({
                "code": "MISSING-ENGINEERING-BREP",
                "message": "Module geometry asset is tagged promo_mesh / engineeringValid=false; calibrated engineering_brep is required.",
              })
        except Exception:
          pass

    is_uncalibrated = (
      self.source_trust == "external-simready-uncalibrated"
      or spec.get("state") == "uncalibrated-reference"
      or spec.get("calibration_status") == "uncalibrated_reference"
    )
    if is_uncalibrated:
      issues.append({
        "code": "TRUST-SIMREADY-UNCALIBRATED-001",
        "message": (
          "External SimReady import is in uncalibrated-reference state; calibrate specification, "
          "engineering_brep, and .lib before strict-derived signoff."
        ),
      })
      has_eng_brep = (
        isinstance(self.engineering_geometry, dict)
        and self.engineering_geometry.get("representation") == "engineering_brep"
      )
      if not has_eng_brep and not any(item["code"] == "MISSING-ENGINEERING-BREP" for item in issues):
        issues.append({
          "code": "MISSING-ENGINEERING-BREP",
          "message": "Uncalibrated SimReady import lacks calibrated engineering_brep geometry.",
        })
      if self.liberty is None or self.liberty.state not in {"known", "calibrated-reference"}:
        issues.append({
          "code": "MISSING-CALIBRATED-LIBERTY",
          "message": "Uncalibrated SimReady import lacks a calibrated Liberty (.lib) operating envelope.",
        })
    elif self.liberty is not None and self.liberty.state == "uncalibrated-reference":
      issues.append({
        "code": "MISSING-CALIBRATED-LIBERTY",
        "message": "Liberty (.lib) performance table is in uncalibrated-reference state.",
      })

    return issues

  @property
  def views(self) -> dict[str, bool]:
    assets = self.manifest.get("assets", {})
    kinds = {a["kind"] for a in assets.values()}
    has_visual = self.visual_path is not None
    has_eng_geom = self.engineering_geometry is not None and "geometry" in kinds
    has_sim = self.simulation is not None
    return {
      "lef": "geometry" in kinds and "specification" in kinds,
      "symbol": "symbol" in kinds,
      "liberty": self.liberty is not None,
      "fmu": self.fmu_path is not None,
      "behavior": self.behavior is not None,
      "fsm": self.fsm is not None,
      "control_graph": self.control_graph is not None,
      "mpc": self.mpc is not None,
      "visual": has_visual,
      "engineering_geometry": has_eng_geom,
      "simulation": has_sim,
      "three_tier_complete": has_visual and has_eng_geom and has_sim,
    }

  def summary(self) -> dict[str, Any]:
    return {
      "name": self.name,
      "version": self.version,
      "entry": self.entry,
      "module_dir": str(self.module_dir),
      "views": self.views,
      "liberty_model": self.liberty.model if self.liberty else None,
      "liberty_axes": list(self.liberty.axis_names) if self.liberty else [],
      "liberty_outputs": sorted(self.liberty.outputs) if self.liberty else [],
      "fmu_path": str(self.fmu_path) if self.fmu_path else None,
      "fsm_model": self.fsm.model if self.fsm is not None else None,
      "mpc_model": self.mpc.model if self.mpc is not None else None,
      "source_trust": self.source_trust,
      "strict_qualified": len(qual_issues := self.strict_qualification_issues()) == 0,
      "qualification_issues": qual_issues,
      "digests": dict(self.digests),
    }


def load_pdk_module(module_dir: Path) -> PdkModule:
  """Load a multi-view PDK module directory containing ``module.toml`` and its declared assets."""
  folder = module_dir.expanduser().resolve()
  manifest_path = folder / MODULE_MANIFEST
  if not manifest_path.is_file():
    raise PdkError(f"Module manifest not found: {manifest_path}")

  # Discover entry SDL first so read_module_manifest can validate port bindings.
  sdl_files = sorted(folder.glob("*.sdl.json"))
  if not sdl_files:
    raise PdkError(f"No SDL entry file found in PDK module directory: {folder}")
  sdl_path = sdl_files[0]
  sdl = _load_json(sdl_path.read_text(encoding="utf-8"))
  root_name = sdl.get("root", "")
  ports = sdl.get("components", {}).get(root_name, {}).get("ports", {})
  manifest = read_module_manifest(manifest_path, sdl_path.name, ports)

  digests: dict[str, str] = {
    MODULE_MANIFEST: file_digest(manifest_path),
    sdl_path.name: file_digest(sdl_path),
  }
  specification: dict[str, Any] | None = None
  behavior: dict[str, Any] | None = None
  liberty: LibertyTable | None = None
  fmu_path: Path | None = None
  fsm: Any | None = None
  control_graph: dict[str, Any] | None = None
  mpc: Any | None = None
  visual_path: Path | None = None
  engineering_geometry: dict[str, Any] | None = None
  simulation: dict[str, Any] | None = None

  for key, asset in sorted(manifest.get("assets", {}).items()):
    asset_file = (folder / asset["path"]).resolve()
    digests[key] = file_digest(asset_file)
    kind = asset["kind"]
    if kind == "specification":
      specification = _load_json(asset_file.read_text(encoding="utf-8"))
    elif kind == "behavior":
      behavior = _load_json(asset_file.read_text(encoding="utf-8"))
    elif kind == "liberty":
      liberty = load_liberty_table(asset_file)
    elif kind == "fmu":
      fmu_path = asset_file
    elif kind == "visual":
      visual_path = asset_file
    elif kind == "engineering-geometry":
      engineering_geometry = _load_json(asset_file.read_text(encoding="utf-8"))
    elif kind == "simulation":
      simulation = _load_json(asset_file.read_text(encoding="utf-8"))
    elif kind == "fsm":
      from texsys.fsm import FsmError, load_fsm_spec
      try:
        fsm = load_fsm_spec(asset_file)
      except FsmError as error:
        raise PdkError(str(error)) from error
    elif kind == "control-graph":
      control_graph = _load_json(asset_file.read_text(encoding="utf-8"))
    elif kind == "mpc-spec":
      from texsys.mpc import MpcError, load_mpc_spec
      try:
        mpc = load_mpc_spec(asset_file)
      except MpcError as error:
        raise PdkError(str(error)) from error

  return PdkModule(
    module_dir=folder,
    name=manifest["name"],
    version=manifest["version"],
    entry=manifest["entry"],
    manifest=manifest,
    sdl=sdl,
    specification=specification,
    behavior=behavior,
    liberty=liberty,
    fmu_path=fmu_path,
    digests=digests,
    fsm=fsm,
    control_graph=control_graph,
    mpc=mpc,
    visual_path=visual_path,
    engineering_geometry=engineering_geometry,
    simulation=simulation,
  )
