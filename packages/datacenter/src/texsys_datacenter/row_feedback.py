"""Discrete flow feedback, re-solving the whole friction network for every changed actuator command."""

from __future__ import annotations

from copy import deepcopy
import math

from texsys.evidence import canonical_digest


def parameters(spec, timing):
  raw = spec["controller"]
  if (raw["model"] != "sampled-integral-linear-valve-v1" or raw["evidence"] != spec["evidence"]["id"]
      or not raw["basis"]):
    raise ValueError("unbound-controller")
  values = {}
  units = {**dict.fromkeys(("gain", "fault_gain", "opening_min", "opening_nominal", "pulse", "recovery_band",
                           "hunting_span"), "1"), "period": "s", "hunting_cycles": "cycle"}
  if set(raw) != set(units) | {"basis", "evidence", "model"}:
    raise ValueError("controller-parameter-set:" + ",".join(sorted(set(units) - set(raw))))
  for name, unit in units.items():
    x = raw[name]["value"]
    if raw[name]["unit"] != unit or type(x) not in (int, float) or not math.isfinite(x) or x <= 0:
      raise ValueError("invalid-controller:" + name)
    values[name] = x
  period = values["period"]
  if (not (period / (timing["sample"] * 2)).is_integer()
      or not all((timing[k] / period).is_integer() for k in ("trigger", "clear", "horizon"))):
    raise ValueError("controller-clock")
  if (not values["opening_min"] < values["opening_nominal"] < 1 or values["pulse"] >= 1
      or not values["recovery_band"] < values["hunting_span"] < 1
      or type(values["hunting_cycles"]) is not int or values["hunting_cycles"] < 2):
    raise ValueError("controller-limits")
  return values


def flow_routes(net, solution, inventory):
  """Decompose signed solved flows at well-mixed junctions. No equal split at ties."""
  supply, back = inventory["supply_id"], inventory["return_id"]
  racks = {r.pipe: r for r in inventory["racks"]}
  edges = {}
  incoming = {n["id"]: 0 for n in net["nodes"]}
  for pipe in net["pipes"]:
    pid = pipe["id"]
    q = solution["pipes"][pid]["flow_lpm"]
    if not math.isfinite(q) or (pipe.get("closed") and q != 0):
      raise ArithmeticError("invalid-solved-pipe:" + pid)
    if not q:
      continue
    a, b = pipe["from_node"], pipe["to_node"]
    if q < 0:
      a, b = b, a
    if a == back or b == supply or (b == back) != (pid in racks):
      raise ValueError("unsupported-flow-direction:" + pid)
    edges.setdefault(a, []).append((pid, b, abs(q)))
    incoming[b] += 1
  if supply not in edges:
    raise ValueError("no-active-supply")
  routes = {item.rack_id: [] for item in inventory["racks"]}
  prefix = {supply: [(1.0, [inventory["cdu_id"], supply])]}
  ready = [supply]
  visited = set()
  while ready:
    start = ready.pop()
    if start in visited:
      raise ValueError("cyclic-hydraulic-routes")
    visited.add(start)
    streams = prefix[start]
    total = sum(q for q, _ in streams)
    outgoing = edges.get(start, [])
    if start != supply and abs(total - sum(item[2] for item in outgoing)) > 1e-4:
      raise ArithmeticError("junction-flow-imbalance:" + start)
    for pid, end, q in outgoing:
      for fraction, path in streams:
        amount = q * fraction / total
        if end == back:
          rack = racks[pid]
          routes[rack.rack_id].append({
            "flow_lpm": amount, "path": [*path, pid, pid + "/valve", rack.rack_id, back, inventory["cdu_id"]],
          })
        else:
          prefix.setdefault(end, []).append((amount, [*path, pid, end]))
      incoming[end] -= 1
      if end != back and incoming[end] == 0:
        ready.append(end)
  if visited != set(edges):
    raise ValueError("unreachable-flow-path")
  return routes


def hydraulic_state(net, inventory, solve):
  solution = solve(net["nodes"], net["pipes"], net["pumps"], net["fluid"])
  if solution["converged"] is not True:
    raise ValueError("fault-hydraulic-nonconvergence")
  flow = {r.rack_id: solution["pipes"][r.pipe]["flow_lpm"] for r in inventory["racks"]}
  if not all(math.isfinite(q) and q >= 0 for q in flow.values()):
    raise ValueError("reversed-or-invalid-flow")
  return {"network": net, "input_digest": canonical_digest(net), "solution": solution,
          "rack_flows_lpm": flow, "routes": flow_routes(net, solution, inventory)}


def feedback(design, inventory, case, p, cfg, solve):
  """A measurement is sampled before each actuation. The next sample sees the rebalanced network."""
  mode, _, target = case
  racks = inventory["racks"]
  nominal = cfg["opening_nominal"]
  opening = {r.rack_id: nominal for r in racks}
  actual = {r.rack_id: r.flow_lpm for r in racks}
  ticks, solves = [], {}
  previous = {rid: 0 for rid in opening}
  swings = {rid: 0 for rid in opening}
  detected_at = {}
  for index in range(int(p["trigger"] / cfg["period"]), int(p["horizon"] / cfg["period"])):
    start = index * cfg["period"]
    active = start < p["clear"]
    gain = cfg["fault_gain"] if mode == "controller-oscillation" and active else cfg["gain"]
    net = deepcopy(design["hydraulic_network"])
    pipes = {pipe["id"]: pipe for pipe in net["pipes"]}
    samples = {}
    for rack in racks:
      rid = rack.rack_id
      bias = p["meter_bias"] if active and mode == "sensor-drift" and rack == target else 0.0
      if mode == "controller-oscillation" and start == p["trigger"]:
        bias = cfg["pulse"]
      measured = actual[rid] + bias * rack.flow_lpm
      error = (rack.flow_lpm - measured) / rack.flow_lpm
      old = opening[rid]
      requested = old + nominal * gain * error
      new = min(1.0, max(cfg["opening_min"], requested))
      opening[rid] = new
      pipe = pipes[rack.pipe]
      pipe["kv_m3_h_bar"] *= new / nominal
      direction = (1 if new > old else -1) if abs(new - old) >= cfg["hunting_span"] else 0
      swings[rid] = (swings[rid] + 1 if direction == -previous[rid] else 1) if direction else 0
      previous[rid] = direction
      if swings[rid] >= 2 * cfg["hunting_cycles"]:
        detected_at.setdefault(rid, start)
      samples[rid] = {"prior_flow_lpm": actual[rid], "measurement_lpm": measured, "setpoint_lpm": rack.flow_lpm,
                      "opening_before": old, "opening_after": new, "requested_opening": requested,
                      "effective_kv": pipe["kv_m3_h_bar"], "alternating_moves": swings[rid]}
    key = canonical_digest(net)
    if key not in solves:
      solves[key] = hydraulic_state(net, inventory, solve)
    actual = solves[key]["rack_flows_lpm"]
    ticks.append({"at_s": start, "gain": gain, "samples": samples, "network": key})
  return {"period_s": cfg["period"], "ticks": ticks, "states": solves, "hunting_at_s": detected_at}
