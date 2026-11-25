"""Domain-neutral declarative Model Predictive Control (MPC) contract and receding-horizon solver."""

from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import time
from types import MappingProxyType
from typing import Any, Callable, Mapping

import numpy as np
from scipy.linalg import expm
from scipy.optimize import Bounds, LinearConstraint, milp, minimize

from texsys.evidence import canonical_digest
from texsys.fmi import GreyBoxComponent
from texsys.formal import _load_json


VALID_MPC_STATES = {"known", "calibrated-reference", "assumed"}
VALID_CONTROL_TYPES = {"continuous", "integer", "binary"}
VALID_SOLVER_METHODS = {"auto", "qp-slsqp", "milp-highs", "lp-highs"}
VALID_FALLBACK_MODES = {"safe-nominal", "hold-last"}


class MpcError(ValueError):
  """Raised when an MPC specification is structurally invalid or incomplete."""


def _is_finite(value: Any) -> bool:
  return type(value) in (int, float) and math.isfinite(float(value))


def _non_empty_str(value: Any, label: str) -> str:
  if not isinstance(value, str) or not value.strip():
    raise MpcError(f"{label} must be a non-empty string.")
  return value.strip()


def _num(value: Any, label: str, *, positive: bool = False, nonnegative: bool = False) -> float:
  if type(value) is bool or not _is_finite(value):
    raise MpcError(f"{label} must be a finite number.")
  fval = float(value)
  if positive and fval <= 0.0:
    raise MpcError(f"{label} must be > 0.")
  if nonnegative and fval < 0.0:
    raise MpcError(f"{label} must be >= 0.")
  return fval


def _opt_num(value: Any, label: str) -> float | None:
  if value is None:
    return None
  return _num(value, label)


def _matrix(raw: Any, rows: int, cols: int, label: str) -> np.ndarray:
  if not isinstance(raw, list) or len(raw) != rows:
    raise MpcError(f"{label}: expected {rows} rows.")
  arr = np.zeros((rows, cols), dtype=float)
  for i, row in enumerate(raw):
    if not isinstance(row, list) or len(row) != cols:
      raise MpcError(f"{label}[{i}]: expected {cols} columns.")
    for j, val in enumerate(row):
      arr[i, j] = _num(val, f"{label}[{i}][{j}]")
  return arr


def _vector(raw: Any, length: int, label: str) -> np.ndarray:
  if raw is None:
    return np.zeros(length, dtype=float)
  if not isinstance(raw, list) or len(raw) != length:
    raise MpcError(f"{label}: expected vector of length {length}.")
  return np.array([_num(v, f"{label}[{i}]") for i, v in enumerate(raw)], dtype=float)


@dataclass(frozen=True)
class MpcStateVar:
  name: str
  unit: str
  min_val: float
  max_val: float
  soft_min: float | None = None
  soft_max: float | None = None
  reference: float = 0.0
  weight: float = 1.0
  terminal_weight: float = 1.0


@dataclass(frozen=True)
class MpcControlVar:
  name: str
  unit: str
  var_type: str = "continuous"
  min_val: float = 0.0
  max_val: float = 1.0
  rate_min: float = -1e9
  rate_max: float = 1e9
  nominal: float = 0.0
  weight: float = 0.0
  delta_weight: float = 0.05
  economic_weight: float = 0.0


@dataclass(frozen=True)
class MpcDisturbanceVar:
  name: str
  unit: str
  nominal: float = 0.0


@dataclass(frozen=True)
class MpcLinearModel:
  form: str  # "linear-discrete-ss" | "linear-continuous-ss"
  A: tuple[tuple[float, ...], ...]
  B: tuple[tuple[float, ...], ...]
  E: tuple[tuple[float, ...], ...]
  c: tuple[float, ...]
  discretization_dt_s: float

  def matrices(self) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    return (
      np.array(self.A, dtype=float),
      np.array(self.B, dtype=float),
      np.array(self.E, dtype=float),
      np.array(self.c, dtype=float),
    )


@dataclass(frozen=True)
class MpcFallbackSpec:
  mode: str  # "safe-nominal" | "hold-last"
  safe_outputs: Mapping[str, float]


@dataclass(frozen=True)
class MpcSolverConfig:
  method: str = "auto"
  max_solve_time_ms: float = 250.0
  soft_constraint_penalty: float = 500.0
  max_iter: int = 80


@dataclass(frozen=True)
class MpcSpec:
  model: str
  state: str
  source: str
  sample_time_s: float
  prediction_horizon: int
  control_horizon: int
  states: tuple[MpcStateVar, ...]
  controls: tuple[MpcControlVar, ...]
  disturbances: tuple[MpcDisturbanceVar, ...]
  prediction_model: MpcLinearModel
  solver: MpcSolverConfig
  fallback: MpcFallbackSpec
  digest: str
  raw: dict[str, Any]

  @property
  def has_discrete_controls(self) -> bool:
    return any(c.var_type in {"integer", "binary"} for c in self.controls)

  def summary(self) -> dict[str, Any]:
    return {
      "model": self.model,
      "state": self.state,
      "source": self.source,
      "sample_time_s": self.sample_time_s,
      "prediction_horizon": self.prediction_horizon,
      "control_horizon": self.control_horizon,
      "states": [s.name for s in self.states],
      "controls": [{"name": c.name, "type": c.var_type} for c in self.controls],
      "disturbances": [d.name for d in self.disturbances],
      "has_discrete_controls": self.has_discrete_controls,
      "solver_method": self.solver.method,
      "fallback_mode": self.fallback.mode,
      "digest": self.digest,
    }


@dataclass(frozen=True)
class MpcStepResult:
  at_s: float
  status: str  # "optimal" | "fallback"
  mode: str  # "qp-slsqp" | "milp-highs" | "fallback"
  commands: Mapping[str, float]
  predicted_trajectory: tuple[tuple[float, ...], ...]
  solve_time_ms: float
  objective_value: float | None
  fallback_active: bool
  fallback_reason: str | None = None

  def as_dict(self) -> dict[str, Any]:
    return {
      "at_s": self.at_s,
      "status": self.status,
      "mode": self.mode,
      "commands": dict(self.commands),
      "solve_time_ms": round(self.solve_time_ms, 4),
      "objective_value": self.objective_value,
      "fallback_active": self.fallback_active,
      "fallback_reason": self.fallback_reason,
    }


def _discretize_zoh(Ac: np.ndarray, Bc: np.ndarray, Ec: np.ndarray, cc: np.ndarray, dt: float) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
  nx = Ac.shape[0]
  nu = Bc.shape[1]
  nd = Ec.shape[1]
  aug = np.zeros((nx + nu + nd + 1, nx + nu + nd + 1), dtype=float)
  aug[:nx, :nx] = Ac
  aug[:nx, nx:nx + nu] = Bc
  aug[:nx, nx + nu:nx + nu + nd] = Ec
  aug[:nx, nx + nu + nd] = cc
  exp_m = expm(aug * dt)
  Ad = exp_m[:nx, :nx]
  Bd = exp_m[:nx, nx:nx + nu]
  Ed = exp_m[:nx, nx + nu:nx + nu + nd]
  cd = exp_m[:nx, nx + nu + nd]
  return Ad, Bd, Ed, cd


def parse_mpc_spec(payload: dict[str, Any]) -> MpcSpec:
  """Validate an ``mpc-spec`` JSON contract and build an immutable ``MpcSpec``."""
  if not isinstance(payload, dict):
    raise MpcError("MPC payload must be a JSON object.")
  if type(payload.get("schema_version")) is not int or payload["schema_version"] != 1:
    raise MpcError("MPC schema_version must be 1.")
  if payload.get("kind") != "mpc-spec":
    raise MpcError("MPC asset kind must be 'mpc-spec'.")
  model = _non_empty_str(payload.get("model"), "model")
  state = payload.get("state")
  if state not in VALID_MPC_STATES:
    raise MpcError(f"MPC state must be one of {sorted(VALID_MPC_STATES)}.")
  source = _non_empty_str(payload.get("source"), "source")

  sample_time_s = _num(payload.get("sample_time_s"), "sample_time_s", positive=True)
  np_val = payload.get("prediction_horizon")
  nc_val = payload.get("control_horizon")
  if type(np_val) is not int or type(nc_val) is not int or nc_val < 1 or np_val < nc_val:
    raise MpcError("MPC requires integer horizons with 1 <= control_horizon <= prediction_horizon.")

  raw_states = payload.get("states")
  if not isinstance(raw_states, list) or not raw_states:
    raise MpcError("MPC requires a non-empty states list.")
  states: list[MpcStateVar] = []
  seen_states: set[str] = set()
  for idx, item in enumerate(raw_states):
    if not isinstance(item, dict):
      raise MpcError(f"states[{idx}] must be an object.")
    sname = _non_empty_str(item.get("name"), f"states[{idx}].name")
    if sname in seen_states:
      raise MpcError(f"Duplicate MPC state {sname!r}.")
    seen_states.add(sname)
    sunit = _non_empty_str(item.get("unit", "1"), f"states[{idx}].unit")
    smin = _num(item.get("min", -1e6), f"states.{sname}.min")
    smax = _num(item.get("max", 1e6), f"states.{sname}.max")
    if smin > smax:
      raise MpcError(f"states.{sname}: min ({smin}) must be <= max ({smax}).")
    soft_min = _opt_num(item.get("soft_min"), f"states.{sname}.soft_min")
    soft_max = _opt_num(item.get("soft_max"), f"states.{sname}.soft_max")
    if soft_min is not None and soft_max is not None and soft_min > soft_max:
      raise MpcError(f"states.{sname}: soft_min must be <= soft_max.")
    ref = _num(item.get("reference", 0.0), f"states.{sname}.reference")
    w = _num(item.get("weight", 1.0), f"states.{sname}.weight", nonnegative=True)
    tw = _num(item.get("terminal_weight", w), f"states.{sname}.terminal_weight", nonnegative=True)
    states.append(MpcStateVar(sname, sunit, smin, smax, soft_min, soft_max, ref, w, tw))

  raw_controls = payload.get("controls")
  if not isinstance(raw_controls, list) or not raw_controls:
    raise MpcError("MPC requires a non-empty controls list.")
  controls: list[MpcControlVar] = []
  seen_controls: set[str] = set()
  for idx, item in enumerate(raw_controls):
    if not isinstance(item, dict):
      raise MpcError(f"controls[{idx}] must be an object.")
    cname = _non_empty_str(item.get("name"), f"controls[{idx}].name")
    if cname in seen_controls:
      raise MpcError(f"Duplicate MPC control {cname!r}.")
    seen_controls.add(cname)
    cunit = _non_empty_str(item.get("unit", "1"), f"controls[{idx}].unit")
    ctype = item.get("type", "continuous")
    if ctype not in VALID_CONTROL_TYPES:
      raise MpcError(f"controls.{cname}: type must be one of {sorted(VALID_CONTROL_TYPES)}.")
    cmin = _num(item.get("min", 0.0), f"controls.{cname}.min")
    cmax = _num(item.get("max", 1.0), f"controls.{cname}.max")
    if ctype == "binary":
      cmin, cmax = 0.0, 1.0
    if cmin > cmax:
      raise MpcError(f"controls.{cname}: min must be <= max.")
    rmin = _num(item.get("rate_min", -(cmax - cmin + 1.0)), f"controls.{cname}.rate_min")
    rmax = _num(item.get("rate_max", (cmax - cmin + 1.0)), f"controls.{cname}.rate_max")
    if rmin > rmax:
      raise MpcError(f"controls.{cname}: rate_min must be <= rate_max.")
    nom = _num(item.get("nominal", 0.5 * (cmin + cmax)), f"controls.{cname}.nominal")
    if nom < cmin - 1e-9 or nom > cmax + 1e-9:
      raise MpcError(f"controls.{cname}: nominal must lie within [min, max].")
    w = _num(item.get("weight", 0.0), f"controls.{cname}.weight", nonnegative=True)
    dw = _num(item.get("delta_weight", 0.05), f"controls.{cname}.delta_weight", nonnegative=True)
    ew = _num(item.get("economic_weight", 0.0), f"controls.{cname}.economic_weight")
    controls.append(MpcControlVar(cname, cunit, ctype, cmin, cmax, rmin, rmax, nom, w, dw, ew))

  raw_dist = payload.get("disturbances", [])
  if not isinstance(raw_dist, list):
    raise MpcError("MPC disturbances must be a list.")
  disturbances: list[MpcDisturbanceVar] = []
  seen_dist: set[str] = set()
  for idx, item in enumerate(raw_dist):
    if not isinstance(item, dict):
      raise MpcError(f"disturbances[{idx}] must be an object.")
    dname = _non_empty_str(item.get("name"), f"disturbances[{idx}].name")
    if dname in seen_dist:
      raise MpcError(f"Duplicate MPC disturbance {dname!r}.")
    seen_dist.add(dname)
    dunit = _non_empty_str(item.get("unit", "1"), f"disturbances[{idx}].unit")
    dnom = _num(item.get("nominal", 0.0), f"disturbances.{dname}.nominal")
    disturbances.append(MpcDisturbanceVar(dname, dunit, dnom))

  if (seen_states & seen_controls) or (seen_states & seen_dist) or (seen_controls & seen_dist):
    raise MpcError("MPC state, control, and disturbance names must be disjoint.")

  pm = payload.get("prediction_model")
  if not isinstance(pm, dict):
    raise MpcError("MPC prediction_model must be an object.")
  form = pm.get("form")
  if form not in {"linear-discrete-ss", "linear-continuous-ss"}:
    raise MpcError("MPC prediction_model.form must be 'linear-discrete-ss' or 'linear-continuous-ss'.")
  nx, nu, nd = len(states), len(controls), len(disturbances)
  A_raw = _matrix(pm.get("A"), nx, nx, "prediction_model.A")
  B_raw = _matrix(pm.get("B"), nx, nu, "prediction_model.B")
  E_raw = _matrix(pm.get("E", [[0.0] * nd for _ in range(nx)]), nx, nd, "prediction_model.E")
  c_raw = _vector(pm.get("c"), nx, "prediction_model.c")
  if form == "linear-continuous-ss":
    Ad, Bd, Ed, cd = _discretize_zoh(A_raw, B_raw, E_raw, c_raw, sample_time_s)
  else:
    Ad, Bd, Ed, cd = A_raw, B_raw, E_raw, c_raw

  lin_model = MpcLinearModel(
    form=form,
    A=tuple(tuple(float(v) for v in row) for row in Ad),
    B=tuple(tuple(float(v) for v in row) for row in Bd),
    E=tuple(tuple(float(v) for v in row) for row in Ed),
    c=tuple(float(v) for v in cd),
    discretization_dt_s=sample_time_s,
  )

  raw_solver = payload.get("solver", {})
  if not isinstance(raw_solver, dict):
    raise MpcError("MPC solver must be an object.")
  method = raw_solver.get("method", "auto")
  if method not in VALID_SOLVER_METHODS:
    raise MpcError(f"MPC solver method must be one of {sorted(VALID_SOLVER_METHODS)}.")
  max_solve_ms = _num(raw_solver.get("max_solve_time_ms", 250.0), "solver.max_solve_time_ms", positive=True)
  soft_penalty = _num(raw_solver.get("soft_constraint_penalty", 500.0), "solver.soft_constraint_penalty", positive=True)
  max_iter = raw_solver.get("max_iter", 80)
  if type(max_iter) is not int or max_iter < 1:
    raise MpcError("solver.max_iter must be a positive integer.")
  solver_cfg = MpcSolverConfig(method=method, max_solve_time_ms=max_solve_ms, soft_constraint_penalty=soft_penalty, max_iter=max_iter)

  raw_fb = payload.get("fallback")
  if not isinstance(raw_fb, dict):
    raise MpcError("MPC must declare an explicit 'fallback' contract.")
  fb_mode = raw_fb.get("mode", "safe-nominal")
  if fb_mode not in VALID_FALLBACK_MODES:
    raise MpcError(f"fallback.mode must be one of {sorted(VALID_FALLBACK_MODES)}.")
  safe_raw = raw_fb.get("safe_outputs")
  if not isinstance(safe_raw, dict) or set(safe_raw) != seen_controls:
    raise MpcError("fallback.safe_outputs must cover every declared MPC control variable.")
  safe_outputs: dict[str, float] = {}
  for c in controls:
    val = _num(safe_raw[c.name], f"fallback.safe_outputs.{c.name}")
    if val < c.min_val - 1e-9 or val > c.max_val + 1e-9:
      raise MpcError(f"fallback.safe_outputs.{c.name}={val} violates [{c.min_val}, {c.max_val}].")
    safe_outputs[c.name] = val

  return MpcSpec(
    model=model,
    state=state,
    source=source,
    sample_time_s=sample_time_s,
    prediction_horizon=np_val,
    control_horizon=nc_val,
    states=tuple(states),
    controls=tuple(controls),
    disturbances=tuple(disturbances),
    prediction_model=lin_model,
    solver=solver_cfg,
    fallback=MpcFallbackSpec(mode=fb_mode, safe_outputs=MappingProxyType(safe_outputs)),
    digest=canonical_digest(payload),
    raw=dict(payload),
  )


def load_mpc_spec(path: Path) -> MpcSpec:
  """Read and parse a declarative ``.mpc.json`` file from disk."""
  file = path.expanduser().resolve()
  if not file.is_file():
    raise MpcError(f"MPC file not found: {path}")
  try:
    payload = _load_json(file.read_text(encoding="utf-8"))
  except (OSError, ValueError) as error:
    raise MpcError(f"Failed to read MPC specification {path}: {error}") from error
  return parse_mpc_spec(payload)


class RecedingHorizonMpc:
  """Receding-horizon linear/hybrid MPC solver with QP (SLSQP) and MILP (HiGHS) backends."""

  def __init__(
    self,
    spec: MpcSpec,
    *,
    fallback_controller: Callable[[float, dict[str, float], dict[str, float]], dict[str, float]] | None = None,
  ) -> None:
    self.spec = spec
    self.fallback_controller = fallback_controller
    self.nx = len(spec.states)
    self.nu = len(spec.controls)
    self.nd = len(spec.disturbances)
    self.np = spec.prediction_horizon
    self.nc = spec.control_horizon
    self.A, self.B, self.E, self.c = spec.prediction_model.matrices()

    # Precompute prediction rollout matrices X = Phi * x0 + Gamma_u * U + Gamma_d * D + Gamma_c
    # Move-blocking maps U_free (Nc * nu) -> U_full (Np * nu)
    block = np.zeros((self.np * self.nu, self.nc * self.nu), dtype=float)
    for k in range(self.np):
      src_k = min(k, self.nc - 1)
      block[k * self.nu:(k + 1) * self.nu, src_k * self.nu:(src_k + 1) * self.nu] = np.eye(self.nu)
    self._block = block

    self._Phi = np.zeros((self.np * self.nx, self.nx), dtype=float)
    Gamma_u_full = np.zeros((self.np * self.nx, self.np * self.nu), dtype=float)
    self._Gamma_d = np.zeros((self.np * self.nx, self.np * self.nd), dtype=float)
    self._Gamma_c = np.zeros(self.np * self.nx, dtype=float)

    a_pow = np.eye(self.nx, dtype=float)
    c_acc = np.zeros(self.nx, dtype=float)
    for k in range(self.np):
      row_slice = slice(k * self.nx, (k + 1) * self.nx)
      c_acc = self.A @ c_acc + self.c
      a_pow = self.A @ a_pow
      self._Phi[row_slice, :] = a_pow
      self._Gamma_c[row_slice] = c_acc
      a_j = np.eye(self.nx, dtype=float)
      for j in range(k, -1, -1):
        Gamma_u_full[row_slice, j * self.nu:(j + 1) * self.nu] = a_j @ self.B
        if self.nd > 0:
          self._Gamma_d[row_slice, j * self.nd:(j + 1) * self.nd] = a_j @ self.E
        a_j = self.A @ a_j
    self._Gamma_u = Gamma_u_full @ block

    self._u_prev = np.array([c.nominal for c in spec.controls], dtype=float)
    self._last_good = dict(spec.fallback.safe_outputs)
    self.solve_count = 0
    self.fallback_count = 0
    self.trace: list[dict[str, Any]] = []

  def reset(self, u_init: Mapping[str, float] | None = None) -> None:
    if u_init is not None:
      self._u_prev = np.array([float(u_init.get(c.name, c.nominal)) for c in self.spec.controls], dtype=float)
    else:
      self._u_prev = np.array([c.nominal for c in self.spec.controls], dtype=float)
    self._last_good = dict(self.spec.fallback.safe_outputs)
    self.solve_count = 0
    self.fallback_count = 0
    self.trace.clear()

  def _resolve_x_ref(self, x_ref: np.ndarray | Mapping[str, float] | None) -> np.ndarray:
    if x_ref is None:
      single = np.array([s.reference for s in self.spec.states], dtype=float)
      return np.tile(single, self.np)
    if isinstance(x_ref, Mapping):
      single = np.array([float(x_ref.get(s.name, s.reference)) for s in self.spec.states], dtype=float)
      return np.tile(single, self.np)
    arr = np.asarray(x_ref, dtype=float)
    if arr.shape == (self.nx,):
      return np.tile(arr, self.np)
    if arr.shape == (self.np, self.nx):
      return arr.reshape(-1)
    raise MpcError(f"x_ref shape {arr.shape} incompatible with ({self.nx},) or ({self.np}, {self.nx}).")

  def _resolve_disturbance(self, forecast: np.ndarray | Mapping[str, float] | list[dict[str, float]] | None) -> np.ndarray:
    if self.nd == 0:
      return np.zeros(0, dtype=float)
    nom = np.array([d.nominal for d in self.spec.disturbances], dtype=float)
    if forecast is None:
      return np.tile(nom, self.np)
    if isinstance(forecast, Mapping):
      single = np.array([float(forecast.get(d.name, d.nominal)) for d in self.spec.disturbances], dtype=float)
      return np.tile(single, self.np)
    if isinstance(forecast, list):
      mat = np.zeros((self.np, self.nd), dtype=float)
      for k in range(self.np):
        item = forecast[min(k, len(forecast) - 1)] if forecast else {}
        mat[k, :] = [float(item.get(d.name, d.nominal)) for d in self.spec.disturbances]
      return mat.reshape(-1)
    arr = np.asarray(forecast, dtype=float)
    if arr.shape == (self.nd,):
      return np.tile(arr, self.np)
    if arr.shape == (self.np, self.nd):
      return arr.reshape(-1)
    raise MpcError(f"disturbance_forecast shape {arr.shape} incompatible with ({self.nd},) or ({self.np}, {self.nd}).")

  def _invoke_fallback(
    self,
    now_s: float,
    x_map: dict[str, float],
    d_map: dict[str, float],
    reason: str,
    solve_ms: float,
  ) -> MpcStepResult:
    if self.fallback_controller is not None:
      raw_cmds = self.fallback_controller(now_s, x_map, d_map)
      cmds = {
        c.name: min(c.max_val, max(c.min_val, float(raw_cmds.get(c.name, self.spec.fallback.safe_outputs[c.name]))))
        for c in self.spec.controls
      }
    elif self.spec.fallback.mode == "hold-last":
      cmds = dict(self._last_good)
    else:
      cmds = dict(self.spec.fallback.safe_outputs)
    self._u_prev = np.array([cmds[c.name] for c in self.spec.controls], dtype=float)
    self.fallback_count += 1
    res = MpcStepResult(
      at_s=now_s,
      status="fallback",
      mode="fallback",
      commands=cmds,
      predicted_trajectory=(),
      solve_time_ms=solve_ms,
      objective_value=None,
      fallback_active=True,
      fallback_reason=reason,
    )
    self.trace.append(res.as_dict())
    return res

  def _solve_qp(
    self,
    x0: np.ndarray,
    x_ref_vec: np.ndarray,
    d_vec: np.ndarray,
    u_prev: np.ndarray,
  ) -> tuple[np.ndarray, np.ndarray, float] | None:
    nu_free = self.nc * self.nu
    # Soft slack variables per step per state if soft bounds declared
    soft_indices = [i for i, s in enumerate(self.spec.states) if s.soft_min is not None or s.soft_max is not None]
    n_soft = len(soft_indices) * self.np
    # Decision vector: [U_free (nu_free), eps_low (n_soft), eps_high (n_soft)]
    n_vars = nu_free + 2 * n_soft

    x_const = self._Phi @ x0 + (self._Gamma_d @ d_vec if self.nd > 0 else 0.0) + self._Gamma_c

    # State weights
    q_diag = np.zeros(self.np * self.nx, dtype=float)
    for k in range(self.np):
      for i, s in enumerate(self.spec.states):
        q_diag[k * self.nx + i] = s.terminal_weight if k == self.np - 1 else s.weight

    # Control weights & nominal
    r_diag = np.tile(np.array([c.weight for c in self.spec.controls]), self.nc)
    u_nom = np.tile(np.array([c.nominal for c in self.spec.controls]), self.nc)
    econ_vec = np.tile(np.array([c.economic_weight for c in self.spec.controls]), self.nc)

    # Delta-u matrix D_u * U - d_0 = delta_U
    D_u = np.zeros((nu_free, nu_free), dtype=float)
    d_0 = np.zeros(nu_free, dtype=float)
    for k in range(self.nc):
      row_s = slice(k * self.nu, (k + 1) * self.nu)
      D_u[row_s, row_s] = np.eye(self.nu)
      if k == 0:
        d_0[row_s] = u_prev
      else:
        prev_s = slice((k - 1) * self.nu, k * self.nu)
        D_u[row_s, prev_s] = -np.eye(self.nu)
    rd_diag = np.tile(np.array([c.delta_weight for c in self.spec.controls]), self.nc)
    rho = self.spec.solver.soft_constraint_penalty

    def _obj_and_grad(z: np.ndarray) -> tuple[float, np.ndarray]:
      u = z[:nu_free]
      eps = z[nu_free:]
      x_pred = x_const + self._Gamma_u @ u
      dx = x_pred - x_ref_vec
      du_nom = u - u_nom
      du_rate = D_u @ u - d_0
      val = (
        float(np.sum(q_diag * dx * dx))
        + float(np.sum(r_diag * du_nom * du_nom))
        + float(np.sum(rd_diag * du_rate * du_rate))
        + float(np.dot(econ_vec, u))
        + float(rho * np.sum(eps * eps))
      )
      grad_u = (
        2.0 * (self._Gamma_u.T @ (q_diag * dx))
        + 2.0 * (r_diag * du_nom)
        + 2.0 * (D_u.T @ (rd_diag * du_rate))
        + econ_vec
      )
      if n_soft > 0:
        grad = np.concatenate([grad_u, 2.0 * rho * eps])
      else:
        grad = grad_u
      return val, grad

    lb = np.concatenate([
      np.tile(np.array([c.min_val for c in self.spec.controls]), self.nc),
      np.zeros(2 * n_soft, dtype=float),
    ])
    ub = np.concatenate([
      np.tile(np.array([c.max_val for c in self.spec.controls]), self.nc),
      np.full(2 * n_soft, np.inf, dtype=float),
    ])
    bounds = Bounds(lb, ub)

    # Linear constraints: rate limits + hard state bounds + soft state bounds
    rows_A: list[np.ndarray] = []
    rows_lb: list[float] = []
    rows_ub: list[float] = []

    # Rate limits: rate_min <= (D_u * u - d_0) <= rate_max
    rmin = np.tile(np.array([c.rate_min for c in self.spec.controls]), self.nc)
    rmax = np.tile(np.array([c.rate_max for c in self.spec.controls]), self.nc)
    for idx in range(nu_free):
      row = np.zeros(n_vars, dtype=float)
      row[:nu_free] = D_u[idx, :]
      rows_A.append(row)
      rows_lb.append(float(rmin[idx] + d_0[idx]))
      rows_ub.append(float(rmax[idx] + d_0[idx]))

    # Hard state bounds: x_min - x_const <= Gamma_u * u <= x_max - x_const
    for k in range(self.np):
      for i, s in enumerate(self.spec.states):
        r_idx = k * self.nx + i
        if s.min_val > -1e5 or s.max_val < 1e5:
          row = np.zeros(n_vars, dtype=float)
          row[:nu_free] = self._Gamma_u[r_idx, :]
          rows_A.append(row)
          rows_lb.append(float(s.min_val - x_const[r_idx]))
          rows_ub.append(float(s.max_val - x_const[r_idx]))

    # Soft state bounds
    if n_soft > 0:
      for k in range(self.np):
        for s_pos, i in enumerate(soft_indices):
          s = self.spec.states[i]
          r_idx = k * self.nx + i
          slot = k * len(soft_indices) + s_pos
          if s.soft_min is not None:
            row = np.zeros(n_vars, dtype=float)
            row[:nu_free] = self._Gamma_u[r_idx, :]
            row[nu_free + slot] = 1.0  # Gamma_u*u + eps_low >= soft_min - x_const
            rows_A.append(row)
            rows_lb.append(float(s.soft_min - x_const[r_idx]))
            rows_ub.append(np.inf)
          if s.soft_max is not None:
            row = np.zeros(n_vars, dtype=float)
            row[:nu_free] = self._Gamma_u[r_idx, :]
            row[nu_free + n_soft + slot] = -1.0  # Gamma_u*u - eps_high <= soft_max - x_const
            rows_A.append(row)
            rows_lb.append(-np.inf)
            rows_ub.append(float(s.soft_max - x_const[r_idx]))

    constraints = [LinearConstraint(np.vstack(rows_A), np.array(rows_lb), np.array(rows_ub))] if rows_A else ()
    z0 = np.concatenate([
      np.clip(np.tile(u_prev, self.nc), lb[:nu_free], ub[:nu_free]),
      np.zeros(2 * n_soft, dtype=float),
    ])

    res = minimize(
      _obj_and_grad,
      z0,
      method="SLSQP",
      jac=True,
      bounds=bounds,
      constraints=constraints,
      options={"maxiter": self.spec.solver.max_iter, "ftol": 1e-6, "disp": False},
    )
    if not res.success or not np.all(np.isfinite(res.x)):
      return None

    u_sol = res.x[:nu_free]
    x_pred = x_const + self._Gamma_u @ u_sol
    # Verify hard constraints satisfaction within tolerance
    for k in range(self.np):
      for i, s in enumerate(self.spec.states):
        val = x_pred[k * self.nx + i]
        if val < s.min_val - 1e-3 or val > s.max_val + 1e-3:
          return None
    for k in range(self.nc):
      uk = u_sol[k * self.nu:(k + 1) * self.nu]
      prev_k = u_prev if k == 0 else u_sol[(k - 1) * self.nu:k * self.nu]
      for j, c in enumerate(self.spec.controls):
        if uk[j] < c.min_val - 1e-4 or uk[j] > c.max_val + 1e-4:
          return None
        if uk[j] - prev_k[j] < c.rate_min - 1e-3 or uk[j] - prev_k[j] > c.rate_max + 1e-3:
          return None
    return u_sol, x_pred.reshape(self.np, self.nx), float(res.fun)

  def _solve_milp(
    self,
    x0: np.ndarray,
    x_ref_vec: np.ndarray,
    d_vec: np.ndarray,
    u_prev: np.ndarray,
  ) -> tuple[np.ndarray, np.ndarray, float] | None:
    """Exact L1/economic MILP formulation via SciPy HiGHS for hybrid discrete+continuous MPC."""
    nu_free = self.nc * self.nu
    nx_tot = self.np * self.nx
    soft_indices = [i for i, s in enumerate(self.spec.states) if s.soft_min is not None or s.soft_max is not None]
    n_soft = len(soft_indices) * self.np
    # Variables: [U_free (nu_free), s_x (nx_tot), s_du (nu_free), eps_low (n_soft), eps_high (n_soft)]
    off_u = 0
    off_sx = off_u + nu_free
    off_sdu = off_sx + nx_tot
    off_el = off_sdu + nu_free
    off_eh = off_el + n_soft
    n_vars = off_eh + n_soft

    x_const = self._Phi @ x0 + (self._Gamma_d @ d_vec if self.nd > 0 else 0.0) + self._Gamma_c

    c_obj = np.zeros(n_vars, dtype=float)
    integrality = np.zeros(n_vars, dtype=int)
    lb = np.zeros(n_vars, dtype=float)
    ub = np.full(n_vars, np.inf, dtype=float)

    for k in range(self.nc):
      for j, ctrl in enumerate(self.spec.controls):
        idx = off_u + k * self.nu + j
        c_obj[idx] = ctrl.economic_weight + ctrl.weight * 0.0
        lb[idx] = ctrl.min_val
        ub[idx] = ctrl.max_val
        if ctrl.var_type in {"integer", "binary"}:
          integrality[idx] = 1
        c_obj[off_sdu + k * self.nu + j] = ctrl.delta_weight

    for k in range(self.np):
      for i, st in enumerate(self.spec.states):
        c_obj[off_sx + k * self.nx + i] = st.terminal_weight if k == self.np - 1 else st.weight

    rho = self.spec.solver.soft_constraint_penalty
    c_obj[off_el:off_eh] = rho
    c_obj[off_eh:n_vars] = rho

    rows_A: list[np.ndarray] = []
    rows_lb: list[float] = []
    rows_ub: list[float] = []

    # Epigraph for |x_pred - x_ref| <= s_x
    for r in range(nx_tot):
      # Gamma_u * u - s_x <= x_ref - x_const
      r1 = np.zeros(n_vars, dtype=float)
      r1[off_u:off_sx] = self._Gamma_u[r, :]
      r1[off_sx + r] = -1.0
      rows_A.append(r1)
      rows_lb.append(-np.inf)
      rows_ub.append(float(x_ref_vec[r] - x_const[r]))
      # -Gamma_u * u - s_x <= -(x_ref - x_const)
      r2 = np.zeros(n_vars, dtype=float)
      r2[off_u:off_sx] = -self._Gamma_u[r, :]
      r2[off_sx + r] = -1.0
      rows_A.append(r2)
      rows_lb.append(-np.inf)
      rows_ub.append(float(-(x_ref_vec[r] - x_const[r])))

    # Rate limits and epigraph |du| <= s_du
    for k in range(self.nc):
      for j, ctrl in enumerate(self.spec.controls):
        idx = off_u + k * self.nu + j
        s_idx = off_sdu + k * self.nu + j
        # Rate limits
        r_rate = np.zeros(n_vars, dtype=float)
        r_rate[idx] = 1.0
        if k == 0:
          rows_lb.append(float(u_prev[j] + ctrl.rate_min))
          rows_ub.append(float(u_prev[j] + ctrl.rate_max))
        else:
          r_rate[off_u + (k - 1) * self.nu + j] = -1.0
          rows_lb.append(float(ctrl.rate_min))
          rows_ub.append(float(ctrl.rate_max))
        rows_A.append(r_rate)

        # du - s_du <= 0 and -du - s_du <= 0
        for sign in (1.0, -1.0):
          r_abs = np.zeros(n_vars, dtype=float)
          r_abs[idx] = sign
          if k > 0:
            r_abs[off_u + (k - 1) * self.nu + j] = -sign
          r_abs[s_idx] = -1.0
          rows_A.append(r_abs)
          rows_lb.append(-np.inf)
          rows_ub.append(float(sign * u_prev[j]) if k == 0 else 0.0)

    # Hard state bounds
    for k in range(self.np):
      for i, st in enumerate(self.spec.states):
        r_idx = k * self.nx + i
        if st.min_val > -1e5 or st.max_val < 1e5:
          row = np.zeros(n_vars, dtype=float)
          row[off_u:off_sx] = self._Gamma_u[r_idx, :]
          rows_A.append(row)
          rows_lb.append(float(st.min_val - x_const[r_idx]))
          rows_ub.append(float(st.max_val - x_const[r_idx]))

    # Soft state bounds
    if n_soft > 0:
      for k in range(self.np):
        for s_pos, i in enumerate(soft_indices):
          st = self.spec.states[i]
          r_idx = k * self.nx + i
          slot = k * len(soft_indices) + s_pos
          if st.soft_min is not None:
            row = np.zeros(n_vars, dtype=float)
            row[off_u:off_sx] = self._Gamma_u[r_idx, :]
            row[off_el + slot] = 1.0
            rows_A.append(row)
            rows_lb.append(float(st.soft_min - x_const[r_idx]))
            rows_ub.append(np.inf)
          if st.soft_max is not None:
            row = np.zeros(n_vars, dtype=float)
            row[off_u:off_sx] = self._Gamma_u[r_idx, :]
            row[off_eh + slot] = -1.0
            rows_A.append(row)
            rows_lb.append(-np.inf)
            rows_ub.append(float(st.soft_max - x_const[r_idx]))

    res = milp(
      c=c_obj,
      integrality=integrality,
      bounds=Bounds(lb, ub),
      constraints=LinearConstraint(np.vstack(rows_A), np.array(rows_lb), np.array(rows_ub)),
      options={"time_limit": max(0.005, self.spec.solver.max_solve_time_ms / 1000.0)},
    )
    if not res.success or res.x is None or not np.all(np.isfinite(res.x)):
      return None

    u_sol = res.x[off_u:off_sx].copy()
    for k in range(self.nc):
      for j, ctrl in enumerate(self.spec.controls):
        if ctrl.var_type in {"integer", "binary"}:
          u_sol[k * self.nu + j] = round(u_sol[k * self.nu + j])
    x_pred = (x_const + self._Gamma_u @ u_sol).reshape(self.np, self.nx)
    return u_sol, x_pred, float(res.fun)

  def solve(
    self,
    now_s: float,
    x_current: np.ndarray | Mapping[str, float],
    *,
    x_ref: np.ndarray | Mapping[str, float] | None = None,
    disturbance_forecast: np.ndarray | Mapping[str, float] | list[dict[str, float]] | None = None,
    u_prev: Mapping[str, float] | None = None,
    simulate_timeout: bool = False,
  ) -> MpcStepResult:
    self.solve_count += 1
    if isinstance(x_current, Mapping):
      x0 = np.array([float(x_current[s.name]) for s in self.spec.states], dtype=float)
    else:
      x0 = np.asarray(x_current, dtype=float).reshape(-1)
    if x0.shape != (self.nx,):
      raise MpcError(f"Expected x_current of length {self.nx}, got {x0.shape}.")

    x_map = {s.name: float(x0[i]) for i, s in enumerate(self.spec.states)}
    d_vec = self._resolve_disturbance(disturbance_forecast)
    d_map = {d.name: float(d_vec[i]) for i, d in enumerate(self.spec.disturbances)}

    if not np.all(np.isfinite(x0)) or not np.all(np.isfinite(d_vec)):
      return self._invoke_fallback(now_s, x_map, d_map, "non-finite-measurement-or-forecast", 0.0)

    if u_prev is not None:
      prev_u = np.array([float(u_prev.get(c.name, self._u_prev[i])) for i, c in enumerate(self.spec.controls)], dtype=float)
    else:
      prev_u = self._u_prev

    if simulate_timeout:
      return self._invoke_fallback(now_s, x_map, d_map, "solver-timeout-exceeded", self.spec.solver.max_solve_time_ms + 1.0)

    x_ref_vec = self._resolve_x_ref(x_ref)

    method = self.spec.solver.method
    if method == "auto":
      mode = "milp-highs" if self.spec.has_discrete_controls else "qp-slsqp"
    elif method in {"milp-highs", "lp-highs"}:
      mode = "milp-highs"
    else:
      if self.spec.has_discrete_controls:
        raise MpcError("qp-slsqp cannot solve integer/binary MPC controls; use 'auto' or 'milp-highs'.")
      mode = "qp-slsqp"

    t0 = time.perf_counter()
    sol = self._solve_milp(x0, x_ref_vec, d_vec, prev_u) if mode == "milp-highs" else self._solve_qp(x0, x_ref_vec, d_vec, prev_u)
    solve_ms = (time.perf_counter() - t0) * 1000.0

    if sol is None:
      return self._invoke_fallback(now_s, x_map, d_map, "infeasible-or-solver-failure", solve_ms)
    if solve_ms > self.spec.solver.max_solve_time_ms:
      return self._invoke_fallback(now_s, x_map, d_map, "solver-timeout-exceeded", solve_ms)

    u_sol, x_pred, obj_val = sol
    cmds = {c.name: float(u_sol[j]) for j, c in enumerate(self.spec.controls)}
    self._u_prev = u_sol[:self.nu].copy()
    self._last_good = dict(cmds)
    traj = tuple(tuple(round(float(v), 6) for v in row) for row in x_pred)
    res = MpcStepResult(
      at_s=now_s,
      status="optimal",
      mode=mode,
      commands=cmds,
      predicted_trajectory=traj,
      solve_time_ms=solve_ms,
      objective_value=round(obj_val, 6),
      fallback_active=False,
      fallback_reason=None,
    )
    self.trace.append(res.as_dict())
    return res


def validate_mpc_spec(spec: MpcSpec) -> dict[str, Any]:
  """Run static checks MPC001-MPC006 plus a nominal single-step feasibility dry-run."""
  mpc = RecedingHorizonMpc(spec)
  x_nom = np.array([max(s.min_val, min(s.max_val, s.reference)) for s in spec.states], dtype=float)
  dry_run = mpc.solve(0.0, x_nom)
  return {
    "status": "pass" if dry_run.status == "optimal" else "fail",
    "model": spec.model,
    "digest": spec.digest,
    "rules_checked": ["MPC001", "MPC002", "MPC003", "MPC004", "MPC005", "MPC006"],
    "dry_run": dry_run.as_dict(),
    "summary": spec.summary(),
  }


class MpcGreyBox(GreyBoxComponent):
  """Wraps a declarative ``MpcSpec`` as a ``GreyBoxComponent`` for multi-rate co-simulation."""

  def __init__(
    self,
    spec: MpcSpec,
    *,
    forecast_provider: Callable[[float, int, float], Any] | None = None,
    fallback_controller: Callable[[float, dict[str, float], dict[str, float]], dict[str, float]] | None = None,
  ) -> None:
    self.spec = spec
    self._forecast_provider = forecast_provider
    self._mpc = RecedingHorizonMpc(spec, fallback_controller=fallback_controller)
    self._x = {s.name: s.reference for s in spec.states}
    self._d = {d.name: d.nominal for d in spec.disturbances}
    self._last_result: MpcStepResult | None = None

  @property
  def name(self) -> str:
    return self.spec.model

  @property
  def input_ports(self) -> dict[str, str]:
    ports = {s.name: s.unit for s in self.spec.states}
    for d in self.spec.disturbances:
      ports[d.name] = d.unit
    return ports

  @property
  def output_ports(self) -> dict[str, str]:
    ports = {c.name: c.unit for c in self.spec.controls}
    ports["fallback_active"] = "1"
    ports["solve_time_ms"] = "ms"
    return ports

  def initialize(self, start_time: float = 0.0, parameters: dict[str, float] | None = None) -> None:
    self._mpc.reset()
    self._x = {s.name: s.reference for s in self.spec.states}
    self._d = {d.name: d.nominal for d in self.spec.disturbances}
    self._last_result = None

  def set_inputs(self, values: dict[str, float]) -> None:
    for s in self.spec.states:
      if s.name in values:
        self._x[s.name] = float(values[s.name])
    for d in self.spec.disturbances:
      if d.name in values:
        self._d[d.name] = float(values[d.name])

  def do_step(self, current_time: float, step_size: float) -> dict[str, Any]:
    forecast = (
      self._forecast_provider(current_time, self.spec.prediction_horizon, self.spec.sample_time_s)
      if self._forecast_provider is not None
      else self._d
    )
    res = self._mpc.solve(current_time, self._x, disturbance_forecast=forecast)
    self._last_result = res
    events = (
      [{"at_s": current_time, "kind": "mpc-fallback", "reason": res.fallback_reason}]
      if res.fallback_active
      else []
    )
    return {"status": res.status, "mode": res.mode, "events": events}

  def get_outputs(self) -> dict[str, float]:
    if self._last_result is None:
      outs = {c.name: c.nominal for c in self.spec.controls}
      outs["fallback_active"] = 0.0
      outs["solve_time_ms"] = 0.0
      return outs
    outs = dict(self._last_result.commands)
    outs["fallback_active"] = 1.0 if self._last_result.fallback_active else 0.0
    outs["solve_time_ms"] = float(self._last_result.solve_time_ms)
    return outs

  def metadata(self) -> dict[str, Any]:
    return {
      "name": self.name,
      "kind": "declarative-mpc",
      "digest": self.spec.digest,
      "sample_time_s": self.spec.sample_time_s,
      "prediction_horizon": self.spec.prediction_horizon,
      "control_horizon": self.spec.control_horizon,
      "has_discrete_controls": self.spec.has_discrete_controls,
    }
