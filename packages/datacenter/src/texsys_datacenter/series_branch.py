"""Physical parameters for a series branch. Keep circuit boundaries explicit.

Unlike the default glycol / nominal-bore screening estimates, these inputs specify actual
inside diameter, cold resistance, fitted loss coefficients and the number of series legs.
No additional lift term is passed to the steady solver for a closed, filled circuit.
"""

from dataclasses import dataclass
from itertools import pairwise
import math

from texsys.evidence import finite_scalar
from .service_routes import Path3D


def _checked(values, allow_zero=False):
  for name, v in values.items():
    if not finite_scalar(v) or v < 0 or (v == 0 and not allow_zero):
      raise ValueError(f"invalid {name}={v}")


def _sum_legs(paths):
  if not paths or len({p.net for p in paths}) != len(paths):
    raise ValueError("empty or duplicate series route")
  for p in paths:
    if (
      any(sum(x != y for x, y in zip(a, b, strict=True)) != 1 for a, b in pairwise(p.points))
      or len(p.points) != p.bends + 2
    ):
      raise ValueError(f"{p.net} needs compact orthogonal centre lines")
    for a, b, c in zip(p.points, p.points[1:], p.points[2:]):
      if any(x != y and y != z for x, y, z in zip(a, b, c, strict=True)):
        raise ValueError(f"{p.net} has a reversal")
  return (math.fsum(r.length for r in paths), sum(r.bends for r in paths))


@dataclass(frozen=True)
class WaterSeries:
  length_m: float
  inside_m: float
  bends: int
  k_bends: float
  k_equipment: float
  volume_m3: float
  static_rise_m: float

  def parameters(self):
    return {"length_m": self.length_m, "diameter_mm": self.inside_m * 1000, "k_minor": self.k_bends + self.k_equipment}


def water_series(paths: tuple[Path3D, ...], *, inside_m: float, k_elbow: float, k_equipment: float, closed=True):
  """Aggregate ONLY legs of a single flow. Do not roll valve Kv into k_equipment."""
  _checked({"inside_m": inside_m})
  _checked({"k_elbow": k_elbow, "k_equipment": k_equipment}, True)
  if type(closed) is not bool:
    raise ValueError("closed must be a boolean")
  length, bends = _sum_legs(paths)
  rise = math.fsum(p.points[-1][2] - p.points[0][2] for p in paths)
  if closed and abs(rise) > 1e-6:
    raise ValueError("nonzero elevation sum for closed series; include all series legs and equipment rises")
  return WaterSeries(length, inside_m, bends, bends * k_elbow, k_equipment, length * math.pi * inside_m**2 / 4, rise)


@dataclass(frozen=True)
class PhaseSeries:
  length_m: float
  bends: int
  wire_r_ohm: float
  wire_x_ohm: float
  terminal_r_ohm: float

  def parameters(self):
    return {"r_ohm": self.wire_r_ohm + self.terminal_r_ohm, "x_ohm": self.wire_x_ohm}


def phase_series(
  paths: tuple[Path3D, ...],
  *,
  area_mm2: float,
  metal_c: float,
  rho20_ohm_m: float,
  alpha_per_k: float,
  ac_multiplier: float,
  x_ohm_m: float,
  terminal_r_ohm: float,
):
  """One-way length for one phase. Bends in a continuous conductor do not add fictitious joints."""
  _checked({"area_mm2": area_mm2, "rho20_ohm_m": rho20_ohm_m, "ac_multiplier": ac_multiplier})
  _checked({"x_ohm_m": x_ohm_m, "terminal_r_ohm": terminal_r_ohm, "alpha_per_k": alpha_per_k}, True)
  if not finite_scalar(metal_c) or metal_c <= -273.15 or 1 + alpha_per_k * (metal_c - 20) <= 0 or ac_multiplier < 1:
    raise ValueError("nonphysical temperature or AC factor")
  length, bends = _sum_legs(paths)
  r = length * rho20_ohm_m / (area_mm2 * 1e-6) * (1 + alpha_per_k * (metal_c - 20)) * ac_multiplier
  return PhaseSeries(length, bends, r, length * x_ohm_m, terminal_r_ohm)


def match_flow(evaluate, *, target, lower, upper, tolerance=1e-6):
  """Least speed satisfying a flow contract on a monotone bracket. Reject unmet duty and solver jumps."""
  _checked(dict(lower=lower, upper=upper, target=target, tolerance=tolerance))
  if lower >= upper:
    raise ValueError("invalid speed interval")
  points = []

  def read(x):
    q = evaluate(x)
    if not finite_scalar(q):
      raise ValueError("invalid returned flow")
    points.append((x, float(q)))
    return q

  lo = read(lower)
  hi = read(upper)
  if hi < target or lo > target + tolerance or hi <= lo:
    raise ValueError("target outside monotone bracket")
  if target <= lo <= target + tolerance:
    return lower, points
  for _ in range(56):
    if hi - target <= tolerance:
      return upper, points
    mid = (lower + upper) / 2
    q = read(mid)
    if q < lo - tolerance or q > hi + tolerance:
      raise ValueError("non-monotone flow response")
    if q >= target:
      upper, hi = mid, q
    else:
      lower, lo = mid, q
  raise ValueError("flow constraint did not converge")


def thermal_pulse(
  *, length_m, inside_m, flow_m3_s, density_kg_m3, cp_j_kgk, initial_c, pulse_kw, duration_s, cells, courant=0.8
):
  """Transient 1D advection of a terminal heat pulse to the return header, constant properties.

  Finite-volume upwind fluxes with an exact final shortened injection step. Inlet and outlet
  energies are integrated with the same numerical flux as used in the state update.
  """
  _checked({k: v for k, v in locals().items() if k != "initial_c"})
  if (
    type(cells) is not int
    or not 4 <= cells <= 4096
    or courant > 1
    or not finite_scalar(initial_c)
    or initial_c <= -273.15
  ):
    raise ValueError("invalid pipe discretisation, CFL or inlet temperature")
  import numpy as np

  volume = length_m * math.pi * inside_m**2 / 4
  tau = volume / flow_m3_s
  step = tau / cells * courant
  capacity = flow_m3_s * density_kg_m3 * cp_j_kgk / 1000
  delta = pulse_kw / capacity
  t = export = moment = 0.0
  cells_temp = np.zeros(cells)
  trajectory = [(0.0, initial_c + delta, initial_c, 0.0, 0.0)]
  stop = duration_s + 2.75 * tau
  if stop / step > 300000:
    raise ValueError("time horizon too long for explicit thermal step")
  while t < stop:
    hot = t < duration_s
    end = min(t + step, duration_s if hot else stop)
    dt = end - t
    if dt <= 0:
      raise ValueError("thermal time step cannot advance")
    incoming = delta if hot else 0.0
    out = cells_temp[-1] * capacity * dt
    export += out
    moment += (t + dt / 2) * out
    fraction = dt * cells / tau
    cells_temp[1:] += fraction * (cells_temp[:-1] - cells_temp[1:])
    cells_temp[0] += fraction * (incoming - cells_temp[0])
    t = end
    stored = float(cells_temp.sum() * capacity * tau / cells)
    trajectory.append((t, initial_c + incoming, float(initial_c + cells_temp[-1]), float(export), stored))
  injected = duration_s * pulse_kw
  return {
    "residence_s": tau,
    "centroid_delay_s": float(moment / export - duration_s / 2),
    "input_kj": injected,
    "exported_kj": float(export),
    "remaining_kj": stored,
    "imbalance_kj": float(injected - export - stored),
    "history": trajectory,
  }
