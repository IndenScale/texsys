"""同一批机柜的两列供电、单台 CDU 配流、掉电与重启。只消费由评审方固定的对象和工况。"""

from math import dist, fsum, hypot, sqrt

from texsys.assessment import bind, choice, fields, finite, require
from texsys.project import ProjectError

from .physics import feed, pressure, pump, ride_through


SIGNATURES = {
  ("racks", "service", "==", "布尔"): "A-PATH A-ROOT",
  ("racks", "service", "<=", "A"): "A-AMP",
  ("racks", "service", "<=", "%"): "A-DROP",
  ("racks", "service", "<=", "L/min"): "A-COUPLER",
  ("racks", "service", "<=", "kPa"): "A-HEAD",
  ("racks", "service", "<=", "m/s"): "A-SPEED",
  ("plant", "service", "<=", "kVA"): "A-UPS",
  ("plant", "service", "<=", "kWh"): "A-RESERVE",
  ("plant", "service", "<=", "kW"): "A-ROOM A-REJECT A-BALANCE",
  ("plant", "service", "<=", "°C"): "A-PEAK A-RECOVER",
  ("plant", "service", "<=", "kJ"): "A-STORAGE",
  ("plant", "site", "<=", "kPa"): "A-LOAD",
  ("plant", "site", "<=", "m"): "A-HEIGHT A-BAY",
}


def _validate(contract):
  bind(contract, SIGNATURES, "dual-rail-buffer/1.1")
  spec = contract["requirements"]
  groups = contract["groups"]
  cases = spec["cases"]
  rails, cdus = spec["rails"], spec["cdus"]
  expected = {(rail, cdu) for rail in rails for cdu in cdus}
  actual = {(case["rail"], case["cdu"]) for case in cases}
  if (len(set(rails)) != len(rails) or len(set(cdus)) != len(cdus)
      or len(rails) < 2 or len(cdus) < 2 or actual != expected
      or {case["id"] for case in cases} != set(groups["service"]) or len(cases) != len(groups["service"])
      or set(spec["racks"]) != set(groups["racks"])):
    raise ProjectError("供电、冷却、负载或工况矩阵缺失")
  for key in ("delta_k", "internal_lpm", "voltage_v", "max_speed_m_s", "window_s"):
    if not finite(spec[key]) or spec[key] <= 0:
      raise ProjectError("无效的设备参数 " + key)
  water = spec["water"]
  if water["kind"] != "pg25_water" or any(not finite(water[k]) or water[k] <= 0 for k in
                                         ("density_kg_m3", "viscosity_pa_s", "cp_kj_kg_k", "roughness_mm")):
    raise ProjectError("介质或热物性与模型不符")
  if any(not finite(spec[k]) or not 0 < spec[k] <= 1 for k in ("efficiency", "pf", "aux_pf")):
    raise ProjectError("效率或功率因数无效")
  for name, fields_ in (("cables", ("ohm_m", "rated_a")), ("pipes", ("od_mm", "wall_mm")),
                        ("tanks", ("usable_l", "width_m", "mass_kg", "fill")), ("batteries", ("usable_kwh",)),
                        ("sinks", ("kw",)), ("racks", ("kw",))):
    if any(not finite(row[k]) or row[k] <= 0 for row in spec[name].values() for k in fields_):
      raise ProjectError("物性参数或容量无效 " + name)
  if (any(p["od_mm"] <= 2 * p["wall_mm"] or p["k"] < 0 or tag != p["id"] for tag, p in spec["pipes"].items())
      or any(t["fill"] > 1 for t in spec["tanks"].values())):
    raise ProjectError("管径、阻力或水箱有效占比无效")
  for case in cases:
    if (any(not finite(case[k]) for k in ("high_share", "liquid_fraction", "bridge_s", "restart_s", "ramp_s",
                                          "resistance_factor", "ampacity_factor", "start_c"))
        or not 0.5 <= case["high_share"] < 1 or not 0 < case["liquid_fraction"] <= 1
        or min(case["bridge_s"], case["restart_s"]) < 0 or case["ramp_s"] <= 0
        or min(case["resistance_factor"], case["ampacity_factor"]) <= 0):
      raise ProjectError("工况的时序、热份额、流量分配或降额因子无效")


def route(start, end, z):
  a, b, c = start
  x, y, h = end
  points = [start, [a, b, z], [x, b, z], [x, y, z], end]
  return [p for i, p in enumerate(points) if i == 0 or p != points[i-1]]


def run_length(points):
  return fsum(dist(a, b) for a, b in zip(points, points[1:]))


def _line(review, target, layer, points, width_mm):
  for a, b in zip(points, points[1:]):
    center = [(p + q) * 500 for p, q in zip(a, b)]
    size = [abs(p - q) * 1000 if p != q else width_mm for p, q in zip(a, b)]
    review.box(target, layer, center, size)


def position(spec, tag):
  item = spec["assets"][tag]
  return [*item["xy_m"], item["size_mm"][2] / 1000]


def _pipes(spec, tag, pipe, count, review):
  """Two header axes, with distinct terminal taps; both supply and return count towards resistance."""
  offset = spec["tap_offset_m"]
  paths = []
  for side, z in (("supply", spec["header_z_m"]), ("return", spec["header_z_m"] + offset)):
    x, y, h = position(spec, tag)
    y += offset * (0.5 if side == "return" else -0.5)
    end = [*spec["manifold_xy_m"], z]
    path = route([x, y, h], end, z)
    paths.append(path)
    _line(review, tag, side, path, pipe["od_mm"])
  length = sum(run_length(p) for p in paths)
  review.item(tag, pipe["id"], count * length, "m", pipe["cost_m"], pairs=count, path_m=length)
  return dict(length_m=length, paths=paths, pairs=count)


def _install(spec, design, review):
  assets = spec["assets"]
  cabinets = spec["racks"]
  loops, power = {}, {}
  review.facts["routes"] = legs = {}
  for tag, obj in assets.items():
    w, d, h = obj["size_mm"]
    x, y = obj["xy_m"]
    review.box(tag, obj["kind"], [x * 1000, y * 1000, h / 2], [w, d, h])
    review.item(tag, obj["part"], 1, "台", obj["cost"])
  for tag, rack in cabinets.items():
    data = fields(design["racks"][tag], ("feeds", "pairs", "pipe"), tag)
    feeds = data["feeds"]
    require(isinstance(feeds, dict) and set(feeds) <= set(spec["rails"]), f"{tag} 供电列未知")
    for rail, feed_data in feeds.items():
      fields(feed_data, ("section", "parallel"), f"{tag}.{rail}")
      section = choice(spec["cables"], feed_data["section"], tag)
      count = feed_data["parallel"]
      require(type(count) is int and 1 <= count <= spec["max_parallel"], f"{tag} 并联引线超界")
      path = route(position(spec, rail), position(spec, tag), spec["riser_z_m"])
      length = run_length(path)
      resistance = length * section["ohm_m"] + spec["termination_ohm"]
      power[tag, rail] = (section, resistance, count)
      legs[f"{tag}/{rail}"] = dict(length_m=length, paths=[path], feeds=count)
      review.item(tag, feed_data["section"], count * length, "m", section["cost_m"],
                  rail=rail, parallel=count, route_m=length)
      _line(review, tag, "power", path, 54)
    pairs = data["pairs"]
    require(type(pairs) is int and 1 <= pairs <= spec["max_pairs"], f"{tag} 柜顶接口对数超界")
    tube = choice(spec["pipes"], data["pipe"], tag)
    legs[tag] = _pipes(spec, tag, tube, pairs, review)
    loops[tag] = (tube, pairs, legs[tag]["length_m"])
    review.item(tag, spec["coupler"]["model"], 2 * pairs, "套", spec["price_qd"])
  header = choice(spec["pipes"], design["header"], "header")
  for tag in spec["cdus"]:
    legs[tag] = _pipes(spec, tag, header, 1, review)
  return loops, power, header


def _rack_electrical(tag, kw, case, spec, feeds, review):
  rail, name = case["rail"], case["id"]
  present = (tag, rail) in feeds
  review.measure("A-PATH", tag, name, int(present), 1, detail={"rail": rail})
  if not present:
    return None
  cable, resistance, count = feeds[tag, rail]
  result = feed(kw, spec["voltage_v"], spec["pf"], resistance * case["resistance_factor"], count)
  review.measure("A-ROOT", tag, name, int(result is not None), 1)
  if result is not None:
    review.measure("A-AMP", tag, name, result["amperes"], cable["rated_a"] * case["ampacity_factor"],
                   detail={"rail": rail, **result})
    review.measure("A-DROP", tag, name, result["drop_pct"], spec["max_drop_pct"])
  return result


def _water(tag, flow, leg, common, max_head, case, spec, review):
  water, qd = spec["water"], spec["coupler"]
  tube, pairs, length = leg
  lane = flow * (case["high_share"] if pairs == 2 else 1)
  local = pressure(lane, tube, length, water)
  review.measure("A-COUPLER", tag, case["id"], lane, qd["reference_lpm"], detail={"pairs": pairs})
  if not local or not common or max_head is None:
    return None
  quick = 2 * 6.894757293 * (lane / 3.785411784 / qd["cv"]) ** 2 * water["density_kg_m3"] / 1000
  terminal = spec["internal_kpa"] * (lane / spec["internal_lpm"]) ** 2
  need = local["kpa"] + common["kpa"] + quick + terminal + spec["trim_kpa"]
  details = dict(branch=local, header=common, quick_kpa=quick, terminal_kpa=terminal,
                 total_kpa=need, available_kpa=max_head, cdu=case["cdu"])
  review.measure("A-HEAD", tag, case["id"], need, max_head, detail=details,
                 uncertainty=spec["chart_uncertainty_kpa"])
  review.measure("A-SPEED", tag, case["id"], max(local["velocity"], common["velocity"]), spec["max_speed_m_s"])
  return details


def evaluate(contract, design, review):
  _validate(contract)
  spec = contract["requirements"]
  fields(design, ("racks", "header", "tank", "sink", "battery"), "design")
  fields(design["racks"], spec["racks"], "racks")
  tank = choice(spec["tanks"], design["tank"], "tank")
  sink = choice(spec["sinks"], design["sink"], "sink")
  battery = choice(spec["batteries"], design["battery"], "battery")
  for label, item in (("tank", tank), ("sink", sink), ("battery", battery)):
    review.item("PLANT", design[label], 2 if label == "battery" else 1, "套", item["cost"])
  loops, feeds, header = _install(spec, design, review)
  water = spec["water"]
  capacity = tank["usable_l"] * water["density_kg_m3"] / 1000 * water["cp_kj_kg_k"]
  volume = tank["usable_l"] / 1000 / tank["fill"]
  width = tank["width_m"]
  height = volume / width ** 2
  floor_kpa = (volume * water["density_kg_m3"] + tank["mass_kg"]) * 9.80665 / 1000 / width ** 2
  review.measure("A-LOAD", "PLANT", "site", floor_kpa, spec["floor_kpa"])
  review.measure("A-HEIGHT", "PLANT", "site", height, spec["tank_bay_m"][2])
  review.measure("A-BAY", "PLANT", "site", width, min(spec["tank_bay_m"][:2]))
  x, y = spec["tank_center_m"]
  review.box("PLANT", "tank", [x * 1000, y * 1000, height * 500], [width * 1000, width * 1000, height * 1000])
  review.facts["loads"] = spec["racks"]
  review.facts["scenarios"] = scenarios = {}
  review.facts["sequence"] = ["隔离停用列", "确认备用列与循环", "核查储能", "冷源重启", "复核供液恢复"]
  for case in spec["cases"]:
    name = case["id"]
    cdu = case["cdu"]
    heat = {k: v["kw"] * case["liquid_fraction"] for k, v in spec["racks"].items()}
    load = sum(v["kw"] for v in spec["racks"].values())
    liquid = sum(heat.values())
    flow = {k: q * 60000 / (water["density_kg_m3"] * water["cp_kj_kg_k"] * spec["delta_k"])
            for k, q in heat.items()}
    operating = sum(flow.values())
    head = pump(spec["curve"], operating)
    common = pressure(operating, header, review.facts["routes"][cdu]["length_m"], water)
    trial = scenarios[name] = {"condition": case, "liquid_kw": liquid, "rack_kw": load, "flow_lpm": flow,
                               "power": {}, "water": {}, "curve_kpa": head}
    for tag, rack in spec["racks"].items():
      trial["power"][tag] = _rack_electrical(tag, rack["kw"], case, spec, feeds, review)
      trial["water"][tag] = _water(tag, flow[tag], loops[tag], common, head, case, spec, review)
    if any(v is None for v in trial["power"].values()):
      continue
    loss = sum(v["loss_kw"] for v in trial["power"].values())
    aux = spec["cdu_kw"] + spec["control_kw"] + spec["fans_kw"]
    kw = load + loss + aux
    kvar = sum(v["kvar"] for v in trial["power"].values()) + aux * sqrt(1 / spec["aux_pf"] ** 2 - 1)
    kva = hypot(kw, kvar)
    required = kw / spec["efficiency"] * case["bridge_s"] / 3600
    ups_loss = kw * (1 / spec["efficiency"] - 1)
    room = load - liquid + loss + ups_loss + spec["control_kw"] + spec["fans_kw"]
    trial.update(rail_kw=kw, rail_kva=kva, losses_kw=loss, ups_loss_kw=ups_loss,
                 room_kw=room, battery_kwh=required, source_kw=kw + ups_loss)
    review.measure("A-UPS", "PLANT", name, kva, spec["ups_kva"])
    review.measure("A-RESERVE", "PLANT", name, required, battery["usable_kwh"])
    review.measure("A-ROOM", "PLANT", name, room, spec["room_kw"])
    thermal = liquid + spec["cdu_kw"]
    review.measure("A-BALANCE", "PLANT", name, abs(trial["source_kw"] - room - thermal), 1e-7)
    review.measure("A-REJECT", "PLANT", name, thermal, sink["kw"])
    # No fabricated supply trace where the prescribed flow cannot be established.
    if any(v is None for v in trial["water"].values()) or any(
      review.entries[rule, tag, name]["status"] != "pass" for tag in spec["racks"]
      for rule in ("A-HEAD", "A-SPEED", "A-COUPLER", "A-AMP", "A-DROP")
    ) or any(review.entries[rule, "PLANT", name]["status"] != "pass" for rule in ("A-UPS", "A-RESERVE", "A-ROOM", "A-BALANCE")):
      continue
    history = ride_through(thermal, sink["kw"], capacity, case["start_c"],
                           case["bridge_s"] + case["restart_s"], case["ramp_s"], spec["window_s"])
    trial["transient"] = history
    review.measure("A-PEAK", "PLANT", name, history["peak_c"], spec["max_supply_c"],
                   uncertainty=spec["temperature_tolerance_k"], detail={"time_s": history["peak_s"]})
    review.measure("A-RECOVER", "PLANT", name, history["final_c"], spec["recovered_c"],
                   uncertainty=spec["temperature_tolerance_k"])
    review.measure("A-STORAGE", "PLANT", name, history["residual_kj"], 1e-6)
  review.metrics.update(it_kw=sum(v["kw"] for v in spec["racks"].values()), tank_l=tank["usable_l"])
  if all("transient" in trial for trial in scenarios.values()):
    review.metrics["peak_c"] = max(t["transient"]["peak_c"] for t in scenarios.values())
    review.metrics["max_loss_kw"] = max(t["losses_kw"] for t in scenarios.values())
