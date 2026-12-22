"""全库静态盘点与单工程锁定选型复核。两个入口不共享解析缓存或检索路径。"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import re

from texsys.geometry import native_geometry_issues
from texsys.evidence import canonical_digest, file_digest
from texsys.pdk import PdkModule, load_pdk_module


def _component(model: PdkModule) -> dict:
  return model.sdl["components"][model.sdl["root"]]


def wetted_source(model: PdkModule, ref: str) -> dict:
  """投影单件族规格中的接液材料。外壳、绝热层和一般材料字段不得替代接液声明。"""
  spec = model.specification or {}
  keys = [key for key, item in model.manifest["assets"].items() if item["kind"] == "specification"]
  key = keys[0] if len(keys) == 1 else None
  return {
    "ref": ref,
    "version": model.version,
    "asset": model.manifest["assets"][key]["path"] if key else None,
    "source_digest": model.digests.get(key),
    "locator": "/properties/wetted_material",
    "producer": "pdk:specification",
    "state": spec.get("state"),
    "value": (spec.get("properties") or {}).get("wetted_material"),
    "basis": spec.get("basis"),
    "conditions": spec.get("limitations"),
    "uncertainty": None,
    "manufacturing_tolerance": None,
  }


def _materials(model: PdkModule) -> list[str]:
  """只读取显式材料名，缺项留空。"""
  props = (model.specification or {}).get("properties", {})
  names = [props.get(k) for k in ("material", "wetted_material", "concrete_grade", "rebar_grade")]
  for records in (
    (model.simulation or {}).get("ancillaries", []),
    (model.engineering_geometry or {}).get("layers", []),
  ):
    names.extend(item.get("material") for item in records)
  return sorted({v for v in names if isinstance(v, str) and v.strip()})


def _disciplines(model: PdkModule) -> list[str]:
  """以声明的外部接口归类。单个模块可跨专业，保留实际端口供逐项核对。"""
  classes = {
    "electrical": r"(^|[-_])(ac|dc|mv|lv|power|voltage|earth|earthing|electric|battery|ups)",
    "thermal": r"(water|air|coolant|tcs|fws|liquid|chilled|refrigerant|^cw$)",
    "controls": r"(signal|command|control|sensor|actuator|alarm)",
    "network": r"(ethernet|fabric|optic|network|management)",
    "structure": r"(load|anchor|structural|support|rebar|bearing|concrete)",
    "architecture": r"(space|opening|floor|wall|door|stair|partition)",
  }
  kinds = {value.get("kind", "") for value in _component(model).get("ports", {}).values()}
  roles = {role for role, pattern in classes.items() if any(re.search(pattern, kind) for kind in kinds)}
  package = model.module_dir.parents[3].name
  if package in classes:
    roles.add(package)
  if package == "hvac-equipment":
    roles.add("thermal")
  if model.sdl["root"] in ("FirePartitionWall", "RaisedAccessFloor"):
    roles.add("architecture")
  if model.sdl["root"] == "FirePartitionWall":
    roles.add("fire-protection")
  return sorted(roles)


def _visual_inventory(model: PdkModule) -> dict:
  if model.visual_path is None:
    return {"available": False}
  text = model.visual_path.read_text(encoding="utf-8")
  blocks = re.split(r'"(callout|hero_render|walkthrough|context)"\s*\{', text)[1:]
  shapes = {
    name: re.findall(r'def (Cube|Cylinder|Mesh|Sphere|Cone|Capsule) "([^"]+)"', body)
    for name, body in zip(blocks[::2], blocks[1::2], strict=True)
  }
  return {
    "available": True,
    "variant_shape_counts": {name: len(items) for name, items in shapes.items()},
    "distinct_shape_lists": len({tuple(items) for items in shapes.values()}),
    "excludes_engineering": 'texsys:representation = "promo_mesh"' in text
    and bool(re.search(r"texsys:engineeringValid = (?:0|false)", text)),
  }


def _family_row(model: PdkModule) -> dict:
  spec = model.specification or {}
  props = spec.get("properties", {})
  geo = model.engineering_geometry or {}
  sim = model.simulation or {}
  root = _component(model)
  table = model.liberty
  return {
    "version": model.version,
    "purpose": model.name,
    "disciplines": _disciplines(model),
    "category": props.get("category"),
    "vendor": spec.get("vendor"),
    "model": spec.get("model_number"),
    "specification": {
      "properties": props,
      "mass_kg": spec.get("mass_kg", props.get("mass_kg")),
      "envelope_m": spec.get("envelope_m"),
    },
    "materials": _materials(model),
    "ports": root.get("ports", {}),
    "interfaces": spec.get("interfaces", {}),
    "behavior_parameters": (root.get("behavior") or {}).get("parameters", {}),
    "views": model.views,
    "asset_digests": model.digests,
    "geometry": {
      "representation": geo.get("representation"),
      "parts": [p.get("shape") for p in geo.get("parts", [])],
      "layers": geo.get("layers", []),
      "tolerances": geo.get("tolerances", []),
      "clearances_m": spec.get("clearances_m"),
    },
    "visual": _visual_inventory(model),
    "simulation": {
      name: {
        "declared_status": tier.get("status"),
        "model": tier.get("model"),
        "evidence_state": tier.get("evidence_state"),
      }
      for name, tier in sim.get("tiers", {}).items()
    },
    "curve": None
    if not table
    else {
      "model": table.model,
      "source": table.source,
      "state": table.state,
      "uncertainty_pct": table.uncertainty_pct,
      "envelope": table.operating_envelope,
      "axes": [{"name": a.name, "unit": a.unit, "values": list(a.values)} for a in table.axes],
      "outputs": sorted(table.outputs),
    },
    "evidence": {
      "state": spec.get("state"),
      "basis": spec.get("basis"),
      "limitations": spec.get("limitations"),
      "engineering_acceptance": "not-assessed",
    },
  }


def inventory(packages: Path) -> dict:
  """离线静态目录，不作为项目加载器。残缺模块仍留在分母中。"""
  entries = []
  for path in sorted(packages.resolve().glob("*/src/library/modules/*/module.toml")):
    package, slug = path.relative_to(packages.resolve()).parts[0], path.parent.name
    item = {
      "package": package,
      "slug": slug,
      "ref": f"@{package}/{slug}",
      "manifest": path.relative_to(packages.resolve()).as_posix(),
    }
    try:
      if path.resolve() != path:
        raise ValueError("symbolic link in module path")
      item.update(_family_row(load_pdk_module(path.parent)))
    except (ValueError, KeyError, OSError, TypeError) as exc:
      item["error"] = str(exc)
    entries.append(item)
  counts = Counter(row["package"] for row in entries)
  return {
    "schema_version": 1,
    "kind": "aidc-family-inventory",
    "scope": "static-assets-only",
    "summary": {
      "modules": len(entries),
      "by_discipline": dict(Counter(d for row in entries for d in row.get("disciplines", []))),
      "by_package": dict(counts),
      "errors": sum("error" in row for row in entries),
      "declared_views": dict(Counter(k for row in entries for k, present in row.get("views", {}).items() if present)),
    },
    "modules": entries,
    "digest": canonical_digest(entries),
  }


def _positive(value: float, label: str) -> float:
  if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
    raise ValueError(f"{label} must be finite and positive")
  return value


def _rack_point(model: PdkModule, power_kw: float, supply_c: float) -> dict:
  """以功率列反求负荷率。非线性的负荷率轴不能用 kW/铭牌功率替代。"""
  table = model.liberty
  if not table or table.axis_names != ("load_fraction", "tcs_supply_c"):
    return {"status": "indeterminate", "reason": "rack-curve-unavailable"}
  point = table.invert_increasing_output("load_fraction", "total_power_kw", power_kw, {"tcs_supply_c": supply_c})
  if point["status"] == "indeterminate":
    reason = point["reason"]
    point["reason"] = {"output-outside-table": "power-outside-table", "ambiguous-output-inverse": "ambiguous-power-inverse",
                       "fixed-coordinate-outside-table": "tcs-outside-table"}.get(reason, reason)
    if "range" in point:
      point["power_range_kw"] = point.pop("range")
  return point


def _tray_connections(model: PdkModule) -> dict:
  """统计具体供回液配对，记录每一条端点，避免把歧管的可装口数当成已接支路。"""
  component = _component(model)
  connections = component.get("connections", [])
  supply = Counter(
    (c["from"].split(".")[0], c["to"].split(".")[0])
    for c in connections
    if c["from"].endswith(".branch_supply") and c["to"].endswith(".bmqc_supply")
  )
  returns = Counter(
    (c["to"].split(".")[0], c["from"].split(".")[0])
    for c in connections
    if c["from"].endswith(".bmqc_return") and c["to"].endswith(".branch_return")
  )
  groups = defaultdict(list)
  for manifold, tray in sorted(supply & returns):
    groups[manifold].append(tray)
  return {
    "paired": dict(groups),
    "count": sum(len(v) for v in groups.values()),
    "complete_pairs": bool(supply)
    and supply == returns
    and all(n == 1 for n in supply.values())
    and len({item[1] for item in supply}) == len(supply),
  }


def _connections(models: dict[str, PdkModule], trial: dict) -> dict:
  def port(ref: str) -> dict:
    role, name = ref.split(".")
    return _component(models[role])["ports"].get(name, {})

  result = {}
  for name, edges in trial.items():
    output = []
    for src, dst in edges:
      a, b = port(src), port(dst)
      reason = None
      if not a or not b:
        reason = "missing-port"
      elif a["kind"] != b["kind"]:
        reason = "port-kind-transition-unproven"
      elif a["direction"] not in ("out", "inout") or b["direction"] not in ("in", "inout"):
        reason = "direction-conflict"
      output.append(
        {
          "from": src,
          "to": dst,
          "kinds": [a.get("kind"), b.get("kind")],
          "reason": reason,
          "type_match": reason is None,
        }
      )
    result[name] = output
  return result


def _support_trial(design: dict, trial: dict, models: dict[str, PdkModule]) -> dict:
  """映射到 TCS 的一段实长。计算满液和连接件的已知重力项，不借用 FWS 管道的单位质量。"""
  (segment,) = [s for s in design["pipe_segments_3d"] if s["id"] == trial["segment_id"]]
  network = design["hydraulic_network"]
  (pipe,) = [p for p in network["pipes"] if p["id"] == trial["network_pipe_id"]]
  positions = trial["support_fractions"]
  if (
    len(positions) < 2
    or positions[0] != 0
    or positions[-1] != 1
    or any(type(x) not in (int, float) or not math.isfinite(x) for x in positions)
    or any(b <= a for a, b in zip(positions, positions[1:]))
  ):
    raise ValueError("support_fractions must increase strictly between 0 and 1 including both ends")
  a, b = segment["p0_m"], segment["p1_m"]
  if len(a) != 3 or len(b) != 3 or a[2] != b[2]:
    raise ValueError("support trial requires a horizontal 3D segment")
  length = _positive(math.dist(a, b), "length")
  bore = _positive(pipe["diameter_mm"], "diameter_mm") / 1000
  rho = _positive(network["fluid"]["density_kg_m3"], "density_kg_m3")
  volume = math.pi * (bore / 2) ** 2 * length
  water = volume * rho
  gravity = 9.80665
  masses = {
    name: _positive(models[name].simulation["tiers"]["L0_planning"]["metrics"]["unit_mass_kg"], name)
    for name in ("hanger", "rod", "anchor")
  }
  reactions = []
  for i, x in enumerate(positions):
    left, right = positions[max(0, i - 1)], positions[min(i + 1, len(positions) - 1)]
    fluid = water * (right - left) * 0.5
    rod_load = ((fluid + masses["hanger"]) / 2 + masses["rod"]) * gravity
    reactions.append(
      {
        "id": f"{segment['id']}-H{i + 1}",
        "station_m": x * length,
        "position_m": [start + x * (end - start) for start, end in zip(a, b, strict=True)],
        "fluid_reaction_n": fluid * gravity,
        "per_rod_top_n": rod_load,
        "per_anchor_to_host_n": rod_load + masses["anchor"] * gravity,
      }
    )
  total_mass = water + len(positions) * (masses["hanger"] + 2 * (masses["rod"] + masses["anchor"]))
  return {
    "segment_id": segment["id"],
    "network_pipe_id": pipe["id"],
    "modeled_length_m": length,
    "unmapped_network_length_m": pipe["length_m"] - length,
    "bore_m": bore,
    "radial_space_outside_bore_mm": (segment["outer_radius_m"] - bore / 2) * 1000,
    "fluid_volume_m3": volume,
    "fluid_mass_kg": water,
    "support_reactions": reactions,
    "max_span_m": max(y - x for x, y in zip(positions, positions[1:])) * length,
    "max_rod_load_lower_bound_n": max(item["per_rod_top_n"] for item in reactions),
    "known_gravity_n": total_mass * gravity,
    "force_residual_n": sum(2 * r["per_anchor_to_host_n"] for r in reactions) - total_mass * gravity,
    "fluid_moment_residual_nm": sum(r["station_m"] * r["fluid_reaction_n"] for r in reactions)
    - water * gravity * length / 2,
    "gravity_m_s2": gravity,
    "distributed_dp_pa_per_darcy_f_per_m3s_squared": 8 * rho * length / (math.pi**2 * bore**5),
    "exclusions": ["pipe-dry-mass", "insulation", "fittings", "lateral-actions", "anchor-group-and-host-resistance"],
  }


def _parameters(model: PdkModule) -> list[dict]:
  """仅记录有单位的物理量。曲线的不确定度不能套给额定值或装配公差。"""
  entries = []
  spec = model.specification or {}
  sim = model.simulation or {}
  units = {
    "_kg": "kg",
    "_kw": "kW",
    "_w": "W",
    "_mm": "mm",
    "_mm2": "mm²",
    "_kva": "kVA",
    "_kpa": "kPa",
    "_kn": "kN",
    "_lpm": "L/min",
    "_m": "m",
    "_v": "V",
    "_a": "A",
    "_kv": "kV",
    "_k": "K",
    "_w_mk": "W/(m K)",
    "_mohm_per_m": "mΩ/m",
    "_bar": "bar",
    "_k_per_kw": "K/kW",
    "_ratio": "1",
    "_fraction": "1",
    "_count": "count",
  }

  def add(prefix: str, raw: dict, source: str, state: str, condition: str | None) -> None:
    for key, value in raw.items():
      unit = next(
        (u for suffix, u in sorted(units.items(), key=lambda pair: -len(pair[0])) if key.endswith(suffix)), None
      )
      if unit and (type(value) in (int, float) or isinstance(value, list)):
        entries.append(
          {
            "path": f"{prefix}/{key}",
            "value": value,
            "unit": unit,
            "source": source,
            "version": model.version,
            "state": state,
            "conditions": condition,
            "uncertainty_pct": None,
            "manufacturing_tolerance": None,
          }
        )

  for prefix, values in (("specification#", spec), ("specification#/properties", spec.get("properties", {}))):
    add(prefix, values, spec.get("basis"), spec.get("state"), spec.get("limitations"))
  if model.liberty:
    add(
      "liberty#/operating_envelope",
      model.liberty.operating_envelope,
      model.liberty.source,
      model.liberty.state,
      model.liberty.limitations,
    )
  if sim:
    tier = sim.get("tiers", {}).get("L0_planning", {})
    source = next(a["source"] for a in model.manifest["assets"].values() if a["kind"] == "simulation")
    for key in ("electrical", "thermal_params"):
      add(f"simulation#/{key}", sim.get(key, {}), source, tier.get("evidence_state"), spec.get("limitations"))
    add(
      "simulation#/tiers/L0_planning/metrics",
      tier.get("metrics", {}),
      source,
      tier.get("evidence_state"),
      spec.get("limitations"),
    )
    for i, item in enumerate(sim.get("ancillaries", [])):
      add(
        f"simulation#/ancillaries/{i}/physical_params",
        item.get("physical_params", {}),
        source,
        tier.get("evidence_state"),
        item.get("role"),
      )
  return entries


def _ac_trial(models: dict[str, PdkModule], trial: dict, rack_kw: float, pump_kw: float) -> dict:
  """取 UPS 铭牌电压及 PF 做单列容量筛查。仅以端口间距计算三相铜耗下界。"""
  n = trial["series_busbar_modules"]
  if type(n) is not int or n < 1:
    raise ValueError("series_busbar_modules must be a positive integer")
  ups = models["ups"].liberty
  bar = models["ac_busbar"]
  ports = bar.specification["interfaces"]
  length = n * math.dist(ports["line_in"]["position_m"], ports["line_out"]["position_m"])
  resistance = length * _positive(bar.simulation["electrical"]["r_mohm_per_m"], "r_mohm_per_m") / 1000
  voltage = ups.operating_envelope["nominal_voltage_v"]
  pf = ups.operating_envelope["power_factor"]
  output = rack_kw + pump_kw
  current = 1000 * output / (math.sqrt(3) * voltage * pf)
  thermal_kw = 3 * current**2 * resistance / 1000
  ups_out = output + thermal_kw
  point = ups.evaluate({"load_fraction": ups_out / ups.operating_envelope["rated_kw"]})
  result = {
    "basis": trial["basis"],
    "series_busbar_modules": n,
    "busbar_total_mass_kg": n * bar.specification["mass_kg"],
    "busbar_minimum_conductor_length_m": length,
    "per_phase_minimum_r_ohm": resistance,
    "rack_kw": rack_kw,
    "dual_pump_limit_kw": pump_kw,
    "line_current_a": current,
    "line_voltage_v": voltage,
    "power_factor": pf,
    "busbar_loss_kw": thermal_kw,
    "ups_output_kw": ups_out,
    "ups_point": point.as_dict(),
  }
  if point.status != "indeterminate":
    ups_in = ups_out / point.value("efficiency")
    result["ups_input_kw"] = ups_in
    result["ups_loss_kw"] = ups_in - ups_out
    result["residual_kw"] = ups_in - result["ups_loss_kw"] - thermal_kw - pump_kw - rack_kw
  return result


def _evaluate(design: dict, models: dict[str, PdkModule], assembly: dict, result: dict) -> None:
  checks = result["checks"]

  def check(rule: str, target: str, status: str, reason: str, **values) -> None:
    checks.append({"rule": rule, "target": target, "status": status, "reason": reason, **values})

  def limit(rule: str, target: str, actual: float, upper: float, unit: str, reason: str) -> None:
    check(
      rule,
      target,
      "fail" if actual > upper else "pass",
      reason,
      actual=actual,
      limit=upper,
      unit=unit,
      margin=upper - actual,
    )

  racks = design["racks"]
  places = {p["id"]: p for p in design["placements"]}
  site = design["site_conditions"]
  (source,) = design["electrical_network"]["sources"]
  (feeder,) = design["electrical_network"]["branches"]
  (load,) = design["electrical_network"]["loads"]
  if source["bus_id"] != feeder["from_bus"] or feeder["to_bus"] != load["bus_id"] or feeder.get("open"):
    check("ROW-FEEDER", feeder["id"], "fail", "interrupted-or-reversed-dc-path")
  power = sum(_positive(r["power_kw"], "rack power") for r in racks)
  heat = sum(r["power_kw"] * r["liquid_cooling_fraction"] for r in racks)
  difference = load["p_kw"] - power
  result["balance"] = {
    "rack_it_kw": power,
    "liquid_kw": heat,
    "air_kw": power - heat,
    "feeder_kw": load["p_kw"],
    "unallocated_kw": difference,
    "power_boundary": "Unallocated includes any conversion losses or other loads. No inferred multiplier.",
  }
  check(
    "ROW-ALLOCATION",
    load["id"],
    "indeterminate" if difference >= 0 else "fail",
    "missing-load-ledger-and-conversion-losses",
    unallocated_kw=difference,
  )
  check(
    "ROW-REDUNDANCY",
    feeder["id"],
    "indeterminate",
    "single-feeder-and-unverified-backup",
    required=design["power_redundancy"],
    cdu_required=design["cdu_redundancy"],
  )
  result["paths"] = {
    "dc": [source["id"], source["bus_id"], feeder["id"], load["bus_id"], load["id"]],
    "trials": _connections(models, assembly["trial_connections"]),
  }
  for group in ("ac", "pump_control", "primary", "secondary", "support"):
    if not result["paths"]["trials"].get(group):
      check("ROW-PATH", group, "indeterminate", "missing-trial-connections")
  check("ROW-CONVERSION", load["id"], "indeterminate", "missing-dc-to-ac-and-auxiliary-distribution")
  for group, edges in result["paths"]["trials"].items():
    for edge in edges:
      if edge["reason"]:
        check("ROW-PORT", f"{group}/{edge['from']}->{edge['to']}", "indeterminate", edge["reason"])
  check("ROW-ISOLATION", "secondary", "indeterminate", "unqualified-valves-reducers-and-return-fittings")
  check("ROW-REJECTION", "rejector", "indeterminate", "missing-ambient-fan-command-and-fws-pump-operating-point")
  rack_model = models["rack"]
  tray_map = _tray_connections(rack_model)
  result["paths"]["internal"] = tray_map
  man_count = models["manifold"].specification["properties"]["branch_count"]
  for manifold, consumers in tray_map["paired"].items():
    limit("ROW-MANIFOLD-CAPACITY", manifold, len(consumers), man_count, "count", "paired-consumers-per-manifold")
  if not tray_map["complete_pairs"]:
    check("ROW-PAIR", "rack", "indeterminate", "missing-or-duplicate-internal-connection")
  for alias, role in (("OcpManifold", "manifold"), ("OcpPowerShelf", "shelf")):
    ref = models[role].module_dir
    expected = f"@{ref.parents[3].name}/library/modules/{ref.name}/{models[role].entry}"
    if rack_model.sdl.get("imports", {}).get(alias) != expected:
      check("ROW-INTERNAL-MODEL", role, "indeterminate", "trial-does-not-match-rack-sdl-import")
  result["paths"]["rack_terminals"] = {}
  pipes = design["hydraulic_network"]["pipes"]
  result["selection"] = {}
  used = set()
  for rack in racks:
    rid = rack["id"]
    terminal = [p for p in pipes if p["id"] == rack.get("hydraulic_pipe_id")]
    if len(terminal) != 1:
      check("ROW-PIPE", rid, "indeterminate", "missing-or-duplicate-rack-pipe")
    else:
      pipe = terminal[0]
      result["paths"]["rack_terminals"][rid] = {
        "branch": [pipe["from_node"], pipe["id"], pipe["to_node"]],
        "declared_liquid_kw": rack["power_kw"] * rack["liquid_cooling_fraction"],
        "declared_air_kw": rack["power_kw"] * (1 - rack["liquid_cooling_fraction"]),
        "placement_id": rack.get("placement_id"),
      }
      if pipe.get("closed"):
        check("ROW-PIPE", rid, "fail", "rack-pipe-closed")
    e = rack_model.liberty.operating_envelope
    kw = rack["power_kw"]
    limit("ROW-CONTINUOUS", rid, kw, e["nominal_rack_power_kw"], "kW", "continuous-design-vs-reference-nominal")
    if "peak_edpp_power_kw" in e:
      limit("ROW-PEAK", rid, kw, e["peak_edpp_power_kw"], "kW", "peak-is-not-continuous-capacity")
    limit(
      "ROW-COLDPLATE",
      rid,
      rack["package_heat_w"],
      models["coldplate"].simulation["thermal_params"]["rated_q_w"],
      "W",
      "trial-one-package-per-plate",
    )
    if rack.get("coupler_family") != models["coupler"].specification["properties"]["coupler_family"]:
      check("ROW-COUPLER", rid, "indeterminate", "missing-or-unmatched-coupler")
    check(
      "ROW-BRANCH-MAP",
      rid,
      "indeterminate",
      "missing-flow-split-and-physical-branch-mapping",
      modeled=rack.get("branch_count"),
      paired_consumers=tray_map["count"],
    )
    place_id = rack.get("placement_id")
    place = places.get(place_id)
    if not place or place.get("category") != "rack" or place_id in used:
      check("ROW-PLACEMENT", rid, "indeterminate", "missing-or-duplicate-rack-placement")
      place = None
    used.add(place_id)
    options = result["selection"][rid] = {}
    for role in ("rack", "alternative"):
      cand = models[role]
      point = _rack_point(cand, kw, site["tcs_supply_c"])
      bounds = cand.specification["envelope_m"]
      margins = [x - y for x, y in zip(place["size_m"], bounds, strict=True)] if place else None
      options[role] = {
        "power_point": point,
        "fit_margin_m": margins,
        "model": cand.specification["model_number"],
        "state": "trial-only",
      }
      if point["status"] == "indeterminate" and role == "rack":
        check("ROW-CURVE", rid, "indeterminate", point["reason"])
      if margins and min(margins) < 0:
        if role == "rack":
          check("ROW-FIT", rid, "fail", "placement-smaller-than-equipment", margins_m=margins)
        options[role]["state"] = "rejected-envelope"
      if point.get("outputs"):
        q = point["outputs"]["liquid_heat_kw"]["value"]
        options[role]["liquid_load_shift_kw"] = q - kw * rack["liquid_cooling_fraction"]
        options[role]["heat_balance_residual_kw"] = q + point["outputs"]["air_heat_kw"]["value"] - kw
    if place:
      result["geometry"][rid] = _placed_ports(place, rack_model, "rack")
  cdu_id = assembly["cdu_placement_id"]
  if cdu_id not in places or places[cdu_id]["category"] != "cdu":
    check("ROW-PLACEMENT", cdu_id, "indeterminate", "missing-cdu-placement")
  else:
    geo = _placed_ports(places[cdu_id], models["cdu"], "cdu")
    result["geometry"][cdu_id] = geo
    if min(geo["fit_margin_m"]) < 0:
      check("ROW-FIT", cdu_id, "fail", "placement-smaller-than-equipment", margins_m=geo["fit_margin_m"])
  cdu = models["cdu"].liberty
  if cdu.axis_names != ("load_fraction", "fws_supply_c"):
    raise ValueError("unsupported CDU curve axes")
  ceiling = cdu.operating_envelope["dual_pump_max_kw"]
  ac = result["ac_trial"] = _ac_trial(models, assembly["ac_trial"], power, ceiling)
  limit(
    "ROW-UPS-OUTPUT",
    "ups",
    ac["ups_output_kw"],
    models["ups"].liberty.operating_envelope["rated_kw"],
    "kW",
    "row-only-capacity-screen",
  )
  limit(
    "ROW-AC-BUSBAR",
    "ac_busbar",
    ac["line_current_a"],
    models["ac_busbar"].simulation["electrical"]["rated_a"],
    "A",
    "row-only-current-screen",
  )
  if ac["ups_point"]["status"] == "indeterminate":
    check("ROW-UPS-CURVE", "ups", "indeterminate", ac["ups_point"]["reason"])
  else:
    limit(
      "ROW-TRANSFORMER",
      "transformer",
      ac["ups_input_kw"],
      models["transformer"].liberty.operating_envelope["rated_kva"],
      "kVA",
      "row-only-minimum-apparent-power-at-unity-pf",
    )
    limit(
      "ROW-AC-BREAKER",
      "breaker",
      ac["ups_input_kw"] * 1000 / (math.sqrt(3) * ac["line_voltage_v"]),
      models["breaker"].specification["properties"]["rated_a"],
      "A",
      "upstream-minimum-current-at-unity-pf",
    )
  check("ROW-AC-TRIAL", "ups", "indeterminate", "unverified-ratings-at-site-battery-protection-and-control-loads")
  demand = cdu.evaluate(
    {"load_fraction": heat / cdu.operating_envelope["rated_capacity_kw"], "fws_supply_c": site["fws_supply_c"]}
  )
  conflicts = []
  for load_fraction in cdu.axes[0].values:
    for fws in cdu.axes[1].values:
      cell = cdu.evaluate({"load_fraction": load_fraction, "fws_supply_c": fws})
      if cell.value("pump_power_kw") > ceiling:
        conflicts.append({**cell.inputs, "pump_power_kw": cell.value("pump_power_kw")})
  result["cdu"] = {
    "point": demand.as_dict(),
    "conflicting_cells": conflicts,
    "dual_pump_max_kw": ceiling,
    "load_fraction_basis": "Only rack liquid kW / rated capacity. Hydraulic point not established.",
  }
  if conflicts:
    check("ROW-CDU-TABLE", cdu_id, "indeterminate", "dual-pump-table-above-rating", excluded_cells=conflicts)
  if demand.status == "indeterminate":
    check("ROW-CDU-POINT", cdu_id, "indeterminate", demand.reason)
  else:
    pump = demand.outputs["pump_power_kw"]
    check(
      "ROW-CDU-POINT",
      cdu_id,
      "fail" if pump["value"] > ceiling else "indeterminate" if pump["upper"] > ceiling else "pass",
      "dual-pump-envelope-with-curve-uncertainty",
      pump_power_kw=pump,
      max_kw=ceiling,
    )
  hist = assembly["historical_tim_comparison"]
  (tim,) = [a for a in models["coldplate"].simulation["ancillaries"] if a["role"] == "thermal-interface"]

  def area_r(props: dict) -> float:
    return _positive(props["thickness_mm"], "thickness") * 1e-3 / _positive(props["k_w_mk"], "conductivity")

  r = area_r(tim["physical_params"])
  result["tim"] = {
    "material": tim["material"],
    "area_resistance_m2_k_w": r,
    "historical_area_resistance_m2_k_w": area_r(hist),
    "ratio": r / area_r(hist),
    "historical_source": hist["source"],
  }
  check("ROW-TIM", "coldplate", "indeterminate", "missing-batch-compression-contact-and-area")
  result["geometry"]["support"] = support = _support_trial(design, assembly["support_trial"], models)
  if abs(support["unmapped_network_length_m"]) > 1e-9:
    check(
      "ROW-ROUTE",
      support["segment_id"],
      "indeterminate",
      "unmapped-network-length",
      delta_m=support["unmapped_network_length_m"],
    )
  if support["radial_space_outside_bore_mm"] <= 0:
    check("ROW-BORE", support["segment_id"], "fail", "no-radial-space-for-pipe-wall")
  check(
    "ROW-STRUCTURE",
    support["segment_id"],
    "indeterminate",
    "partial-gravity-and-unverified-capacity",
    exclusions=support["exclusions"],
  )
  if abs(support["force_residual_n"]) > 1e-7 or abs(support["fluid_moment_residual_nm"]) > 1e-7:
    check("ROW-EQUILIBRIUM", support["segment_id"], "error", "force-or-moment-residual")
  count = len(support["support_reactions"])
  quantities = {
    "valve": sum(1 for p in design["hydraulic_network"]["pipes"] if p.get("valve", {}).get("family") == "valve"),
    "rack": len(racks),
    "cdu": 1,
    "ac_busbar": ac["series_busbar_modules"],
    "transformer": 1,
    "breaker": 1,
    "ups": 1,
    "hanger": count,
    "rod": 2 * count,
    "anchor": 2 * count,
    "manifold": len(tray_map["paired"]) * len(racks),
    "coupler": 2 * tray_map["count"] * len(racks),
    "shelf": sum(i["component"] == "OcpPowerShelf" for i in _component(rack_model)["instances"].values()) * len(racks),
  }
  water = {endpoint.split(".")[0] for side in ("primary", "secondary") for pair in assembly["trial_connections"][side]
           for endpoint in pair}
  for role, model in models.items():
    if role == "alternative":
      continue
    qty = quantities.get(role)
    result["bom"].append(
      {
        "role": role,
        "ref": result["sources"][role]["ref"],
        "name": model.name,
        "quantity": qty,
        "unit": "count",
        "materials": _materials(model),
        **({"wetted_source": wetted_source(model, result["sources"][role]["ref"])} if role in water else {}),
        "basis": "synthetic-hydraulic-trial"
        if role == "valve"
        else "design"
        if role in ("rack", "cdu")
        else "row-ac-trial"
        if role in ("ac_busbar", "transformer", "breaker", "ups")
        else "support-trial"
        if role in ("hanger", "rod", "anchor")
        else "included-in-rack-reference"
        if qty is not None
        else "unsized-trial",
      }
    )
  result["bom"].append(
    {
      "role": "tcs-straight",
      "id": support["segment_id"],
      "quantity": support["modeled_length_m"],
      "unit": "m",
      "basis": "modeled-portion-only",
    }
  )
  result["bom"].extend(
    {
      "role": item["role"],
      "parent": role,
      "name": item["name"],
      "material": item["material"],
      "quantity": None,
      "basis": "component-ancillary",
    }
    for role, model in models.items()
    for item in (model.simulation or {}).get("ancillaries", [])
  )


def _placed_ports(place: dict, model: PdkModule, role: str) -> dict:
  spec = model.specification
  return {
    "placement_id": place["id"],
    "role": role,
    "origin_m": place["origin_m"],
    "envelope_m": spec["envelope_m"],
    "mass_kg": spec.get("mass_kg"),
    "operating_mass_kg": spec.get("operating_mass_kg"),
    "fit_margin_m": [a - b for a, b in zip(place["size_m"], spec["envelope_m"], strict=True)],
    "service_requirements_m": spec.get("clearances_m"),
    "ports": {
      name: {
        "position_m": [a + b for a, b in zip(place["origin_m"], port["position_m"], strict=True)],
        "normal": port["normal"],
        "spec": port.get("spec"),
      }
      for name, port in spec["interfaces"].items()
    },
  }


def assess_assembly(design: dict, roots: dict[str, Path], assembly: dict) -> dict:
  """仅使用调用方从当前工程锁验证的 roots。静态 inventory 不进入判定。"""
  from texsys.locked_assets import locked_module
  from texsys.project import ProjectError

  result = {
    "schema_version": 1,
    "kind": "aidc-row-assembly",
    "scope": assembly.get("scope"),
    "checks": [],
    "paths": {},
    "bom": [],
    "geometry": {},
    "sources": {},
    "parameters": {},
  }
  try:
    if assembly.get("schema_version") != 1:
      raise ValueError("unsupported assembly schema")
    refs = {**assembly["families"], **{role: design["pdk_refs"][role] for role in ("rack", "cdu")}}
    if "valve" in design.get("pdk_refs", {}):
      refs["valve"] = design["pdk_refs"]["valve"]
    models = {}
    for role, ref in sorted(refs.items()):
      model = load_pdk_module(locked_module(roots, ref))
      models[role] = model
      result["sources"][role] = {"ref": ref, "version": model.version, "digests": model.digests}
      result["parameters"][role] = _parameters(model)
    if issues := native_geometry_issues(design, ("placements", "pipe_segments_3d")):
      result["checks"].extend(issues)
    else:
      _evaluate(design, models, assembly, result)
  except (ProjectError, OSError) as exc:
    result["checks"].append({"rule": "ROW-LOCK", "target": "pdk", "status": "error", "reason": str(exc)})
  except (KeyError, TypeError, ValueError, AttributeError, IndexError, ZeroDivisionError) as exc:
    result["checks"].append({"rule": "ROW-INPUT", "target": "assembly", "status": "indeterminate", "reason": str(exc)})
  statuses = {item["status"] for item in result["checks"]}
  result["status"] = next((s for s in ("error", "fail", "indeterminate", "pass") if s in statuses), "indeterminate")
  result["input_digest"] = canonical_digest(
    {
      "assembly": assembly,
      "design": design,
      "sources": result["sources"],
      "implementation": file_digest(Path(__file__)),
    }
  )
  return result


def main() -> int:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--output", type=Path, required=True)
  args = parser.parse_args()
  report = inventory(Path(__file__).resolve().parents[1] / "packages")
  args.output.parent.mkdir(exist_ok=True, parents=True)
  with args.output.open("x", encoding="utf-8") as stream:
    json.dump(report, stream, indent=2, ensure_ascii=False, allow_nan=False)
    stream.write("\n")
  return 2 if report["summary"]["errors"] or not report["modules"] else 0


if __name__ == "__main__":
  raise SystemExit(main())
