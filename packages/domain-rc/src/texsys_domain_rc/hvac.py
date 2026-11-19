"""Steady outdoor air and summer ventilation calculations."""


import math


def minimum_outdoor_air(occupants, per_person_m3_h, pressure_flow_m3_h):
  people_flow = occupants * per_person_m3_h
  return people_flow, max(people_flow, pressure_flow_m3_h)


def summer_air_exchange(flow_m3_h, density_kg_m3, inside, outside):
  """Multiply dry-air mass flow by a positive outdoor-to-indoor property difference."""
  return density_kg_m3 * flow_m3_h * max(0, outside - inside)


def boundary_leakage(pressure, boundaries):
  result = {}
  for key, item in boundaries.items():
    delta = pressure - item["pressure_pa"]
    magnitude = item["coefficient_m3_h_pa_n"] * abs(delta) ** item["exponent"]
    result[key] = math.copysign(magnitude, delta)
  return result


def room_pressure(net, boundaries):
  active = [item for item in boundaries.values() if item["coefficient_m3_h_pa_n"] > 0]
  span = min((abs(net) / item["coefficient_m3_h_pa_n"]) ** (1 / item["exponent"]) for item in active)
  lo = min(item["pressure_pa"] for item in active) - span - 1
  hi = max(item["pressure_pa"] for item in active) + span + 1
  if not math.isfinite(lo) or not math.isfinite(hi) or not math.isfinite(hi - lo):
    raise ValueError("风量或压力超出数值求解范围")
  for _ in range(100):
    mid = lo + (hi - lo) / 2
    if math.fsum(boundary_leakage(mid, boundaries).values()) < net:
      lo = mid
    else:
      hi = mid
  pressure = lo + (hi - lo) / 2
  leakage = boundary_leakage(pressure, boundaries)
  residual = math.fsum(leakage.values()) - net
  if abs(residual) > max(1e-6, abs(net) * 1e-9):
    raise ValueError("压力求解的风量残差超限")
  return pressure, leakage, residual
