"""Project BOM, material takeoff and bounded manufacturer substitution studies."""

from collections import Counter
from math import dist, isclose, pi
from pathlib import PurePosixPath

from .transient import positive


def valve_comparison(network, normal, choices, library):
  family = library["valve_family"]
  catalog = {}
  for values in family["variants"]:
    record = dict(zip(family["fields"], values, strict=True))
    if record["code"] in catalog:
      raise ValueError("重复阀门编码")
    catalog[record["code"]] = record
  changes = {}
  for name, v in network["valves"].items():
    segment = v["segment"]
    run = network["segments"][segment]
    if name not in run["valves"] or not v["normally_open"] or normal["pipes"][segment]["isolated"]:
      raise ValueError(f"{name} 需与正常运行的常开管段绑定")
    code = choices[run["type"]]
    candidate = catalog[code]
    kv = positive(candidate["kvs_m3_h"], code)
    pipe = normal["pipes"][segment]
    q = abs(pipe["flow_m3_s"]) * 3600
    loss = 100 * (q / kv)**2
    baseline = v["minor_k"] * normal["fluid"]["density_kg_m3"] * pipe["velocity_m_s"]**2 / 2000
    changes[name] = dict(segment=segment, model=code, dn=candidate["dn"], flow_m3_h=q, base_kpa=baseline,
                         candidate_kpa=loss, delta_kpa=loss-baseline, spare=candidate["liner_code"],
                         weight_kg=candidate["mass_kg"])
  return changes


def takeoff(models, density):
  totals = {}
  fluid = models["fws-network-study"]["cases"]["normal"]["fluid"]
  for name, row in models["fws-network"]["segments"].items():
    length = dist(*row["points_m"])
    sec = row["hydraulic_section"]
    outer, inner, jacket = sec["outside_m"], sec["inside_m"], sec["insulation_m"]
    if not 0 < inner < outer or jacket < 0 or not isclose(length, row["length_m"], abs_tol=1e-6):
      raise ValueError(f"{name} 管段几何与计量不一致")
    key = f"{outer*1000:g} × {(outer-inner)*500:g} + {jacket*1000:g} mm"
    qty = totals.setdefault(key, dict(length_m=0, steel_kg=0, water_kg=0, insulation_m3=0, ids=[]))
    qty["length_m"] += length
    qty["steel_kg"] += length * pi/4 * (outer**2-inner**2) * density
    qty["water_kg"] += length * pi/4 * inner**2 * fluid["density_kg_m3"]
    qty["insulation_m3"] += length * pi/4 * ((outer + 2*jacket)**2-outer**2)
    qty["ids"].append(name)
  water = sum(row["water_kg"] for row in totals.values())
  if not isclose(water / fluid["density_kg_m3"], models["fws-thermal-parameters"]["extracted_volume_m3"], abs_tol=1e-6):
    raise ValueError("水量与热容模型失配")
  return totals


def _wet_exposures(shapes):
  power = [s for s in shapes if s["layer"] == "power"]
  overlaps = []
  for pipe in shapes:
    if pipe["layer"] not in ("supply", "return"):
      continue
    for box in power:
      if pipe["max"][2] <= box["min"][2]:
        continue
      if all(min(pipe["max"][i], box["max"][i]) > max(pipe["min"][i], box["min"][i]) for i in (0, 1)):
        overlaps.append([pipe["id"], box["id"]])
  return overlaps


def upright_replacement(pods):
  """Necessary opening size only. The narrower side may lead, without tilting or disassembly."""
  results = {}
  for name, pod in pods.items():
    if not pod["doors"]:
      raise ValueError(f"{name} 没有登记更换门洞")
    for key, part in pod["local_equipment"].items():
      if part["family"] not in {"liquid-cooled-rack", "coolant-distribution-unit", "precision-air-unit"}:
        continue
      x, y, height = (positive(v, key) for v in part["dimensions_m"])
      options = {}
      for door, opening in pod["doors"].items():
        w = positive(opening["clear_width_m"], door)
        h = positive(opening["clear_height_m"], door)
        width_mm, height_mm = round((w-min(x,y))*1000, 6), round((h-height)*1000, 6)
        options[door] = {"width_margin_mm": width_mm, "height_margin_mm": height_mm,
                         "min_margin_mm": min(width_mm, height_mm)}
      best = max(options, key=lambda d: options[d]["min_margin_mm"])
      margin = options[best]["min_margin_mm"]
      results[name+"/"+key] = {"family": part["family"], "best_door": best, "best_margin_mm": margin,
                               "upright": "excluded" if margin < 0 else "pending", "doors": options}
  return results


def coupling_comparison(study, families, branch_counts, capacity):
  if (type(capacity) is not int or not branch_counts
      or any(type(n) is not int or n <= 0 or n > capacity for n in branch_counts)
      or len(set(branch_counts)) != len(branch_counts)):
    raise ValueError("快接支路数缺失、重复或超过歧管连接上限")
  trials = []
  for pod, row in study["cases"]["normal"]["pods"].items():
    side = row["available_side"]
    required = study["sides"][pod][side]["required_duty"]
    for rack, result in row["racks"].items():
      duty = required["racks"][rack]
      flow = positive(result["flow_m3_s"], rack)
      if not isclose(flow, duty["flow_m3_s"], rel_tol=1e-7):
        raise ValueError(f"{pod}/{rack} 未达到设计流量，不能按全流量替换")
      q = flow * 3600
      base = positive(duty["equipment_drop_parts_kpa"]["quick_disconnect_pair_drop"], "快接压损")
      for family, spec in families.items():
        kv = positive(spec["kv_m3_h"], family)
        for n in branch_counts:
          drop = 2 * 100 * (q/n/kv)**2
          trials.append({"family": family, "rack": pod+"/"+rack, "side": side, "branch_count": n,
                         "max_connections": capacity, "flow_l_min_per_branch": q*1000/(60*n),
                         "reference_pair_kpa": base, "candidate_pair_kpa": drop, "delta_kpa": drop-base,
                         "coefficient_basis": spec["coefficient_basis"]})
  return trials


def equipment_index(models, programme):
  """Preserve installed assemblies even when their BOM consists entirely of smaller parts."""
  assets, placed = {}, {}
  for top, row in models["layout"]["objects"].items():
    placed[top] = (PurePosixPath(row["module"]).parent.name, row["module"], row, "site")
  for pod, data in models["pod-layout"]["pods"].items():
    for key, row in data["local_equipment"].items():
      placed[pod+"/"+key] = (row["family"], row["document"], row, "pod")
  shapes = {s["guid"]: s for s in programme["shapes"] if s["guid"]}
  for guid, product in models["ifc-map"]["objects"].items():
    if not product["identity"].startswith("asset/") or "owner" in product:
      continue
    name = product["identity"].removeprefix("asset/")
    if name not in placed or name in assets:
      raise ValueError(f"{name} 不是唯一的布置对象")
    family, module, record, frame = placed[name]
    task = programme["ifc_tasks"][guid]
    shape = shapes.get(guid)
    size = [round((b-a)*1000, 4) for a, b in zip(record["minimum_m"], record["maximum_m"], strict=True)]
    if product.get("geometry"):
      solid = product["geometry"]
      actual = [round((b-a)*1000, 4) for a, b in zip(solid["minimum_m"], solid["maximum_m"], strict=True)]
      if sorted(size) != sorted(actual):
        raise ValueError(f"{name} 安装包络与 IFC 不一致")
    assets[name] = {"family": family, "module": module, "guid": guid, "ifc_class": product["ifc_class"],
                    "frame": frame, "size_mm": size, "ports_m": record["ports_m"],
                    "activity": task, "day": shape["day"] if shape else None, "items": []}
  if placed.keys() != assets.keys():
    raise ValueError("布置对象缺少 IFC 映射")
  # Find the nearest mapped ancestor by path segments, never by textual prefix or proximity.
  index = {}
  for item in models["bom"]["items"]:
    name = item["id"]
    if name in index:
      raise ValueError(f"重复 BOM 实例 {name}")
    owner = name
    while owner and owner not in assets:
      owner = owner.rpartition("/")[0]
    if owner:
      assets[owner]["items"].append(name)
    index[name] = {"asset": owner or None, "relationship": "direct" if owner == name else "parent" if owner else "unplaced",
                   "guid": assets[owner]["guid"] if owner else None}
  for name, asset in assets.items():
    if asset["family"] in {"liquid-cooled-rack", "coolant-distribution-unit"} and not asset["items"]:
      raise ValueError(f"{name} 没有对应的设备或子件清单")
  return assets, index


def study(models, library, cfg, programme):
  parts = dict(library["parts"])
  source = models["generator-yard"]["reference"]
  rating = dict(library["yard_rating"])
  if (source["document"] != rating["document"] or source["model"] in parts or "MTU" in library["sources"]
      or (source["voltage_v"], source["frequency_hz"]) != (400, 50)):
    raise ValueError("备选场坪机组与定额资料不一致")
  note = rating.pop("conditions")
  fields = ("gross_kw", "gross_kva", "radiator_kw", "rated_fuel_lph", "voltage_v", "frequency_hz", "radiator_reference_c")
  parts[source["model"]] = ["MTU", "柴油机", {**rating, **{k: source[k] for k in fields}}, note]
  sources = {**library["sources"], "MTU": [source["document"], source["url"]]}
  for series, group in library["couplings"].items():
    for color, socket, plug in group["codes"]:
      for part, kind, end in [(socket, "插座", "socket_end"), (plug, "插头", "plug_end")]:
        if part in parts:
          raise ValueError(f"重复快接 {part}")
        params = {key: group[key] for key in ("housing", "seal", "temperature_c", "pressure_bar", "kv_m3_h")}
        params.update(series=series, color=color, termination=group[end])
        parts[part] = [group["source"], "快接"+kind, params, group["coefficient_basis"]+"。系数用于对接组件。"]
  valves = library["valve_family"]
  for row in valves["variants"]:
    spec = dict(zip(valves["fields"], row, strict=True))
    code = spec.pop("code")
    liner = spec.pop("liner_code")
    if liner in parts or code in parts:
      raise ValueError("重复备件或型号")
    parts[code] = [valves["source"], valves["model"], {**spec, "pn": valves["pn"]}, valves["basis"]]
    parts[liner] = [valves["source"], "EPDM 阀座", {"dn": spec["dn"], "pn": valves["pn"]}, "对夹蝶阀维修件。"]
  if not all(url.startswith("https://") and label for label, url in sources.values()):
    raise ValueError("厂商资料缺少原始定位")
  candidates, cables = [], models["telecom-study"]["cables"]
  demand = max(row["demand_kw"] for row in models["generator-yard"]["power_and_fuel_cases"].values())
  def check(model, target, margin, unit, basis):
    candidates.append({"model": model, "target": target, "margin": margin, "unit": unit, "criterion": basis,
                       "status": "excluded" if margin < -1e-9 else "pending"})
  for model, (ref, kind, params, note) in parts.items():
    if not note or ref not in sources or not params:
      raise ValueError(f"{model} 缺少参数来源")
    if kind == "单模光模块":
      for key, row in cables.items():
        available = params["tx_min_dbm"] - params["rx_min_dbm"]
        check(model, key, available-row["required_db"], "dB", "逐通道最小功率差减含预留的损耗")
        check(model, key, params["reach_m"]-row["basis_length_m"], "m", "单模传输距离")
    if "size_mm" in params:
      family = {"机柜外壳": "liquid-cooled-rack", "CDU": "coolant-distribution-unit"}[kind]
      for pod, data in models["pod-layout"]["pods"].items():
        for key, part in data["local_equipment"].items():
          if part["family"] == family:
            margin = min(a*1000-b for a, b in zip(part["dimensions_m"], params["size_mm"], strict=True))
            check(model, pod+"/"+key, margin, "mm", "同朝向原设备包络三轴最小净余量")
    if "standby_kw" in params:
      check(model, "单机", params["standby_kw"]-demand, "kW", "备用有功对比全场需求，尚未扣除辅机")
    if "rated_a" in params:
      for side in models["power-installation"]["cases"].values():
        for key, row in side["busways"].items():
          check(model, key, params["rated_a"]-row["current_a"], "A", "额定电流对比单路工作电流")
  anchors = Counter()
  foundations = models["equipment-foundations"]["foundations"]
  for base in foundations.values():
    for bolt in base["anchors"].values():
      anchors[bolt["type"]] += 1
  quantity = Counter()
  for item in models["bom"]["items"]:
    quantity[item["family"]] += item["quantity"]
  if dict(quantity) != {row["family"]: row["quantity"] for row in models["bom"]["groups"]}:
    raise ValueError("设备族与逐件清单不一致")
  assets, index = equipment_index(models, programme)
  catalog = models["catalog"]
  limits = [module["connection_limits"] for module in catalog["modules"].values()
            if module["connection_limits"]]
  if not limits:
    raise ValueError("已装配族缺少供回歧管支路上限")
  max_branches = min(limit[key] for limit in limits for key in ("branch_supply", "branch_return"))
  trials = coupling_comparison(models["tcs-study"], library["couplings"], cfg["parallel_branches"], max_branches)
  for name, asset in assets.items():
    node = catalog["nodes"][name]
    if asset["module"] and node["document"] != asset["module"]:
      raise ValueError(f"{name} SDL 装配与安装记录的来源不一致")
    asset["parameters"] = node["parameters"]
    asset["component"] = node["component"]
  return {"scope": library["scope"], "assumption": cfg["assumption"], "reviewed": library["reviewed"],
          "sources": sources, "parts": parts, "families": models["bom"]["groups"], "items": models["bom"]["items"],
          "assets": assets, "item_index": index,
          "modules": catalog["modules"], "compatibility": catalog["compatibility"],
          "coupling_study": trials, "coupling_basis": cfg["coupling_basis"],
          "replacement": upright_replacement(models["pod-layout"]["pods"]),
          "substitutions": candidates, "anchors": dict(anchors),
          "foundation_concrete_m3": sum(x["concrete_m3"] for x in foundations.values()),
          "material": cfg["pipe_material"],
          "pipes": takeoff(models, positive(parts[cfg["pipe_material"]][2]["density_kg_m3"], "材料密度")),
          "valves": valve_comparison(models["fws-network"], models["fws-network-study"]["cases"]["normal"],
                                     cfg["valves_by_type"], library),
          "exposures": _wet_exposures(programme["shapes"])}


def assess(models, sources, registry, selection, programme, cae):
  library = sources["assurance-library"]
  clauses = {row["id"]: row for row in sources["design-basis"]["requirements"]}
  results = models["design-checks"]["checks"]
  if not clauses or set(clauses) != {r["id"] for r in results} or len(results) != len(clauses):
    raise ValueError("设计依据和条文计算未逐项对应")
  rules = []
  for row in results:
    record = clauses[row["id"]]
    if row["clause"] != record["clause"] or record["citation"]["rule"] not in record["rules"]:
      raise ValueError("条号或规则键失配")
    rules.append({**row, "locator": record["citation"]["locator"], "keys": record["rules"],
                  "applicability": "pending", "source_state": record["state"]})
  standards = [dict(zip(library["standards_fields"], row, strict=True)) for row in library["standards"]]
  for code in standards:
    if not code["url"].startswith("https://") or code["discipline"] not in models["review"]["disciplines"]:
      raise ValueError(f"规范定位或专业缺失 {code['number']}")
    code["coverage"] = "partial" if code["number"] == "GB 50174-2017" else "reference-only"
  inv = {r["id"]: r["title"] for r in registry["invariants"]}
  rows = []
  for record in library["practice"]:
    item = dict(zip(library["practice_fields"], record, strict=True))
    key = item["id"]
    if item["origin"] != "project" and item["origin"] not in library["events"]:
      raise ValueError(f"{key} 缺少事件出处")
    item["reference"] = inv[item["invariant"]]
    status = "indeterminate"
    if key == "WET-POWER":
      findings = selection["exposures"]
    elif key in ("UPS-END", "GEN-NET", "FWS-HOT", "NO-RECOVERY"):
      findings = [k for k, v in cae["cases"].items() if key in v["violations"]]
      if "transfer" in findings:
        status = "fail"
    elif key == "GEN-DUTY":
      trials = cae["options"]["trials"]
      findings = sorted({v["model"] for v in trials if v["duty_violations"]})
      if any(v["id"] == "yard" and v["duty_violations"] for v in trials):
        status = "fail"
    elif key == "GEN-SPILL":
      trials = cae["options"]["trials"]
      findings = [t["title"] for t in trials if t["upper_containment_margin_m3"] < 0]
      if any(t["id"] == "yard" and t["upper_containment_margin_m3"] < 0 for t in trials):
        status = "fail"
    elif key == "CCF-START":
      findings = [k for k, v in models["layout"]["objects"].items() if "generator-command-panel/" in v["module"]]
    elif key == "LIFT":
      findings = [k for k, v in programme["lifts"].items() if v["margin_kg"] < 0]
      if findings:
        status = "fail"
    elif key == "SEQUENCE":
      findings = programme["critical"] if programme["deadline_margin_days"] < 0 else []
      status = "fail" if findings else "pass"
    elif key == "VALVE":
      findings = [k for k, v in selection["valves"].items() if v["delta_kpa"] > 0]
    elif key == "PDK-FIT":
      findings = [k for case in selection["compatibility"] if case["direct_fit"] == "excluded" for k in case["instances"]]
    elif key == "QD-FLOW":
      findings = sorted({f"{r['family']} · {r['branch_count']} 路" for r in selection["coupling_study"]
                         if r["delta_kpa"] > 1e-8})
    elif key == "UPRIGHT":
      findings = [k for k,r in selection["replacement"].items() if r["upright"] == "excluded"]
    elif key in ("OPTICS", "ENVELOPE"):
      units = ("m", "dB") if key == "OPTICS" else ("mm",)
      findings = sorted({v["model"] for v in selection["substitutions"] if v["unit"] in units and v["status"] == "excluded"})
    else:
      raise ValueError(f"未定义的失效模式 {key}")
    rows.append(dict(item, findings=findings, base_status=status))
  if {r["id"] for r in rows} != {"WET-POWER", "UPS-END", "GEN-NET", "FWS-HOT", "NO-RECOVERY", "CCF-START",
                                   "LIFT", "SEQUENCE", "VALVE", "OPTICS", "ENVELOPE", "PDK-FIT",
                                   "QD-FLOW", "UPRIGHT", "GEN-DUTY", "GEN-SPILL"} or len(rows) != 16:
    raise ValueError("失效模式清单不全或标识重复")
  return {"standards": standards, "clauses": rules, "practice": rows, "events": library["events"],
          "watch": library["watch"], "scope": library["jurisdiction"], "decision": "pending-responsible-review"}

