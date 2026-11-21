"""Closed-loop discrete PID controller, multi-unit staging state machine, and oscillation detector."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math
from typing import Any

from texsys.fmi import GreyBoxComponent


def _finite(value: Any) -> bool:
  return type(value) in (int, float) and math.isfinite(float(value))


@dataclass(frozen=True)
class PidTuning:
  kp: float
  ki: float = 0.0
  kd: float = 0.0
  output_min: float = 0.0
  output_max: float = 1.0
  deadband: float = 0.0
  max_rate_per_s: float = 1.0
  derivative_filter_s: float = 1.0
  dead_time_s: float = 0.0
  reverse_acting: bool = False
  fail_safe_output: float = 1.0

  def __post_init__(self) -> None:
    if not all(_finite(x) for x in (
      self.kp, self.ki, self.kd, self.output_min, self.output_max,
      self.deadband, self.max_rate_per_s, self.derivative_filter_s,
      self.dead_time_s, self.fail_safe_output,
    )):
      raise ValueError("PID tuning parameters must be finite numbers.")
    if self.output_max <= self.output_min:
      raise ValueError("PID output_max must exceed output_min.")
    if self.deadband < 0 or self.max_rate_per_s <= 0 or self.dead_time_s < 0 or self.derivative_filter_s <= 0:
      raise ValueError("PID deadband/dead_time must be >= 0 and rate/filter must be > 0.")


class DiscretePidController:
  """Industrial discrete PID with anti-windup, dead-time delay, slew-rate limit, and quality fallback."""

  def __init__(self, tuning: PidTuning, *, initial_output: float | None = None) -> None:
    self.tuning = tuning
    init_u = tuning.output_min if initial_output is None else float(initial_output)
    self._output = min(tuning.output_max, max(tuning.output_min, init_u))
    self._integral = self._output
    self._prev_error = 0.0
    self._d_filtered = 0.0
    self._initialized = False
    self._delay_buffer: deque[tuple[float, float, str]] = deque()
    self.trace: list[dict[str, Any]] = []

  @property
  def output(self) -> float:
    return self._output

  def reset(self, initial_output: float | None = None) -> None:
    init_u = self.tuning.output_min if initial_output is None else float(initial_output)
    self._output = min(self.tuning.output_max, max(self.tuning.output_min, init_u))
    self._integral = self._output
    self._prev_error = 0.0
    self._d_filtered = 0.0
    self._initialized = False
    self._delay_buffer.clear()
    self.trace.clear()

  def _delayed_sample(self, now_s: float, measurement: float, quality: str) -> tuple[float, str]:
    if self.tuning.dead_time_s <= 0.0:
      return measurement, quality
    self._delay_buffer.append((now_s, measurement, quality))
    target_t = now_s - self.tuning.dead_time_s
    chosen_m, chosen_q = self._delay_buffer[0][1], self._delay_buffer[0][2]
    while len(self._delay_buffer) > 1 and self._delay_buffer[1][0] <= target_t + 1e-9:
      self._delay_buffer.popleft()
      chosen_m, chosen_q = self._delay_buffer[0][1], self._delay_buffer[0][2]
    return chosen_m, chosen_q

  def step(
    self,
    now_s: float,
    measurement: float,
    setpoint: float,
    dt_s: float,
    *,
    quality: str = "good",
  ) -> float:
    if not (_finite(now_s) and _finite(measurement) and _finite(setpoint) and _finite(dt_s) and dt_s > 0):
      raise ValueError("PID step requires finite time, measurement, setpoint, and positive dt_s.")
    if quality not in {"good", "bad", "stale"}:
      raise ValueError(f"Unsupported signal quality: {quality!r}")

    meas, eff_quality = self._delayed_sample(now_s, float(measurement), quality)
    if eff_quality != "good":
      # Fail-safe slew toward configured safe output (e.g., 100% cooling speed on sensor fault).
      max_delta = self.tuning.max_rate_per_s * dt_s
      target = min(self.tuning.output_max, max(self.tuning.output_min, self.tuning.fail_safe_output))
      delta = max(-max_delta, min(max_delta, target - self._output))
      self._output += delta
      self._integral = self._output
      self.trace.append({"at_s": now_s, "quality": eff_quality, "output": self._output, "mode": "fail-safe"})
      return self._output

    raw_error = (float(setpoint) - meas) if self.tuning.reverse_acting else (meas - float(setpoint))
    if abs(raw_error) <= self.tuning.deadband:
      error = 0.0
    else:
      error = raw_error - math.copysign(self.tuning.deadband, raw_error)

    if not self._initialized:
      self._prev_error = error
      self._initialized = True

    # Filtered derivative term
    raw_d = (error - self._prev_error) / dt_s
    alpha = dt_s / (self.tuning.derivative_filter_s + dt_s)
    self._d_filtered += alpha * (raw_d - self._d_filtered)
    self._prev_error = error

    p_term = self.tuning.kp * error
    d_term = self.tuning.kd * self._d_filtered

    # Conditional integration (anti-windup)
    candidate_integral = self._integral + self.tuning.ki * error * dt_s
    raw_cmd = p_term + candidate_integral + d_term
    saturated_high = raw_cmd > self.tuning.output_max and error > 0
    saturated_low = raw_cmd < self.tuning.output_min and error < 0
    if not (saturated_high or saturated_low):
      self._integral = min(self.tuning.output_max, max(self.tuning.output_min, candidate_integral))

    unslewed = min(self.tuning.output_max, max(self.tuning.output_min, p_term + self._integral + d_term))
    max_delta = self.tuning.max_rate_per_s * dt_s
    delta = max(-max_delta, min(max_delta, unslewed - self._output))
    self._output = min(self.tuning.output_max, max(self.tuning.output_min, self._output + delta))
    return self._output


class PidGreyBox(GreyBoxComponent):
  """Wraps ``DiscretePidController`` as a ``GreyBoxComponent`` for heterogeneous co-simulation."""

  def __init__(
    self,
    tuning: PidTuning,
    *,
    meas_unit: str = "degC",
    output_unit: str = "1",
    initial_output: float = 0.5,
  ) -> None:
    self._controller = DiscretePidController(tuning, initial_output=initial_output)
    self._initial_output = initial_output
    self._meas_unit = meas_unit
    self._output_unit = output_unit
    self._meas = 0.0
    self._sp = 0.0

  @property
  def name(self) -> str:
    return "DiscretePidGreyBox"

  @property
  def input_ports(self) -> dict[str, str]:
    return {"measurement": self._meas_unit, "setpoint": self._meas_unit}

  @property
  def output_ports(self) -> dict[str, str]:
    return {"command": self._output_unit}

  def initialize(self, start_time: float = 0.0, parameters: dict[str, float] | None = None) -> None:
    self._controller.reset(self._initial_output)

  def set_inputs(self, values: dict[str, float]) -> None:
    if "measurement" in values:
      self._meas = float(values["measurement"])
    if "setpoint" in values:
      self._sp = float(values["setpoint"])

  def do_step(self, current_time: float, step_size: float) -> dict[str, Any]:
    cmd = self._controller.step(current_time, self._meas, self._sp, step_size)
    return {"command": cmd}

  def get_outputs(self) -> dict[str, float]:
    return {"command": self._controller.output}

  def metadata(self) -> dict[str, Any]:
    return {
      "name": self.name,
      "kind": "python-pid-controller",
      "kp": self._controller.tuning.kp,
      "ki": self._controller.tuning.ki,
      "kd": self._controller.tuning.kd,
      "dead_time_s": self._controller.tuning.dead_time_s,
    }


@dataclass(frozen=True)
class StagingConfig:
  total_units: int
  min_active: int = 1
  stage_up_load_ratio: float = 0.85
  stage_down_load_ratio: float = 0.45
  stage_up_delay_s: float = 15.0
  stage_down_delay_s: float = 45.0
  min_on_s: float = 60.0
  min_off_s: float = 60.0

  def __post_init__(self) -> None:
    if self.total_units < 1 or not (1 <= self.min_active <= self.total_units):
      raise ValueError("Invalid total_units / min_active in StagingConfig.")
    if not (0.0 < self.stage_down_load_ratio < self.stage_up_load_ratio <= 1.0):
      raise ValueError("Staging thresholds must satisfy 0 < stage_down < stage_up <= 1.")
    if any(x < 0 for x in (self.stage_up_delay_s, self.stage_down_delay_s, self.min_on_s, self.min_off_s)):
      raise ValueError("Staging timers must be non-negative.")


class StagingStateMachine:
  """Multi-unit lead-lag staging controller with hysteresis and anti-short-cycling dwell timers."""

  def __init__(self, config: StagingConfig, *, initial_active: int | None = None) -> None:
    self.config = config
    self.active_units = config.min_active if initial_active is None else max(
      config.min_active, min(config.total_units, initial_active),
    )
    self._last_stage_up_s = -1e9
    self._last_stage_down_s = -1e9
    self._up_pending_since_s: float | None = None
    self._down_pending_since_s: float | None = None
    self.stage_transitions = 0
    self.trace: list[dict[str, Any]] = []

  def step(self, now_s: float, total_load_kw: float, unit_capacity_kw: float, *, available_units: int | None = None) -> int:
    if unit_capacity_kw <= 0:
      raise ValueError("unit_capacity_kw must be positive.")
    max_avail = self.config.total_units if available_units is None else max(0, min(self.config.total_units, available_units))
    if self.active_units > max_avail:
      prev = self.active_units
      self.active_units = max_avail
      self.stage_transitions += 1
      self.trace.append({"at_s": now_s, "event": "forced-derate", "from": prev, "to": self.active_units})

    if self.active_units == 0 and max_avail > 0:
      self.active_units = min(self.config.min_active, max_avail)
      self._last_stage_up_s = now_s
      self.stage_transitions += 1
      self.trace.append({"at_s": now_s, "event": "restart-min", "to": self.active_units})
      return self.active_units

    if self.active_units == 0:
      return 0

    load_ratio = max(0.0, total_load_kw) / (self.active_units * unit_capacity_kw)

    # Check stage-up condition
    if load_ratio >= self.config.stage_up_load_ratio and self.active_units < max_avail:
      self._down_pending_since_s = None
      if self._up_pending_since_s is None:
        self._up_pending_since_s = now_s
      dwell_ok = (now_s - self._last_stage_down_s) >= self.config.min_off_s
      delay_ok = (now_s - self._up_pending_since_s) >= self.config.stage_up_delay_s
      if dwell_ok and delay_ok:
        prev = self.active_units
        self.active_units += 1
        self._last_stage_up_s = now_s
        self._up_pending_since_s = None
        self.stage_transitions += 1
        self.trace.append({"at_s": now_s, "event": "stage-up", "from": prev, "to": self.active_units, "load_ratio": round(load_ratio, 4)})
      return self.active_units

    # Check stage-down condition
    if load_ratio <= self.config.stage_down_load_ratio and self.active_units > self.config.min_active:
      self._up_pending_since_s = None
      # Verify post-shed load will not immediately breach stage_up_load_ratio.
      next_ratio = max(0.0, total_load_kw) / ((self.active_units - 1) * unit_capacity_kw)
      if next_ratio < self.config.stage_up_load_ratio:
        if self._down_pending_since_s is None:
          self._down_pending_since_s = now_s
        dwell_ok = (now_s - self._last_stage_up_s) >= self.config.min_on_s
        delay_ok = (now_s - self._down_pending_since_s) >= self.config.stage_down_delay_s
        if dwell_ok and delay_ok:
          prev = self.active_units
          self.active_units -= 1
          self._last_stage_down_s = now_s
          self._down_pending_since_s = None
          self.stage_transitions += 1
          self.trace.append({"at_s": now_s, "event": "stage-down", "from": prev, "to": self.active_units, "load_ratio": round(load_ratio, 4)})
      return self.active_units

    self._up_pending_since_s = None
    self._down_pending_since_s = None
    return self.active_units


def analyze_oscillation(
  times_s: list[float],
  values: list[float],
  *,
  setpoint: float | None = None,
  analysis_start_s: float = 0.0,
  tail_window_s: float = 60.0,
  max_tail_p2p: float = 0.6,
  max_decay_ratio: float = 0.55,
  min_oscillation_cycles: int = 3,
) -> dict[str, Any]:
  """Quantify closed-loop hunting/oscillation via extrema, decay ratio, and tail amplitude."""
  if len(times_s) != len(values) or len(times_s) < 5:
    return {
      "classification": "indeterminate",
      "reason": "insufficient-samples",
      "tail_peak_to_peak": None,
      "decay_ratio": None,
      "estimated_period_s": None,
      "extrema_count": 0,
    }

  pairs = [(t, v) for t, v in zip(times_s, values, strict=True) if t >= analysis_start_s]
  if len(pairs) < 5:
    return {
      "classification": "indeterminate",
      "reason": "insufficient-window-samples",
      "tail_peak_to_peak": None,
      "decay_ratio": None,
      "estimated_period_s": None,
      "extrema_count": 0,
    }

  ts = [p[0] for p in pairs]
  vs = [p[1] for p in pairs]
  end_t = ts[-1]
  tail_start = max(ts[0], end_t - tail_window_s)
  tail_vals = [v for t, v in pairs if t >= tail_start]
  tail_p2p = (max(tail_vals) - min(tail_vals)) if tail_vals else 0.0
  ref = float(setpoint) if setpoint is not None else (sum(tail_vals) / len(tail_vals))

  # Identify strict local maxima and minima (ignoring flat numerical noise < 1e-4).
  peaks: list[tuple[float, float]] = []
  troughs: list[tuple[float, float]] = []
  for i in range(1, len(vs) - 1):
    dv_prev = vs[i] - vs[i - 1]
    dv_next = vs[i + 1] - vs[i]
    if dv_prev > 1e-5 and dv_next <= 0.0:
      peaks.append((ts[i], vs[i]))
    elif dv_prev < -1e-5 and dv_next >= 0.0:
      troughs.append((ts[i], vs[i]))

  # Count sign reversals around reference in the analysis window.
  zero_crossings = 0
  prev_sign = 0
  for v in vs:
    err = v - ref
    sign = 1 if err > 1e-4 else (-1 if err < -1e-4 else 0)
    if sign != 0 and prev_sign != 0 and sign != prev_sign:
      zero_crossings += 1
    if sign != 0:
      prev_sign = sign

  # Estimate period and decay ratio from consecutive peaks.
  est_period_s: float | None = None
  decay_ratio: float | None = None
  if len(peaks) >= 2:
    periods = [b[0] - a[0] for a, b in zip(peaks, peaks[1:]) if b[0] > a[0]]
    if periods:
      est_period_s = round(sum(periods) / len(periods), 3)
  if len(peaks) >= 3:
    # Compare last two peak amplitudes relative to the tail mean.
    amps = [abs(v - ref) for _, v in peaks[-3:]]
    if amps[-2] > 1e-4:
      decay_ratio = round(amps[-1] / amps[-2], 4)

  cycles = min(len(peaks), len(troughs))
  is_oscillating = (
    tail_p2p > max_tail_p2p
    and cycles >= min_oscillation_cycles
    and zero_crossings >= (2 * min_oscillation_cycles - 1)
    and (decay_ratio is None or decay_ratio >= max_decay_ratio)
  )

  if is_oscillating:
    classification = "oscillating_fail"
  elif tail_p2p <= max_tail_p2p and cycles <= 1:
    classification = "stable"
  elif tail_p2p <= max_tail_p2p:
    classification = "damped"
  else:
    # Persistent large amplitude even without classic symmetric peaks (e.g., slow hunting/drift).
    classification = "oscillating_fail" if zero_crossings >= 2 * min_oscillation_cycles else "damped"

  return {
    "classification": classification,
    "reference": round(ref, 4),
    "tail_peak_to_peak": round(tail_p2p, 4),
    "max_tail_p2p_limit": max_tail_p2p,
    "decay_ratio": decay_ratio,
    "max_decay_ratio_limit": max_decay_ratio,
    "estimated_period_s": est_period_s,
    "peak_count": len(peaks),
    "trough_count": len(troughs),
    "zero_crossings": zero_crossings,
    "extrema_count": len(peaks) + len(troughs),
  }
