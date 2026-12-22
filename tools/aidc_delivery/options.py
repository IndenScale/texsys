"""Compare yard alternatives against one lost set per train. Never changes the placed design."""

from math import hypot, isclose, sqrt

from .transient import positive, simulate


def _rating(parts, key):
  _, kind, data, _ = parts[key]
  if (kind != "柴油机" or not data["document"] or not data["rating"]
      or type(data["constant_load_allowed"]) is not bool):
    raise ValueError(f"缺少机组定额或负荷类型 {key}")
  for field in ("gross_kw", "gross_kva", "radiator_kw", "rated_fuel_lph", "frequency_hz", "voltage_v"):
    positive(data[field], field)
  if not data["radiator_kw"] < data["gross_kw"] <= data["gross_kva"]:
    raise ValueError("毛出力、辅机和视在功率不相容")
  positive(data["max_average_fraction"], "允许平均负载率", ceiling=1)
  if data["annual_h_cap"] is not None:
    positive(data["annual_h_cap"], "年运行时限", ceiling=8760)
  return data


def _containment(yard, fuel):
  """Check the F-010 water balance before adding incremental inventory to its worst event."""
  reserve = positive(fuel["family_assumptions"]["containment"]["minimum_remaining_storage_m3"],
                     "密闭池最低余量", zero=True)
  tanks = [positive(row["gross_l"], "日用箱毛容量") for row in fuel["day_tanks"].values()]
  rain = yard["rain_cases"]
  if not rain or len(tanks) != 4 or not isclose(min(tanks), max(tanks)):
    raise ValueError("缺少雨型或日用箱配置不一致")
  for event, r in rain.items():
    capacity = positive(r["capacity_m3"], "事故池有效容积")
    occupied = sum(positive(r[k], k, zero=True) for k in ("rain_m3", "prior_m3", "spill_m3"))
    if not isclose(capacity-occupied, r["remaining_m3"], abs_tol=1e-7):
      raise ValueError(f"事故池水量不闭合 {event}")
  event = min(rain, key=lambda name: (rain[name]["remaining_m3"], name))
  return event, rain[event]["remaining_m3"] - reserve, max(tanks) / 1000


def compare(cae, yard, fuel, electrical, parts, spec):
  """Gross ratings include each radiator. Count online buffers once across both trains."""
  p, settings = cae["parameters"], cae["settings"]
  cases = yard["power_and_fuel_cases"]
  original, other = yard["reference"]["model"], spec["substitute"]
  base, swap = _rating(parts, original), _rating(parts, other)
  if (not isclose(base["gross_kw"], p["nameplate_kw"]) or not isclose(base["radiator_kw"], p["radiator_kw"])
      or base["document"] != yard["reference"]["document"] or base["document"] == swap["document"]
      or any(swap[k] != base[k] for k in ("voltage_v", "frequency_hz", "radiator_reference_c"))):
    raise ValueError("机组定额、电压、频率或散热器参考温度不匹配")
  # OFF is the case key. Confirm that the parallel option cannot silently reuse a failed unit.
  trains = {side: {k for k, row in cases.items() if row["train"] == side} for side in ("A", "B")}
  if (set(cases) != trains["A"] | trains["B"] or any(len(units) != 2 for units in trains.values())
      or any({k, cases[k]["running"]} != units for units in trains.values() for k in units)):
    raise ValueError("比选需要每列两个不同机位及逐台退出工况")
  usable = min(positive(row["usable_l"], "单列净可用油量") for row in cases.values())
  duration = max(positive(row["required_h"], "供油时长") for row in cases.values())
  hours = positive(spec["annual_runtime_h"], "年运行时长", ceiling=8760)
  if hours < duration:
    raise ValueError("年运行假设小于一次连续供电时间")
  stores = spec["extra_buffers"]
  _, kind, buffer, _ = parts[spec["buffer"]]
  if type(stores) is not int or stores < 1 or kind != "缓冲罐":
    raise ValueError("在线增罐台数或设备类型无效")
  litres = positive(buffer["nominal_l"], "罐体名义容积")
  reserve = positive(spec["extra_usable_fuel_l_per_train"], "增储净油量", zero=True)
  basin = positive(spec["extra_containment_m3"], "增设净收容容积", zero=True)
  rain, initial_margin, day_m3 = _containment(yard, fuel)
  line = sqrt(3) * base["voltage_v"] / 1000
  pf = positive(electrical["facility_pf"], "设施功率因数", ceiling=1)
  fan_pf = positive(electrical["radiator_pf"], "风机功率因数", ceiling=1)
  feeder = positive(electrical["generator_feeder_ampacity_a"], "单机馈线")
  transfer = positive(electrical["facility_transfer_ampacity_a"], "设施切换开关")
  trials = []
  # Fuel and basin changes do not alter the power/temperature history in this model.
  thermal = {(original, 1, 0): cae["cases"]["combined"]}
  for key, title, model, count, tanks, extra, added_basin in (
    ("yard", "原备选场坪", original, 1, 0, 0, 0),
    ("storage", "仅增罐", original, 1, stores, 0, 0),
    ("standby", "换备用定额并增罐", other, 1, stores, 0, 0),
    ("pair", "双机并联", original, 2, 0, 0, 0),
    ("pair_storage", "双机并联并增罐", original, 2, stores, 0, 0),
    ("joint", "双机、增罐与增油", original, 2, stores, reserve, 0),
    ("joint_basin", "联合扩容并扩池", original, 2, stores, reserve, basin),
  ):
    unit = base if model == original else swap
    gross = unit["gross_kw"] * count
    fans = unit["radiator_kw"] * count
    volume = tanks * litres / 1000
    updated = dict(p, nameplate_kw=gross, radiator_kw=fans, flowing_volume_m3=p["flowing_volume_m3"]+volume,
                   water_kj_k=p["water_kj_k"]+volume*p["volumetric_kj_m3_k"])
    state = model, count, tanks
    if state not in thermal:
      thermal[state] = simulate(updated, settings)["cases"]["combined"]
    run = thermal[state]
    # Test the sustained requested duty even if the simulation shed compressor load.
    steady = p["design_kw"] + fans
    mean_margin = gross * unit["max_average_fraction"] - steady
    duty = []
    if mean_margin < 0:
      duty.append("平均负载率")
    if not unit["constant_load_allowed"]:
      duty.append("恒定负荷")
    if unit["annual_h_cap"] is not None and hours > unit["annual_h_cap"]:
      duty.append("年运行时长")
    peak = max(p["design_kw"], run["peak_facility_kw"])
    kvar = peak * sqrt(1/pf**2 - 1) + fans * sqrt(1/fan_pf**2 - 1)
    kva = hypot(peak + fans, kvar) / count
    ampacity = max(unit["gross_kva"], kva) / line
    fuel_required = count * unit["rated_fuel_lph"] * duration
    # A single affected train. Added pipe contents and added tank heel are unknown, so
    # this is a lower bound on the extra inventory and an upper bound on residual space.
    spill_min = extra / 1000 + (count-1)*day_m3
    margins = {
      "机组视在功率": unit["gross_kva"] * (1-run["derate"]) - kva,
      "机组馈线": feeder - ampacity,
      "设施切换电流": transfer - peak / pf / line,
      "额定储油": usable + extra - fuel_required,
      "事故池容积": initial_margin + added_basin - spill_min,
    }
    blockers = [*run["violations"], *duty, *(name for name, margin in margins.items() if margin < 0)]
    if run["status"] == "indeterminate":
      blockers.append("恢复或误差边界待核")
    trials.append({
      "id": key, "title": title, "model": model, "document": unit["document"], "rating": unit["rating"],
      "running_per_train": count, "positions_per_train": count+1, "new_positions_per_train": count-1,
      "buffer": spec["buffer"] if tanks else None, "extra_online_buffers": tanks, "extra_nominal_m3": volume,
      "gross_kw": gross, "radiator_kw": fans, "steady_fraction": steady / gross,
      "max_average_fraction": unit["max_average_fraction"], "average_margin_kw": mean_margin,
      "annual_runtime_h": hours, "annual_h_cap": unit["annual_h_cap"], "duty_violations": duty,
      "required_h": duration, "required_fuel_l": fuel_required, "usable_l": usable,
      "added_usable_l": extra, "fuel_margin_l": margins["额定储油"], "peak_demand_kw": peak,
      "storm": rain, "min_extra_spill_m3": spill_min, "added_containment_m3": added_basin,
      "upper_containment_margin_m3": margins["事故池容积"],
      "min_more_containment_m3": max(0, -margins["事故池容积"]),
      "kva_margin_per_unit": margins["机组视在功率"], "feeder_margin_a": margins["机组馈线"],
      "transfer_margin_a": margins["设施切换电流"], "blockers": blockers,
      "status": "excluded" if blockers else "pending",
      **{k: run[k] for k in ("blackout_s", "derate", "peak_c", "first_hot_s", "recovered_s", "power_margin_kw",
                              "battery_margin_s", "error_k", "energy_residual_kj")},
    })
  return {"trials": trials, "scope": spec["scope"], "model": "yard-options/1"}

