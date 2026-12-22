"""由额定热量推导支路需求，反算平衡阀和双泵压差。只验证假设流量可否由定压系统维持。"""

from math import ceil, fsum, isclose, log10, pi

from texsys.evidence import finite_scalar

from .layout import positive


def interpolate(points, x):
  if not finite_scalar(x) or len(points) < 2 or any(not finite_scalar(v) for pair in points for v in pair):
    raise ValueError("曲线缺少有效点")
  if any(a >= b for (a, _), (b, _) in zip(points, points[1:])):
    raise ValueError("曲线横轴重复或逆序")
  for (x0, y0), (x1, y1) in zip(points, points[1:]):
    if x0 <= x <= x1:
      return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
  return None


def loss(segment, lpm, fluid, roughness_mm):
  if lpm == 0:
    return {"lpm": 0, "velocity_m_s": 0, "re": 0, "kpa": 0}
  section = segment["hydraulic_section"]
  bore = positive(section["inside_m"])
  rho = positive(fluid["density_kg_m3"])
  velocity = positive(lpm) / 60000 / (pi / 4 * bore**2)
  re = rho * velocity * bore / positive(fluid["viscosity_pa_s"])
  if re < 2300:
    f = 64 / re
  elif re < 4000:
    return {"lpm": lpm, "velocity_m_s": velocity, "re": re, "kpa": None}
  else:
    # Haaland approximation to the turbulent Darcy factor.
    f = (-1.8 * log10((positive(roughness_mm) / 1000 / (3.7 * bore)) ** 1.11 + 6.9 / re)) ** -2
  dp = (f * positive(segment["length_m"]) / bore + segment["minor_k"]) * rho * velocity**2 / 2000
  return {"lpm": lpm, "velocity_m_s": velocity, "re": re, "kpa": dp}


def requests(parent, catalog, *, original_fraction=False):
  fluid = parent["hydraulic_network"]["fluid"]
  unit = catalog["rack"]
  content = unit["contents"]
  racks = {}
  for r in parent["racks"]:
    heat = positive(r["power_kw"])
    fraction = r["liquid_cooling_fraction"] if original_fraction else unit["thermal"]["nominal_liquid_fraction"]
    if not 0 < positive(fraction) <= 1:
      raise ValueError("分热比例越界")
    liquid = heat * fraction
    flow = (
      liquid
      * 60000
      / (positive(fluid["density_kg_m3"]) * positive(fluid["cp_kj_kg_k"]) * positive(r["design_delta_t_k"]))
    )
    gpu_count = content["compute"] * content["gpu_per_compute"]
    gpu_kw = gpu_count * positive(r["package_heat_w"]) / 1000
    if r["id"] in racks:
      raise ValueError("重复机柜")
    racks[r["id"]] = {
      "kw": heat,
      "liquid_kw": liquid,
      "air_kw": heat - liquid,
      "flow_lpm": flow,
      "delta_k": r["design_delta_t_k"],
      "gpu_count": gpu_count,
      "gpu_stress_kw": gpu_kw,
      "unassigned_liquid_kw": liquid - gpu_kw,
      "package_w": r["package_heat_w"],
    }
    if not isclose(
      flow / 60000 * fluid["density_kg_m3"] * fluid["cp_kj_kg_k"] * r["design_delta_t_k"], liquid, abs_tol=1e-7
    ):
      raise ArithmeticError("逐柜热量不守恒")
  return racks


def distribute(layout, loads, cdu, split):
  """对实际投影的每条供、回支路，按左右切面流量之和建立有向流。"""
  taps, order = layout["taps"], layout["order"]
  if cdu not in taps or taps[cdu]["kind"] != "cdu":
    raise ValueError("运行 CDU 不存在")
  ratios = split if isinstance(split, dict) else {rack: split for rack in loads}
  if ratios.keys() != loads.keys():
    raise ValueError("缺少逐柜配流比例")
  flows = {}
  for rack, item in loads.items():
    pair = ratios[rack]
    if (
      not isinstance(pair, list)
      or any(not finite_scalar(x) or x < 0 for x in pair)
      or not isclose(fsum(pair), 1, abs_tol=1e-10, rel_tol=0)
    ):
      raise ValueError("配流比例无效")
    for i, fraction in enumerate(pair):
      flows[f"{rack}/L{i + 1}"] = item["flow_lpm"] * fraction
  if flows.keys() != {key for key, tap in taps.items() if tap["kind"] == "rack"}:
    raise ValueError("支路身份和柜外配对不符")
  total = fsum(flows.values())
  source = order.index(cdu)
  segments = {}
  paths = {}
  for lane, flow in flows.items():
    if flow == 0:
      continue
    target = order.index(lane)
    spans = range(source, target) if source < target else range(source - 1, target - 1, -1)
    path = [cdu + "/drop", *[f"H{i + 1:02d}" for i in spans], lane + "/drop"]
    paths[lane] = [leg + "/" + part for leg in ("supply", "return") for part in path]
  residual = {}
  for leg, sign in (("supply", 1), ("return", -1)):
    for k, entry in enumerate(order):
      branch = -total if entry == cdu else flows.get(entry, 0)
      segments[f"{leg}/{entry}/drop"] = branch * sign
      if k < len(order) - 1:
        segments[f"{leg}/H{k + 1:02d}"] = sign * (
          (total if k >= source else 0) - fsum(flows.get(j, 0) for j in order[: k + 1])
        )
  if segments.keys() != layout["pipes"].keys():
    raise ValueError("图模与流量支路不一致")
  for key, edge in layout["pipes"].items():
    a, b = edge["nodes"]
    residual[a] = residual.get(a, 0) - segments[key]
    residual[b] = residual.get(b, 0) + segments[key]
  for key, node in layout["nodes"].items():
    if node["owner"] is None and abs(residual[key]) > 1e-7:
      raise ArithmeticError("节点流量不闭合 " + key)
  for lane, path in paths.items():
    for leg in ("supply", "return"):
      here = f"{leg}/{cdu}/top"
      for ref in path:
        if not ref.startswith(leg + "/"):
          continue
        src, dst = layout["pipes"][ref]["nodes"]
        if (segments[ref] > 0) != (leg == "supply"):
          src, dst = dst, src
        if src != here:
          raise ArithmeticError("去回水路径断开 " + ref)
        here = dst
      if here != f"{leg}/{lane}/top":
        raise ArithmeticError("终点不符 " + lane)
  return total, flows, segments, paths, max(abs(residual[k]) for k, v in layout["nodes"].items() if v["owner"] is None)


def assess(parent, layout, cfg, catalog, loads, cdu, *, split=None):
  site, fluid = parent["site_conditions"], parent["hydraulic_network"]["fluid"]
  water = cfg["water"]
  if split is None:
    split = water["rack_split"]
  total, flows, segments, paths, residual = distribute(layout, loads, cdu, split)
  coupler = catalog["coupler"]
  data = coupler["performance"]
  ref = catalog["cdu"]
  rack = catalog["rack"]
  fail = []
  missing = []
  if water["reference_coupling"] != coupler["half"]["candidate"] or data["model"] != rack["manifold"]["external"]:
    fail.append("external-coupler")
  if water["cdu_mode"] != ref["curve"]["mode"]:
    raise ValueError("过滤或泵组合与压差曲线不一致")
  head = interpolate(ref["curve"]["points"], total)
  available = positive(water["trial_head_kpa"])
  if head is None:
    missing.append("cdu-flow-outside-table")
  elif head - positive(water["chart_discount_kpa"]) < available:
    fail.append("cdu-dp")
  losses = {}
  for name, value in segments.items():
    losses[name] = loss(layout["pipes"][name], abs(value), fluid, water["roughness_mm"])
    losses[name]["signed_lpm"] = value
    if losses[name]["kpa"] is None:
      missing.append("transition:" + name)
  results = {}
  per_circuit = positive(data["reference_lpm"])
  for key, flow in flows.items():
    if not flow:
      results[key] = {"isolated": True, "lpm": 0}
      continue
    margin = per_circuit - flow
    if margin < 0:
      fail.append("above-catalog-flow:" + key)
    path = paths[key]
    details = {"lpm": flow, "reference_margin_lpm": margin, "path": path, "isolated": False}
    results[key] = details
    if margin < 0 or any(losses[k]["kpa"] is None for k in path):
      details["required_kpa"] = None
      continue
    # A coupled FD83 on supply and another on return. Specific gravity correction only.
    qd = 2 * 6.894757293 * (flow / 3.785411784 / positive(data["cv"])) ** 2 * fluid["density_kg_m3"] / 1000
    internal = positive(water["rack_reference_kpa"]) * (flow / positive(water["rack_reference_lpm"])) ** 2
    pipes = fsum(losses[k]["kpa"] for k in path)
    base = qd + internal + pipes
    trim = available - base
    net = trim - positive(water["trim_kpa"])
    if net < 0:
      fail.append("pressure:" + key)
    details.update(
      pipe_kpa=pipes, couplers_kpa=qd, internal_kpa=internal, required_kpa=base, balancing_kpa=trim, margin_kpa=net
    )
  sup = site["tcs_supply_c"]
  ret = sup + max(load["delta_k"] for load in loads.values())
  limits = rack["water"]
  if not limits["supply_c"][0] <= sup <= limits["supply_c"][1] or ret >= limits["return_below_c"]:
    fail.append("rack-water-temperature")
  if positive(water["secondary_filter_um"]) > limits["filtration_um"]:
    fail.append("filtration")
  gauge = positive(water["fill_return_kpag"]) + available
  if gauge >= limits["operating_below_psig"] * 6.894757293 or gauge > 100 * data["max_bar"]:
    fail.append("static-gauge-budget")
  if any(v["unassigned_liquid_kw"] < 0 for v in loads.values()):
    fail.append("gpu-heat-budget")
  peak = max(flows.values())
  return {
    "status": "fail" if fail else "indeterminate" if missing else "pass",
    "failures": fail,
    "missing": missing,
    "active": cdu,
    "supply_c": sup,
    "return_c": ret,
    "total_lpm": total,
    "filtered_curve_kpa": head,
    "regulated_kpa": available,
    "pair_limit_lpm": per_circuit,
    "maximum_pair_lpm": peak,
    "minimum_pairs": {k: ceil(v["flow_lpm"] / per_circuit) for k, v in loads.items()},
    "static_supply_budget_kpag": gauge,
    "lanes": results,
    "segments": losses,
    "node_residual_lpm": residual,
    "curve_applies_to_actual_fluid": None,
    "actual_flow_lpm": None,
    "scope": "按目标配流反求所需压差。额定流量筛查不外推。PG25 修正、最小稳定转速、末端实测阻力及实际流量未审定。",
  }
