"""1 秒离散控制与水容、供电及蓄冷连续联算。执行请求、到位信号和热移除各自保留。"""

from math import isclose

from texsys.fsm import DeclarativeFsmRuntime

from .network import Loop


def point(asset, kind="TT", leg="supply"):
  return f"{leg}/{asset}/drop/{kind}"


def protected(ctx, active):
  e = ctx["e10"]
  return [point(active), *[point(r + "/" + lane) for r in e["racks"] for lane in e["lanes"]]]


def schedule(case, model, t):
  cycle = case["type"] == "cycle"
  outage = case["type"] == "transfer" and t >= 0
  qualifies = model["backup"]["qualify_s"]
  start = case.get("restart_s", model["backup"]["restart_s"])
  left, right = case.get("window_s", (0, 0))
  fault = left <= t < right
  return {
    "run": not cycle or t < 0 or t >= case["request_s"],
    "demand": not cycle or t < 0 or t >= case["load_s"],
    "supply": not outage or t >= qualifies,
    "ready": (not outage or t >= qualifies + start) and not (fault and case.get("retrip", False)),
    "fault": fault,
    "control": not (fault and case.get("common")),
    "closed": case.get("closed_lane") if fault else None,
    "reset": case.get("reset_s") == t,
  }


def simulate(ctx, case, *, step=0.25, mesh=1, loop=None):
  if step not in (1.0, 0.5, 0.25, 0.125, 0.0625) or mesh not in (1, 2, 4, 8):
    raise ValueError("通信网格不对齐")
  model = ctx["model"]
  e = ctx["e10"]
  active = case.get("active", "XDU-01")
  rail = case.get("rail", "A")
  loop = loop or Loop(ctx, active, mesh)
  if active != loop.active or loop.ctx is not ctx or mesh != loop.mesh:
    raise ValueError("不同活动机组或物理快照不得复用")
  p = loop.trial["power"][rail]
  q = loop.trial["heat"][rail]
  ctl = DeclarativeFsmRuntime(ctx["fsm"])
  ctl.reset(start_time=e["start_s"])
  source = model["backup"]
  tank = model["store"]
  params = model["control"]
  cold_cap = ctx["cfg"]["water"]["stage_heat_rejection_kw"]
  x = loop.initial.copy()
  initial_cold = case.get("store_kwh", tank["useful_kwh"]) * 3600
  initial_ups = case.get("ups_kwh", source["usable_ups_kwh"]) * 3600
  if not 0 <= initial_cold <= tank["useful_kwh"] * 3600 or not 0 <= initial_ups <= source["usable_ups_kwh"] * 3600:
    raise ValueError("初始储量越界")
  reserve, cold = initial_ups, initial_cold
  position = 0.0
  ramp = 1.0
  trace = []
  alarms = set()
  monitored = protected(ctx, active)
  transitions = []
  terminal = None
  totals = {
    k: 0.0
    for k in (
      "liquid_kj",
      "electric_kj",
      "utility_kj",
      "generator_kj",
      "ups_kj",
      "discharged_kj",
      "plant_kj",
      "outside_kj",
      "it_unserved_kj",
      "electrical_balance_kj",
      "water_balance_kj",
    )
  }
  maximum = 0.0
  events = {}
  max_position = case.get("max_open", 1.0)

  def event(field, t):
    events.setdefault(field, t)

  finish_at = e["extension_end_s"] if case["type"] == "transfer" else e["end_s"]
  for t in range(e["start_s"], finish_at + 1, e["scan_s"]):
    ex = schedule(case, model, t)
    after_loss = t >= 0 and case["type"] == "transfer"
    grid = ex["supply"] and (not after_loss or source["rated_kw"] >= p["input_kw"])
    powered = bool(grid or reserve > 1e-8)
    control = powered and ex["control"]
    available = case.get("capacity_factor", 1.0) if ex["fault"] else 1.0
    ramp = min(ramp, available)
    if not grid or not ex["ready"] or not ctl.outputs["cool"]:
      ramp = 0.0
    if grid and after_loss:
      event("qualified_s", t)
    if ex["ready"] and after_loss and grid:
      event("ready_s", t)
    # Feedback is sampled from the preceding command and current physical availability.
    sensed = loop.get_op(ex["closed"]) if ctl.outputs["pump"] and control else None
    ft = point(active, "FT")
    missing_flow = ex["fault"] and case.get("stale_ft", False)
    inputs = {
      "run": ex["run"],
      "power": control,
      "source": grid,
      "flow": bool(sensed and sensed["total_lpm"] >= params["flow_proof_lpm"]),
      "ready": grid and ex["ready"],
      "stable": ramp >= 1 - 1e-10,
      "reset": ex["reset"],
    }
    quality = {"flow": "stale"} if missing_flow else {}
    if ex["fault"] and case.get("stale_ready"):
      quality["ready"] = "stale"
    signal = ctl.step(t, inputs, qualities=quality)
    if signal["transition"]:
      transitions.append(signal["transition"])
    cmd = signal["outputs"]
    pump = cmd["pump"] and control
    enabled = cmd["cool"] and inputs["ready"] and control
    discharge = cmd["store"] and control
    if not enabled:
      ramp = 0.0
    if t >= 0 and discharge:
      event("open_request_s", t)
    if t >= 0 and position >= 1 - 1e-9:
      event("open_proof_s", t)
    if after_loss and enabled:
      event("plant_permit_s", t)
    if after_loss and enabled and ramp >= 1 - 1e-9:
      event("full_capacity_s", t)
    if after_loss and signal["state"] == "RUN":
      event("back_to_run_s", t)
    op = loop.get_op(ex["closed"]) if pump else None
    physical = loop.values(x, op)
    quality_map = {k: v for k, v in quality.items() if k != "flow"}
    if missing_flow:
      quality_map[ft] = "stale"
    if ex["fault"] and case.get("stale_tt"):
      quality_map[case["stale_tt"]] = "stale"
    readings = {}
    for key in monitored:
      bias = 0.0
      if key == point(active) and "bias_k" in case:
        bias = case["bias_k"] * min(1.0, max(0.0, (t - case["drift_start_s"]) / case["drift_duration_s"]))
      reading = physical[key] + bias
      if key in quality_map:
        reading = None
      readings[key] = reading
      if reading is not None and reading >= params["alarm_c"]:
        alarms.add(key)
      if reading is not None and reading <= params["clear_c"]:
        alarms.discard(key)
    loaded = ex["demand"] and powered
    row = {
      "t": t,
      "state": signal["state"],
      "inputs": inputs,
      "commands": cmd,
      "physical": physical,
      "run_requested": ex["run"],
      "demand_kw": p["it_kw"] if ex["demand"] else 0.0,
      "it_kw": p["it_kw"] if loaded else 0.0,
      "energized": powered,
      "pump_running": pump,
      "closed": ex["closed"],
      "readings": readings,
      "bad_quality": quality_map,
      "alarms": sorted(alarms),
      "valve_fraction": position,
      "available_plant_kw": ramp * cold_cap,
      "reserve_kwh": reserve / 3600,
      "cold_kwh": cold / 3600,
      "fws_c": float(x[loop.primary]),
      "hot_return_c": float(x[loop.hot]),
      "peak_rack_out_c": max(float(x[i]) for i in loop.rack.values()),
    }
    trace.append(row)
    if t == finish_at:
      break
    # Values below are interval energies over [t,t+1), not measurements at the scan.
    clock = float(t)
    energies = {"plant": 0.0, "storage": 0.0, "input": 0.0, "hx": 0.0}
    while clock < t + 1 - 1e-9:
      dt = min(step, t + 1 - clock)
      on = bool(grid or reserve > 1e-8)
      circulation = pump and on
      demand = ex["demand"] and on
      primary = ex["run"] and on
      auxiliary = p["aux_kw"]["primary_pump"] * primary
      if demand:
        auxiliary += q["air_condenser_kw"]
      direct = p["aux_kw"]["rejection_fan"] if primary else 0.0
      heat = loop.liquid_kw * demand + loop.pump_kw * circulation + auxiliary
      # Electrical ledger uses DC05 UPS input. At idle only the declared pumps/fan remain.
      power = (
        (p["input_kw"] - (0 if circulation else p["aux_kw"]["cdu"]))
        if demand
        else (p["aux_kw"]["cdu"] * circulation + p["aux_kw"]["primary_pump"] * primary + direct)
      )
      if abs(power - heat - direct) > 1e-7:
        raise ArithmeticError("电源输入与热源不平衡")
      if demand and circulation and primary and abs(p["input_kw"] - power) > 1e-7:
        raise ArithmeticError("动态热源与单列输入未对齐")
      if on and not grid and power > 0:
        dt = min(dt, reserve / power)
        reserve = max(0.0, reserve - dt * power)
        if reserve <= 1e-8:
          event("ups_empty_s", clock + dt)
      finish = clock + dt
      ramp1 = min(available, ramp + dt / source["ramp_s"]) if enabled and on else 0.0
      target = max_position if discharge and on else 0.0
      speed = dt / tank["stroke_s"]
      pos1 = max(position - speed, min(position + speed, target))
      # Source priority, finite valve travel, capacity ramp and storage depletion.
      hx = loop.conductance * (x[loop.hot] - x[loop.primary]) if circulation else 0.0
      requested = max(
        0.0,
        hx
        + auxiliary
        + (x[loop.primary] - loop.fws_c) * loop.capacity[loop.primary] / model["primary"]["recovery_time_s"],
      )
      main = min(requested, cold_cap * (ramp + ramp1) * 0.5) if enabled and on else 0.0
      offered = tank["kw"] * (position + pos1) * 0.5 if primary and not case.get("no_discharge", False) else 0.0
      delivery = min(max(0.0, requested - main), offered, cold / dt)
      if delivery > 1e-7:
        event("first_delivery_interval_s", clock)
      if main > 1e-7 and after_loss:
        event("first_rejection_interval_s", clock)
      cold = max(0.0, cold - delivery * dt)
      if cold <= 1e-8 and discharge:
        event("storage_empty_s", finish)
      x, residual = loop.advance(x, dt, demand, circulation, auxiliary - main - delivery, ex["closed"])
      totals["water_balance_kj"] += residual
      maximum = max(maximum, abs(residual))
      for k, v in (("plant", main), ("storage", delivery), ("input", power), ("hx", hx)):
        energies[k] += float(v) * dt
      totals["liquid_kj"] += float(heat) * dt
      totals["outside_kj"] += float(direct) * dt
      totals["electric_kj"] += float(power) * dt
      totals["generator_kj" if after_loss and grid else "utility_kj" if grid else "ups_kj"] += float(power) * dt
      totals["it_unserved_kj"] += p["it_kw"] * dt * (ex["demand"] and not on)
      position = pos1
      ramp = ramp1
      clock = finish
    row["interval_kj"] = energies
    totals["plant_kj"] += energies["plant"]
    totals["discharged_kj"] += energies["storage"]
    limits = ctx["catalog"]["rack"]["water"]
    if (
      x[loop.primary] > e["primary_thermal_limit_c"]
      or any(x[i] >= limits["return_below_c"] for i in loop.rack.values())
      or any(not limits["supply_c"][0] <= x[loop.station[k]] <= limits["supply_c"][1] for k in monitored)
    ):
      terminal = {
        "at_s": t + 1,
        "reason": "temperature-outside-model",
        "fws_c": float(x[loop.primary]),
        "highest_supply_c": max(float(x[loop.station[k]]) for k in monitored),
        "max_rack_out_c": max(float(x[i]) for i in loop.rack.values()),
      }
      break
  stored = float(loop.capacity @ (x - loop.initial))
  totals["water_delta_kj"] = stored
  totals["maximum_step_residual_kj"] = maximum
  totals["electrical_balance_kj"] = (
    totals["electric_kj"] - totals["generator_kj"] - totals["utility_kj"] - totals["ups_kj"]
  )
  totals["integrated_residual_kj"] = (
    totals["electric_kj"] - totals["outside_kj"] - totals["plant_kj"] - totals["discharged_kj"] - stored
  )
  if (
    abs(totals["integrated_residual_kj"]) > 1e-5
    or abs(totals["electrical_balance_kj"]) > 1e-6
    or not isclose(initial_cold - cold, totals["discharged_kj"], abs_tol=1e-6)
    or not isclose(initial_ups - reserve, totals["ups_kj"], abs_tol=1e-6)
  ):
    raise ArithmeticError("累计电热或储量收支不符")
  return {
    "id": case["id"],
    "active": active,
    "rail": rail,
    "step_s": step,
    "mesh": mesh,
    "states": len(loop.initial),
    "events": events,
    "transitions": transitions,
    "balance": totals,
    "trace": trace,
    "truncated": terminal,
  }
