"""稳态纯阻三相馈线、二次侧定流需求与冷源重启的显式能量平衡。"""

from math import fsum, log10, pi, sqrt


def feed(kw, voltage, pf, resistance, count):
  """Per-conductor line-to-line receiving voltage from the high-voltage two-bus root."""
  watts = kw * 1000 / count
  apparent = watts / pf
  linear = voltage ** 2 - 2 * resistance * watts
  discriminant = linear ** 2 - 4 * (resistance * apparent) ** 2
  if linear <= 0 or discriminant < 0:
    return None
  # Use the algebraic reactive-power identity to avoid platform-dependent tan(acos(pf)).
  v = sqrt((linear + sqrt(discriminant)) / 2)
  current = apparent / (sqrt(3) * v)
  loss = 3 * current ** 2 * resistance * count / 1000
  return dict(v=v, amperes=current, loss_kw=loss, kvar=kw * sqrt((1 - pf) * (1 + pf)) / pf,
              drop_pct=100 * (voltage - v) / voltage, resistance=resistance, parallel=count)


def pressure(lpm, pipe, length, water):
  """Darcy–Weisbach using the Colebrook equation. No inferred transition-zone factor."""
  bore = (pipe["od_mm"] - 2 * pipe["wall_mm"]) / 1000
  rho = water["density_kg_m3"]
  speed = lpm / 60000 / (pi / 4 * bore ** 2)
  re = speed * bore * rho / water["viscosity_pa_s"]
  if re < 2300:
    f = 64 / re
  elif re < 4000:
    return None
  else:
    inv = 7.0
    for _ in range(32):
      nxt = -2 * log10(water["roughness_mm"] / 1000 / (3.7 * bore) + 2.51 * inv / re)
      if abs(nxt - inv) < 1e-11:
        break
      inv = nxt
    else:
      raise ArithmeticError("Colebrook 未收敛")
    f = inv ** -2
  dp = (f * length / bore + pipe["k"]) * rho * speed ** 2 / 2000
  return dict(kpa=dp, velocity=speed, reynolds=re, factor=f, length_m=length, lpm=lpm, diameter_m=bore)


def pump(points, lpm):
  if len(points) < 2 or any(b[0] <= a[0] or b[1] > a[1] for a, b in zip(points, points[1:])):
    raise ValueError("机外可用压差表横坐标或方向异常")
  for (q0, p0), (q1, p1) in zip(points, points[1:]):
    if q0 <= lpm <= q1:
      return p0 + (p1 - p0) * (lpm - q0) / (q1 - q0)
  return None


def ride_through(heat_kw, sink_kw, capacity_kj_k, start_c, delay_s, ramp_s, window_s):
  """Exact piecewise integral under ramped rejection and ideal modulation at the initial setpoint."""
  if min(heat_kw, sink_kw, capacity_kj_k, ramp_s, window_s) <= 0 or delay_s < 0:
    raise ValueError("冷源试验参数无效")
  crossover = delay_s + ramp_s * heat_kw / sink_kw if sink_kw > heat_kw else window_s
  peak_at = min(window_s, crossover)

  def state(t):
    elapsed = max(0.0, t - delay_s)
    ramp = min(ramp_s, elapsed)
    available = sink_kw * (ramp ** 2 / (2 * ramp_s) + elapsed - ramp)
    incoming = heat_kw * t
    removed = min(incoming, available)
    rise = (incoming - removed) / capacity_kj_k
    return [t, start_c + rise, incoming, removed]

  times = {0, peak_at, window_s, *range(0, int(window_s), 5)}
  times.update(t for t in (delay_s, delay_s + ramp_s) if t < window_s)
  trace = [state(t) for t in sorted(times)]
  residual = max(abs(fsum([j, -k, -(temp - start_c) * capacity_kj_k])) for _, temp, j, k in trace)
  return dict(peak_c=state(peak_at)[1], peak_s=peak_at, final_c=trace[-1][1], residual_kj=residual,
              capacity_kj_k=capacity_kj_k, heat_kw=heat_kw, rejection_kw=sink_kw, series=trace)
