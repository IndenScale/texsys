"""Inventory-bound synthetic ride-through experiments for a two-terminal T04 row."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import math
from pathlib import Path
from typing import Any

from texsys.evidence import canonical_digest, file_digest
from . import row_feedback


_UNITS = {
  **dict.fromkeys(("trigger", "clear", "horizon", "sample", "standby_delay", "restart_delay",
                   "second_trip_delay", "oscillation_half_period"), "s"),
  **dict.fromkeys(("ups_rated", "standby_rated", "pump_draw", "control_draw"), "kW"),
  **dict.fromkeys(("low_soc", "discharge_efficiency", "degraded_flow", "filter_resistance_ratio",
                   "meter_bias", "stuck_opening"), "1"),
  "ups_usable": "kWh", "rack_heat_capacity": "kJ/K", "return_limit": "degC", "specific_heat": "kJ/(kg K)",
}
_MISSING = [
  "馈线余量对应的逐负荷清单、两路独立电源与转换设备实测损耗",
  "UPS 放电曲线、备用启动时序、泵和控制回路的实际供电及联锁图",
  "CDU 主备机清单、一次侧排热、泵阀滤网曲线、隔离与管网重分配实测",
  "逐柜热容、允许回液温度、传感器误差、接头和制造公差的设备依据及复核记录",
  "阀门特性、控制周期与增益、联锁及恢复整定记录，低流量过渡区阻力标定",
]


def _require(condition: bool, reason: str) -> None:
  if not condition:
    raise ValueError(reason)


def _positive(value: Any, label: str) -> float:
  _require(type(value) in (int, float) and math.isfinite(value) and value > 0, label)
  return float(value)


def _records(items: list[dict]) -> dict[str, dict]:
  by_id = {item["id"]: item for item in items}
  _require(len(by_id) == len(items) and all(isinstance(k, str) and k.strip() for k in by_id), "invalid-identity")
  return by_id


def _parameters(spec: dict) -> dict[str, float]:
  evidence = spec["evidence"]
  _require(spec["kind"] == "row-fault-experiment" and spec["schema_version"] == 2
           and evidence["id"] == "synthetic-row-v2" and evidence["state"] == "assumed"
           and all(evidence[k] for k in ("source", "locator", "applies_to"))
           and evidence["uncertainty"] is None and evidence["manufacturing_tolerance"] is None,
           "unsupported-evidence")
  values = spec["parameters"]
  _require(set(values) == set(_UNITS), "parameter-set:" + ",".join(sorted(set(values) ^ set(_UNITS))))
  p = {}
  for key, unit in _UNITS.items():
    _require(values[key]["unit"] == unit, f"unit:{key}")
    p[key] = _positive(values[key]["value"], key)
  for k in ("low_soc", "degraded_flow", "meter_bias", "stuck_opening"):
    _require(p[k] < 1, f"fraction:{k}")
  _require(p["discharge_efficiency"] <= 1 and p["filter_resistance_ratio"] > 1, "invalid-efficiency-or-filter")
  _require(p["trigger"] < p["clear"] < p["horizon"] and p["horizon"] / p["sample"] <= 2000, "time-window")
  _require(all(p[k] < p["clear"] - p["trigger"] for k in ("standby_delay", "second_trip_delay",
                                                          "oscillation_half_period")), "event-window")
  _require(all((p[k] / (2 * p["sample"])).is_integer() for k, u in _UNITS.items() if u == "s" and k != "sample"),
           "events-must-align-with-coarsest-grid")
  return p


@dataclass(frozen=True)
class _Rack:
  rack_id: str
  pipe: str
  power_kw: float
  liquid_kw: float
  flow_lpm: float
  required_lpm: float
  connector_ceiling_lpm: float
  path: list[str]


def _inventory(design: dict, verification: dict, spec: dict) -> dict:
  _require(verification["design_digest"] == canonical_digest(design), "stale-design")
  if verification["status"] == "error":
    raise RuntimeError("base-verification-error")
  _require(verification["status"] == "pass" and not verification["violations"] and not verification["unresolved"],
           "base-verification-not-passed")
  solved = verification["domain_results"]
  hyd = solved["hydraulic_network"]
  elec = solved["electrical_network"]
  _require(hyd["converged"] is True and elec["converged"] is True, "unconverged-base-network")
  c = spec["connections"]
  aux = spec["test_equipment"]
  _require(set(aux) == {"utility", "ups", "standby", "controller", "pump"}
           and all(isinstance(v, str) and v.strip() for v in aux.values())
           and len(set(aux.values())) == len(aux), "invalid-test-equipment")
  cdu = _records([r for r in design["placements"] if r["category"] == "cdu"])
  _require(set(cdu) == {c["cdu"]}, "cdu-identity")
  circuit = design["electrical_network"]
  for group, key in (("branches", "feeder"), ("sources", "source"), ("loads", "load")):
    _require(set(_records(circuit[group])) == {c[key]}, f"unsupported-circuit:{group}")
  source, feeder, load = (circuit[group][0] for group in ("sources", "branches", "loads"))
  buses = _records(circuit["buses"])
  _require(not feeder.get("open") and source["bus_id"] == feeder["from_bus"] and load["bus_id"] == feeder["to_bus"]
           and set(buses) == {source["bus_id"], load["bus_id"]} and len(buses) == 2
           and all(b["kind"] == "dc" for b in buses.values()), "open-or-unsupported-dc-path")
  # Independent high-voltage root. Bind the loss and storage duty to the same constant-power feeder.
  v = _positive(buses[source["bus_id"]]["base_kv"], "base_kv") * 1000 * _positive(source["v_pu"], "v_pu")
  r = _positive(source["r_thevenin_ohm"], "source-resistance") + _positive(feeder["r_ohm"], "feeder-resistance")
  kw = _positive(load["p_kw"], "load")
  disc = v**2 - 4000 * kw * r
  _require(disc >= 0, "no-steady-dc-root")
  amps = 2000 * kw / (v + math.sqrt(disc))
  _require(amps <= _positive(feeder["ampacity_a"], "ampacity_a") and
           abs(amps - elec["branches"][c["feeder"]]["current_a"]) <= 0.001, "feeder-limit-or-solver-mismatch")
  net = design["hydraulic_network"]
  pipes, nodes = _records(net["pipes"]), _records(net["nodes"])
  _require(all(nodes[c[k]]["kind"] == "reservoir" for k in ("supply", "return"))
           and c["supply"] != c["return"], "missing-reservoir")
  _require(set(pipes) == set(hyd["pipes"]) and set(nodes) == set(hyd["nodes"]) and not net["pumps"]
           and len(nodes) == 4 and len(pipes) == 5 and all(
             n["kind"] == "junction" and n["demand_lpm"] == 0
             for k, n in nodes.items() if k not in (c["supply"], c["return"])
           ), "hydraulic-inventory-mismatch")
  paths = {c["supply"]: [c["cdu"], c["supply"]]}
  for pid, pipe in pipes.items():
    u, w = pipe["from_node"], pipe["to_node"]
    if u == c["supply"] and not pipe.get("closed") and hyd["pipes"][pid]["flow_lpm"] > 0:
      paths[w] = [*paths[u], pid, w]
  raw_racks = _records(design["racks"])
  _require(len(raw_racks) == 2 and set(raw_racks) == set(solved["rack_supply"]), "row-identity")
  placements = _records([r for r in design["placements"] if r["category"] == "rack"])
  _require(len(placements) == len(raw_racks) and set(placements) == {r["placement_id"] for r in raw_racks.values()},
           "rack-placement-mismatch")
  _require(not set(aux.values()).intersection({*raw_racks, *pipes, *nodes, *c.values(), *buses}), "aliased-equipment")
  racks = []
  for rid, rack in sorted(raw_racks.items()):
    pid = rack["hydraulic_pipe_id"]
    pipe = pipes[pid]
    supply = solved["rack_supply"][rid]
    _require(supply.get("model") == "pressure-driven-fixed-kv"
             and pipe.get("valve", {}).get("id") == f"{pid}/valve"
             and pipe["valve"]["family"] in design["pdk_refs"], f"missing-valve:{pid}")
    flow = _positive(supply["delivered_lpm"], f"delivered_lpm:{rid}")
    required = _positive(supply["required_lpm"], f"required_lpm:{rid}")
    _require(supply["pipe_id"] == pid and not pipe.get("closed") and pipe["to_node"] == c["return"]
             and pipe["from_node"] in paths and flow == hyd["pipes"][pid]["flow_lpm"],
             f"broken-flow-path:{rid}")
    power = _positive(rack["power_kw"], f"power:{rid}")
    fraction = _positive(rack["liquid_cooling_fraction"], f"liquid-fraction:{rid}")
    _require(fraction <= 1, f"liquid-fraction:{rid}")
    expected = power * fraction * 60000 / (_positive(rack["design_delta_t_k"], "design-delta")
                                          * net["fluid"]["cp_kj_kg_k"] * net["fluid"]["density_kg_m3"])
    connector = solved["frc"]["checks"]["branch_couplers"][rid + "-MANIFOLD"]
    active = rack["branch_count"] - rack.get("isolated_branches", 0)
    ceiling = _positive(connector["max_branch_flow_lpm"], "connector-ceiling") * active
    _require(connector["active_branches"] == active and connector["coupler_family"] == rack["coupler_family"]
             and abs(expected - required) < 1e-7 and required <= flow <= ceiling, f"unverified-duty:{rid}")
    racks.append(_Rack(rid, pid, power, power * fraction, flow, required, ceiling,
                       [*paths[pipe["from_node"]], pid, rid, c["return"], c["cdu"]]))
  _require(len({r.pipe for r in racks}) == len(racks), "shared-terminal-not-resolved")
  unallocated = kw - sum(r.power_kw for r in racks)
  _require(unallocated >= 0, "negative-unallocated-load")
  common = sorted(set(pipes) - {r.pipe for r in racks})
  _require(len(paths) == 3 and len({pipes[r.pipe]["from_node"] for r in racks}) == 2
           and all(not pipe.get("closed") for pipe in pipes.values())
           and sum(pipes[pid]["from_node"] == c["supply"] for pid in common) == 2
           and sum({pipes[pid]["from_node"], pipes[pid]["to_node"]} == set(paths) - {c["supply"]} for pid in common) == 1,
           "unsupported-header-topology")
  return {
    "supply_id": c["supply"], "return_id": c["return"], "cdu_id": c["cdu"], "common_pipes": common,
    "source_voltage_v": v, "source_resistance_ohm": source["r_thevenin_ohm"], "line_resistance_ohm": feeder["r_ohm"],
    "racks": racks, "unallocated_kw": unallocated, "load_kw": kw, "source_kw": amps * v / 1000,
    "loss_kw": amps**2 * r / 1000, "current_a": amps,
    "density_kg_l": _positive(net["fluid"]["density_kg_m3"], "density") / 1000,
    "supply_c": _positive(design["site_conditions"]["tcs_supply_c"], "supply-temperature"),
    "power_path": [c["source"], source["bus_id"], c["feeder"], load["bus_id"], c["load"]],
    "auxiliary_path": [aux["controller"], aux["pump"], c["cdu"]],
    "power_sources": {role: aux[role] for role in ("utility", "ups", "standby")},
    "equipment_by_pipe": {r.pipe: [f"{r.pipe}/{device}" for device in ("filter", "isolation", "meter", "valve")]
                          for r in racks},
  }


def _cases(inventory: dict, spec: dict):
  c, aux = spec["connections"], spec["test_equipment"]
  yield "normal", [], None
  yield "cdu-trip", [c["cdu"]], None
  yield "pump-degradation", [aux["pump"]], None
  yield "controller-oscillation", [aux["controller"]], None
  yield "forced-pump-cycling", [aux["controller"]], None
  yield "pump-trip", [aux["pump"]], None
  yield "controller-trip", [aux["controller"]], None
  yield "source-trip", [c["source"]], None
  yield "utility-ups-inverter-trip", [aux["utility"], aux["ups"]], None
  for pid in inventory["common_pipes"]:
    yield "shared-pipe-isolation", [pid], None
  yield "utility-outage", [aux["utility"]], None
  yield "ups-energy-shortage", [aux["utility"], aux["ups"]], None
  yield "standby-start-failure", [aux["utility"], aux["standby"]], None
  yield "shared-feeder-trip", [c["feeder"]], None
  yield "common-control-loss", [aux["controller"], aux["pump"]], None
  for rack in inventory["racks"]:
    for mode, device in (("filter-clog", "filter"), ("leak-isolation", "isolation"),
                         ("sensor-drift", "meter"), ("actuator-stuck", "valve")):
      yield mode, [f"{rack.pipe}/{device}"], rack
    yield "maintenance-plus-trip", [rack.pipe, c["cdu"]], rack


def _redistribute(design: dict, inventory: dict, case: tuple, p: dict, solve) -> dict | None:
  """Re-solve each distinct active valve/head configuration, including the unaffected terminal."""
  mode, triggers, target = case
  if target is None and mode not in ("pump-degradation", "shared-pipe-isolation"):
    return None
  net = deepcopy(design["hydraulic_network"])
  if mode == "shared-pipe-isolation":
    _records(net["pipes"])[triggers[0]]["closed"] = True
  elif mode == "pump-degradation":
    nodes = _records(net["nodes"])
    supply, back = [(nodes[inventory["racks"][0].path[i]]) for i in (1, -2)]
    _require(supply["elevation_m"] == back["elevation_m"], "pump-test-requires-level-boundaries")
    supply["pressure_kpa"] = back["pressure_kpa"] + (
      supply["pressure_kpa"] - back["pressure_kpa"]) * p["degraded_flow"]**2
  else:
    pipe = _records(net["pipes"])[target.pipe]
    if mode in {"leak-isolation", "maintenance-plus-trip"}:
      pipe["closed"] = True
    else:
      ratio = {"filter-clog": 1 / math.sqrt(p["filter_resistance_ratio"]), "actuator-stuck": p["stuck_opening"]}[mode]
      pipe["kv_m3_h_bar"] *= ratio
  return row_feedback.hydraulic_state(net, inventory, solve)


def _advance(t0: float, inlet: float, heat: float, conductance: float, capacity: float, dt: float):
  """Exact zero-order hold and separately integrated heat export, in °C, kW/K and kJ."""
  if not conductance:
    return t0 + dt * heat / capacity, 0.0
  steady = inlet + heat / conductance
  x = conductance * dt / capacity
  t1 = t0 + (steady - t0) * (-math.expm1(-x))
  export = conductance * ((steady - inlet) * dt + (t0 - steady) * (-math.expm1(-x)) * capacity / conductance)
  return t1, export


def _run(inventory: dict, p: dict, case: tuple, step: float, *, trace: bool, shifted: dict | None, controls, cfg) -> dict:
  mode, triggers, target = case
  racks = inventory["racks"]
  trigger, clear = p["trigger"], p["clear"]
  grid_trip = mode in {"utility-outage", "ups-energy-shortage", "standby-start-failure", "utility-ups-inverter-trip"}
  ups_available = mode != "utility-ups-inverter-trip"
  standby_at = trigger + p["standby_delay"]
  aux_kw = p["pump_draw"] + p["control_draw"]
  demand_kw = inventory["source_kw"] + aux_kw
  standby_starts = mode != "standby-start-failure" and demand_kw <= p["standby_rated"]
  initial_kwh = energy = p["ups_usable"] * (p["low_soc"] if mode == "ups-energy-shortage" else 1)
  # Insert an exact split at battery exhaustion. No fractional power hiding a service interruption.
  cuts = {i * step for i in range(round(p["horizon"] / step) + 1)}
  if grid_trip and ups_available and demand_kw <= p["ups_rated"]:
    empty_at = trigger + energy * 3600 * p["discharge_efficiency"] / demand_kw
    if empty_at < (standby_at if standby_starts else clear):
      cuts.add(empty_at)
  clock = sorted(cuts)
  factor = p["specific_heat"] * inventory["density_kg_l"] / 60
  temp = {r.rack_id: inventory["supply_c"] + r.liquid_kw / (factor * r.flow_lpm) for r in racks}
  worst = {rid: p["return_limit"] - t for rid, t in temp.items()}
  connector_margin = {r.rack_id: r.connector_ceiling_lpm - r.flow_lpm for r in racks}
  first: dict[str, dict] = {}
  timeline, transitions = [], []
  state = None
  restart_at = outage_kwh = max_heat_residual = ups_output_kwh = 0.0
  recovered = service_restored = None
  for start, end in zip(clock, clock[1:]):
    dt = end - start
    active = trigger <= start < clear
    source = "utility"
    if grid_trip and active:
      if start >= standby_at and standby_starts:
        source = "standby"
      elif ups_available and energy > 1e-10 and demand_kw <= p["ups_rated"]:
        source = "ups"
      else:
        source = "offline"
    power = source != "offline"
    feeder_on = power and not (active and mode in {"shared-feeder-trip", "source-trip"})
    control = power and not (active and mode in {"common-control-loss", "controller-trip"})
    if not control or (mode in {"cdu-trip", "pump-trip"} and active) or (
      mode == "maintenance-plus-trip" and active and start >= trigger + p["second_trip_delay"]
    ):
      restart_at = end + p["restart_delay"]
    pump = control and start >= restart_at
    pump_speed = float(pump)
    if active and mode == "pump-degradation":
      pump_speed *= p["degraded_flow"]
    if active and mode == "forced-pump-cycling" and int((start - trigger) // p["oscillation_half_period"]) % 2 == 0:
      pump_speed = 0.0
    hydraulic = shifted if active else None
    tick = None
    if controls and start >= trigger:
      tick = controls["ticks"][int((start - trigger) // cfg["period"])]
      hydraulic = controls["states"][tick["network"]]
    pump_kw = p["pump_draw"] if pump_speed else 0.0
    delivered_kw = inventory["load_kw"] if feeder_on else 0.0
    drawn_kw = (inventory["source_kw"] if feeder_on else 0) + pump_kw + (p["control_draw"] if control else 0)
    if source == "ups":
      ups_output_kwh += drawn_kw * dt / 3600
      energy = max(0.0, energy - drawn_kw * dt / (3600 * p["discharge_efficiency"]))
    outage_kwh += (inventory["load_kw"] - delivered_kw) * dt / 3600
    current = (source, feeder_on, control, pump_speed)
    if state != current:
      transitions.append({"at_s": start, "source": source, "feeder_on": feeder_on,
                          "control_on": control, "pump_speed_fraction": pump_speed})
      state = current
    readings = {}
    settled = True
    under_limit_at_start = all(t <= p["return_limit"] for t in temp.values())
    for rack in racks:
      rid = rack.rack_id
      flow = rack.flow_lpm
      if hydraulic is not None:
        flow = hydraulic["rack_flows_lpm"][rid]
      if pump_speed == 0:
        flow = 0.0
      settled = (settled and flow <= rack.connector_ceiling_lpm
                 and abs(flow - rack.flow_lpm) <= cfg["recovery_band"] * rack.flow_lpm)
      connector_margin[rid] = min(connector_margin[rid], rack.connector_ceiling_lpm - flow)
      heat = rack.liquid_kw if feeder_on else 0.0
      before = temp[rid]
      after, export = _advance(before, inventory["supply_c"], heat, factor * flow, p["rack_heat_capacity"], dt)
      residual = heat * dt - export - p["rack_heat_capacity"] * (after - before)
      max_heat_residual = max(max_heat_residual, abs(residual))
      temp[rid] = after
      worst[rid] = min(worst[rid], p["return_limit"] - after)
      if rid not in first:
        if before > p["return_limit"]:
          first[rid] = {"at_s": start, "rule": "ROW-RETURN-TEMPERATURE", "target": rid}
        elif not feeder_on:
          first[rid] = {"at_s": start, "rule": "ROW-IT-CONTINUITY", "target": rid}
        elif flow > rack.connector_ceiling_lpm:
          first[rid] = {"at_s": start, "rule": "ROW-CONNECTOR-FLOW", "target": rid}
        elif controls and controls["hunting_at_s"].get(rid) == start:
          first[rid] = {"at_s": start, "rule": "ROW-CONTROL-HUNTING", "target": rid}
        elif after > p["return_limit"]:
          first[rid] = {"at_s": end, "rule": "ROW-RETURN-TEMPERATURE", "target": rid}
      if trace:
        readings[rid] = {"it_kw": rack.power_kw if feeder_on else 0.0, "liquid_kw": heat,
                         "air_kw": rack.power_kw - heat if feeder_on else 0.0,
                         "flow_lpm": flow, "return_c": after, "export_kj": export,
                         "connector_margin_lpm": rack.connector_ceiling_lpm - flow,
                         "storage_kj": p["rack_heat_capacity"] * (after - before)}
    if first:
      if not feeder_on:
        service_restored = None
      elif outage_kwh and service_restored is None:
        service_restored = start
      if (not active or grid_trip) and settled and control and pump_speed == 1 and feeder_on and all(
        t <= p["return_limit"] for t in temp.values()
      ):
        if recovered is None:
          recovered = start if under_limit_at_start else end
      else:
        recovered = None
    if trace:
      amps = inventory["current_a"] if feeder_on else 0.0
      line_kw = amps**2 * inventory["line_resistance_ohm"] / 1000
      source_loss_kw = amps**2 * inventory["source_resistance_ohm"] / 1000
      unallocated = inventory["unallocated_kw"] if feeder_on else 0.0
      total_flow = sum(reading["flow_lpm"] for reading in readings.values())
      dp = (hydraulic or inventory["nominal"])["solution"]["nodes"]
      head = dp[inventory["supply_id"]]["head_m"] - dp[inventory["return_id"]]["head_m"]
      hydraulic_kw = inventory["density_kg_l"] * 9.80665 * head * total_flow / 60000
      if hydraulic_kw > pump_kw + 1e-7:
        raise ValueError("pump-input-below-hydraulic-work")
      timeline.append({"start_s": start, "end_s": end, "source": source, "source_kw": drawn_kw,
                       "feeder_kw": delivered_kw, "ups_remaining_kwh": energy, "pump_kw": pump_kw,
                       "control_on": control, "control_kw": p["control_draw"] if control else 0.0,
                       "unallocated_kw": unallocated, "dc_current_a": amps, "source_loss_kw": source_loss_kw,
                       "line_loss_kw": line_kw, "hydraulic_kw": hydraulic_kw,
                       "pump_other_kw": pump_kw - hydraulic_kw, "control_tick_s": tick["at_s"] if tick else None,
                       "network": (hydraulic or inventory["nominal"])["input_digest"] if pump_speed else None,
                       "racks": readings})
  residual_kwh = abs(initial_kwh - energy - ups_output_kwh / p["discharge_efficiency"])
  if max_heat_residual > 1e-7 or residual_kwh > 1e-8:
    raise ArithmeticError("energy-balance-residual")
  earliest = min((f["at_s"] for f in first.values()), default=None)
  paths = {}
  for rack in racks:
    if rack.rack_id not in first:
      continue
    if grid_trip or mode in {"shared-feeder-trip", "source-trip"}:
      paths[rack.rack_id] = [*inventory["power_path"], rack.rack_id]
    else:
      paths[rack.rack_id] = [*inventory["auxiliary_path"][:-1], *rack.path]
  return {
    "id": mode + (f":{target.pipe}" if target else ":" + triggers[0] if mode == "shared-pipe-isolation" else ""),
    "mode": mode, "triggers": triggers,
    "status": "fail" if first else "pass", "first_violation": [f for f in first.values() if f["at_s"] == earliest],
    "by_rack": first, "affected_racks": sorted(first), "worst_margin_k": min(worst.values()),
    "propagation_paths": paths, "it_power_restored_at_s": service_restored,
    "min_connector_margin_lpm": connector_margin,
    "margin_by_rack_k": worst, "unserved_feeder_kwh": outage_kwh, "recovered_at_s": recovered,
    "ups_output_kwh": ups_output_kwh, "ups_residual_kwh": residual_kwh, "max_heat_residual_kj": max_heat_residual,
    "transitions": transitions, "trace": timeline,
  }


def run_row_faults(design: dict, verification: dict, scenario: dict, *, hydraulic_solver=None) -> dict:
  """Assess synthetic experiments separately from the engineering evidence needed for this row."""
  report: dict[str, Any] = {
    "kind": "texsys.aidc.row-faults", "schema_version": 2, "evidence_class": "synthetic",
    "status": "indeterminate", "synthetic_status": "indeterminate", "missing_evidence": list(_MISSING),
    "scenarios": [], "model_digest": file_digest(Path(__file__)),
  }
  try:
    report["input_digest"] = canonical_digest([design, verification, scenario, report["model_digest"]])
    p = _parameters(scenario)
    cfg = row_feedback.parameters(scenario, p)
    inventory = _inventory(design, verification, scenario)
    _require(p["specific_heat"] == design["hydraulic_network"]["fluid"]["cp_kj_kg_k"], "inconsistent-specific-heat")
    _require(callable(hydraulic_solver), "missing-hydraulic-solver")
    report["hydraulic_solver_digest"] = file_digest(Path(hydraulic_solver.__code__.co_filename))
    report["control_model_digest"] = file_digest(Path(row_feedback.__file__))
    report["input_digest"] = canonical_digest([report["input_digest"], report["hydraulic_solver_digest"],
                                               report["control_model_digest"]])
    nominal = row_feedback.hydraulic_state(design["hydraulic_network"], inventory, hydraulic_solver)
    _require(canonical_digest(nominal["solution"]) == canonical_digest(verification["domain_results"]["hydraulic_network"]),
             "base-hydraulic-solution-mismatch")
    inventory["nominal"] = nominal
    report["design_digest"] = canonical_digest(design)
    report["upstream_digest"] = canonical_digest(verification)
    report["bindings"] = {
      **{k: v for k, v in inventory.items() if k != "racks"},
      "racks": [vars(r) for r in inventory["racks"]], "equipment": scenario["test_equipment"],
    }
    report["experiment"] = scenario
    for case in _cases(inventory, scenario):
      controls = None
      if case[0] in ("sensor-drift", "controller-oscillation"):
        controls = row_feedback.feedback(design, inventory, case, p, cfg, hydraulic_solver)
        shifted = controls["states"][controls["ticks"][0]["network"]]
      else:
        shifted = _redistribute(design, inventory, case, p, hydraulic_solver)
      result = _run(inventory, p, case, p["sample"], trace=True, shifted=shifted, controls=controls, cfg=cfg)
      result["control_history"] = controls
      result["fault_hydraulics"] = shifted
      grid = []
      for factor in (2, 1, 0.5):
        item = result if factor == 1 else _run(inventory, p, case, p["sample"] * factor, trace=False, shifted=shifted,
                                           controls=controls, cfg=cfg)
        grid.append({"step_s": p["sample"] * factor, **{k: item[k] for k in
                     ("status", "worst_margin_k", "first_violation", "recovered_at_s", "unserved_feeder_kwh")}})
      result["step_study"] = grid
      margins = [item["worst_margin_k"] for item in grid]
      result["step_margin_spread_k"] = max(margins) - min(margins)
      if len({item["status"] for item in grid}) != 1 or result["step_margin_spread_k"] > 1e-6:
        result.update(status="indeterminate", reason="step-dependent-verdict")
      report["scenarios"].append(result)
    statuses = {r["status"] for r in report["scenarios"]}
    report["synthetic_status"] = next(s for s in ("indeterminate", "fail", "pass") if s in statuses)
  except (KeyError, ValueError, TypeError, IndexError) as exc:
    report["reason"] = f"invalid-or-missing-basis:{exc}"
    # A partial experiment may explain a rejected run, but cannot stand in for the complete case set.
    report["completed_before_stop"] = [s["id"] for s in report["scenarios"]]
    report["scenarios"] = []
  except (ArithmeticError, RuntimeError, AttributeError) as exc:
    report.update(status="error", synthetic_status="error", scenarios=[], reason=f"{type(exc).__name__}:{exc}")
  report["digest"] = canonical_digest(report)
  return report
