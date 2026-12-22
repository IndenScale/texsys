"""Liquid row pressure transients about a solved operating point, using two travelling waves per pipe."""

from __future__ import annotations

from collections import defaultdict, deque
import math

from texsys.evidence import canonical_digest

MISSING = [
  "commissioned-valve-location-and-stroke",
  "wave-speed-by-pipe-and-entrained-gas",
  "pump-reservoir-and-reflection-boundaries",
  "connector-location-and-transient-rating",
  "absolute-pressure-and-vapour-curve",
  "directional-dynamic-restraints-and-anchors",
]


def _require(predicate, reason):
  if not predicate:
    raise ValueError(reason)


def _pos(x):
  return type(x) in (float, int) and math.isfinite(x) and x > 0


def _index(rows):
  result = {r["id"]: r for r in rows}
  _require(result and len(result) == len(rows) and all(isinstance(k, str) and k for k in result), "ambiguous-inventory")
  return result


def _prepare(design, report, cfg, connector, solve):
  _require(report["design_digest"] == canonical_digest(design), "stale-design")
  _require(cfg["schema_version"] == 1 and cfg["model"] == "lossless-row-moc-v1"
           and cfg["evidence_class"] == "synthetic" and cfg["basis"], "unqualified-transient-basis")
  a, fast, slow, end = (cfg[k] for k in ("wave_speed_m_s", "fast_s", "slow_s", "duration_s"))
  _require(all(map(_pos, (a, fast, slow, end))) and fast < slow < end and a * end <= 5000, "invalid-clock")
  net = design["hydraulic_network"]
  nodes, pipes = _index(net["nodes"]), _index(net["pipes"])
  rho = net["fluid"]["density_kg_m3"]
  hyd = report["domain_results"]["hydraulic_network"]
  _require(_pos(rho) and not net["pumps"] and hyd["converged"] is True and set(pipes) == set(hyd["pipes"])
           and set(nodes) == set(hyd["nodes"]), "incomplete-hydraulic-solution")
  racks = _index(design["racks"])
  limits = connector["properties"]
  _require(_pos(limits["max_working_pressure_kpa_g"]), "missing-working-limit")
  branches = {}
  for rid, rack in racks.items():
    pid = rack["hydraulic_pipe_id"]
    _require(pid in pipes and pid not in branches and rack["coupler_family"] == limits["coupler_family"],
             "unbound-rack-or-connector")
    supplied = report["domain_results"]["rack_supply"][rid]
    _require(supplied["model"] == "pressure-driven-fixed-kv" and _pos(supplied["delivered_lpm"])
             and supplied["pipe_id"] == pid and supplied["delivered_lpm"] == hyd["pipes"][pid]["flow_lpm"],
             "unverified-delivery")
    branches[pid] = rid
  _require(len(branches) == 2, "outside-two-rack-study")
  for node in nodes.values():
    _require(node["kind"] == "reservoir" or (node["kind"] == "junction" and node["demand_lpm"] == 0),
             "unknown-node-boundary")
  lines = {}
  for pid, pipe in pipes.items():
    sol = hyd["pipes"][pid]
    u, v = pipe["from_node"], pipe["to_node"]
    length, diameter = pipe["length_m"], pipe["diameter_mm"]
    _require(_pos(length) and _pos(diameter) and not sol["closed"] and (sol["from_node"], sol["to_node"]) == (u, v)
             and u != v and length <= a * end and float(length).is_integer(), "unresolved-travel-grid:" + pid)
    area = math.pi * (diameter / 2000)**2
    q = sol["flow_lpm"] / 60000
    valve, k = None, 0.0
    if pid in branches:
      valve = pipe["valve"]["id"]
      _require(valve and pipe["valve"]["setting"] == "kv_m3_h_bar" and _pos(pipe["kv_m3_h_bar"])
               and nodes[v]["kind"] == "reservoir" and nodes[u]["kind"] == "junction", "invalid-valve:" + pid)
      k = 100 * rho / 1000 * (3600 / pipe["kv_m3_h_bar"])**2
      _require(fast * a < 2 * length < slow * a and (end - slow) * a >= 2 * length, "unresolved-reflection-window")
    else:
      _require(pipe.get("kv_m3_h_bar") is None and pipe.get("valve") is None, "unbound-valve:" + pid)
    p0 = hyd["nodes"][u]["pressure_kpa_g"]
    p1 = hyd["nodes"][v]["pressure_kpa_g"] + k * q**2
    lines[pid] = {"ends": [u, v], "length_m": length, "area_m2": area, "z": rho * a / (area * 1000),
                  "q0_m3_s": q, "p0_kpa_g": [p0, p1], "valve": valve, "k": k, "rack": branches.get(pid)}
  _require(len({lines[p]["valve"] for p in branches}) == 2, "duplicate-valve")
  # Do not accept a matching design digest with forged or stale network fields.
  fresh = solve(net["nodes"], net["pipes"], net["pumps"], net["fluid"])
  _require(canonical_digest(fresh) == canonical_digest(hyd), "hydraulic-replay-mismatch")
  return lines, nodes, limits["max_working_pressure_kpa_g"]


def _propagate(lines, nodes, trial, a, end, dx, limit):
  """CFL=1. Values at a port use positive perturbation flow INTO that pipe."""
  dt = dx / a
  steps = round(end / dt)
  _require(abs(steps * dt - end) < 1e-10 and 0 < steps <= 20000, "unaligned-end-time")
  close = trial["close_s"]
  active = trial["pipe_ids"]
  junctions = defaultdict(list)
  waves, impedance, area, base = {}, {}, {}, {}
  for pid, line in lines.items():
    for side, node in enumerate(line["ends"]):
      port = (pid, side)
      junctions[node].append(port)
      waves[port] = deque([0.] * round(line["length_m"] / dx))
      impedance[port] = line["z"]
      area[port] = line["area_m2"]
      base[port] = line["p0_kpa_g"][side]
  ports = list(waves)
  first, peaks, traces = {}, {}, []
  outside_domain = None
  reference = {pid: {"first_return_s": 2 * lines[pid]["length_m"] / a,
                     "instantaneous_rise_kpa": lines[pid]["z"] * lines[pid]["q0_m3_s"],
                     "max_before_return_error_kpa": 0.} for pid in active}
  vol, work, imbalance = 0., 0., 0.
  for step in range(steps + 1):
    t = step * dt
    # Incoming characteristic is the other port's outgoing value after one pipe transit.
    incoming = {(pid, i): waves[pid, 1-i].popleft() for pid, i in ports}
    pressure, flow = {}, {}
    for node, linked in junctions.items():
      fixed = nodes[node]["kind"] == "reservoir"
      dp = 0. if fixed else sum(incoming[h] / impedance[h] for h in linked) / sum(1 / impedance[h] for h in linked)
      for h in linked:
        pid, side = h
        z, line, c = impedance[h], lines[pid], incoming[h]
        if side == 1 and line["valve"]:
          q0, k = line["q0_m3_s"], line["k"]
          if pid in active:
            dq = q0 * min(1., t / close)
          else:
            # Unactuated terminal: K Q|Q| + Z Q = C+ + Z Q0 + K Q0².
            b = c + q0 * (z + k * q0)
            q = 2 * b / (z + math.sqrt(z*z + 4*k*abs(b)))
            dq = q0 - q
          flow[h], pressure[h] = dq, c + z * dq
        else:
          flow[h], pressure[h] = (dp - c) / z, dp
        waves[h].append(2 * pressure[h] - c)
        vol += flow[h] * dt
        work += 1000 * pressure[h] * flow[h] * dt
      if not fixed:
        imbalance = max(imbalance, abs(sum(flow[h] for h in linked)))
    for pid, ref in reference.items():
      if t < ref["first_return_s"] - 1e-12:
        analytical = ref["instantaneous_rise_kpa"] * min(1., t / close)
        error = abs(pressure[pid, 1] - analytical)
        ref["max_before_return_error_kpa"] = max(ref["max_before_return_error_kpa"], error)
    snapshot = []
    for h in ports:
      pid, side = h
      value = base[h] + pressure[h]
      if value <= 0 and outside_domain is None:
        outside_domain = {"time_s": t, "pipe": pid, "side": side, "reason": "nonpositive-gauge-without-vapour-basis"}
      rec = peaks.setdefault(h, {"pipe": pid, "node": lines[pid]["ends"][side], "side": side,
                                 "max_kpa_g": value, "min_kpa_g": value, "peak_s": 0., "trough_s": 0.,
                                 "max_abs_delta_kpa": 0., "peak_axial_increment_kn": 0.})
      if value > rec["max_kpa_g"]:
        rec.update(max_kpa_g=value, peak_s=t)
      if value < rec["min_kpa_g"]:
        rec.update(min_kpa_g=value, trough_s=t)
      rec["max_abs_delta_kpa"] = max(rec["max_abs_delta_kpa"], abs(pressure[h]))
      rec["peak_axial_increment_kn"] = area[h] * rec["max_abs_delta_kpa"]
      if side == 1 and lines[pid]["valve"]:
        if value > limit and pid not in first:
          first[pid] = {"rack": lines[pid]["rack"], "valve": lines[pid]["valve"], "sample_s": t, "previous_s": max(0, t-dt)}
        snapshot.extend([value, (lines[pid]["q0_m3_s"] - flow[h]) * 60000])
    if dx == 0.25:
      traces.append([t, *snapshot])
  stored = sum(sum(x*x for x in waves[h]) / (4 * impedance[h]) for h in ports) * dt * 1000
  compressed = sum(sum(waves[h]) / (2 * impedance[h]) for h in ports) * dt
  return {"outside_domain": outside_domain, "dx_m": dx, "dt_s": dt, "steps": steps, "reference": reference, "extrema": list(peaks.values()),
          "crossings": first, "trace": traces, "stored_j": stored, "work_j": work,
          "energy_residual_j": work - stored, "volume_residual_m3": vol - compressed, "junction_residual_m3_s": imbalance}


def _trial(lines, nodes, cfg, condition, limit):
  grids = [_propagate(lines, nodes, condition, cfg["wave_speed_m_s"], cfg["duration_s"], dx, limit)
           for dx in (1., 0.5, 0.25)]
  fine = grids[-1]
  error = max(abs(x[key] - y[key]) for g in grids[:-1] for x, y in zip(g["extrema"], fine["extrema"], strict=True)
              for key in ("max_kpa_g", "min_kpa_g"))
  consistent = all(abs(g["energy_residual_j"]) < 1e-7 and abs(g["volume_residual_m3"]) < 1e-10
                   and g["junction_residual_m3_s"] < 1e-10
                   and all(v["max_before_return_error_kpa"] < 1e-7 for v in g["reference"].values()) for g in grids)
  valves = [v for v in fine["extrema"] if v["side"] == 1 and lines[v["pipe"]]["valve"]]
  margin = limit - max(v["max_kpa_g"] for v in valves)
  crossings = fine["crossings"]
  first = min((e["sample_s"] for e in crossings.values()), default=None)
  times_agree = all(set(g["crossings"]) == set(crossings)
                    and all(abs(g["crossings"][k]["sample_s"] - v["sample_s"]) <= g["dt_s"] + 1e-12
                            for k, v in crossings.items()) for g in grids)
  valid = not any(g["outside_domain"] for g in grids)
  status = ("error" if not consistent else "indeterminate" if not valid or not times_agree or error > 0.5 or abs(margin) <= error
            else "fail" if margin < 0 else "pass")
  return {**condition, "status": status, "margin_kpa": margin, "grid_spread_kpa": error,
          "time_consistent": times_agree, "first": [e for e in crossings.values() if e["sample_s"] == first],
          "grids": grids, "trace_columns": ["time_s", *[f"{v['pipe']}.{s}" for v in valves for s in ("kpa_g", "lpm")]]}


def run_row_surge(design, report, cfg, connector, *, hydraulic_solver):
  """Screen a trial exposure at each terminal. Working pressure is not a transient qualification."""
  result = {"status": "indeterminate", "model": "lossless-row-moc-v1", "evidence_class": "synthetic",
            "missing_evidence": MISSING.copy(), "scenarios": [], "design_digest": canonical_digest(design),
            "input_digest": canonical_digest([design, cfg, connector, report.get("domain_results", {}).get("hydraulic_network")])}
  try:
    lines, nodes, limit = _prepare(design, report, cfg, connector, hydraulic_solver)
    branches = sorted(k for k in lines if lines[k]["valve"])
    scenarios = [_trial(lines, nodes, cfg, {"pipe_ids": [], "profile": "hold-open", "close_s": None}, limit)]
    for ids in ([branches[0]], [branches[1]], branches):
      for profile in ("slow", "fast"):
        condition = {"pipe_ids": ids, "profile": profile, "close_s": cfg[profile+"_s"]}
        scenarios.append(_trial(lines, nodes, cfg, condition, limit))
    result.update(lines=lines, scenarios=scenarios, trial_working_limit_kpa_g=limit,
                  tolerance={"energy_j": 1e-7, "volume_m3": 1e-10, "continuity_m3_s": 1e-10,
                             "first_wave_kpa": 1e-7, "grid_spread_kpa": 0.5, "time": "one coarse interval"},
                  scope="terminal pressure and axial increment only, prescribed flow ramps. No equipment certification.")
    if any(s["status"] == "error" for s in scenarios):
      result["status"] = "error"
  except (KeyError, TypeError, ValueError) as exc:
    result["reason"] = str(exc)
  result["digest"] = canonical_digest(result)
  return result
