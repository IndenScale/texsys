"""Industrial composite control strategies (cascade, feedforward, split-range, gain-scheduled, override, fallback mux)."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Mapping, Sequence

from texsys.fmi import GreyBoxComponent
from texsys_controls.pid import DiscretePidController, PidTuning, StagingConfig, StagingStateMachine


def _finite(value: Any) -> bool:
  return type(value) in (int, float) and math.isfinite(float(value))


class CascadePidController:
  """Two-loop cascade PID with outer-loop back-calculation anti-windup on inner saturation."""

  def __init__(
    self,
    outer_tuning: PidTuning,
    inner_tuning: PidTuning,
    *,
    initial_outer: float | None = None,
    initial_inner: float | None = None,
    inner_ratio: int = 1,
  ) -> None:
    if inner_ratio < 1:
      raise ValueError("inner_ratio must be >= 1.")
    self.outer = DiscretePidController(outer_tuning, initial_output=initial_outer)
    self.inner = DiscretePidController(inner_tuning, initial_output=initial_inner)
    self.inner_ratio = inner_ratio
    self._tick = 0
    self._inner_sp = self.outer.output

  @property
  def output(self) -> float:
    return self.inner.output

  @property
  def inner_setpoint(self) -> float:
    return self._inner_sp

  def reset(self, initial_outer: float | None = None, initial_inner: float | None = None) -> None:
    self.outer.reset(initial_outer)
    self.inner.reset(initial_inner)
    self._tick = 0
    self._inner_sp = self.outer.output

  def step(
    self,
    now_s: float,
    outer_meas: float,
    outer_sp: float,
    inner_meas: float,
    dt_s: float,
    *,
    outer_quality: str = "good",
    inner_quality: str = "good",
  ) -> float:
    if self._tick % self.inner_ratio == 0:
      outer_dt = dt_s * self.inner_ratio
      inner_saturated_high = self.inner.output >= self.inner.tuning.output_max - 1e-9
      inner_saturated_low = self.inner.output <= self.inner.tuning.output_min + 1e-9
      prev_integral = self.outer._integral
      candidate_sp = self.outer.step(now_s, outer_meas, outer_sp, outer_dt, quality=outer_quality)
      # Freeze outer integral if inner actuator is saturated in the direction of outer demand
      if (inner_saturated_high and candidate_sp > self._inner_sp) or (inner_saturated_low and candidate_sp < self._inner_sp):
        self.outer._integral = prev_integral
      self._inner_sp = candidate_sp
    self._tick += 1
    return self.inner.step(now_s, inner_meas, self._inner_sp, dt_s, quality=inner_quality)


class CascadePidGreyBox(GreyBoxComponent):
  """Grey-box wrapper for ``CascadePidController``."""

  def __init__(
    self,
    outer_tuning: PidTuning,
    inner_tuning: PidTuning,
    *,
    outer_unit: str = "degC",
    inner_unit: str = "kPa",
    output_unit: str = "1",
    initial_outer: float | None = None,
    initial_inner: float | None = None,
  ) -> None:
    self._ctrl = CascadePidController(outer_tuning, inner_tuning, initial_outer=initial_outer, initial_inner=initial_inner)
    self._outer_unit = outer_unit
    self._inner_unit = inner_unit
    self._output_unit = output_unit
    self._initial_outer = initial_outer
    self._initial_inner = initial_inner
    self._outer_meas = 0.0
    self._outer_sp = 0.0
    self._inner_meas = 0.0

  @property
  def name(self) -> str:
    return "CascadePidGreyBox"

  @property
  def input_ports(self) -> dict[str, str]:
    return {
      "outer_measurement": self._outer_unit,
      "outer_setpoint": self._outer_unit,
      "inner_measurement": self._inner_unit,
    }

  @property
  def output_ports(self) -> dict[str, str]:
    return {"command": self._output_unit, "inner_setpoint": self._inner_unit}

  def initialize(self, start_time: float = 0.0, parameters: dict[str, float] | None = None) -> None:
    self._ctrl.reset(self._initial_outer, self._initial_inner)

  def set_inputs(self, values: dict[str, float]) -> None:
    if "outer_measurement" in values:
      self._outer_meas = float(values["outer_measurement"])
    if "outer_setpoint" in values:
      self._outer_sp = float(values["outer_setpoint"])
    if "inner_measurement" in values:
      self._inner_meas = float(values["inner_measurement"])

  def do_step(self, current_time: float, step_size: float) -> dict[str, Any]:
    cmd = self._ctrl.step(current_time, self._outer_meas, self._outer_sp, self._inner_meas, step_size)
    return {"command": cmd, "inner_setpoint": self._ctrl.inner_setpoint}

  def get_outputs(self) -> dict[str, float]:
    return {"command": self._ctrl.output, "inner_setpoint": self._ctrl.inner_setpoint}

  def metadata(self) -> dict[str, Any]:
    return {"name": self.name, "kind": "python-cascade-pid"}


class FeedforwardPidController:
  """Discrete feedback PID combined with lead-lag filtered disturbance feedforward."""

  def __init__(
    self,
    tuning: PidTuning,
    *,
    ff_gain: float = 0.0,
    ff_lead_s: float = 0.0,
    ff_lag_s: float = 1.0,
    disturbance_ref: float = 0.0,
    initial_output: float | None = None,
  ) -> None:
    if ff_lead_s < 0 or ff_lag_s <= 0:
      raise ValueError("Feedforward lead must be >= 0 and lag must be > 0.")
    self.pid = DiscretePidController(tuning, initial_output=initial_output)
    self.ff_gain = float(ff_gain)
    self.ff_lead_s = float(ff_lead_s)
    self.ff_lag_s = float(ff_lag_s)
    self.disturbance_ref = float(disturbance_ref)
    self._prev_d = float(disturbance_ref)
    self._ff_filtered = 0.0
    self._output = self.pid.output

  @property
  def output(self) -> float:
    return self._output

  def reset(self, initial_output: float | None = None) -> None:
    self.pid.reset(initial_output)
    self._prev_d = self.disturbance_ref
    self._ff_filtered = 0.0
    self._output = self.pid.output

  def step(
    self,
    now_s: float,
    measurement: float,
    setpoint: float,
    disturbance: float,
    dt_s: float,
    *,
    quality: str = "good",
  ) -> float:
    u_fb = self.pid.step(now_s, measurement, setpoint, dt_s, quality=quality)
    if quality != "good":
      self._output = u_fb
      return self._output
    d_err = float(disturbance) - self.disturbance_ref
    dd = (float(disturbance) - self._prev_d) / dt_s
    self._prev_d = float(disturbance)
    target_ff = self.ff_gain * (d_err + self.ff_lead_s * dd)
    alpha = dt_s / (self.ff_lag_s + dt_s)
    self._ff_filtered += alpha * (target_ff - self._ff_filtered)
    t = self.pid.tuning
    self._output = min(t.output_max, max(t.output_min, u_fb + self._ff_filtered))
    return self._output


class FeedforwardPidGreyBox(GreyBoxComponent):
  """Grey-box wrapper for ``FeedforwardPidController``."""

  def __init__(
    self,
    tuning: PidTuning,
    *,
    ff_gain: float = 0.0,
    ff_lead_s: float = 0.0,
    ff_lag_s: float = 1.0,
    disturbance_ref: float = 0.0,
    meas_unit: str = "degC",
    disturbance_unit: str = "kW",
    output_unit: str = "1",
    initial_output: float = 0.5,
  ) -> None:
    self._ctrl = FeedforwardPidController(
      tuning, ff_gain=ff_gain, ff_lead_s=ff_lead_s, ff_lag_s=ff_lag_s,
      disturbance_ref=disturbance_ref, initial_output=initial_output,
    )
    self._meas_unit = meas_unit
    self._dist_unit = disturbance_unit
    self._output_unit = output_unit
    self._initial_output = initial_output
    self._meas = 0.0
    self._sp = 0.0
    self._dist = disturbance_ref

  @property
  def name(self) -> str:
    return "FeedforwardPidGreyBox"

  @property
  def input_ports(self) -> dict[str, str]:
    return {
      "measurement": self._meas_unit,
      "setpoint": self._meas_unit,
      "disturbance": self._dist_unit,
    }

  @property
  def output_ports(self) -> dict[str, str]:
    return {"command": self._output_unit}

  def initialize(self, start_time: float = 0.0, parameters: dict[str, float] | None = None) -> None:
    self._ctrl.reset(self._initial_output)

  def set_inputs(self, values: dict[str, float]) -> None:
    if "measurement" in values:
      self._meas = float(values["measurement"])
    if "setpoint" in values:
      self._sp = float(values["setpoint"])
    if "disturbance" in values:
      self._dist = float(values["disturbance"])

  def do_step(self, current_time: float, step_size: float) -> dict[str, Any]:
    cmd = self._ctrl.step(current_time, self._meas, self._sp, self._dist, step_size)
    return {"command": cmd}

  def get_outputs(self) -> dict[str, float]:
    return {"command": self._ctrl.output}

  def metadata(self) -> dict[str, Any]:
    return {"name": self.name, "kind": "python-feedforward-pid", "ff_gain": self._ctrl.ff_gain}


@dataclass(frozen=True)
class SplitRangeBand:
  channel: str
  in_low: float
  in_high: float
  out_low: float = 0.0
  out_high: float = 1.0

  def __post_init__(self) -> None:
    if self.in_high <= self.in_low:
      raise ValueError(f"SplitRangeBand {self.channel!r}: in_high must exceed in_low.")


class SplitRangeController:
  """Maps a single normalized demand signal across sequenced actuator bands with optional overlap."""

  def __init__(self, bands: Sequence[SplitRangeBand]) -> None:
    if not bands:
      raise ValueError("SplitRangeController requires at least one band.")
    self.bands = tuple(bands)

  def evaluate(self, demand: float) -> dict[str, float]:
    u = float(demand)
    out: dict[str, float] = {}
    for band in self.bands:
      if u <= band.in_low:
        frac = 0.0
      elif u >= band.in_high:
        frac = 1.0
      else:
        frac = (u - band.in_low) / (band.in_high - band.in_low)
      out[band.channel] = band.out_low + frac * (band.out_high - band.out_low)
    return out


class SplitRangeGreyBox(GreyBoxComponent):
  """Grey-box wrapper for ``SplitRangeController``."""

  def __init__(self, bands: Sequence[SplitRangeBand], *, unit: str = "1") -> None:
    self._ctrl = SplitRangeController(bands)
    self._unit = unit
    self._demand = 0.0
    self._outputs = self._ctrl.evaluate(0.0)

  @property
  def name(self) -> str:
    return "SplitRangeGreyBox"

  @property
  def input_ports(self) -> dict[str, str]:
    return {"demand": self._unit}

  @property
  def output_ports(self) -> dict[str, str]:
    return {b.channel: self._unit for b in self._ctrl.bands}

  def initialize(self, start_time: float = 0.0, parameters: dict[str, float] | None = None) -> None:
    self._demand = 0.0
    self._outputs = self._ctrl.evaluate(0.0)

  def set_inputs(self, values: dict[str, float]) -> None:
    if "demand" in values:
      self._demand = float(values["demand"])

  def do_step(self, current_time: float, step_size: float) -> dict[str, Any]:
    self._outputs = self._ctrl.evaluate(self._demand)
    return dict(self._outputs)

  def get_outputs(self) -> dict[str, float]:
    return dict(self._outputs)

  def metadata(self) -> dict[str, Any]:
    return {"name": self.name, "kind": "python-split-range", "channels": [b.channel for b in self._ctrl.bands]}


class GainScheduledPidController:
  """Piecewise-linear gain-scheduled discrete PID with bumpless transfer."""

  def __init__(self, schedule: Sequence[tuple[float, PidTuning]], *, initial_output: float | None = None) -> None:
    if len(schedule) < 2:
      raise ValueError("GainScheduledPidController requires at least 2 schedule breakpoints.")
    sorted_sched = sorted(schedule, key=lambda item: item[0])
    if any(b[0] <= a[0] for a, b in zip(sorted_sched, sorted_sched[1:])):
      raise ValueError("Schedule breakpoints must be strictly ascending.")
    self.schedule = tuple(sorted_sched)
    self._pid = DiscretePidController(self.schedule[0][1], initial_output=initial_output)
    self._base_tuning = self.schedule[0][1]

  @property
  def output(self) -> float:
    return self._pid.output

  def reset(self, initial_output: float | None = None) -> None:
    self._pid.tuning = self._base_tuning
    self._pid.reset(initial_output)

  def _interpolated_tuning(self, sched_var: float) -> PidTuning:
    if sched_var <= self.schedule[0][0]:
      return self.schedule[0][1]
    if sched_var >= self.schedule[-1][0]:
      return self.schedule[-1][1]
    for (x0, t0), (x1, t1) in zip(self.schedule, self.schedule[1:]):
      if x0 <= sched_var <= x1:
        w = (sched_var - x0) / (x1 - x0)
        return PidTuning(
          kp=t0.kp + w * (t1.kp - t0.kp),
          ki=t0.ki + w * (t1.ki - t0.ki),
          kd=t0.kd + w * (t1.kd - t0.kd),
          output_min=t0.output_min + w * (t1.output_min - t0.output_min),
          output_max=t0.output_max + w * (t1.output_max - t0.output_max),
          deadband=t0.deadband + w * (t1.deadband - t0.deadband),
          max_rate_per_s=t0.max_rate_per_s + w * (t1.max_rate_per_s - t0.max_rate_per_s),
          derivative_filter_s=t0.derivative_filter_s + w * (t1.derivative_filter_s - t0.derivative_filter_s),
          dead_time_s=self._base_tuning.dead_time_s,
          reverse_acting=self._base_tuning.reverse_acting,
          fail_safe_output=self._base_tuning.fail_safe_output,
        )
    return self.schedule[-1][1]

  def step(
    self,
    now_s: float,
    measurement: float,
    setpoint: float,
    schedule_var: float,
    dt_s: float,
    *,
    quality: str = "good",
  ) -> float:
    old_kp = self._pid.tuning.kp
    new_tuning = self._interpolated_tuning(float(schedule_var))
    # Bumpless transfer: absorb sudden kp jump into integral state
    if self._pid._initialized and new_tuning.kp != old_kp:
      err = (float(setpoint) - float(measurement)) if new_tuning.reverse_acting else (float(measurement) - float(setpoint))
      self._pid._integral = min(
        new_tuning.output_max,
        max(new_tuning.output_min, self._pid._integral + (old_kp - new_tuning.kp) * err),
      )
    self._pid.tuning = new_tuning
    return self._pid.step(now_s, measurement, setpoint, dt_s, quality=quality)


class GainScheduledPidGreyBox(GreyBoxComponent):
  """Grey-box wrapper for ``GainScheduledPidController``."""

  def __init__(
    self,
    schedule: Sequence[tuple[float, PidTuning]],
    *,
    meas_unit: str = "degC",
    schedule_unit: str = "1",
    output_unit: str = "1",
    initial_output: float = 0.5,
  ) -> None:
    self._ctrl = GainScheduledPidController(schedule, initial_output=initial_output)
    self._meas_unit = meas_unit
    self._schedule_unit = schedule_unit
    self._output_unit = output_unit
    self._initial_output = initial_output
    self._meas = 0.0
    self._sp = 0.0
    self._sched = schedule[0][0]

  @property
  def name(self) -> str:
    return "GainScheduledPidGreyBox"

  @property
  def input_ports(self) -> dict[str, str]:
    return {
      "measurement": self._meas_unit,
      "setpoint": self._meas_unit,
      "schedule": self._schedule_unit,
    }

  @property
  def output_ports(self) -> dict[str, str]:
    return {"command": self._output_unit}

  def initialize(self, start_time: float = 0.0, parameters: dict[str, float] | None = None) -> None:
    self._ctrl.reset(self._initial_output)

  def set_inputs(self, values: dict[str, float]) -> None:
    if "measurement" in values:
      self._meas = float(values["measurement"])
    if "setpoint" in values:
      self._sp = float(values["setpoint"])
    if "schedule" in values:
      self._sched = float(values["schedule"])

  def do_step(self, current_time: float, step_size: float) -> dict[str, Any]:
    cmd = self._ctrl.step(current_time, self._meas, self._sp, self._sched, step_size)
    return {"command": cmd}

  def get_outputs(self) -> dict[str, float]:
    return {"command": self._ctrl.output}

  def metadata(self) -> dict[str, Any]:
    return {"name": self.name, "kind": "python-gain-scheduled-pid"}


class OverrideSelector:
  """Min/Max override selector for multivariable constraint protection."""

  def __init__(self, *, mode: str = "max", num_channels: int = 2) -> None:
    if mode not in {"min", "max"}:
      raise ValueError("OverrideSelector mode must be 'min' or 'max'.")
    if num_channels < 2:
      raise ValueError("OverrideSelector requires at least 2 channels.")
    self.mode = mode
    self.num_channels = num_channels

  def select(self, values: Sequence[float]) -> tuple[float, int]:
    if len(values) != self.num_channels:
      raise ValueError(f"Expected {self.num_channels} channel values, got {len(values)}.")
    best_idx = 0
    best_val = float(values[0])
    for idx in range(1, len(values)):
      val = float(values[idx])
      if (self.mode == "max" and val > best_val) or (self.mode == "min" and val < best_val):
        best_val = val
        best_idx = idx
    return best_val, best_idx


class OverrideSelectorGreyBox(GreyBoxComponent):
  """Grey-box wrapper for ``OverrideSelector``."""

  def __init__(self, *, mode: str = "max", num_channels: int = 2, unit: str = "1") -> None:
    self._sel = OverrideSelector(mode=mode, num_channels=num_channels)
    self._unit = unit
    self._vals = [0.0] * num_channels
    self._cmd = 0.0
    self._active = 0

  @property
  def name(self) -> str:
    return "OverrideSelectorGreyBox"

  @property
  def input_ports(self) -> dict[str, str]:
    return {f"channel_{i}": self._unit for i in range(self._sel.num_channels)}

  @property
  def output_ports(self) -> dict[str, str]:
    return {"command": self._unit, "active_channel": "1"}

  def initialize(self, start_time: float = 0.0, parameters: dict[str, float] | None = None) -> None:
    self._vals = [0.0] * self._sel.num_channels
    self._cmd = 0.0
    self._active = 0

  def set_inputs(self, values: dict[str, float]) -> None:
    for i in range(self._sel.num_channels):
      key = f"channel_{i}"
      if key in values:
        self._vals[i] = float(values[key])

  def do_step(self, current_time: float, step_size: float) -> dict[str, Any]:
    self._cmd, self._active = self._sel.select(self._vals)
    return {"command": self._cmd, "active_channel": self._active}

  def get_outputs(self) -> dict[str, float]:
    return {"command": self._cmd, "active_channel": float(self._active)}

  def metadata(self) -> dict[str, Any]:
    return {"name": self.name, "kind": "python-override-selector", "mode": self._sel.mode}


class FallbackMuxGreyBox(GreyBoxComponent):
  """Explicit hierarchical arbitration: L0 interlock > L1/L2 local fallback > L3 MPC."""

  def __init__(self, *, safe_command: float = 1.0, unit: str = "1") -> None:
    self.safe_command = float(safe_command)
    self._unit = unit
    self._interlock_trip = 0.0
    self._mpc_fallback = 0.0
    self._l1_cmd = self.safe_command
    self._l3_cmd = self.safe_command
    self._cmd = self.safe_command
    self._layer = 3

  @property
  def name(self) -> str:
    return "FallbackMuxGreyBox"

  @property
  def input_ports(self) -> dict[str, str]:
    return {
      "interlock_trip": "1",
      "mpc_fallback": "1",
      "l1_command": self._unit,
      "l3_command": self._unit,
    }

  @property
  def output_ports(self) -> dict[str, str]:
    return {"command": self._unit, "active_layer": "1"}

  def initialize(self, start_time: float = 0.0, parameters: dict[str, float] | None = None) -> None:
    if parameters and "safe_command" in parameters:
      self.safe_command = float(parameters["safe_command"])
    self._interlock_trip = 0.0
    self._mpc_fallback = 0.0
    self._l1_cmd = self.safe_command
    self._l3_cmd = self.safe_command
    self._cmd = self.safe_command
    self._layer = 3

  def set_inputs(self, values: dict[str, float]) -> None:
    if "interlock_trip" in values:
      self._interlock_trip = float(values["interlock_trip"])
    if "mpc_fallback" in values:
      self._mpc_fallback = float(values["mpc_fallback"])
    if "l1_command" in values:
      self._l1_cmd = float(values["l1_command"])
    if "l3_command" in values:
      self._l3_cmd = float(values["l3_command"])

  def do_step(self, current_time: float, step_size: float) -> dict[str, Any]:
    prev_layer = self._layer
    if self._interlock_trip > 0.5:
      self._cmd = self.safe_command
      self._layer = 0
    elif self._mpc_fallback > 0.5:
      self._cmd = self._l1_cmd
      self._layer = 1
    else:
      self._cmd = self._l3_cmd
      self._layer = 3
    events = (
      [{"at_s": current_time, "kind": "layer-switch", "from": prev_layer, "to": self._layer}]
      if self._layer != prev_layer
      else []
    )
    return {"command": self._cmd, "active_layer": self._layer, "events": events}

  def get_outputs(self) -> dict[str, float]:
    return {"command": self._cmd, "active_layer": float(self._layer)}

  def metadata(self) -> dict[str, Any]:
    return {"name": self.name, "kind": "python-fallback-mux", "safe_command": self.safe_command}


class StagingGreyBox(GreyBoxComponent):
  """Grey-box wrapper for ``StagingStateMachine``."""

  def __init__(self, config: StagingConfig, *, unit_capacity_kw: float = 1000.0) -> None:
    self._cfg = config
    self._unit_capacity_kw = float(unit_capacity_kw)
    self._fsm = StagingStateMachine(config)
    self._load = 0.0

  @property
  def name(self) -> str:
    return "StagingGreyBox"

  @property
  def input_ports(self) -> dict[str, str]:
    return {"load_signal": "kW"}

  @property
  def output_ports(self) -> dict[str, str]:
    return {"stage_command": "1"}

  def initialize(self, start_time: float = 0.0, parameters: dict[str, float] | None = None) -> None:
    self._fsm = StagingStateMachine(self._cfg)
    self._load = 0.0

  def set_inputs(self, values: dict[str, float]) -> None:
    if "load_signal" in values:
      self._load = float(values["load_signal"])

  def do_step(self, current_time: float, step_size: float) -> dict[str, Any]:
    before = len(self._fsm.trace)
    active = self._fsm.step(current_time, self._load, self._unit_capacity_kw)
    return {"stage_command": active, "events": self._fsm.trace[before:]}

  def get_outputs(self) -> dict[str, float]:
    return {"stage_command": float(self._fsm.active_units)}

  def metadata(self) -> dict[str, Any]:
    return {"name": self.name, "kind": "python-staging-fsm"}


def _pid_from_params(params: Mapping[str, float]) -> PidTuning:
  return PidTuning(
    kp=float(params.get("kp", 0.12)),
    ki=float(params.get("ki", 0.015)),
    kd=float(params.get("kd", 0.0)),
    output_min=float(params.get("output_min", 0.0)),
    output_max=float(params.get("output_max", 1.0)),
    deadband=float(params.get("deadband", 0.0)),
    max_rate_per_s=float(params.get("max_rate_per_s", 1.0)),
    dead_time_s=float(params.get("dead_time", params.get("dead_time_s", 0.0))),
    reverse_acting=bool(params.get("reverse_acting", 0.0)),
  )


def register_control_factories() -> None:
  """Register all standard control blocks with ``texsys.hybrid_sim``."""
  from texsys.hybrid_sim import register_block_factory
  from texsys_controls.pid import PidGreyBox

  def _pid(_inst, params, _pdk, behavior):
    return PidGreyBox(
      _pid_from_params(params),
      meas_unit=str(behavior.get("meas_unit", "1")),
      output_unit=str(behavior.get("output_unit", "1")),
      initial_output=float(params.get("initial_output", 0.5)),
    )

  def _cascade(_inst, params, _pdk, behavior):
    outer = PidTuning(
      kp=float(params.get("outer_kp", 0.15)),
      ki=float(params.get("outer_ki", 0.02)),
      kd=float(params.get("outer_kd", 0.0)),
      output_min=float(params.get("outer_min", 0.0)),
      output_max=float(params.get("outer_max", 100.0)),
      max_rate_per_s=float(params.get("outer_max_rate_per_s", 5.0)),
    )
    inner = PidTuning(
      kp=float(params.get("inner_kp", 0.25)),
      ki=float(params.get("inner_ki", 0.05)),
      kd=float(params.get("inner_kd", 0.0)),
      output_min=float(params.get("output_min", 0.0)),
      output_max=float(params.get("output_max", 1.0)),
      max_rate_per_s=float(params.get("max_rate_per_s", 1.0)),
    )
    return CascadePidGreyBox(
      outer,
      inner,
      outer_unit=str(behavior.get("outer_unit", "1")),
      inner_unit=str(behavior.get("inner_unit", "1")),
      output_unit=str(behavior.get("output_unit", "1")),
    )

  def _feedforward(_inst, params, _pdk, _behavior):
    return FeedforwardPidGreyBox(
      _pid_from_params(params),
      ff_gain=float(params.get("ff_gain", 0.0)),
      ff_lead_s=float(params.get("ff_lead_s", 0.0)),
      ff_lag_s=float(params.get("ff_lag_s", 1.0)),
      disturbance_ref=float(params.get("disturbance_ref", 0.0)),
    )

  def _staging(_inst, params, _pdk, _behavior):
    cfg = StagingConfig(
      total_units=int(params.get("total_units", 3)),
      min_active=int(params.get("min_active", 1)),
      stage_up_load_ratio=float(params.get("stage_up_load_ratio", 0.85)),
      stage_down_load_ratio=float(params.get("stage_down_load_ratio", 0.45)),
      stage_up_delay_s=float(params.get("stage_up_delay_s", 15.0)),
      stage_down_delay_s=float(params.get("stage_down_delay_s", 45.0)),
      min_on_s=float(params.get("min_on_time", 60.0)),
      min_off_s=float(params.get("min_off_s", 60.0)),
    )
    return StagingGreyBox(cfg, unit_capacity_kw=float(params.get("unit_capacity_kw", 1000.0)))

  def _mux(_inst, params, _pdk, _behavior):
    return FallbackMuxGreyBox(safe_command=float(params.get("safe_command", 1.0)))

  register_block_factory("pid-controller", _pid)
  register_block_factory("cascade-pid-controller", _cascade)
  register_block_factory("feedforward-pid-controller", _feedforward)
  register_block_factory("staging-controller", _staging)
  register_block_factory("fallback-mux", _mux)
