"""一次设施水与多个 CDU 回水热容的研究模型。状态机按离散时刻放行冷源。"""

from math import fsum, isclose

from mdr.assessment import assess_temperature
from texsys.evidence import finite_scalar
from texsys.fsm import DeclarativeFsmRuntime


def _positive(value):
  if not finite_scalar(value) or value <= 0:
    raise ValueError("热容、流量、额定值及时间参数须为有限正值")
  return value


def _same(actual, expected):
  if not isclose(actual, expected, rel_tol=1e-9, abs_tol=1e-7):
    raise ValueError(f"工况不闭合 {actual} 与 {expected}")


def plant(data, ledger, criteria):
  """只接受同一套供回水、稳态路径和运行列，维持该工况的流量并逐柜核对显热。"""
  isolated = criteria["plant_out"]
  case = "plant-off:" + isolated
  facility = data["water"]["cases"][case]
  normal = data["water"]["cases"]["normal"]
  pods = data["secondary"]["cases"][case]["pods"]
  primary = data["simulation"]["parameters"]
  settings = data["simulation"]["settings"]
  cfg = data["curve"]
  if (
    ledger["status"] != "pass"
    or facility["status"] != "pass"
    or facility["unavailable_plants"] != [isolated]
    or isolated in facility["duty"]
    or any(facility[k] != normal[k] for k in ("pipes", "fluid", "duty"))
    or set(pods) != set(criteria["pods"])
    or set(pods) != set(ledger["pods"])
    or set(pods) != set(facility["terminals"])
    or criteria["start_s"] != 0
    or criteria["quantity"] != "tcs_supply_c"
    or criteria["unit"] != "degC"
  ):
    raise ValueError("检修工况、供液边界或静态对账未闭合")
  _same(criteria["blackout_s"], settings["base_blackout_s"])
  _same(criteria["step_s"], settings["sample_s"])
  _same(criteria["end_s"], settings["duration_s"])
  loops = {}
  for name, pod in pods.items():
    instance = name + "/Cdu" + pod["available_side"]
    terminal = facility["terminals"][name]
    params = data["assets"][instance]["parameters"]
    if (
      pod["status"] != "pass"
      or not terminal["pass"]
      or pod["available_side"] != criteria["active_side"]
      or set(pod["racks"]) != set(criteria["racks"])
      or params["minimum_approach"]["unit"] != "K"
      or params["nameplate_capacity"]["unit"] != "kW"
    ):
      raise ValueError(f"{instance} 容量、端口或运行侧不一致")
    heat = _positive(terminal["heat_kw"])
    _same(heat, ledger["pods"][name]["liquid_kw"])
    _same(pod["facility_inlet_c"], primary["setpoint_c"])
    _same(terminal["single_cdu_capacity_kw"], params["nameplate_capacity"]["value"])
    cvol = _positive(cfg["fluid"]["density_kg_m3"]) * _positive(cfg["fluid"]["cp_kj_kg_k"])
    secondary = 0.0
    for rack, row in pod["racks"].items():
      entry = ledger["racks"][name + "/" + rack]
      if entry["cdu"] != instance or not row["pass"]:
        raise ValueError(f"{instance} 机柜绑定错误")
      _same(entry["it_kw"], criteria["rack_kw"])
      _same(row["tcs_supply_c"], cfg["secondary_target_supply_c"])
      rate = cvol * _positive(row["flow_m3_s"])
      _same(rate * (row["tcs_return_c"] - row["tcs_supply_c"]), entry["liquid_kw"])
      secondary += rate
    primary_rate = _positive(terminal["flow_m3_s"]) * _positive(primary["volumetric_kj_m3_k"])
    _same(primary_rate * facility["fluid"]["delta_t_k"], heat)
    delta = heat / secondary
    approach = _positive(params["minimum_approach"]["value"])
    hot = cfg["secondary_target_supply_c"] + delta
    if min(secondary, primary_rate) * (hot - primary["setpoint_c"] - approach) < heat - 1e-7:
      raise ValueError(f"{instance} 初态换热端差不足")
    loops[instance + ".tcs_supply"] = {
      "heat_kw": heat,
      "inventory_kj_k": cvol * _positive(pod["fluid_volume_m3"]),
      "primary_kw_k": primary_rate,
      "secondary_kw_k": secondary,
      "approach_k": approach,
      "initial_return_c": hot,
      "limit_kw": _positive(terminal["single_cdu_capacity_kw"]),
      "racks": [name + "/" + key for key in sorted(pod["racks"])],
    }
  _same(fsum(x["heat_kw"] for x in loops.values()), primary["load_kw"])
  return {
    "primary": primary,
    "settings": settings,
    "loops": loops,
    "plant_out": isolated,
    "scenario": "transfer",
    "active_side": criteria["active_side"],
    "rack_kw": criteria["rack_kw"],
  }


def _heat(loop, stored, water_c):
  """理想逆流端差约束。热侧为有热容的回水，供液为换热器出口。"""
  hot = loop["initial_return_c"] + stored / loop["inventory_kj_k"]
  cap = min(loop["primary_kw_k"], loop["secondary_kw_k"]) * max(0, hot - water_c - loop["approach_k"])
  # The regulating valve prevents delivery below the design supply set point.
  regulated = loop["heat_kw"] + stored * loop["secondary_kw_k"] / loop["inventory_kj_k"]
  transfer = min(loop["limit_kw"], cap, regulated)
  return transfer, hot - transfer / loop["secondary_kw_k"]


def simulate(model, fsm, *, delay_s, step, flow_feedback=True):
  p, spec, loops = model["primary"], model["settings"], model["loops"]
  if not loops or type(flow_feedback) is not bool:
    raise ValueError("回路或流量反馈状态缺失")
  horizon, period, blackout = spec["duration_s"], spec["sample_s"], spec["base_blackout_s"]
  _positive(step)
  if (
    horizon / step > 200_000
    or any(not (_positive(t) / step).is_integer() for t in (horizon, period, blackout, delay_s, spec["ramp_s"]))
    or horizon % period
  ):
    raise ValueError("时间步须覆盖每个采样、转换与终止时刻")
  for x in loops.values():
    if step * max(_positive(x["secondary_kw_k"]), _positive(x["primary_kw_k"])) > _positive(x["inventory_kj_k"]):
      raise ValueError("时间步超出二次侧热容的积分范围")
  if (
    not finite_scalar(p["engine_derate"])
    or not 0 <= p["engine_derate"] < 1
    or _positive(spec["effective_water_fraction"]) > 1
    or _positive(spec["ride_through_fraction"]) > 1
  ):
    raise ValueError("功率降额或有效比例超出范围")
  _same(fsum(_positive(loop["heat_kw"]) for loop in loops.values()), _positive(p["load_kw"]))
  cp = _positive(p["water_kj_k"]) * _positive(spec["effective_water_fraction"])
  energy = _positive(p["battery_kwh"]) * _positive(spec["ride_through_fraction"])
  reserve = energy - _positive(p["critical_kw"]) * blackout / 3600
  net = p["nameplate_kw"] * (1 - p["engine_derate"]) - p["radiator_kw"]
  installed = min(p["installed_cooling_kw"], p["cw_ceiling_kw"])
  max_cold = min(installed, (net - p["fixed_kw"]) * _positive(p["cop"]))
  if reserve < 0 or max_cold <= 0 or step * fsum(loop["primary_kw_k"] for loop in loops.values()) > cp:
    raise ValueError("电源或一次侧热容超出模型适用范围")
  runtime = DeclarativeFsmRuntime(fsm)
  storage = {key: 0.0 for key in loops}
  values = {key: [] for key in loops}
  water = removed = 0.0
  max_residual = peak_power = 0.0
  history = []
  interval = round(period / step)
  count = round(horizon / step)
  for n in range(count + 1):
    t = n * step
    signals = {"supply_proved": t >= blackout, "flow_proved": flow_feedback, "plant_ready": t >= blackout + delay_s}
    state = runtime.step(t, signals)
    if state["state"] == "BLOCKED" or not flow_feedback:
      return {"events": runtime.trace, "series": {}, "incomplete": "flow-or-control-unproved", "stop_s": t}
    inlet = p["setpoint_c"] + water / cp
    exchanges = {}
    for key, loop in loops.items():
      kw, supply = _heat(loop, storage[key], inlet)
      exchanges[key] = kw
      if n % interval == 0:
        values[key].append(supply)
    rate = fsum(exchanges.values())
    if n % interval == 0:
      history.append([t, state["state"], inlet, rate, water, fsum(storage.values()), removed])
    if n == count:
      break
    ramp = min(1.0, (t + step / 2 - runtime.state_entered_s) / spec["ramp_s"])
    cooling = min(installed * ramp, max_cold, rate + water / step) if state["outputs"]["allow_cooling"] else 0.0
    power = p["fixed_kw"] + cooling / p["cop"] if signals["supply_proved"] else 0.0
    if power > net + 1e-7 or (cooling and not all(signals.values())):
      raise ArithmeticError("联锁或可用功率越界")
    peak_power = max(peak_power, power)
    removed += cooling * step
    water += (rate - cooling) * step
    for key, loop in loops.items():
      storage[key] += (loop["heat_kw"] - exchanges[key]) * step
    residual = p["load_kw"] * (n + 1) * step - removed - water - fsum(storage.values())
    max_residual = max(max_residual, abs(residual))
    if abs(residual) > 1e-4 or min(water, *storage.values()) < -1e-7:
      raise ArithmeticError("液侧储热与排热不守恒")
  return {
    "events": runtime.trace,
    "series": values,
    "history": history,
    "net_kw": net,
    "peak_kw": peak_power,
    "max_residual_kj": max_residual,
    "remaining_battery_kwh": reserve,
    "columns": ["time_s", "state", "mixed_c", "exchange_kw", "primary_kj", "secondary_kj", "removed_kj"],
  }


def experiment(model, fsm, criteria, *, delay_s, flow_feedback=True):
  """两套时间步独立运行。只用时序匹配且满足收敛检查的口径判定采样点。"""
  spec = model["settings"]
  step = spec["time_step_s"]
  a, b = (simulate(model, fsm, delay_s=delay_s, step=h, flow_feedback=flow_feedback) for h in (step, step / 2))
  if a["events"] != b["events"]:
    raise ValueError("控制事件随积分步长漂移")
  period = spec["sample_s"]
  loops = model["loops"]
  readings = {}
  delta = 0.0
  first = []
  for key, values in b["series"].items():
    samples = []
    for i, (coarse, fine) in enumerate(zip(a["series"][key], values, strict=True)):
      diff = abs(coarse - fine)
      delta = max(delta, diff)
      samples.append([i * period, fine, diff])
    readings[key] = samples
  threshold = _positive(model["primary"]["limit_c"])
  mixed = []
  for left, right in zip(a.get("history", []), b.get("history", []), strict=True):
    if left[0] != right[0] or left[1] != right[1]:
      raise ValueError("控制状态随积分步长漂移")
    mixed.append((right[0], right[2], abs(right[2] - left[2])))
  diff_water = max((e for _, _, e in mixed), default=0)
  crossing = next((t for t, v, e in mixed if v - e > threshold), None)
  water_status = (
    "fail"
    if crossing is not None
    else ("indeterminate" if not mixed or any(v + e > threshold for _, v, e in mixed) else "pass")
  )
  if max(delta, diff_water) > _positive(spec["max_refinement_k"]):
    raise ArithmeticError("供液温度步长差超过项目收敛阈值")
  racks = {name for loop in loops.values() for name in loop["racks"]}
  result = assess_temperature(
    criteria,
    {
      "quantity": "tcs_supply_c",
      "unit": "degC",
      "scenario": model["scenario"],
      "blackout_s": spec["base_blackout_s"],
      "plant_out": model["plant_out"],
      "active_side": model["active_side"],
      "rack_kw": model["rack_kw"],
      "racks": sorted({name.split("/")[1] for name in racks}),
      "pods": sorted({name.split("/")[0] for name in racks}),
      "series": readings,
    },
  )
  for fault in result["first_exceedances"]:
    key = fault["point"]
    last = next((event for event in reversed(b["events"]) if event["at_s"] <= fault["time_s"]), None)
    unsafe = [t for t, v, err in readings[key] if v + err > criteria["maximum"]]
    next_t = unsafe[-1] + period
    first.append(
      {
        **fault,
        "last_transition": last,
        "racks": loops[key]["racks"],
        "back_in_band_s": next_t if next_t <= criteria["end_s"] else None,
      }
    )
  affected = sorted({rack for f in first for rack in f["racks"]})
  return {
    "assumptions": {"restart_delay_s": delay_s, "flow_feedback": flow_feedback},
    "resolution_s": [step, step / 2],
    "max_step_difference_k": delta if readings else None,
    "model_uncertainty_k": None,
    "mixed_check": {
      "status": water_status,
      "first_s": crossing,
      "limit_c": threshold,
      "max_step_difference_k": diff_water if mixed else None,
    },
    "assessment": result,
    "exceedances": first,
    "affected_racks": affected,
    "associated_it_kw": len(affected) * model["rack_kw"] if readings else None,
    "unserved_it_kw": None,
    "series_columns": ["time_s", "supply_c", "step_difference_k"],
    "series": readings,
    **{k: v for k, v in b.items() if k != "series"},
  }
