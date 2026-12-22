"""设施电力预算、柴油机带载与 FWS 集总水温。全部功率为 kW，热容为 kJ/K。"""

from math import isclose, isfinite, sqrt


def positive(value, key, *, zero=False, ceiling=None):
  if (type(value) not in (int, float) or not isfinite(value) or value < 0 or (value == 0 and not zero)
      or (ceiling is not None and value > ceiling)):
    raise ValueError(f"{key} 超出模型范围")
  return value


def inputs(models, config):
  """Strict single surviving train, normal hydraulic balance and one operating standby set."""
  hydraulic = models["fws-network-study"]["cases"]["normal"]
  thermal = models["fws-thermal-parameters"]
  cw = models["cw-study"]
  supply = models["fws-transient"]["settings"]
  trains = models["power-study"]["trains"]
  yard = models["generator-yard"]
  duty = hydraulic["duty"]
  if set(trains) != {"A", "B"} or not duty or set(duty) != set(cw["cases"]["normal"]["duty"]):
    raise ValueError("电源列或水侧运行设备不一致")
  if not isclose(trains["A"]["critical_kw"], trains["B"]["critical_kw"]):
    raise ValueError("本工况要求两列分别承担同一份关键负荷")
  fluid = hydraulic["fluid"]
  liquid = hydraulic["demand_kw"]
  q = sum(unit["flow_m3_s"] for unit in duty.values())
  transported = q * fluid["density_kg_m3"] * fluid["cp_kj_kg_k"] * fluid["delta_t_k"]
  cop = cw["parameters"]["cop"]
  compressor = sum(unit["compressor_kw"] for unit in cw["cases"]["normal"]["duty"].values())
  if not isclose(transported, liquid, abs_tol=1e-4) or not isclose(compressor * cop, liquid, abs_tol=1e-4):
    raise ValueError("流量、冷量与压缩机功率不闭合")
  buffers = [r for r in thermal["buffers"].values() if r["plant"] in duty]
  if sorted(x["plant"] for x in buffers) != sorted(duty):
    raise ValueError("每台运行冷机需对应一个在线缓冲罐")
  if set(thermal["segments"]) != set(hydraulic["pipes"]):
    raise ValueError("管段清单与热容提取不一致")
  flowing = [row for key, row in thermal["segments"].items()
             if not hydraulic["pipes"][key]["isolated"] and abs(row["normal_flow_m3_s"]) > 1e-11]
  capacity = sum(row["water_capacity_kj_k"] for row in flowing+buffers)
  volume = sum(row["water_volume_m3"] for row in flowing) + sum(b["working_volume_m3"] for b in buffers)
  if not isclose(capacity, volume * fluid["density_kg_m3"] * fluid["cp_kj_kg_k"], rel_tol=1e-8):
    raise ValueError("设施水热容与在线容积不闭合")
  ref = yard["reference"]
  worst = max(yard["power_and_fuel_cases"].values(), key=lambda row: row["demand_kw"])
  critical = trains["A"]["critical_kw"]
  # Deduct the compressor exactly once. Retain all other coincident loads at the governing budget.
  return {
    "critical_kw": critical, "load_kw": liquid, "cop": cop, "flow_l_s": q * 1000,
    "fixed_kw": worst["demand_kw"] - compressor, "design_kw": worst["demand_kw"],
    "nameplate_kw": ref["gross_kw"], "radiator_kw": ref["radiator_kw"],
    "engine_derate": config["site_derate_fraction"], "stress_derate": worst["sensitivity_derate_fraction"],
    "battery_kwh": min(t["battery_kwh"] for t in trains.values()),
    "installed_cooling_kw": sum(u["cooling_available_kw"] for u in duty.values()),
    "cw_ceiling_kw": sum((u["available_rejection_kw"] - (u["rejection_kw"] - u["evaporator_kw"]
                       - u["compressor_kw"])) / (1 + 1 / cop) for u in cw["cases"]["normal"]["duty"].values()),
    "water_kj_k": capacity, "flowing_volume_m3": volume, "flowing_pipes": len(flowing),
    "volumetric_kj_m3_k": fluid["density_kg_m3"] * fluid["cp_kj_kg_k"],
    "setpoint_c": supply["supply_setpoint_c"], "limit_c": supply["terminal_inlet_limit_c"],
    "energy_check_kw": transported - liquid,
  }


def sizing(p, spec, blackout, derate):
  """Inverse of the capped linear ramp. Temperature and recovery are independent constraints."""
  heat = p["load_kw"]
  ramp = spec["ramp_s"]
  horizon = spec["duration_s"]
  start = blackout + spec["recovery_delay_s"]
  active = horizon - start
  installed = min(p["installed_cooling_kw"], p["cw_ceiling_kw"])
  slope = installed / ramp
  # No added storage can eliminate a sustained power deficit. This volume assumes enough
  # cooling to get back to the set point and the original heat-removal ramp slope.
  peak_heat = heat * (start + heat / (2 * slope))
  required_kj_k = peak_heat / (p["limit_c"] - p["setpoint_c"])
  effective = required_kj_k / p["volumetric_kj_m3_k"]
  nominal = effective / spec["effective_water_fraction"]
  out = {"recovery_by_s": horizon, "thermal_floor_kj_k": required_kj_k,
         "min_effective_m3": effective, "min_nominal_m3": nominal,
         "added_nominal_m3": max(0, nominal - p["flowing_volume_m3"]),
         "required_cooling_kw": None, "min_net_kw": None, "min_gross_kw": None,
         "added_gross_kw": None, "governing": "cooling"}
  # With C capped before the end of the ramp, available energy is C (active - C / 2r).
  # Use the smaller quadratic root in rationalized form to avoid cancellation.
  demand = heat * horizon
  if installed * (active - ramp/2) < demand:
    return out
  needed = 2 * demand / (active + sqrt(max(0, active**2 - 2 * demand / slope)))
  net = p["fixed_kw"] + needed / p["cop"]
  gross = (net + p["radiator_kw"]) / (1 - derate) if derate < 1 else None
  out.update(required_cooling_kw=needed, min_net_kw=net, min_gross_kw=gross,
             added_gross_kw=None if gross is None else max(0, gross - p["nameplate_kw"]),
             governing="unavailable" if gross is None else "sized")
  return out


def _run(p, spec, blackout, derate, step, save):
  """Midpoint power integration with a thermostat at the supply set point."""
  heat, cop = p["load_kw"], p["cop"]
  storage = p["water_kj_k"] * spec["effective_water_fraction"]
  energy = p["battery_kwh"] * spec["ride_through_fraction"]
  available = p["nameplate_kw"] * (1 - derate) - p["radiator_kw"]
  installed = min(p["installed_cooling_kw"], p["cw_ceiling_kw"])
  cap = min(installed, max(0, (available - p["fixed_kw"]) * cop))
  start = blackout + spec["recovery_delay_s"]
  ramp = spec["ramp_s"]
  duration = spec["duration_s"]
  stored = removed = peak = peak_s = peak_cooling = 0.0
  t, crossing, recovery = 0, None, None
  trace = []
  sample = spec["sample_s"]
  battery_limit = energy * 3600 / p["critical_kw"]

  def point(cooling):
    return [round(t, 7), round(p["setpoint_c"] + stored / storage, 6), round(cooling, 5),
            round(p["fixed_kw"] + cooling / cop if t > blackout else 0, 5),
            round(max(0, energy - p["critical_kw"] * min(t, blackout) / 3600), 6)]

  if save:
    trace.append(point(0))
  count = round(duration / step)
  for index in range(1, count + 1):
    mid = (index - .5) * step
    t = index * step
    requested = installed * max(0, min(1, (mid - start) / ramp))
    cooling = min(requested, cap, heat + stored / step)
    peak_cooling = max(peak_cooling, cooling)
    stored += (heat - cooling) * step
    removed += cooling * step
    if stored > peak:
      peak, peak_s = stored, t
    if crossing is None and stored / storage > p["limit_c"] - p["setpoint_c"] + 1e-9:
      crossing = t
    if recovery is None and t > start and stored <= 1e-7 and peak > 0:
      recovery = t
    if save and index % round(sample / step) == 0:
      trace.append(point(cooling))
  # Independent integral to the point where heat and the ramp first meet, or the end of the run.
  active = max(0.0, duration - start)
  stop_ramp = min(heat, cap) * ramp / installed
  rise = min(active, stop_ramp)
  exact_peak = heat * min(start, duration) + heat * rise - installed * rise**2 / (2 * ramp)
  exact_peak += max(0, heat - cap) * (active - rise)
  # The nominal volume bound assumes the same fraction stays hydraulically effective after resizing.
  reserve = storage * (p["limit_c"] - p["setpoint_c"])
  return {
    "heat_margin_kj": reserve - exact_peak, "required_storage_factor": exact_peak/reserve,
    "blackout_limit_s": (reserve / heat - spec["recovery_delay_s"] - stop_ramp/2) if cap >= heat else None,
    "peak_c": p["setpoint_c"] + peak / storage, "peak_s": peak_s,
    "analytic_peak_c": p["setpoint_c"] + exact_peak / storage,
    "end_c": p["setpoint_c"] + stored / storage, "first_hot_s": crossing, "recovered_s": recovery,
    "battery_margin_s": battery_limit - blackout, "power_margin_kw": available - p["design_kw"],
    "generator_net_kw": available, "cooling_ceiling_kw": cap, "blackout_s": blackout, "derate": derate,
    "peak_facility_kw": p["fixed_kw"] + peak_cooling / cop,
    "effective_kj_k": storage, "energy_residual_kj": heat * duration - removed - stored,
    "trace": trace
  }


def simulate(p, spec):
  for key in ("critical_kw", "load_kw", "cop", "fixed_kw", "design_kw", "nameplate_kw", "radiator_kw",
              "battery_kwh", "installed_cooling_kw", "cw_ceiling_kw", "water_kj_k", "setpoint_c", "limit_c",
              "volumetric_kj_m3_k", "flowing_volume_m3"):
    positive(p[key], key)
  if not isclose(p["volumetric_kj_m3_k"] * p["flowing_volume_m3"], p["water_kj_k"], rel_tol=1e-8):
    raise ValueError("在线容积与水热容不符")
  for key in ("engine_derate", "stress_derate"):
    positive(p[key], key, zero=True, ceiling=1)
  if p["setpoint_c"] >= p["limit_c"] or p["fixed_kw"] < p["critical_kw"]:
    raise ValueError("温度限值或关键负荷预算不成立")
  if not isclose(p["fixed_kw"] + p["load_kw"] / p["cop"], p["design_kw"], abs_tol=1e-4):
    raise ValueError("设计功率预算不闭合")
  for key in ("effective_water_fraction", "ride_through_fraction"):
    positive(spec[key], key, ceiling=1)
  for key in ("duration_s", "ramp_s", "sample_s", "time_step_s", "max_refinement_k"):
    positive(spec[key], key)
  for key in ("base_blackout_s", "stress_blackout_s", "recovery_delay_s"):
    positive(spec[key], key, zero=True)
  step = spec["time_step_s"]
  duration = spec["duration_s"]
  if (not spec["base_blackout_s"] < spec["stress_blackout_s"]
      or spec["stress_blackout_s"] + spec["recovery_delay_s"] + spec["ramp_s"] > duration
      or step > min(1, spec["ramp_s"] / 4) or duration / step > 200_000
      or spec["sample_s"] > duration or duration / spec["sample_s"] > 5000
      or any(not isclose(r, round(r), rel_tol=0, abs_tol=1e-8) or r < 1
             for r in [spec["sample_s"] / step, duration / spec["sample_s"]])):
    raise ValueError("时间窗、采样间隔或求解步长无效")
  cases = {}
  for key, blackout, derate in [
    ("transfer", spec["base_blackout_s"], p["engine_derate"]),
    ("delay", spec["stress_blackout_s"], p["engine_derate"]),
    ("derating", spec["base_blackout_s"], p["stress_derate"]),
    ("combined", spec["stress_blackout_s"], p["stress_derate"]),
  ]:
    coarse = _run(p, spec, blackout, derate, step, False)
    fine = _run(p, spec, blackout, derate, step / 2, True)
    error = max(abs(fine["peak_c"] - other) for other in (coarse["peak_c"], fine["analytic_peak_c"]))
    if error > spec["max_refinement_k"] or abs(fine["energy_residual_kj"]) > 1e-5 * max(1, p["load_kw"]):
      raise ValueError(f"{key} 求解未通过独立积分或能量守恒复核")
    issues = []
    if fine["power_margin_kw"] < 0:
      issues.append("GEN-NET")
    if fine["battery_margin_s"] < 0:
      issues.append("UPS-END")
    if fine["first_hot_s"] is not None:
      issues.append("FWS-HOT")
    if fine["cooling_ceiling_kw"] <= p["load_kw"] and fine["end_c"] > p["setpoint_c"] + 1e-6:
      issues.append("NO-RECOVERY")
    unresolved = (fine["recovered_s"] is None or fine["peak_c"] + error >= p["limit_c"])
    cases[key] = dict(fine, error_k=error, violations=issues, sizing=sizing(p, spec, blackout, derate),
                      status="fail" if issues else "indeterminate" if unresolved else "pass")
  return {"model": "facility-transfer/1", "parameters": p, "settings": spec, "cases": cases,
          "trace_columns": ["time_s", "mixed_c", "cooling_kw", "generator_load_kw", "battery_kwh"],
          "limits": "按备用电源有功上限分配给压缩机，忽略充电与电动机启动冲击。假设负荷连续，超过电池时限后的温度仅表示维持负荷所需的排热能力。"}

