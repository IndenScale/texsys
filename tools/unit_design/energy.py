"""在同一机柜表上核对 480 V 供电列、电源变换损耗、房间显热与最终排热需求。"""

from math import dist, fsum, isclose, log, sqrt

from .hydraulic import interpolate
from .layout import positive


def feeder(power_kw, line_v, pf, resistance):
  """三相对称、恒有功及功率因数、纯电阻，取高压根。R 是每相电阻。"""
  watts = positive(power_kw) * 1000
  r = positive(resistance)
  if positive(pf) > 1:
    raise ValueError("功率因数大于一")
  apparent = watts / pf
  k = positive(line_v) ** 2 - 2 * r * watts
  discriminant = k * k - 4 * (r * apparent) ** 2
  if k <= 0 or discriminant < 0:
    return {"status": "fail", "reason": "no-voltage-root"}
  end = sqrt((k + sqrt(discriminant)) / 2)
  current = apparent / (sqrt(3) * end)
  copper = 3 * r * current**2
  reactive = sqrt(max(0, apparent**2 - watts**2))
  # Independent phasor check at the source, including reactive demand.
  residual = (watts + copper) ** 2 + reactive**2 - 3 * (line_v * current) ** 2
  if abs(residual) > 1e-9 * apparent**2:
    raise ArithmeticError("电气支路相量不闭合")
  return {
    "status": "pass",
    "end_v": end,
    "current_a": current,
    "copper_kw": copper / 1000,
    "reactive_kvar": reactive / 1000,
    "source_kw": power_kw + copper / 1000,
    "phase_r_ohm": r,
    "residual_va2": residual,
  }


def _rack_point(obj):
  x, y, z = obj["at"]
  a, b, c = obj["size"]
  return x + a / 2, y + b / 2, z + c


def wiring(layout, cfg, catalog):
  e = cfg["electric"]
  rack = catalog["rack"]
  feeds = e["shelf_feeds"]
  expected = list(range(1, rack["contents"]["shelves"] + 1))
  if (
    set(feeds) != {"A", "B"}
    or sorted(feeds["A"] + feeds["B"]) != expected
    or not all(feeds.values())
    or e["feed_count_per_rack"] != len(expected) * rack["shelves"]["whips"]
    or rack["whips"]["count"] != e["feed_count_per_rack"]
  ):
    raise ValueError("电源架分配或引线数量不一致")
  paths = e["external"]
  if set(paths) != {"A", "B"} or any(
    len(p) != 3 or p[1] != "UPS-" + k or len(set(p)) != len(p) or any(type(s) is not str or not s for s in p)
    for k, p in paths.items()
  ):
    raise ValueError("供电列拓扑不完整")
  common = sorted(set(paths["A"]) & set(paths["B"]))
  height = positive(e["riser_height_m"])
  wires = {}
  for rail, path in paths.items():
    start = _rack_point(layout["objects"][path[1]])
    for key, obj in layout["objects"].items():
      if obj["role"] != "rack":
        continue
      end = _rack_point(obj)
      if height <= max(start[2], end[2]):
        raise ValueError("线路标高低于设备顶面")
      points = [start, (start[0], start[1], height), (end[0], start[1], height), (end[0], end[1], height), end]
      length = fsum(dist(a, b) for a, b in zip(points, points[1:]))
      for shelf in feeds[rail]:
        for index in range(rack["shelves"]["whips"]):
          feed = f"{key}/PS{shelf}/W{index + 1}"
          wires[feed] = {
            "rail": rail,
            "shelf": shelf,
            "rack": key,
            "path": [*path, feed, key],
            "points_m": points,
            "length_m": length,
            "phase_r_ohm": positive(e["phase_r_ohm_per_m"]) * length + positive(e["termination_r_ohm"]),
          }
  return {
    "circuits": wires,
    "shared": common,
    "source_paths": paths,
    "scope": "几何走线为电阻试算路径，未计桥架弯曲、支路开关、RPP 内部与上游阻抗。引线供电分组待厂商核实。",
  }


def _budget(parent, config, catalog, board, loads, rail, compressor):
  e = config["electric"]
  w = config["water"]
  rack = catalog["rack"]
  ups = catalog["ups"]
  cdu = catalog["cdu"]
  failures = []
  gaps = []
  nominal = positive(e["nominal_v"])
  if (
    any(v != nominal for v in (rack["whips"]["voltage_v"], ups["rated"]["voltage_v"], cdu["power"]["nominal_v"]))
    or e["frequency_hz"] != cdu["power"]["frequency_hz"]
  ):
    failures.append("supply-class")
  if board["shared"]:
    failures.append("common-source")
  p = parent["site_conditions"]
  env = ups["environment"]
  if p["elevation_m"] > env["no_derate_m"] or not env["room_c"][0] <= p["room_air_temp_c"] <= env["room_c"][1]:
    gaps.append("ups-derating")
  currents = {}
  connected = board["circuits"]
  for key, unit in loads.items():
    paths = {k: v for k, v in connected.items() if v["rail"] == rail and v["rack"] == key}
    if not paths:
      raise ValueError("孤立机柜 " + key)
    for name, branch in paths.items():
      result = feeder(unit["kw"] / len(paths), nominal, e["power_factor"], branch["phase_r_ohm"])
      currents[name] = result
      if result["status"] != "pass":
        return {"status": "fail", "failures": ["voltage:" + name], "circuits": currents, "gaps": gaps}
      if result["current_a"] > rack["shelves"]["current_a"]:
        failures.append("whip:" + name)
    if unit["kw"] > len(e["shelf_feeds"][rail]) * rack["shelves"]["rated_kw"]:
      failures.append("shelf-budget:" + key)
  it = fsum(v["kw"] for v in loads.values())
  wire_loss = fsum(v["copper_kw"] for v in currents.values())
  wires_kw = fsum(v["source_kw"] for v in currents.values())
  if not isclose(it + wire_loss, wires_kw, abs_tol=1e-7):
    raise ArithmeticError("上游引线与机柜功率不平衡")
  aux = {
    "cdu": cdu["rating"]["maximum_kw"],
    "primary_pump": w["primary_pump_kw"],
    "rejection_fan": w["fan_kw"],
    "air_fan": w["air_fan_kw"],
    "control": e["control_kw"],
  }
  extra = fsum(positive(v) for v in aux.values()) + compressor
  aux["air_chiller"] = compressor
  pf = positive(e["auxiliary_pf"])
  if pf > 1:
    raise ValueError("辅机功率因数越界")
  kvar = fsum(v["reactive_kvar"] for v in currents.values()) + extra * sqrt(1 / pf**2 - 1)
  output = wires_kw + extra
  kva = sqrt(output**2 + kvar**2)
  amps = kva * 1000 / (sqrt(3) * nominal)
  rating = ups["rated"]
  if output > rating["kw"] or kva > rating["kw"] / rating["pf"] or amps > rating["current_a"]:
    failures.append("ups-rating")
  fraction = output / rating["kw"]
  efficiency = interpolate(ups["efficiency_lower"] + ups["efficiency_upper"], fraction)
  if efficiency is None:
    gaps.append("ups-efficiency-outside-table")
  input_kw = output / efficiency if efficiency else None
  return {
    "status": "fail" if failures else "indeterminate" if gaps else "pass",
    "failures": failures,
    "gaps": gaps,
    "train": rail,
    "circuits": currents,
    "it_kw": it,
    "wire_loss_kw": wire_loss,
    "aux_kw": aux,
    "output_kw": output,
    "kva": kva,
    "phase_a": amps,
    "output_current_margin_a": rating["current_a"] - amps,
    "load_fraction": fraction,
    "efficiency": efficiency,
    "ups_loss_kw": input_kw - output if input_kw else None,
    "input_kw": input_kw,
    "scope": "单列供电替代试算，按整柜交流输入计热。未证明内部直流母排、上游双路、公用系统或备用能源持续性。",
  }


def _room(loads, rail):
  return (
    fsum(v["air_kw"] for v in loads.values())
    + rail["wire_loss_kw"]
    + rail["ups_loss_kw"]
    + rail["aux_kw"]["air_fan"]
    + rail["aux_kw"]["control"]
  )


def rail_budget(parent, config, catalog, board, loads, rail):
  """风冷回路需独立冷水机组。迭代闭合其耗电、上游 UPS 损耗与室内显热。"""
  cop = positive(config["water"]["air_chiller_cop"])
  compressor = 0.0
  for i in range(50):
    result = _budget(parent, config, catalog, board, loads, rail, compressor)
    if result.get("input_kw") is None:
      return result
    next_kw = _room(loads, result) / cop
    if abs(next_kw - compressor) < 1e-9:
      return {**result, "iterations": i + 1, "air_power_residual_kw": next_kw - compressor}
    compressor = next_kw
  raise ArithmeticError("风侧压缩机与 UPS 损耗迭代未收敛")


def rejection(parent, config, loads, rail, cooler):
  """电热对账。液侧吸收 CDU 和一次泵，室内热量由风冷盘管带走，末端风机向室外排热。"""
  if rail.get("input_kw") is None:
    return {"status": "indeterminate", "reason": "missing-upstream-power"}
  site = parent["site_conditions"]
  water = config["water"]
  aux = rail["aux_kw"]
  q_liquid = fsum(v["liquid_kw"] for v in loads.values())
  q_room = _room(loads, rail)
  q_cdu = q_liquid + aux["cdu"]
  primary = q_cdu + aux["primary_pump"]
  reject = primary + q_room + aux["air_chiller"]
  total = reject + aux["rejection_fan"]
  if not isclose(total, rail["input_kw"], rel_tol=0, abs_tol=1e-7):
    raise ArithmeticError("机柜、辅机、损耗与最终排热不守恒")
  supply = site["fws_supply_c"]
  delta = positive(water["primary_delta_k"])
  hot = site["tcs_supply_c"]
  diffs = [hot - supply, hot + min(v["delta_k"] for v in loads.values()) - supply - delta]
  failures = []
  chilled = water["air_chilled_supply_c"]
  if (
    not 0 < chilled < site["it_inlet_air_c"]
    or supply + delta <= chilled
    or water["air_chiller_cop"] >= (chilled + 273.15) / (supply + delta - chilled)
  ):
    failures.append("air-temperature-or-cop")
  if min(diffs) <= 0:
    failures.append("temperature-cross")
  lmtd = None
  if min(diffs) > 0:
    lmtd = diffs[0] if isclose(*diffs) else (diffs[1] - diffs[0]) / log(diffs[1] / diffs[0])
  db = water["ambient_dry_c"]
  if supply - db < positive(water["approach_minimum_k"]):
    failures.append("dry-cooler-approach")
  air_margin = positive(water["air_capacity_kw"]) - q_room
  margin = positive(water["stage_heat_rejection_kw"]) - reject
  if air_margin < 0:
    failures.append("room-capacity")
  if margin < 0:
    failures.append("heat-rejection")
  if cooler["available_kw"] is not None and reject > cooler["available_kw"]:
    failures.append("cooler-envelope")
  return {
    "status": "fail" if failures else "indeterminate" if cooler["available_kw"] is None else "pass",
    "failures": failures,
    "rack_liquid_kw": q_liquid,
    "cdu_duty_kw": q_cdu,
    "lmtd_k": lmtd,
    "minimum_ua_kw_k": q_cdu / lmtd if lmtd else None,
    "primary_cdu_kg_s": q_cdu / (positive(water["primary_cp"]) * delta),
    "primary_liquid_kw": primary,
    "room_kw": q_room,
    "air_condenser_kw": q_room + aux["air_chiller"],
    "air_margin_kw": air_margin,
    "plant_kw": reject,
    "plant_margin_kw": margin,
    "site_to_air_kw": total,
    "residual_kw": rail["input_kw"] - total,
    "scope": "风侧采用独立冷水机组试算，冷凝热并入排热边界。冷源选型、输配、除湿能力及风量待核。",
  }
