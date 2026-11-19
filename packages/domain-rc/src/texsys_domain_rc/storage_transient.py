"""Sensible chilled-water storage, physical transfer paths and time-bounded dispatch."""

import math

from texsys.evidence import canonical_digest, file_digest

from .hydraulic import round_trip, terminal_network
from .thermal import stored_energy_kwh
from .usd_geometry import open_scene, world_box
from .usd_layout import read_port_layout


class MissingStorageEvidence(ValueError):
  """A valid observation cannot be made with the supplied evidence."""


def _field(row, key):
  if key not in row or row[key] is None:
    raise MissingStorageEvidence(f"缺少蓄冷依据 {key}")
  return row[key]


def _text(value):
  if not isinstance(value, str) or not value.strip():
    raise ValueError("需要非空标识或来源")
  return value


def _value(value, *, positive=False):
  if type(value) not in (int, float) or not math.isfinite(value) or value < 0 or (positive and value == 0):
    raise ValueError("蓄冷参数应为有限的非负数，容量特性须为正")
  return value


def tank_observation(key, prim, bounds, levels, capacity):
  low = _field(levels, "minimum_level_m")
  high = _field(levels, "initial_level_m")
  a, b = bounds
  if (any(type(x) not in (int, float) or not math.isfinite(x) for x in (low, high))
      or low < a[2] - 1e-6 or high > b[2] + 1e-6 or high < low):
    raise ValueError(f"{key} 的有效水位与内净包络不符")
  delta = _value(_field(levels, "usable_delta_k"), positive=True)
  fraction = _value(_field(levels, "usable_fraction"), positive=True)
  if fraction > 1:
    raise ValueError("蓄冷可用系数不得超过 1")
  volume = (b[0] - a[0]) * (b[1] - a[1]) * max(0., min(high, b[2]) - max(low, a[2]))
  return {"object": key, "prim": prim, "volume_m3": volume, "usable_delta_k": delta, "usable_fraction": fraction,
          "energy_kwh": stored_energy_kwh(volume, delta, fraction, _value(capacity, positive=True)),
          "source": _text(_field(levels, "source"))}


def storage_network(scene, hydraulic):
  """One possible sensible-cooling transfer per tank/terminal with an installed round trip."""
  from pxr import Usd

  stage = open_scene(scene)
  root = stage.GetDefaultPrim()
  if stage.GetRootLayer().ListAllTimeSamples():
    raise ValueError("蓄冷实施场景须为静态")
  digest = file_digest(scene)
  header = {key: _text(root.GetCustomDataByKey(key)) for key in ("scope", "baseline", "frame")}
  nodes, segments, issues = {}, {}, []
  for prim in Usd.PrimRange(root):
    role = prim.GetCustomDataByKey("role")
    if role not in ("chilled-water-node", "chilled-water-segment"):
      continue
    key = _text(prim.GetCustomDataByKey("identity"))
    if key in nodes or key in segments:
      raise ValueError(f"重复的冷冻水构件 {key}")
    if role == "chilled-water-node":
      nodes[key] = {"kind": _text(prim.GetCustomDataByKey("nodeKind")), "prim": str(prim.GetPath()), "bounds_m": world_box(prim)}
    else:
      circuit = prim.GetCustomDataByKey("circuit")
      if circuit not in ("supply", "return"):
        raise ValueError(f"{key} 未声明管段用途")
      segments[key] = circuit
  if (hydraulic.get("kind") != "domain-netlist" or hydraulic.get("origin") != "physical"
      or hydraulic.get("domain") != "hydraulic" or hydraulic.get("granularity") != "port"
      or type(hydraulic.get("schema_version")) is not int or hydraulic["schema_version"] != 1):
    raise ValueError("热传递提取需要端口级水力物理网表")
  if (hydraulic.get("scope"), hydraulic.get("baseline"), hydraulic.get("sources", {}).get("layout", {}).get("digest")) != (
      header["scope"], header["baseline"], digest):
    issues.append("水力网表与蓄冷场景的范围、基线或来源摘要不一致")
  if (hydraulic.get("complete") is not True or hydraulic.get("unresolved") or root.GetCustomDataByKey("chilledWaterInventoryComplete") is not True
      or set(hydraulic["connections"]) != segments.keys()):
    issues.append("管段、设备或实施端接清单未确认完整")
  stores = {k: n for k, n in nodes.items() if n["kind"] == "storage"}
  loads = {k: n for k, n in nodes.items() if n["kind"] == "terminal"}
  junctions = {k for k, n in nodes.items() if n["kind"] == "junction"}
  ports = {k: {"instance": k, "interface": "sensible-cooling"} for k in stores.keys() | loads.keys()}
  links = {}
  topology = {"supply": {}, "return": {}}
  if not issues:
    layout = read_port_layout(scene)
    for key, conn in hydraulic["connections"].items():
      ends = [hydraulic["ports"][p]["instance"] for p in conn["ports"]]
      if len(ends) != 2 or not all(end in nodes for end in ends):
        raise ValueError(f"{key} 的实施端接引用未知设备")
      for placed, owner in zip(layout["routes"][key]["ends"], ends, strict=True):
        low, high = nodes[owner]["bounds_m"]
        if not all(a-1e-6 <= x <= b+1e-6 for x, a, b in zip(placed["xyz_m"], low, high, strict=True)):
          issues.append(f"{key} 的管段端点位于 {owner} 的设备包络之外")
      topology[segments[key]][key] = ends
  if not issues:
    for store in sorted(stores):
      for load in sorted(loads):
        local = terminal_network(topology, {store}, load, junctions)
        _, supply, returned = round_trip(local, {store}, load)
        if supply is not None and returned is not None:
          links[str(len(links)+1)] = {"ports": [store, load], "evidence": stores[store]["prim"],
                                      "supply": supply, "return": returned}
  return {"kind": "domain-netlist", "schema_version": 1, "origin": "physical", "granularity": "port", "domain": "thermal",
          **header, "scene_digest": digest, "source_digest": canonical_digest(hydraulic), "complete": not issues,
          "unresolved": [{"reason": msg} for msg in issues], "ports": ports, "connections": links, "stores": stores, "terminals": loads,
          "hydraulic_topology": topology, "junctions": sorted(junctions)}


def _integrate(network, tanks, case, *, storage_only):
  energy = {key: data["energy_kwh"] for key, data in tanks.items()}
  allowed = {tuple(connection["ports"]) for connection in network["connections"].values()}
  time, first_loss, trace, issues = 0., None, [], []
  try:
    intervals = _field(case, "intervals")
    if not isinstance(intervals, list):
      raise ValueError("冷负荷时序应为有序区间")
    if not intervals:
      raise MissingStorageEvidence("缺少失冷时序")
    for row in intervals:
      start, end = (_value(_field(row, key)) for key in ("start_min", "end_min"))
      if end <= start or start < time:
        raise ValueError("时间轴存在重叠、倒序或零长区间")
      if start > time:
        raise MissingStorageEvidence(f"{time:g}–{start:g} min 缺少工况记录")
      source = _text(_field(row, "source"))
      demands, limits = _field(row, "terminals"), _field(row, "available_discharge_kw")
      if demands.keys() != network["terminals"].keys() or limits.keys() != tanks.keys():
        raise MissingStorageEvidence("区间的负荷或可用水箱能力清单不完整")
      disabled = _field(row, "unavailable_segments")
      topology = network["hydraulic_topology"]
      segments = topology["supply"].keys() | topology["return"].keys()
      if not isinstance(disabled, list) or any(not isinstance(k, str) or k not in segments for k in disabled) or len(set(disabled)) != len(disabled):
        raise ValueError("工况必须按唯一的已安装管段 ID 声明不可用管段")
      active = {kind: {key: ends for key, ends in paths.items() if key not in disabled} for kind, paths in topology.items()}
      requested = {k: {} for k in tanks}
      routes = {}
      deficit, delivered, gross = {}, {}, {}
      for load, demand in demands.items():
        duty = _value(_field(demand, "load_kw"))
        gross[load] = duty
        restored = 0. if storage_only else _value(_field(demand, "other_delivered_kw"))
        deficit[load] = max(0., duty-restored)
        delivered[load] = min(duty, restored)
        shares = _field(demand, "dispatch_fraction")
        if not isinstance(shares, dict) or shares.keys() - tanks.keys():
          raise ValueError(f"{load} 的调度引用未知水箱")
        fractions = {tank: _value(x) for tank, x in shares.items()}
        if any(x > 1 for x in fractions.values()) or abs(math.fsum(fractions.values())-1.) > 1e-9:
          raise ValueError(f"{load} 的调度比例之和须为 1")
        total_share = math.fsum(fractions.values())
        for tank, share in fractions.items():
          if not share:
            continue
          local = terminal_network(active, {tank}, load, set(network["junctions"]))
          _, supply, returned = round_trip(local, {tank}, load)
          connected = (tank, load) in allowed and supply is not None and returned is not None
          routes.setdefault(tank, {})[load] = {"supply": supply, "return": returned, "available": connected}
          if connected:
            requested[tank][load] = deficit[load]*share/total_share
          elif deficit[load] > 0 and first_loss is None:
            first_loss = start
      before = energy.copy()
      steps, supplied = {}, dict.fromkeys(demands, 0.)
      duration_h = (end-start)/60.
      for tank, allocations in requested.items():
        demand_kw = math.fsum(allocations.values())
        limit_kw = _value(limits[tank])
        if limit_kw > tanks[tank]["max_discharge_kw"]:
          raise ValueError(f"{tank} 的工况放冷功率超出选型能力")
        kw = min(demand_kw, limit_kw)
        spent = min(energy[tank], kw*duration_h)
        exhaustion = start+60*energy[tank]/kw if kw and energy[tank] < kw*duration_h else None
        loss = start if demand_kw > kw else exhaustion
        if loss is not None and (first_loss is None or loss < first_loss):
          first_loss = loss
        energy[tank] -= spent
        for load, duty in allocations.items():
          supplied[load] += spent*duty/demand_kw if demand_kw else 0.
        steps[tank] = {"requested_kw": demand_kw, "available_kw": limit_kw, "discharged_kwh": spent,
                       "depleted_at_min": exhaustion, "assigned_kw": allocations}
      unserved = {k: max(0., duration_h*q-supplied[k]) for k, q in deficit.items()}
      consumed = math.fsum(step["discharged_kwh"] for step in steps.values())
      demand_energy = math.fsum(gross.values())*duration_h
      residual = math.fsum((demand_energy, -math.fsum(delivered.values())*duration_h, -consumed, -math.fsum(unserved.values())))
      if not math.isfinite(residual) or abs(residual) > max(1e-9, 1e-10*demand_energy):
        raise ValueError("时序区间能量收支残差超限")
      trace.append({"gross_load_kw": gross, "energy_balance_residual_kwh": residual, "start_min": start, "end_min": end, "source": source, "storage_demand_kw": deficit,
                    "other_delivered_kw": delivered, "initial_kwh": before, "final_kwh": energy.copy(),
                    "stores": steps, "unserved_kwh": unserved, "transfer_paths": routes, "unavailable_segments": disabled})
      time = end
  except MissingStorageEvidence as exc:
    issues.append(str(exc))
  return {"confirmed_through_min": time, "first_shortfall_min": first_loss, "remaining_kwh": energy,
          "intervals": trace, "unresolved": issues}


def storage_transient(network, inventory, schedule):
  if (type(network.get("schema_version")) is not int or network["schema_version"] != 1
      or (network.get("domain"), network.get("origin"), network.get("kind")) != ("thermal", "physical", "domain-netlist")):
    raise ValueError("需要有实施侧来源的蓄冷热传递网表")
  for record, kind in ((inventory, "storage-inventory"), (schedule, "cooling-sequences")):
    if record.get("kind") != kind or type(record.get("schema_version")) is not int or record["schema_version"] != 1:
      raise ValueError(f"需要版本 1 的 {kind}")
  keys = ("scope", "frame", "baseline")
  header = {key: _text(network[key]) for key in keys}
  tanks, cases, issues = {}, {}, []
  try:
    if not all(all(record.get(key) == header[key] for key in keys) for record in (inventory, schedule)):
      raise MissingStorageEvidence("库存、工况与物理网表的范围、坐标系或基线不一致")
    if not network["complete"] or network["unresolved"] or inventory.get("complete") is not True:
      raise MissingStorageEvidence("热传递网表或蓄冷选型清单尚未完整")
    rows = _field(inventory, "tanks")
    if rows.keys() != network["stores"].keys() or not rows or not network["terminals"]:
      raise MissingStorageEvidence("水箱选型或末端范围与实施清单不符")
    for key, row in rows.items():
      geometry = network["stores"][key]
      tanks[key] = tank_observation(key, geometry["prim"], geometry["bounds_m"], row, _field(row, "heat_capacity_kwh_m3_k"))
      tanks[key]["max_discharge_kw"] = _value(_field(row, "max_discharge_kw"))
    for name, case in _field(schedule, "cases").items():
      _text(name)
      if not isinstance(case, dict):
        raise ValueError("热工况须为对象")
      if not case.get("source"):
        issues.append(f"{name}：缺少工况来源")
        continue
      cases[name] = {"source": _text(case["source"])}
      for track in ("service", "storage_only"):
        result = _integrate(network, tanks, case, storage_only=track == "storage_only")
        cases[name][track] = result
        issues.extend(f"{name}/{track}：{issue}" for issue in result["unresolved"])
    if not cases:
      raise MissingStorageEvidence("缺少冷源失效工况")
  except MissingStorageEvidence as exc:
    issues.append(str(exc))
  return {"kind": "storage-transient", "schema_version": 1, "domain": "thermal", **header, "scene_digest": network["scene_digest"],
          "water_netlist_digest": network["source_digest"], "stores": tanks, "terminals": sorted(network["terminals"]),
          "network_digest": canonical_digest(network), "cases": cases, "complete": not issues, "unresolved": issues}
