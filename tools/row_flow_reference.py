"""按独立水力方程、控制律及供电清单核对每一时段。仅复核两端定压的合成单排。"""

from __future__ import annotations

from copy import deepcopy
import math

from texsys.evidence import canonical_digest


def _check(ok, reason):
  if not ok:
    raise ArithmeticError(reason)


def _equal(a, b, reason, tolerance=1e-7):
  _check(type(a) in (float, int) and math.isfinite(a) and abs(a - b) <= tolerance, reason)


def _turbulent(re, rough):
  lo, hi = 0.5, 64
  for _ in range(60):
    x = 0.5 * (lo + hi)
    if x + 2 * math.log10(rough / 3.7 + 2.51 * x / re) > 0:
      hi = x
    else:
      lo = x
  return x**-2


def _pressure(pipe, fluid, q):
  """Darcy pressure from the measured signed flow. Separate Kv term in bar."""
  diameter = pipe["diameter_mm"] / 1000
  rho, viscosity = fluid["density_kg_m3"], fluid["viscosity_pa_s"]
  relative = pipe.get("roughness_mm", 0.045) / pipe["diameter_mm"]
  v = abs(q) / (15000 * math.pi * diameter**2)
  re = rho * diameter * v / viscosity
  if re <= 2300:
    friction = 32 * viscosity * pipe["length_m"] * v / diameter**2
  elif re >= 4000:
    friction = _turbulent(re, relative) * pipe["length_m"] / diameter * rho * v**2 / 2
  else:
    low = 64 * 2300
    high = 4000**2 * _turbulent(4000, relative)
    interpolated = (low * (4000 - re) + high * (re - 2300)) / 1700
    friction = interpolated * viscosity**2 * pipe["length_m"] / (2 * rho * diameter**3)
  valve = 100 * rho * (q * 0.06 / pipe["kv_m3_h_bar"])**2 if "kv_m3_h_bar" in pipe else 0
  return math.copysign(friction + pipe["k_minor"] * rho * v**2 / 2 + valve, q), re


def _hydraulic(state, expected, bound):
  _check(state["network"] == expected and state["input_digest"] == canonical_digest(expected), "wrong-hydraulic-state")
  sol = state["solution"]
  source, sink = bound["supply_id"], bound["return_id"]
  rack_map = {r["rack_id"]: r for r in bound["racks"]}
  nodes = {n["id"]: n for n in expected["nodes"]}
  pipes = {p["id"]: p for p in expected["pipes"]}
  _check(set(sol["pipes"]) == set(pipes) and sol["converged"] is True, "network-inventory-or-convergence")
  _check(set(sol["nodes"]) == set(nodes) and set(rack_map) == set(state["routes"]) == set(state["rack_flows_lpm"]),
         "node-or-rack-inventory")
  balance = dict.fromkeys(nodes, 0.0)
  route_total = dict.fromkeys(pipes, 0.0)
  for rid, rack in rack_map.items():
    q = sol["pipes"][rack["pipe"]]["flow_lpm"]
    _equal(state["rack_flows_lpm"][rid], q, "rack-flow")
    _equal(sum(r["flow_lpm"] for r in state["routes"][rid]), q, "route-flow")
    for route in state["routes"][rid]:
      path, amount = route["path"], route["flow_lpm"]
      _check(amount > 0 and path[:2] == [bound["cdu_id"], source] and path[-5:] == [
        rack["pipe"], rack["pipe"] + "/valve", rid, sink, bound["cdu_id"]], "route-endpoint")
      _check(len(path) in (9, 11) and len(path[:-1]) == len(set(path[:-1])), "route-length-or-cycle")
      legs = [*path[1:-4], sink]
      for i in range(1, len(legs), 2):
        pid = legs[i]
        pipe, flow = pipes[pid], sol["pipes"][pid]["flow_lpm"]
        pair = [pipe["from_node"], pipe["to_node"]]
        _check([legs[i - 1], legs[i + 1]] == (pair if flow > 0 else pair[::-1]), "route-direction")
        route_total[pid] += math.copysign(amount, flow)
  rho = expected["fluid"]["density_kg_m3"]
  heads = {}
  for nid, node in nodes.items():
    computed = sol["nodes"][nid]
    pressure = computed["pressure_kpa_g"]
    if node["kind"] == "reservoir":
      _equal(pressure, node["pressure_kpa"], "reservoir-boundary", 0.00051)
    heads[nid] = pressure * 1000 + rho * 9.80665 * node["elevation_m"]
    _equal(computed["head_m"], heads[nid] / (rho * 9.80665), "reported-head", 0.00011)
  dissipated, max_dp = 0.0, 0.0
  transition = []
  for pid, pipe in pipes.items():
    reported = sol["pipes"][pid]
    q = reported["flow_lpm"]
    _equal(route_total[pid], q, "pipe-route-conservation", 0.0001)
    _check(reported["closed"] == bool(pipe.get("closed")), "isolation-state")
    if reported["closed"]:
      _equal(q, 0, "flow-through-isolated-pipe")
      continue
    a, b = pipe["from_node"], pipe["to_node"]
    balance[a] -= q
    balance[b] += q
    loss, re = _pressure(pipe, expected["fluid"], q)
    if 2300 < re < 4000:
      transition.append(pid)
    _equal(reported["reynolds"], re, "reynolds", 0.051)
    _equal(1000 * reported["dp_kpa"], abs(loss), "friction-residual", 0.051)
    max_dp = max(max_dp, abs(heads[a] - heads[b] - loss))
    dissipated += loss * q / 60000
  _check(sorted(transition) == sol["transition_pipes"], "undisclosed-friction-transition")
  continuity = max(abs(v) for k, v in balance.items() if k not in (source, sink))
  power = (heads[source] - heads[sink]) * balance[sink] / 60000
  _check(continuity < 0.0001 and max_dp <= 1.01 and abs(power - dissipated) <= 0.001, "hydraulic-balance")
  return {"continuity_lpm": continuity, "max_dp_error_pa": max_dp, "power_w": power,
          "loss_w": dissipated, "transition_pipes": transition}


def _states(case, bound, p, c):
  nominal = bound["nominal"]
  base = nominal["network"]
  states = {nominal["input_digest"]: nominal}
  verified = {}
  control = case["control_history"]
  mode = case["mode"]
  triggers = case["triggers"]
  if mode not in ("sensor-drift", "controller-oscillation"):
    _check(control is None, "extra-control")
    net = deepcopy(base)
    pipes = {r["id"]: r for r in net["pipes"]}
    if mode == "pump-degradation":
      nodes = {r["id"]: r for r in net["nodes"]}
      supply, back = nodes[bound["supply_id"]], nodes[bound["return_id"]]["pressure_kpa"]
      supply["pressure_kpa"] = back + (supply["pressure_kpa"] - back) * p["degraded_flow"]**2
    elif ":" in case["id"]:
      pid = case["id"].split(":", 1)[1]
      pipe = pipes[pid]
      if mode in ("leak-isolation", "maintenance-plus-trip", "shared-pipe-isolation"):
        pipe["closed"] = True
      else:
        ratio = {"filter-clog": 1 / math.sqrt(p["filter_resistance_ratio"]), "actuator-stuck": p["stuck_opening"]}[mode]
        pipe["kv_m3_h_bar"] *= ratio
    shifted = case["fault_hydraulics"]
    if net == base:
      _check(shifted is None, "unexpected-network-change")
    else:
      key = canonical_digest(net)
      verified[key] = _hydraulic(shifted, net, bound)
      states[key] = shifted
    return states, verified

  racks = bound["racks"]
  target = {r["rack_id"]: r["flow_lpm"] for r in racks}
  previous = target.copy()
  nominal_open = c["opening_nominal"]
  openings = dict.fromkeys(target, nominal_open)
  directions = dict.fromkeys(target, 0)
  streak = dict.fromkeys(target, 0)
  detected = {}
  steps = int((p["horizon"] - p["trigger"]) / c["period"])
  _check(control["period_s"] == c["period"] and len(control["ticks"]) == steps, "control-clock")
  for i, sample in enumerate(control["ticks"]):
    t = p["trigger"] + i * c["period"]
    _equal(sample["at_s"], t, "sample-timestamp")
    gain = c["fault_gain"] if t < p["clear"] and mode == "controller-oscillation" else c["gain"]
    _equal(sample["gain"], gain, "wrong-gain")
    net = deepcopy(base)
    pipes = {r["id"]: r for r in net["pipes"]}
    for rack in racks:
      rid, pid = rack["rack_id"], rack["pipe"]
      rec = sample["samples"][rid]
      offset = 0.0
      if mode == "sensor-drift" and pid + "/meter" in triggers and t < p["clear"]:
        offset = target[rid] * p["meter_bias"]
      if mode == "controller-oscillation" and i == 0:
        offset = target[rid] * c["pulse"]
      measured = previous[rid] + offset
      required = openings[rid] + nominal_open * gain * ((target[rid] - measured) / target[rid])
      after = max(c["opening_min"], min(1, required))
      for field, expected in (("measurement_lpm", measured), ("prior_flow_lpm", previous[rid]), ("setpoint_lpm", target[rid]),
                              ("opening_before", openings[rid]), ("requested_opening", required), ("opening_after", after)):
        _equal(rec[field], expected, "control:" + field)
      movement = after - openings[rid]
      direction = 1 if movement >= c["hunting_span"] else -1 if movement <= -c["hunting_span"] else 0
      streak[rid] = 0 if not direction else streak[rid] + 1 if direction * directions[rid] == -1 else 1
      directions[rid] = direction
      _equal(rec["alternating_moves"], streak[rid], "controller-reversals")
      if streak[rid] >= 2 * c["hunting_cycles"]:
        detected.setdefault(rid, t)
      openings[rid] = after
      pipes[pid]["kv_m3_h_bar"] *= after / nominal_open
      _equal(rec["effective_kv"], pipes[pid]["kv_m3_h_bar"], "actuator-law")
    key = sample["network"]
    state = control["states"][key]
    _check(state["input_digest"] == key and state["network"] == net, "actuator-state")
    if key not in verified:
      verified[key] = _hydraulic(state, net, bound)
      states[key] = state
    previous = state["rack_flows_lpm"]
  _check(detected == control["hunting_at_s"] and set(control["states"]) == set(verified), "hunting-or-flow-history")
  _check(case["fault_hydraulics"] == control["states"][control["ticks"][0]["network"]], "wrong-first-actuation")
  return states, verified


def audit_intervals(case, bound, p, c):
  """Reconstruct supply and load from outage timing. Audit the source ledger and selected hydraulic state."""
  states, checks = _states(case, bound, p, c)
  nominal = bound["nominal"]
  checks[nominal["input_digest"]] = _hydraulic(nominal, nominal["network"], bound)
  mode = case["mode"]
  storage = p["ups_usable"] * (p["low_soc"] if mode == "ups-energy-shortage" else 1)
  initial_storage = storage
  transfer = p["trigger"] + p["standby_delay"]
  voltage = bound["source_voltage_v"]
  resistance = bound["source_resistance_ohm"] + bound["line_resistance_ohm"]
  amps = (voltage - math.sqrt(voltage**2 - 4000 * resistance * bound["load_kw"])) / (2 * resistance)
  _equal(amps, bound["current_a"], "base-current", 1e-6)
  duty = voltage * amps / 1000 + p["pump_draw"] + p["control_draw"]
  acceptable_standby = duty <= p["standby_rated"] and mode != "standby-start-failure"
  storage_available = mode != "utility-ups-inverter-trip" and duty <= p["ups_rated"]
  empty = p["trigger"] + 3600 * storage * p["discharge_efficiency"] / duty if storage_available else p["trigger"]
  mains_outage = mode in {"utility-outage", "ups-energy-shortage", "standby-start-failure", "utility-ups-inverter-trip"}
  grid = {i * p["sample"] for i in range(round(p["horizon"] / p["sample"]) + 1)}
  if mains_outage and empty < (transfer if acceptable_standby else p["clear"]):
    grid.add(empty)
  clock = sorted(grid)
  _check(len(clock) == len(case["trace"]) + 1, "wrong-sample-count")
  totals = dict.fromkeys(("source", "it", "unallocated", "line_loss", "source_loss", "pump", "control",
                          "hydraulic", "pump_other", "ups_output", "unserved_feeder", "liquid", "air"), 0.0)
  measured_heat_residual = 0.0
  ready_at = 0.0
  maximum_kw_error = 0.0
  restored_power = None
  changes = []
  last = None
  for i, row in enumerate(case["trace"]):
    start, end = clock[i], clock[i + 1]
    _equal(row["start_s"], start, "interval-start")
    _equal(row["end_s"], end, "interval-end")
    hours = (end - start) / 3600
    active = p["trigger"] <= start < p["clear"]
    source = "utility"
    if active and mains_outage:
      source = "standby" if acceptable_standby and start >= transfer else "ups" if start < empty else "offline"
    _check(source == row["source"], "wrong-source")
    it_on = source != "offline" and not (active and mode in {"source-trip", "shared-feeder-trip"})
    ctrl = source != "offline" and not (active and mode in {"common-control-loss", "controller-trip"})
    _check(ctrl is row["control_on"], "wrong-controller-state")
    inhibited = not ctrl or (active and (mode in {"cdu-trip", "pump-trip"} or
                  (mode == "maintenance-plus-trip" and start >= p["trigger"] + p["second_trip_delay"])))
    if inhibited:
      ready_at = end + p["restart_delay"]
    cycling = mode == "forced-pump-cycling" and active and (start - p["trigger"]) % (2 * p["oscillation_half_period"]) < p["oscillation_half_period"]
    pump = start >= ready_at and not cycling
    speed = float(pump) * (p["degraded_flow"] if active and mode == "pump-degradation" else 1.0)
    now = (source, it_on, ctrl, speed)
    if now != last:
      changes.append({"at_s": start, "source": source, "feeder_on": it_on, "control_on": ctrl,
                      "pump_speed_fraction": speed})
      last = now
    current = amps if it_on else 0.0
    feeder = bound["load_kw"] if it_on else 0.0
    unallocated = bound["unallocated_kw"] if it_on else 0.0
    if not it_on:
      restored_power = None
    elif totals["unserved_feeder"] and restored_power is None:
      restored_power = start
    kv = nominal["input_digest"]
    tick = None
    if case["control_history"] and start >= p["trigger"]:
      sample = case["control_history"]["ticks"][int((start - p["trigger"]) / c["period"])]
      kv, tick = sample["network"], sample["at_s"]
    elif active and case["fault_hydraulics"]:
      kv = case["fault_hydraulics"]["input_digest"]
    _check(row["network"] == (kv if pump else None) and row["control_tick_s"] == tick, "wrong-network-selection")
    power = voltage * current / 1000 + p["pump_draw"] * pump + p["control_draw"] * ctrl
    if source == "ups":
      storage -= hours * power / p["discharge_efficiency"]
      totals["ups_output"] += hours * power
    _check(storage >= -1e-9, "negative-storage")
    for field, expected in (("dc_current_a", current), ("line_loss_kw", current**2 * bound["line_resistance_ohm"] / 1000),
                            ("source_loss_kw", current**2 * bound["source_resistance_ohm"] / 1000),
                            ("pump_kw", p["pump_draw"] * pump), ("control_kw", p["control_draw"] * ctrl),
                            ("unallocated_kw", unallocated), ("source_kw", power), ("feeder_kw", feeder),
                            ("ups_remaining_kwh", storage)):
      _equal(row[field], expected, "interval:" + field)
    work = checks[kv]["power_w"] / 1000 if pump else 0
    _equal(row["hydraulic_kw"], work, "hydraulic-power", 0.00002)
    _equal(row["pump_other_kw"] + row["hydraulic_kw"], row["pump_kw"], "pump-input")
    _check(row["pump_other_kw"] >= -1e-7, "impossible-pump-efficiency")
    rack_power = 0.0
    _check(set(row["racks"]) == {r["rack_id"] for r in bound["racks"]}, "unknown-load")
    for r in bound["racks"]:
      rid = r["rack_id"]
      reading = row["racks"][rid]
      actual = states[kv]["rack_flows_lpm"][rid] if pump else 0
      _equal(reading["flow_lpm"], actual, "unsolved-terminal-flow")
      _equal(reading["connector_margin_lpm"], r["connector_ceiling_lpm"] - actual, "connector-margin")
      _equal(reading["liquid_kw"], r["liquid_kw"] * it_on, "liquid-duty")
      _equal(reading["it_kw"], r["power_kw"] * it_on, "rack-duty")
      _equal(reading["liquid_kw"] + reading["air_kw"], reading["it_kw"], "thermal-split")
      for field in ("air_kw", "export_kj", "storage_kj", "return_c"):
        _check(type(reading[field]) in (int, float) and math.isfinite(reading[field]), "rack-reading:" + field)
      residual = reading["liquid_kw"] * (end - start) - reading["export_kj"] - reading["storage_kj"]
      measured_heat_residual = max(measured_heat_residual, abs(residual))
      totals["liquid"] += reading["liquid_kw"] * hours
      totals["air"] += reading["air_kw"] * hours
      rack_power += reading["it_kw"]
    _equal(rack_power + unallocated, feeder, "feeder-allocation")
    consumption = rack_power + unallocated + sum(row[k + "_kw"] for k in ("control", "pump", "source_loss", "line_loss"))
    maximum_kw_error = max(maximum_kw_error, abs(consumption - row["source_kw"]))
    totals["it"] += rack_power * hours
    totals["unserved_feeder"] += (bound["load_kw"] - feeder) * hours
    for k in ("source", "unallocated", "pump", "control", "line_loss", "source_loss", "hydraulic", "pump_other"):
      totals[k] += row[k + "_kw"] * hours
  for recorded, expected in zip(case["transitions"], changes, strict=True):
    _equal(recorded["at_s"], expected["at_s"], "transition-time", 1e-10)
    _check(recorded == {**expected, "at_s": recorded["at_s"]}, "incorrect-transition-log")
  _check(maximum_kw_error < 1e-6 and case["it_power_restored_at_s"] == restored_power, "bus-balance-or-recovery")
  for k in ("ups_output", "unserved_feeder"):
    _equal(totals[k], case[k + "_kwh"], "energy:" + k)
  battery_residual = abs(initial_storage - case["trace"][-1]["ups_remaining_kwh"]
                         - case["ups_output_kwh"] / p["discharge_efficiency"])
  _equal(case["ups_residual_kwh"], battery_residual, "ups-residual", 1e-11)
  _equal(case["max_heat_residual_kj"], measured_heat_residual, "heat-residual", 1e-10)
  _check(0 <= case["ups_residual_kwh"] <= 1e-8 and battery_residual <= 1e-8, "ups-balance")
  _check(0 <= case["max_heat_residual_kj"] <= 1e-7 and measured_heat_residual <= 1e-7, "thermal-balance")
  return {"ups_balance_error_kwh": battery_residual, "max_heat_balance_error_kj": measured_heat_residual,
          "states": len(checks), "transition_states": {k: v["transition_pipes"] for k, v in checks.items() if v["transition_pipes"]},
          "max_power_error_kw": maximum_kw_error, "integrals_kwh": totals,
          "max_junction_residual_lpm": max(t["continuity_lpm"] for t in checks.values()),
          "max_pressure_error_pa": max(t["max_dp_error_pa"] for t in checks.values()),
          "max_dissipation_error_w": max(abs(t["power_w"] - t["loss_w"]) for t in checks.values())}


def expected_triggers(bindings):
  equipment = bindings["equipment"]
  grid = equipment["utility"]
  pump, controller = equipment["pump"], equipment["controller"]
  cdu = bindings["cdu_id"]
  catalog = {
    "normal": [], "cdu-trip": [cdu], "pump-degradation": [pump], "pump-trip": [pump],
    "controller-oscillation": [controller], "forced-pump-cycling": [controller], "controller-trip": [controller],
    "common-control-loss": [controller, pump], "source-trip": [bindings["power_path"][0]],
    "shared-feeder-trip": [bindings["power_path"][2]], "utility-outage": [grid],
    "utility-ups-inverter-trip": [grid, equipment["ups"]], "ups-energy-shortage": [grid, equipment["ups"]],
    "standby-start-failure": [grid, equipment["standby"]],
  }
  for pipe in bindings["common_pipes"]:
    catalog["shared-pipe-isolation:" + pipe] = [pipe]
  for rack in bindings["racks"]:
    pipe = rack["pipe"]
    for mode, device in (("leak-isolation", "isolation"), ("actuator-stuck", "valve"),
                         ("sensor-drift", "meter"), ("filter-clog", "filter")):
      catalog[mode + ":" + pipe] = [pipe + "/" + device]
    catalog["maintenance-plus-trip:" + pipe] = [pipe, cdu]
  return catalog


def _dependency_paths(bound, design, experiment):
  """Recover direct nominal dependencies from source ports. Flow splits are checked separately."""
  c = experiment["connections"]
  e = experiment["test_equipment"]
  pipes = {p["id"]: p for p in design["hydraulic_network"]["pipes"]}
  live = {pid: p for pid, p in pipes.items() if not p.get("closed")}
  _check(bound["auxiliary_path"] == [e["controller"], e["pump"], c["cdu"]], "auxiliary-path")
  _check(bound["power_sources"] == {k: e[k] for k in ("utility", "ups", "standby")}, "power-source-inventory")
  _check(bound["power_path"][::2] == [c["source"], c["feeder"], c["load"]], "connected-source-ids")
  _check([p["id"] for p in design["placements"] if p["category"] == "cdu"] == [c["cdu"]], "placed-cdu")
  terminals = {r["id"]: r["hydraulic_pipe_id"] for r in design["racks"]}
  devices = {}
  dependencies = {}
  for rid, pid in terminals.items():
    branch = live[pid]
    start = branch["from_node"]
    _check(branch["to_node"] == c["return"] and branch["valve"]["id"] == pid + "/valve", "terminal-port")
    headers = [k for k, p in live.items() if p["from_node"] == c["supply"] and p["to_node"] == start]
    _check(len(headers) == 1 and bound["nominal"]["solution"]["pipes"][headers[0]]["flow_lpm"] > 0,
           "direct-header")
    path = [c["cdu"], c["supply"], headers[0], start, pid, rid, c["return"], c["cdu"]]
    rack, = [r for r in bound["racks"] if r["rack_id"] == rid]
    _check(rack["path"] == path, "nominal-rack-path:" + rid)
    devices[pid] = [pid + "/" + k for k in ("filter", "isolation", "meter", "valve")]
    dependencies[rid] = [e["controller"], e["pump"], *path]
  _check(bound["equipment_by_pipe"] == devices, "branch-device-inventory")
  return dependencies


def _check_affected_paths(case, bound, dependencies):
  power_fault = case["mode"] in {
    "source-trip", "shared-feeder-trip", "utility-outage", "utility-ups-inverter-trip",
    "ups-energy-shortage", "standby-start-failure",
  }
  recipients = set(case["by_rack"])
  _check(recipients <= dependencies.keys() and sorted(recipients) == case["affected_racks"], "affected-inventory")
  expected = {}
  for rid in recipients:
    _check(case["by_rack"][rid]["target"] == rid, "event-target:" + rid)
    expected[rid] = [*bound["power_path"], rid] if power_fault else dependencies[rid]
  _check(case["propagation_paths"] == expected, "propagation-path:" + case["id"])


def check_source(faults, design, verification, experiment):
  b = faults["bindings"]
  _check(faults["digest"] == canonical_digest({k: v for k, v in faults.items() if k != "digest"}), "damaged-fault-record")
  if design is None or verification is None or experiment is None:
    raise KeyError("missing-independent-design-or-screen")
  # Read code identities from the already loaded project modules without calling their calculations.
  import sys
  from pathlib import Path
  from texsys.evidence import file_digest
  models = {}
  for name, key in (("texsys_datacenter.row_faults", "model_digest"),
                    ("texsys_datacenter.row_feedback", "control_model_digest"),
                    ("texsys_domain_rc.network_solvers", "hydraulic_solver_digest")):
    models[key] = file_digest(Path(sys.modules[name].__file__))
    _check(faults[key] == models[key], "wrong-model:" + key)
  upstream = canonical_digest([design, verification, experiment, models["model_digest"]])
  _check(faults["input_digest"] == canonical_digest([upstream, models["hydraulic_solver_digest"],
                                                    models["control_model_digest"]]), "wrong-fault-input-digest")
  _check(verification["status"] == "pass" and not verification["violations"] and not verification["unresolved"]
         and faults["status"] == "indeterminate" and faults["evidence_class"] == "synthetic"
         and faults["schema_version"] == 2 and faults["missing_evidence"], "unqualified-experiment")
  _check(faults["design_digest"] == canonical_digest(design) == verification["design_digest"]
         and faults["upstream_digest"] == canonical_digest(verification) and faults["experiment"] == experiment,
         "stale-fault-input")
  _check(b["nominal"]["network"] == design["hydraulic_network"] and
         b["nominal"]["solution"] == verification["domain_results"]["hydraulic_network"], "wrong-water-source")
  electric = design["electrical_network"]
  source, = electric["sources"]
  line, = electric["branches"]
  load, = electric["loads"]
  bus, = [r for r in electric["buses"] if r["id"] == source["bus_id"]]
  _equal(b["load_kw"], load["p_kw"], "wrong-load")
  _equal(b["source_voltage_v"], bus["base_kv"] * source["v_pu"] * 1000, "wrong-source-voltage")
  _equal(b["source_resistance_ohm"], source["r_thevenin_ohm"], "wrong-source-resistance")
  _equal(b["line_resistance_ohm"], line["r_ohm"], "wrong-feeder-resistance")
  _check(b["power_path"] == [source["id"], source["bus_id"], line["id"], load["bus_id"], load["id"]], "power-path")
  _equal(b["source_kw"], b["source_voltage_v"] * b["current_a"] / 1000, "wrong-source-demand")
  _equal(b["loss_kw"], b["source_kw"] - b["load_kw"], "wrong-source-loss")
  _equal(b["unallocated_kw"], b["load_kw"] - sum(r["power_kw"] for r in design["racks"]), "unallocated-load")
  _check([b["supply_id"], b["return_id"]] == [experiment["connections"][k] for k in ("supply", "return")],
         "wrong-flow-boundaries")
  _equal(b["supply_c"], design["site_conditions"]["tcs_supply_c"], "wrong-inlet")
  _equal(b["density_kg_l"], design["hydraulic_network"]["fluid"]["density_kg_m3"] / 1000, "wrong-density")
  _equal(experiment["parameters"]["specific_heat"]["value"], design["hydraulic_network"]["fluid"]["cp_kj_kg_k"],
         "wrong-specific-heat")
  _check(b["equipment"] == experiment["test_equipment"] and b["cdu_id"] == experiment["connections"]["cdu"],
         "equipment-mismatch")
  racks = {r["id"]: r for r in design["racks"]}
  _check(len(b["racks"]) == len(racks) == 2 and set(racks) == {r["rack_id"] for r in b["racks"]}, "wrong-racks")
  for r in b["racks"]:
    rid = r["rack_id"]
    data = racks[rid]
    _equal(r["power_kw"], data["power_kw"], "rack-power")
    _equal(r["liquid_kw"], data["power_kw"] * data["liquid_cooling_fraction"], "liquid-share")
    _check(r["pipe"] == data["hydraulic_pipe_id"], "wrong-terminal")
    supply = verification["domain_results"]["rack_supply"][rid]
    _equal(r["required_lpm"], supply["required_lpm"], "wrong-required-flow")
    _equal(r["flow_lpm"], supply["delivered_lpm"], "wrong-solved-flow")
    _equal(r["flow_lpm"], b["nominal"]["rack_flows_lpm"][rid], "wrong-initial-flow")
    check = verification["domain_results"]["frc"]["checks"]["branch_couplers"][rid + "-MANIFOLD"]
    _equal(r["connector_ceiling_lpm"], check["active_branches"] * check["max_branch_flow_lpm"], "wrong-capacity")
  _check(set(b["common_pipes"]) == set(b["nominal"]["solution"]["pipes"]) - {r["pipe"] for r in b["racks"]},
         "missing-shared-cuts")
  dependencies = _dependency_paths(b, design, experiment)
  expected = expected_triggers(b)
  _check(len(expected) == len(faults["scenarios"]) and set(expected) == {s["id"] for s in faults["scenarios"]},
         "missing-or-duplicated-fault")
  for case in faults["scenarios"]:
    _check_affected_paths(case, b, dependencies)
    grid = case["step_study"]
    _check([s["step_s"] for s in grid] == [experiment["parameters"]["sample"]["value"] * f for f in (2, 1, 0.5)],
           "invalid-step-study")
    margins = [s["worst_margin_k"] for s in grid]
    _equal(case["step_margin_spread_k"], max(margins) - min(margins), "step-spread")
    _check(all(g["status"] == case["status"] for g in grid) and max(margins) - min(margins) <= 1e-6,
           "step-dependent-result")
    for field in ("first_violation", "recovered_at_s", "worst_margin_k", "unserved_feeder_kwh"):
      _check(grid[1][field] == case[field], "step-nominal:" + field)
    for g in grid:
      _equal(g["unserved_feeder_kwh"], case["unserved_feeder_kwh"], "step-outage")
    _check(case["triggers"] == expected[case["id"]] and case["mode"] == case["id"].split(":")[0], "trigger-mismatch")
  aggregate = "fail" if any(r["status"] == "fail" for r in faults["scenarios"]) else "pass"
  _check(faults["synthetic_status"] == aggregate, "wrong-synthetic-status")
