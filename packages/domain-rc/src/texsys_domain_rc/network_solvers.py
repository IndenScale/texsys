"""Industrial-grade hydraulic network (EPANET-style Newton/Colebrook) & AC/DC electrical network solvers."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from scipy.optimize import root

G_M_S2 = 9.80665


def colebrook_white_friction(reynolds: float, rel_roughness: float) -> float:
  """Darcy factor with an explicitly provisional transition in frictional pressure loss."""
  if reynolds == 0:
    return 0.0
  if reynolds < 0 or not math.isfinite(reynolds):
    raise ValueError("Invalid Reynolds number")
  if reynolds <= 2300:
    return 64.0 / reynolds
  if reynolds < 4000:
    # Interpolate f*Re², proportional to pressure. The mixture is not a calibrated friction law.
    t = (reynolds - 2300) / 1700
    return ((1 - t) * 64 * 2300 + t * 4000**2 * colebrook_white_friction(4000, rel_roughness)) / reynolds**2
  # Haaland initial guess followed by six Colebrook fixed-point iterations.
  term = (rel_roughness / 3.7) ** 1.11 + 6.9 / reynolds
  inv_sqrt_f = -1.8 * math.log10(max(1e-12, term))
  f = max(0.005, 1.0 / (inv_sqrt_f * inv_sqrt_f))
  for _ in range(6):
    rhs = -2.0 * math.log10(max(1e-12, rel_roughness / 3.7 + 2.51 / (reynolds * math.sqrt(f))))
    f = max(0.005, 1.0 / (rhs * rhs))
  return f


def _pipe_resistance_coeff(
  *,
  length_m: float,
  diameter_m: float,
  roughness_m: float,
  k_minor: float,
  flow_m3_s: float,
  rho_kg_m3: float,
  mu_pa_s: float,
) -> tuple[float, float, float]:
  """Return (dp_pa, velocity_m_s, reynolds) for signed volumetric flow Q (m3/s)."""
  area = math.pi * (0.5 * diameter_m) ** 2
  vel = abs(flow_m3_s) / max(area, 1e-12)
  re = rho_kg_m3 * vel * diameter_m / max(mu_pa_s, 1e-9)
  f = colebrook_white_friction(re, roughness_m / max(diameter_m, 1e-6))
  k_total = f * (length_m / max(diameter_m, 1e-6)) + k_minor
  sign_q = 1.0 if flow_m3_s >= 0.0 else -1.0
  dp_pa = sign_q * k_total * 0.5 * rho_kg_m3 * vel * vel
  return dp_pa, vel, re


def solve_hydraulic_network(
  nodes: list[dict[str, Any]],
  pipes: list[dict[str, Any]],
  pumps: list[dict[str, Any]] | None = None,
  fluid: dict[str, Any] | None = None,
) -> dict[str, Any]:
  """Solve steady-state pressurized hydraulic network (tree, loop, parallel pumps).

  Nodes:
    - id: str
    - kind: 'reservoir' | 'junction' (reservoir fixes head_m or pressure_kpa + elevation_m)
    - elevation_m: float (default 0.0)
    - demand_lpm: float (positive = outflow demand at junction, default 0.0)
    - head_m: float (for reservoir) or pressure_kpa: float
  Pipes:
    - id: str
    - from_node: str, to_node: str
    - length_m: float, diameter_mm: float
    - roughness_mm: float (default 0.045)
    - k_minor: float (fittings/bends/valves loss coeff, default 0.0)
    - kv_m3_h_bar: float | None (optional control/isolation valve Kv)
    - closed: bool (default False)
  Pumps:
    - id: str
    - from_node: str, to_node: str
    - shutoff_head_m: float
    - curve_c_m_per_m3s2: float (H(Q) = shutoff_head_m - c * Q^2)
    - speed_ratio: float (default 1.0)
    - npsh_required_m: float (required for margin)
  """
  if not nodes or not pipes:
    raise ValueError("Hydraulic network requires nonempty nodes and pipes.")
  for objects in (nodes, pipes, pumps or []):
    if len({item["id"] for item in objects}) != len(objects):
      raise ValueError("Duplicate hydraulic object identity.")
  for pipe in pipes:
    if any(type(pipe[k]) not in (float, int) or not math.isfinite(pipe[k]) or pipe[k] <= 0
           for k in ("length_m", "diameter_mm")):
      raise ValueError(f"Invalid pipe length or bore: {pipe['id']}")
    for field in ("roughness_mm", "k_minor"):
      value = pipe.get(field, 0.0)
      if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError(f"Invalid {field}: {pipe['id']}")
  fluid = dict(fluid or {})
  rho = float(fluid.get("density_kg_m3", 1015.0))
  mu = float(fluid.get("viscosity_pa_s", 1.15e-3))
  cp_kj_kg_k = float(fluid.get("cp_kj_kg_k", 3.92))
  p_vapor_kpa = fluid.get("vapor_pressure_kpa")
  if p_vapor_kpa is not None and (type(p_vapor_kpa) not in (int, float) or not math.isfinite(p_vapor_kpa) or p_vapor_kpa < 0):
    raise ValueError("Invalid absolute vapor pressure.")
  p_atm_kpa = float(fluid.get("atm_pressure_kpa", 101.325))
  if any(not math.isfinite(v) or v <= 0 for v in (rho, mu, cp_kj_kg_k, p_atm_kpa)):
    raise ValueError("Nonpositive or nonfinite hydraulic fluid properties.")

  node_map: dict[str, dict[str, Any]] = {}
  junction_ids: list[str] = []
  fixed_heads: dict[str, float] = {}

  for n in nodes:
    nid = str(n["id"])
    elev = float(n.get("elevation_m", 0.0))
    node_map[nid] = {**n, "elevation_m": elev}
    if str(n.get("kind", "junction")).lower() in {"reservoir", "fixed-head"}:
      if "head_m" in n and n["head_m"] is not None:
        fixed_heads[nid] = float(n["head_m"])
      else:
        if type(n.get("pressure_kpa")) not in (int, float) or not math.isfinite(n["pressure_kpa"]):
          raise ValueError(f"Missing or invalid pressure boundary: {nid}")
        p_kpa = float(n["pressure_kpa"])
        fixed_heads[nid] = elev + (p_kpa * 1000.0) / (rho * G_M_S2)
    else:
      junction_ids.append(nid)

  if not fixed_heads:
    raise ValueError("Hydraulic network requires at least one fixed-head/reservoir reference node.")

  pumps = list(pumps or [])
  active_pipes = [p for p in pipes if not bool(p.get("closed", False))]
  reachable = set(fixed_heads)
  edges = [(str(p["from_node"]), str(p["to_node"])) for p in [*active_pipes, *pumps]]
  while True:
    more = {n for edge in edges if reachable.intersection(edge) for n in edge} - reachable
    if not more:
      break
    reachable.update(more)
  if not reachable.issubset(node_map) or set(junction_ids) - reachable:
    raise ValueError("Hydraulic network has unknown or disconnected nodes.")
  j_idx = {nid: i for i, nid in enumerate(junction_ids)}
  n_j = len(junction_ids)

  def _edge_flow(edge: dict[str, Any], h_from: float, h_to: float, *, is_pump: bool) -> tuple[float, float, float, float]:
    if is_pump:
      h0 = float(edge["shutoff_head_m"]) * (float(edge.get("speed_ratio", 1.0)) ** 2)
      c_coeff = max(1e-6, float(edge.get("curve_c_m_per_m3s2", 15000.0)))
      # Pump head added = h_to - h_from = h0 - c * Q^2 -> Q = sqrt((h0 - dH)/c)
      dh_req = h_to - h_from
      if dh_req >= h0:
        # Check valve prevents reverse flow through stopped/over-headed pump
        return 0.0, dh_req, 0.0, 0.0
      q_m3_s = math.sqrt((h0 - dh_req) / c_coeff)
      return q_m3_s, h0 - c_coeff * q_m3_s * q_m3_s, 0.0, 0.0

    length_m = float(edge["length_m"])
    d_m = float(edge["diameter_mm"]) / 1000.0
    rough_m = float(edge.get("roughness_mm", 0.045)) / 1000.0
    k_minor = float(edge.get("k_minor", 0.0))
    if edge.get("kv_m3_h_bar") is not None:
      kv = float(edge["kv_m3_h_bar"])
      if not math.isfinite(kv) or kv <= 0:
        raise ValueError(f"Invalid valve Kv: {edge['id']}")
      area = math.pi * (0.5 * d_m) ** 2
      # Kv is referenced to water at 1 bar. Actual pressure loss scales with specific gravity.
      q_ref = kv / 3600.0
      v_ref = q_ref / area
      k_minor += 2.0e5 / (1000.0 * v_ref * v_ref)

    dh = h_from - h_to
    if abs(dh) <= 1e-12:
      return 0.0, 0.0, 0.0, 0.0

    dp_target = dh * rho * G_M_S2
    area = math.pi * (0.5 * d_m) ** 2
    # Invert positive pressure loss. Laminar loss is linear in speed, including at zero flow.
    scale = mu / (rho * d_m)
    low, high = 2300 * scale, 4000 * scale
    linear = 32 * mu * length_m / d_m**2
    high_dp = 0.5 * rho * high**2 * colebrook_white_friction(4000, rough_m / d_m) * length_m / d_m
    b = 0.5 * rho * k_minor
    dp = abs(dp_target)
    if dp <= high_dp + b * high**2:
      a = linear
      rhs = dp
      if dp > linear * low + b * low**2:
        a = (high_dp - linear * low) / (high - low)
        rhs = dp + low * (a - linear)
      speed = 2 * rhs / (a + math.sqrt(a * a + 4 * b * rhs))
    else:
      speed = math.sqrt(2.0 * dp / (rho * (0.02 * length_m / d_m + k_minor)))
      for _ in range(30):
        f = colebrook_white_friction(max(4000, speed / scale), rough_m / d_m)
        updated = math.sqrt(2.0 * dp / (rho * (f * length_m / d_m + k_minor)))
        if abs(updated - speed) <= 1e-12 * max(1.0, updated):
          speed = updated
          break
        speed = updated
    q = math.copysign(speed * area, dp_target)
    dp_pa, vel, re = _pipe_resistance_coeff(
      length_m=length_m,
      diameter_m=d_m,
      roughness_m=rough_m,
      k_minor=k_minor,
      flow_m3_s=q,
      rho_kg_m3=rho,
      mu_pa_s=mu,
    )
    return q, dp_pa, vel, re

  def _residuals(h_vec: np.ndarray) -> np.ndarray:
    def get_h(nid: str) -> float:
      return fixed_heads[nid] if nid in fixed_heads else float(h_vec[j_idx[nid]])

    res = np.zeros(n_j, dtype=float)
    for nid, idx in j_idx.items():
      demand_m3_s = float(node_map[nid].get("demand_lpm", 0.0)) / 60000.0
      res[idx] -= demand_m3_s
    for edge in active_pipes:
      u, v = str(edge["from_node"]), str(edge["to_node"])
      q, _, _, _ = _edge_flow(edge, get_h(u), get_h(v), is_pump=False)
      if u in j_idx:
        res[j_idx[u]] -= q
      if v in j_idx:
        res[j_idx[v]] += q
    for pmp in pumps:
      u, v = str(pmp["from_node"]), str(pmp["to_node"])
      q, _, _, _ = _edge_flow(pmp, get_h(u), get_h(v), is_pump=True)
      if u in j_idx:
        res[j_idx[u]] -= q
      if v in j_idx:
        res[j_idx[v]] += q
    return res

  if n_j > 0:
    ref_head = next(iter(fixed_heads.values()))
    h0_vec = np.full(n_j, ref_head, dtype=float)
    sol = root(_residuals, h0_vec, method="hybr", tol=1e-11)
    if not sol.success:
      sol = root(_residuals, h0_vec, method="lm", tol=1e-10)
    h_solved = sol.x
    final_res = _residuals(h_solved)
  else:
    h_solved = np.zeros(0, dtype=float)
    final_res = np.zeros(0, dtype=float)

  def _node_head(nid: str) -> float:
    return fixed_heads[nid] if nid in fixed_heads else float(h_solved[j_idx[nid]])

  node_results: dict[str, Any] = {}
  for nid, nd in node_map.items():
    h_m = _node_head(nid)
    elev = float(nd["elevation_m"])
    p_gauge_kpa = (h_m - elev) * rho * G_M_S2 / 1000.0
    node_results[nid] = {
      "head_m": round(h_m, 4),
      "elevation_m": elev,
      "pressure_kpa_g": round(p_gauge_kpa, 3),
      "pressure_kpa_abs": round(p_gauge_kpa + p_atm_kpa, 3),
    }

  pipe_results: dict[str, Any] = {}
  total_dp_sum = 0.0
  for edge in pipes:
    pid = str(edge["id"])
    if bool(edge.get("closed", False)):
      pipe_results[pid] = {
        "closed": True, "from_node": edge["from_node"], "to_node": edge["to_node"],
        "flow_lpm": 0.0,
        "flow_kg_s": 0.0,
        "velocity_m_s": 0.0,
        "dp_kpa": 0.0,
        "reynolds": 0.0,
      }
      continue
    u, v = str(edge["from_node"]), str(edge["to_node"])
    q, dp_pa, vel, re = _edge_flow(edge, _node_head(u), _node_head(v), is_pump=False)
    dp_kpa = abs(dp_pa) / 1000.0
    total_dp_sum += dp_kpa
    pipe_results[pid] = {
      "closed": False,
      "from_node": u,
      "to_node": v,
      "kv_m3_h_bar": edge.get("kv_m3_h_bar"),
      "flow_lpm": float(q * 60000.0),
      "flow_kg_s": round(q * rho, 5),
      "velocity_m_s": round(vel, 4),
      "dp_kpa": round(dp_kpa, 4),
      "reynolds": round(re, 1),
      "friction_regime": "laminar" if re <= 2300 else "turbulent" if re >= 4000 else "transition-trial",
      "heat_capacity_10k_kw": round(abs(q) * rho * cp_kj_kg_k * 10.0, 2),
    }

  # Compute pressure drop contribution percentage for bottleneck gradient diagnostics
  for pid, rep in pipe_results.items():
    rep["dp_contribution_pct"] = round(
      100.0 * rep["dp_kpa"] / max(total_dp_sum, 1e-9), 2
    )

  pump_results: dict[str, Any] = {}
  for pmp in pumps:
    pmid = str(pmp["id"])
    u, v = str(pmp["from_node"]), str(pmp["to_node"])
    hu, hv = _node_head(u), _node_head(v)
    q, dh_m, _, _ = _edge_flow(pmp, hu, hv, is_pump=True)
    suction_abs_kpa = node_results[u]["pressure_kpa_abs"]
    npsha_m = None if p_vapor_kpa is None else ((suction_abs_kpa - p_vapor_kpa) * 1000.0) / (rho * G_M_S2)
    npshr_m = pmp.get("npsh_required_m")
    if npshr_m is not None and (type(npshr_m) not in (int, float) or not math.isfinite(npshr_m) or npshr_m <= 0):
      raise ValueError(f"Invalid NPSH requirement: {pmid}")
    pump_results[pmid] = {
      "flow_lpm": round(q * 60000.0, 4),
      "head_added_m": round(dh_m, 4),
      "dp_added_kpa": round(dh_m * rho * G_M_S2 / 1000.0, 3),
      "suction_abs_kpa": suction_abs_kpa,
      "npsh_available_m": None if npsha_m is None else round(npsha_m, 3),
      "npsh_required_m": npshr_m,
      "npsh_margin_m": None if None in (npsha_m, npshr_m) else round(npsha_m - npshr_m, 3),
    }

  max_mass_residual_kg_s = float(np.max(np.abs(final_res)) * rho) if len(final_res) else 0.0
  # Check loop head closure across every active pipe against unrounded solved flows
  max_head_residual_pa = 0.0
  for edge in active_pipes:
    u, v = str(edge["from_node"]), str(edge["to_node"])
    # The residual must include the same valve loss as the edge equation.
    _, dp_pa, _, _ = _edge_flow(edge, _node_head(u), _node_head(v), is_pump=False)
    dh_actual = (_node_head(u) - _node_head(v)) * rho * G_M_S2
    max_head_residual_pa = max(max_head_residual_pa, abs(dh_actual - dp_pa))

  dp_ranking = sorted(
    [{"pipe_id": pid, "dp_kpa": rep["dp_kpa"], "dp_contribution_pct": rep["dp_contribution_pct"]} for pid, rep in pipe_results.items()],
    key=lambda x: x["dp_kpa"],
    reverse=True,
  )

  return {
    "schema_version": 1,
    "kind": "hydraulic-network-solution",
    "converged": bool(active_pipes and (not n_j or sol.success) and
                      max_mass_residual_kg_s < 1e-6 and max_head_residual_pa < 0.1),
    "transition_pipes": sorted(pid for pid, result in pipe_results.items()
                               if result.get("friction_regime") == "transition-trial"),
    "max_mass_residual_kg_s": max_mass_residual_kg_s,
    "max_head_residual_pa": max_head_residual_pa,
    "nodes": node_results,
    "pipes": pipe_results,
    "pumps": pump_results,
    "dp_bottlenecks": dp_ranking,
  }


def solve_electrical_network(
  buses: list[dict[str, Any]],
  branches: list[dict[str, Any]],
  sources: list[dict[str, Any]],
  loads: list[dict[str, Any]] | None = None,
  *,
  include_dc_state: bool = False,
) -> dict[str, Any]:
  """Solve AC/DC power flow, IEC 60909 bolted 3-phase/DC fault current, and GPU step-load voltage droop.

  Buses: id, base_kv (e.g. 0.4 or 0.8 for 800VDC), kind ('ac-3ph' | 'dc'), min_voltage_pu (default 0.95)
  Branches: id, from_bus, to_bus, r_ohm, x_ohm (0 for DC), l_h (optional transient inductance), ampacity_a
  Sources: id, bus_id, v_pu (default 1.0), r_thevenin_ohm, x_thevenin_ohm, breaker_icu_ka
  Loads: id, bus_id, p_kw, pf (default 0.95), step_kw (GPU synchronous step-load), di_dt_a_per_s
  """
  loads = list(loads or [])
  bus_ids = [str(b["id"]) for b in buses]
  bus_idx = {bid: i for i, bid in enumerate(bus_ids)}
  bus_meta = {str(b["id"]): b for b in buses}
  n_b = len(bus_ids)
  if not sources or len(bus_idx) != n_b or len({b["id"] for b in branches}) != len(branches):
    raise ValueError("Electrical network requires sources and unambiguous buses and branches.")
  if n_b == 0:
    raise ValueError("Electrical network requires at least one bus.")
  for group, key in ((buses, "base_kv"), (branches, "r_ohm"), (loads, "p_kw")):
    for row in group:
      value = row.get(key)
      if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"Invalid electrical {key}: {row.get('id')}")
  for source in sources:
    value = source.get("r_thevenin_ohm")
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
      raise ValueError(f"Missing or invalid source resistance: {source.get('id')}")

  # Build complex Y_bus (for AC/DC unified representation, X=0 for DC)
  Y_bus = np.zeros((n_b, n_b), dtype=complex)
  for br in branches:
    if bool(br.get("open", False)):
      continue
    u, v = bus_idx[str(br["from_bus"])], bus_idx[str(br["to_bus"])]
    r = float(br["r_ohm"])
    x = float(br.get("x_ohm", 0.0))
    z = complex(r, x)
    y = 1.0 / z
    Y_bus[u, u] += y
    Y_bus[v, v] += y
    Y_bus[u, v] -= y
    Y_bus[v, u] -= y

  I_src = np.zeros(n_b, dtype=complex)
  source_buses: set[int] = set()
  for src in sources:
    b_id = str(src["bus_id"])
    idx = bus_idx[b_id]
    source_buses.add(idx)
    base_v = float(bus_meta[b_id]["base_kv"]) * 1000.0
    is_dc = str(bus_meta[b_id].get("kind", "ac-3ph")).lower() == "dc"
    v_ln = base_v * float(src.get("v_pu", 1.0)) * (1.0 if is_dc else (1.0 / math.sqrt(3.0)))
    r_th = float(src["r_thevenin_ohm"])
    x_th = 0.0 if is_dc else float(src.get("x_thevenin_ohm", 0.015))
    y_th = 1.0 / complex(r_th, x_th)
    Y_bus[idx, idx] += y_th
    I_src[idx] += v_ln * y_th

  # Check singularity -> disconnected island
  try:
    Z_bus = np.linalg.inv(Y_bus)
  except np.linalg.LinAlgError as error:
    raise ValueError("Electrical network Y_bus is singular (disconnected island without source).") from error

  # Fixed-point constant-power + step-load current injection iteration
  V_node = Z_bus @ I_src
  converged = False
  # Weak DC networks can approach the high-voltage branch slowly.
  # Stop before division by a collapsed voltage.
  dc_only = all(meta.get("kind") == "dc" for meta in bus_meta.values())
  residual_v = None
  for iteration in range(1, (256 if dc_only else 100) + 1):
    if dc_only and (not np.isfinite(V_node).all() or np.min(V_node.real) < 1.0):
      break
    I_load = np.zeros(n_b, dtype=complex)
    for ld in loads:
      b_id = str(ld["bus_id"])
      idx = bus_idx[b_id]
      p_w = float(ld["p_kw"]) * 1000.0
      is_dc = str(bus_meta[b_id].get("kind", "ac-3ph")).lower() == "dc"
      v_cur = V_node[idx]
      if abs(v_cur) < 1.0 or (is_dc and v_cur.real <= 0):
        raise ValueError(f"No physical load voltage at {b_id}.")
      if is_dc:
        i_ld = p_w / v_cur.real
        I_load[idx] -= complex(i_ld, 0.0)
      else:
        pf = float(ld.get("pf", 0.95))
        if not 0 < pf <= 1:
          raise ValueError(f"Power factor outside (0, 1]: {b_id}")
        q_var = p_w * math.tan(math.acos(pf))
        s_per_phase = complex(p_w, q_var) / 3.0
        I_load[idx] -= np.conj(s_per_phase / v_cur)
    V_next = Z_bus @ (I_src + I_load)
    residual_v = float(np.max(np.abs(V_next - V_node)))
    if residual_v < 1e-10:
      converged = True
      V_node = V_next
      break
    V_node = V_next

  bus_results: dict[str, Any] = {}
  min_pu_observed = float("inf")
  max_fault_ka = 0.0

  for bid, idx in bus_idx.items():
    meta = bus_meta[bid]
    is_dc = str(meta.get("kind", "ac-3ph")).lower() == "dc"
    base_v = float(meta["base_kv"]) * 1000.0
    v_nom_ref = base_v if is_dc else base_v / math.sqrt(3.0)
    v_mag = abs(V_node[idx])
    v_pu = v_mag / max(v_nom_ref, 1e-6)
    v_drop_pct = (1.0 - v_pu) * 100.0
    min_pu_observed = min(min_pu_observed, v_pu)

    # IEC 60909 c_max=1.05 (LV) / 1.10 (MV) bolted short circuit at bus
    c_factor = 1.0 if is_dc else (1.05 if float(meta["base_kv"]) <= 1.0 else 1.10)
    z_th_bus = Z_bus[idx, idx]
    ik_ka = (c_factor * v_nom_ref / max(abs(z_th_bus), 1e-7)) / 1000.0
    max_fault_ka = max(max_fault_ka, ik_ka)

    # Transient GPU step-load voltage droop on this bus: dV = R_th * I_step + L_eff * dI/dt
    step_droop_v = 0.0
    for ld in loads:
      if str(ld["bus_id"]) != bid:
        continue
      step_kw = float(ld.get("step_kw", 0.0))
      if step_kw > 0.0:
        i_step = (step_kw * 1000.0) / max(v_nom_ref * (1.0 if is_dc else 3.0), 1.0)
        l_eff = float(ld.get("upstream_inductance_h", 1.5e-6))
        di_dt = float(ld.get("di_dt_a_per_s", i_step / 0.005))
        step_droop_v += float(z_th_bus.real) * i_step + l_eff * di_dt
    v_transient_pu = max(0.0, (v_mag - step_droop_v) / max(v_nom_ref, 1e-6))

    bus_results[bid] = {
      "kind": "dc" if is_dc else "ac-3ph",
      "base_kv": float(meta["base_kv"]),
      "voltage_v": round(v_mag * (1.0 if is_dc else math.sqrt(3.0)), 3),
      "thevenin_r_ohm": float(z_th_bus.real),
      "thevenin_x_ohm": float(z_th_bus.imag),
      "voltage_pu": round(v_pu, 5),
      "v_drop_pct": round(v_drop_pct, 4),
      "transient_min_pu": round(v_transient_pu, 5),
      "fault_ik_ka": round(ik_ka, 3),
    }

  branch_results: dict[str, Any] = {}
  total_loss_kw = 0.0
  for br in branches:
    brid = str(br["id"])
    if bool(br.get("open", False)):
      branch_results[brid] = {"open": True, "current_a": 0.0, "loss_kw": 0.0, "loading_pct": 0.0}
      continue
    u_bid, v_bid = str(br["from_bus"]), str(br["to_bus"])
    u, v = bus_idx[u_bid], bus_idx[v_bid]
    is_dc = str(bus_meta[u_bid].get("kind", "ac-3ph")).lower() == "dc"
    z = complex(float(br["r_ohm"]), float(br.get("x_ohm", 0.0)))
    i_br = (V_node[u] - V_node[v]) / z
    i_mag = abs(i_br)
    loss_w = (i_mag * i_mag) * float(br["r_ohm"]) * (1.0 if is_dc else 3.0)
    total_loss_kw += loss_w / 1000.0
    rating = br.get("ampacity_a")
    ampacity = float(rating) if type(rating) in (int, float) and math.isfinite(rating) and rating > 0 else None
    branch_results[brid] = {
      "open": False,
      "current_a": float(i_mag),
      "ampacity_a": ampacity,
      "loss_kw": round(loss_w / 1000.0, 4),
      "loading_pct": float(100.0 * i_mag / ampacity) if ampacity is not None else None,
    }

  return {
    "schema_version": 1,
    "kind": "electrical-network-solution",
    "converged": converged and bool(np.isfinite(V_node).all()),
    **({"dc_bus_volts": {k: float(V_node[i].real) for i, k in enumerate(bus_ids)}} if include_dc_state else {}),
    "iterations": iteration,
    "fixed_point_residual_v": residual_v,
    "min_voltage_pu": round(min_pu_observed, 5),
    "max_fault_ik_ka": round(max_fault_ka, 3),
    "total_distribution_loss_kw": round(total_loss_kw, 4),
    "buses": bus_results,
    "branches": branch_results,
  }
