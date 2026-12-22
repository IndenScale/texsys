"""从同一已重放的参考工程读取端口、对象、稳态负荷和配电账。"""

from collections import Counter
from math import fsum, isclose

from texsys.evidence import finite_scalar

from .resources import shared_cooling


def _power(record, key, *, zero=False):
  value = record[key]
  if not finite_scalar(value) or value < 0 or (value == 0 and not zero):
    raise ValueError(f"{key} 超出有效域")
  return value


def capacity(data, criteria):
  """核对两个可替代的单列工况，禁止把 A、B 两个供电预算相加。"""
  issues = []

  def check(ok, key, obj, **extra):
    if not ok:
      issues.append({"check": key, "object": obj, **extra})

  def equal(obj, actual, expected):
    check(
      isclose(actual, expected, rel_tol=0, abs_tol=1e-6),
      "balance",
      obj,
      actual_kw=actual,
      expected_kw=expected,
      difference_kw=actual - expected,
    )

  def links(component):
    pairs = [(edge["from"], edge["to"]) for edge in component["connections"]]
    check(len(set(pairs)) == len(pairs), "duplicate-edge", "connections")
    return set(pairs)

  def edge(pairs, start, end):
    check((start, end) in pairs, "missing-edge", f"{start} → {end}")

  pods = set(criteria["pods"])
  racks = set(criteria["racks"])
  expected = {f"{pod}/{rack}" for pod in pods for rack in racks}
  if not pods or not racks or len(pods) != len(criteria["pods"]) or len(racks) != len(criteria["racks"]):
    raise ValueError("验收对象为空或重复")
  scale = data["scale"]
  assets, trains = data["assets"], data["power"]["trains"]
  plant = data["water"]["cases"]["normal"]
  thermal = data["secondary"]["cases"]["normal"]["pods"]
  air = data["air"]["cases"]["normal"]["pods"]
  system, module = data["system"], data["module"]
  root, local = links(system), links(module)
  rack_ids = {k for k, v in assets.items() if v["component"] == "LiquidCooledRack"}
  check(
    rack_ids == expected, "rack-scope", "assets", missing=sorted(expected - rack_ids), extra=sorted(rack_ids - expected)
  )
  guids = Counter(assets[k]["guid"] for k in rack_ids)
  check(all(guids) and len(guids) == len(rack_ids), "duplicate-identity", "IFC")
  check({k for k, v in system["instances"].items() if v["component"] == "ItContainer"} == pods, "pod-scope", "SDL")
  check({k for k, v in module["instances"].items() if v["component"] == "Rack"} == racks, "rack-scope", "SDL")
  check(
    len(expected) == scale["rack_count"]
    and len(pods) == scale["container_count"]
    and len(racks) == scale["racks_per_container"],
    "count",
    "design-basis",
  )
  equal("rack_load", _power(scale, "rack_load_kw"), _power(criteria, "rack_kw"))
  for domain, terms in (
    ("water", plant["terminals"]),
    ("thermal", thermal),
    ("air", air),
    ("CDU", data["secondary"]["sides"]),
  ):
    check(set(terms) == pods, "scope", domain)
  check(set(trains) == {"A", "B"}, "train-scope", "power")
  for side, tr in trains.items():
    check(set(tr["terminal_kw"]) == pods, "terminal-scope", side)
    edge(root, f"Utility{side}.supply", f"PowerPath{side}.utility_in")
    edge(root, f"GenContainer{side}.out", f"PowerPath{side}.genset_in")
    edge(local, f"Feed{side}.out_1", f"Pdu{side}.in")
    edge(local, f"Feed{side}.out_2", f"Cdu{side}.power")
    edge(local, f"Cdu{side}.tcs_supply", f"Supply{side}.in")
    edge(local, f"Return{side}.out", f"Cdu{side}.tcs_return")
    for i, rack in enumerate(criteria["racks"], 1):
      edge(local, f"Pdu{side}.out_{i}", f"{rack}.power_{side.lower()}")
      edge(local, f"Supply{side}.out_{i}", f"{rack}.tcs_in_{side.lower()}")
      edge(local, f"{rack}.tcs_out_{side.lower()}", f"Return{side}.in_{i}")

  rows, groups = {}, {}
  for i, pod in enumerate(criteria["pods"], 1):
    edge(root, f"FwsSupplyHeader.out_{i}", f"{pod}.fws_supply")
    edge(root, f"{pod}.fws_return", f"FwsReturnHeader.in_{i}")
    paths = {}
    for side in ("A", "B"):
      inlet = f"{pod}.power_{side.lower()}"
      taps = [src for src, dst in root if dst == inlet]
      check(len(taps) == 1, "supply-path", inlet)
      for tap in taps:
        bus = tap.split(".")[0]
        check(
          bus.startswith("Busway" + side)
          and bus in trains.get(side, {}).get("duty", {})
          and sum(src == tap for src, _ in root) == 1,
          "tap",
          tap,
        )
        edge(root, f"PowerPath{side}.out", bus + ".in")
        paths[side] = [f"PowerPath{side}", tap, inlet, f"{pod}/Feed{side}", f"{pod}/Pdu{side}"]
    tcs, room = thermal.get(pod, {}), air.get(pod, {})
    if not tcs or not room or pod not in plant["terminals"]:
      continue
    check(set(tcs["racks"]) == set(room["racks"]) == racks, "rack-scope", pod)
    check(tcs["available_side"] == criteria["active_side"], "active-side", pod)
    cdu = pod + "/Cdu" + tcs["available_side"]
    for rack in sorted(racks & tcs["racks"].keys() & room["racks"].keys()):
      key = f"{pod}/{rack}"
      if key not in assets:
        continue
      qty = _power(scale, "rack_load_kw")
      liquid = _power(tcs["racks"][rack], "requested_kw")
      sensible = _power(room["racks"][rack], "sensible_kw", zero=True)
      equal(key, liquid + sensible, qty)
      rows[key] = {
        "it_kw": qty,
        "liquid_kw": liquid,
        "air_kw": sensible,
        "ifc_guid": assets[key]["guid"],
        "terminal": pod,
        "cdu": cdu,
        "point": cdu + ".tcs_supply",
      }
    portion = [rows[k] for k in (pod + "/" + r for r in sorted(racks)) if k in rows]
    total = {key: fsum(v[key] for v in portion) for key in ("it_kw", "liquid_kw", "air_kw")}
    equal(pod + "/fws", total["liquid_kw"], _power(plant["terminals"][pod], "heat_kw"))
    equal(pod + "/tcs", total["liquid_kw"], _power(tcs, "requested_kw"))
    equal(pod + "/it", total["it_kw"], _power(data["water"]["terminals"][pod], "it_kw"))
    groups[pod] = {**total, "power_paths": paths, "cooling_units": {}}
    for side, train in trains.items():
      units = [f"{pod}/Cdu{side}", f"{pod}/Pa{side}1", f"{pod}/Pa{side}2"]
      if any(u not in assets for u in units) or pod not in train["terminal_kw"]:
        check(False, "missing-equipment", f"{pod}/{side}")
        continue
      aux = 0
      for unit in units:
        field = assets[unit]["parameters"]["electrical_input"]
        check(field["unit"] == "kW", "unit", unit)
        aux += _power(field, "value")
      equal(f"{pod}/train-{side}", total["it_kw"] + aux, _power(train["terminal_kw"], pod))
      groups[pod]["cooling_units"][side] = {"ids": units, "load_kw": aux}
  totals = {key: fsum(r[key] for r in rows.values()) for key in ("it_kw", "liquid_kw", "air_kw")}
  equal("it", totals["it_kw"], _power(scale, "it_load_kw"))
  equal("loop", totals["liquid_kw"], _power(plant, "demand_kw"))
  duty = plant["duty"]
  installed = data["water"]["plants"]
  check(criteria["plant_out"] in installed, "unknown-reserve", criteria["plant_out"])
  check(criteria["plant_out"] not in duty, "reserve-in-use", criteria["plant_out"])
  for name in installed:
    idx = name.removeprefix("CoolContainer")
    edge(root, f"{name}.fws_supply", f"FwsSupplyHeader.in_{idx}")
    edge(root, f"FwsReturnHeader.out_{idx}", f"{name}.fws_return")
    edge(root, f"{name}.cw_out", f"CwPump{idx}.in")
    edge(root, f"CwPump{idx}.out", f"Tower{idx}.cw_in")
    edge(root, f"Tower{idx}.cw_out", f"{name}.cw_in")
    edge(root, f"{name}.pump_power_out", f"CwPump{idx}.power")
    edge(root, f"{name}.tower_power_out", f"Tower{idx}.fan_power")
    for side in trains:
      edge(root, f"PowerPath{side}.facility_out", name + ".power_" + side.lower())
  for name in duty:
    check(name in installed, "unknown-plant", name)
    check(duty[name]["heat_kw"] <= _power(duty[name], "cooling_available_kw"), "plant-capacity", name)
  equal("shared-plant", fsum(_power(v, "heat_kw") for v in duty.values()), totals["liquid_kw"])
  # Only the confirmed common header supports all-to-all reachability. Do not invent paths on a broken graph.
  cut = None
  if not issues:
    cut = shared_cooling(
      [{"id": k, "liquid_kw": g["liquid_kw"], "via": sorted(installed)} for k, g in groups.items()],
      [
        {
          "id": k,
          "phase": 1,
          "online": k in duty,
          "cooling_kw": duty[k]["cooling_available_kw"] if k in duty else plant_info["rating_kw"],
        }
        for k, plant_info in sorted(installed.items())
      ],
      phase=1,
    )
    check(cut["status"] == "pass", "shared-capacity", "FwsSupplyHeader")
  eta = _power(data["power"]["assumptions"], "ups_efficiency")
  if eta > 1:
    raise ValueError("UPS 效率越界")
  budget = {}
  for name, tr in trains.items():
    terminal = fsum(_power(tr["terminal_kw"], k) for k in tr["terminal_kw"])
    equal("critical-" + name, terminal, _power(tr, "critical_kw"))
    loss = terminal * (1 / eta - 1)
    other = _power(tr, "facility_without_ups_kw", zero=True)
    equal("input-" + name, terminal + loss + other, _power(tr, "input_kw"))
    budget[name] = {
      "critical_kw": terminal,
      "critical_aux_kw": terminal - totals["it_kw"],
      "ups_loss_kw": loss,
      "other_facility_kw": other,
      "input_kw": tr["input_kw"],
    }
  return {
    "status": "fail" if issues else "pass",
    "issues": issues,
    "racks": rows,
    "pods": groups,
    "totals": totals,
    "alternative_trains": budget,
    "shared_capacity": cut,
    "shared_cooling_kw": {k: v["heat_kw"] for k, v in duty.items()},
    "scope": "正常稳态和两种单列负荷预算。未验证实际切换、检修隔离及备用独立性。",
    "verified_service_kw": None,
  }
