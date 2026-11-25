"""Tests for declarative MPC contracts, ZOH discretization, QP/MILP solvers, and fallback chains."""

from __future__ import annotations

import copy
import math
from pathlib import Path

import numpy as np
import pytest

from texsys.mpc import (
  MpcError,
  MpcGreyBox,
  RecedingHorizonMpc,
  load_mpc_spec,
  parse_mpc_spec,
  validate_mpc_spec,
)


ROOT = Path(__file__).resolve().parents[1]
MPC_PDK_PATH = ROOT / "packages/controls/src/library/modules/mpc-supervisor/assets/mpc.json"


def _two_state_continuous_mpc_payload(*, max_x2: float = 38.0) -> dict:
  # Continuous plant:
  #   dx1/dt = -0.05*(x1 - u) + 0.03*(x2 - x1)
  #   dx2/dt = 0.06*(x1 - x2) + 0.08*d
  return {
    "schema_version": 1,
    "kind": "mpc-spec",
    "model": "cont-thermal-storage-mpc",
    "state": "assumed",
    "source": "Continuous-time ZOH test model",
    "sample_time_s": 10.0,
    "prediction_horizon": 8,
    "control_horizon": 5,
    "states": [
      {
        "name": "x_buf",
        "unit": "degC",
        "min": 10.0,
        "max": 35.0,
        "soft_min": 16.0,
        "soft_max": 26.0,
        "reference": 22.0,
        "weight": 0.2,
        "terminal_weight": 0.4,
      },
      {
        "name": "x_proc",
        "unit": "degC",
        "min": 15.0,
        "max": max_x2,
        "soft_min": 24.0,
        "soft_max": 35.0,
        "reference": 32.0,
        "weight": 2.0,
        "terminal_weight": 5.0,
      },
    ],
    "controls": [
      {
        "name": "u_cmd",
        "unit": "degC",
        "type": "continuous",
        "min": 14.0,
        "max": 28.0,
        "rate_min": -3.0,
        "rate_max": 3.0,
        "nominal": 22.0,
        "weight": 0.05,
        "delta_weight": 0.2,
        "economic_weight": -0.02,
      },
    ],
    "disturbances": [
      {"name": "d_load", "unit": "1", "nominal": 1.0},
    ],
    "prediction_model": {
      "form": "linear-continuous-ss",
      "A": [
        [-0.08, 0.03],
        [0.06, -0.06],
      ],
      "B": [
        [0.05],
        [0.0],
      ],
      "E": [
        [0.0],
        [0.55],
      ],
      "c": [0.0, 0.0],
    },
    "solver": {
      "method": "qp-slsqp",
      "max_solve_time_ms": 500.0,
      "soft_constraint_penalty": 250.0,
      "max_iter": 100,
    },
    "fallback": {
      "mode": "safe-nominal",
      "safe_outputs": {"u_cmd": 16.0},
    },
  }


def test_official_mpc_pdk_validates_and_zoh_discretization_matches_analytical():
  spec = load_mpc_spec(MPC_PDK_PATH)
  rep = validate_mpc_spec(spec)
  assert rep["status"] == "pass"

  # Continuous scalar decay dx/dt = -0.1*x + 0.1*u + 0.0*d + 0.0, dt=10 -> Ad = exp(-1), Bd = 1 - exp(-1)
  scalar_payload = {
    "schema_version": 1,
    "kind": "mpc-spec",
    "model": "scalar-zoh-check",
    "state": "known",
    "source": "Analytical ZOH test",
    "sample_time_s": 10.0,
    "prediction_horizon": 3,
    "control_horizon": 2,
    "states": [{"name": "x", "unit": "1", "min": -100.0, "max": 100.0, "reference": 5.0, "weight": 1.0}],
    "controls": [{"name": "u", "unit": "1", "min": 0.0, "max": 20.0, "nominal": 5.0}],
    "disturbances": [],
    "prediction_model": {
      "form": "linear-continuous-ss",
      "A": [[-0.1]],
      "B": [[0.1]],
      "E": [[]],
      "c": [0.0],
    },
    "fallback": {"mode": "safe-nominal", "safe_outputs": {"u": 5.0}},
  }
  scalar_spec = parse_mpc_spec(scalar_payload)
  Ad, Bd, _, _ = scalar_spec.prediction_model.matrices()
  assert math.isclose(Ad[0, 0], math.exp(-1.0), rel_tol=1e-9)
  assert math.isclose(Bd[0, 0], 1.0 - math.exp(-1.0), rel_tol=1e-9)


def test_predictive_mpc_precools_ahead_of_announced_disturbance_step():
  spec = parse_mpc_spec(_two_state_continuous_mpc_payload(max_x2=45.0))
  A, B, E, c = spec.prediction_model.matrices()

  def _simulate(with_preview: bool) -> tuple[float, float]:
    mpc = RecedingHorizonMpc(spec)
    x = np.array([22.0, 32.0], dtype=float)
    peak_x2 = x[1]
    u_before_step = 22.0
    for step in range(12):
      t = step * spec.sample_time_s
      d_actual = 1.0 if step < 4 else 1.85
      if with_preview:
        forecast = [
          {"d_load": 1.0 if (step + k) < 4 else 1.85}
          for k in range(spec.prediction_horizon)
        ]
      else:
        forecast = {"d_load": d_actual}
      res = mpc.solve(t, x, disturbance_forecast=forecast)
      assert res.status == "optimal"
      u = res.commands["u_cmd"]
      if step == 3:
        u_before_step = u
      x = A @ x + B @ np.array([u]) + E @ np.array([d_actual]) + c
      peak_x2 = max(peak_x2, float(x[1]))
    return peak_x2, u_before_step

  peak_preview, u_pre_preview = _simulate(with_preview=True)
  peak_reactive, u_pre_reactive = _simulate(with_preview=False)
  # Predictive MPC starts precooling BEFORE step 4 and lowers peak temperature!
  assert u_pre_preview < u_pre_reactive - 0.5
  assert peak_preview < peak_reactive


def test_milp_highs_hybrid_discrete_plus_continuous_mpc():
  payload = {
    "schema_version": 1,
    "kind": "mpc-spec",
    "model": "hybrid-milp-mpc",
    "state": "assumed",
    "source": "MILP joint binary + continuous dispatch test",
    "sample_time_s": 10.0,
    "prediction_horizon": 4,
    "control_horizon": 3,
    "states": [
      {
        "name": "x_temp",
        "unit": "degC",
        "min": 15.0,
        "max": 35.0,
        "reference": 25.0,
        "weight": 2.0,
        "terminal_weight": 4.0,
      },
    ],
    "controls": [
      {
        "name": "u_enable",
        "unit": "1",
        "type": "binary",
        "min": 0.0,
        "max": 1.0,
        "rate_min": -1.0,
        "rate_max": 1.0,
        "nominal": 0.0,
        "delta_weight": 0.1,
        "economic_weight": 0.5,
      },
      {
        "name": "u_power",
        "unit": "1",
        "type": "continuous",
        "min": 0.0,
        "max": 1.0,
        "rate_min": -0.5,
        "rate_max": 0.5,
        "nominal": 0.5,
        "delta_weight": 0.05,
        "economic_weight": 0.2,
      },
    ],
    "disturbances": [
      {"name": "d_heat", "unit": "1", "nominal": 1.0},
    ],
    "prediction_model": {
      "form": "linear-discrete-ss",
      "A": [[0.9]],
      "B": [[-1.5, -2.0]],
      "E": [[3.5]],
      "c": [0.0],
    },
    "solver": {
      "method": "auto",
      "max_solve_time_ms": 500.0,
      "soft_constraint_penalty": 200.0,
    },
    "fallback": {
      "mode": "safe-nominal",
      "safe_outputs": {"u_enable": 1.0, "u_power": 1.0},
    },
  }
  spec = parse_mpc_spec(payload)
  assert spec.has_discrete_controls is True
  mpc = RecedingHorizonMpc(spec)
  # High initial temp requires binary enable=1 and positive continuous power
  res_hot = mpc.solve(0.0, {"x_temp": 30.0}, disturbance_forecast={"d_heat": 1.2})
  assert res_hot.status == "optimal"
  assert res_hot.mode == "milp-highs"
  assert res_hot.commands["u_enable"] == 1.0
  assert res_hot.commands["u_power"] > 0.2


def test_mpc_triggers_deterministic_fallback_on_infeasibility_and_timeout():
  spec = parse_mpc_spec(_two_state_continuous_mpc_payload(max_x2=34.0))
  custom_called = []

  def _l1_fb(_t: float, _x: dict[str, float], _d: dict[str, float]) -> dict[str, float]:
    custom_called.append(True)
    return {"u_cmd": 15.0}

  mpc = RecedingHorizonMpc(spec, fallback_controller=_l1_fb)
  # 1. Impossible initial state + disturbance violates hard bound max_x2=34.0 -> fallback
  res_inf = mpc.solve(0.0, {"x_buf": 34.0, "x_proc": 33.9}, disturbance_forecast={"d_load": 5.0})
  assert res_inf.status == "fallback"
  assert res_inf.fallback_active is True
  assert res_inf.mode == "fallback"
  assert res_inf.commands["u_cmd"] == 15.0
  assert len(custom_called) == 1

  # 2. Timeout simulation triggers fallback without custom callback -> safe_outputs
  mpc_default = RecedingHorizonMpc(spec)
  res_to = mpc_default.solve(10.0, {"x_buf": 22.0, "x_proc": 32.0}, simulate_timeout=True)
  assert res_to.fallback_active is True
  assert res_to.fallback_reason == "solver-timeout-exceeded"
  assert res_to.commands["u_cmd"] == 16.0

  # MpcGreyBox exposes fallback_active port
  gb = MpcGreyBox(spec)
  gb.initialize()
  gb.set_inputs({"x_buf": 34.0, "x_proc": 33.9, "d_load": 5.0})
  ev = gb.do_step(0.0, 10.0)
  assert gb.get_outputs()["fallback_active"] == 1.0
  assert ev["events"][0]["kind"] == "mpc-fallback"


def test_mpc_static_validation_rejects_missing_fallback_and_bad_matrices():
  no_fb = copy.deepcopy(_two_state_continuous_mpc_payload())
  del no_fb["fallback"]
  with pytest.raises(MpcError, match="fallback"):
    parse_mpc_spec(no_fb)

  bad_mat = copy.deepcopy(_two_state_continuous_mpc_payload())
  bad_mat["prediction_model"]["B"] = [[0.1]]  # 1 row instead of 2
  with pytest.raises(MpcError, match="expected 2 rows"):
    parse_mpc_spec(bad_mat)

  bad_hor = copy.deepcopy(_two_state_continuous_mpc_payload())
  bad_hor["control_horizon"] = 10
  with pytest.raises(MpcError, match="horizon"):
    parse_mpc_spec(bad_hor)
