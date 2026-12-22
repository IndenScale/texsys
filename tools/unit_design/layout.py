"""由同一组机位和柜顶接口投影设备、管段、支点、计量和静载试算。"""

from itertools import combinations, pairwise
from math import ceil, dist, fsum, pi

from texsys.evidence import finite_scalar


def positive(x):
  if not finite_scalar(x) or x <= 0:
    raise ValueError(f"参数必须为正有限值 {x!r}")
  return x


def _overlap(a, b, gap):
  return all(
    x < y + dy + gap - 1e-9 and y < x + dx + gap - 1e-9
    for x, y, dx, dy in zip(a["at"], b["at"], a["size"], b["size"], strict=True)
  )


def bodies(parent, cfg, catalog):
  rack, ups, cdu = catalog["rack"], catalog["ups"], catalog["cdu"]
  dims = rack["dimensions"]
  contents = rack["contents"]
  mech = cfg["placement"]
  known = dims["frame_kg"] + fsum(dims[k + "_kg"] * contents[k] for k in ("compute", "nvlink", "tor"))
  limit = positive(parent["site_conditions"]["floor_load_kpa"])
  positions = cfg["positions"]
  units = {r["id"]: "rack" for r in parent["racks"]} | {
    "XDU-01": "cdu",
    "XDU-02": "cdu",
    "UPS-A": "ups",
    "UPS-B": "ups",
  }
  if {k: v["role"] for k, v in positions.items()} != units:
    raise ValueError("两柜、两套 CDU 与双列 UPS 的位号或数量不一致")
  objects = {}
  floor = {}
  failures = []
  pad = mech["plinth_m"]
  w, d, h = (positive(t) for t in pad)
  for key, kind in sorted(units.items()):
    x, y = positions[key]["xy_m"]
    z = 0.0
    if kind == "rack":
      model = rack["cto"]["id"]
      sizes = dims
      kg = positive(mech["rack_combined_mass_allowance_kg"])
      if kg < known:
        raise ValueError("假设整柜质量小于已知部件合计")
    elif kind == "ups":
      model, sizes, kg = ups["rated"]["model"], ups["dimensions"], ups["dimensions"]["mass_kg"]
    else:
      model, sizes, kg = cdu["rating"]["model"], cdu["rating"], cdu["rating"]["operating_kg"]
    a, c, b = [v / 1000 for v in sizes["whd_mm"]]
    area = a * b
    design_mass = kg
    if kind == "rack":
      if w < a or d < b:
        failures.append(f"base:{key}")
      z = h
      area = w * d
      design_mass += positive(mech["plinth_mass_kg"])
      objects[key + "/base"] = {
        "role": "base",
        "model": "分载底座试配",
        "at": [x + (a - w) / 2, y + (b - d) / 2, 0],
        "size": pad,
        "kg": mech["plinth_mass_kg"],
      }
    objects[key] = {"role": kind, "model": model, "at": [x, y, z], "size": [a, b, c], "kg": kg}
    stress = design_mass * 9.80665 / area / 1000
    floor[key] = {
      "assumed_uniform_kpa": stress,
      "mass_kg": design_mass,
      "area_m2": area,
      "known_subtotal_kg": known if kind == "rack" else kg,
      "margin_kpa": limit - stress,
      "unspread_kpa": kg * 9.80665 / (a * b * 1000),
      "reaction_verification": None,
    }
    if stress > limit:
      failures.append(f"floor:{key}")
  for col in parent["obstacles"]:
    objects[col["id"]] = {"role": "column", "model": col["kind"], "at": col["origin_m"], "size": col["size_m"]}
  gap = positive(parent["min_3d_clearance_m"])
  width, depth = map(positive, mech["room_xy_m"])
  for name, obj in objects.items():
    x, y, z = obj["at"]
    a, b, c = obj["size"]
    if not all(finite_scalar(v) for v in (x, y, z)) or min(x, y, z) < 0 or x + a > width or y + b > depth:
      failures.append("boundary:" + name)
    if name not in units:
      continue
    front, rear = positive(mech["front_m"]), positive(mech["rear_m"])
    if y < front or y + b + rear > depth:
      failures.append("access:" + name)
    envelope = {"at": [x, y - front, z], "size": [a, b + front + rear, c]}
    for other, body in objects.items():
      if other not in (name, name + "/base") and _overlap(envelope, body, 0):
        failures.append(f"access:{name}:{other}")
  for (i, a), (j, b) in combinations(objects.items(), 2):
    if i == j + "/base" or j == i + "/base":
      continue
    if _overlap(a, b, gap):
      failures.append(f"clash:{i}:{j}")
  return objects, floor, failures


def route(parent, cfg, catalog):
  objects, floor, failures = bodies(parent, cfg, catalog)
  water = cfg["water"]
  gap = parent["min_3d_clearance_m"]
  pairs = water["pairs"]
  if type(pairs) is not int or pairs not in (1, 2) or 2 * pairs > catalog["rack"]["connections"]["pictured_ends"]:
    raise ValueError("候选接头组数与机柜不符")
  taps = {}
  for name, body in sorted(objects.items()):
    kind = body["role"]
    if kind not in ("rack", "cdu"):
      continue
    x, y, z = body["at"]
    w, d, h = body["size"]
    count = 1 if kind == "cdu" else pairs
    for i in range(count):
      xp = x + w / 2 + (i - (count - 1) / 2) * positive(water["tap_pitch_m"])
      if not x < xp < x + w:
        raise ValueError("接口越出柜顶")
      point = name if kind == "cdu" else f"{name}/L{i + 1}"
      taps[point] = {"asset": name, "kind": kind, "x": xp, "top": z + h}
  level = positive(water["header_z_m"])
  slots = sorted(taps, key=lambda k: taps[k]["x"])
  pipes = {}
  supports = {}
  nodes = {}

  def pipe(tag, leg, group, start, stop):
    spec = water["pipe"][group]
    od = positive(spec["od_mm"]) * 0.001
    bore = positive(od - 2 * positive(spec["wall_mm"]) * 0.001)
    a, b = nodes[start]["point"], nodes[stop]["point"]
    length = positive(dist(a, b))
    metal = pi / 4 * (od**2 - bore**2) * length * positive(water["metal_density_kg_m3"])
    volume = pi / 4 * bore**2 * length
    wet = metal + volume * parent["hydraulic_network"]["fluid"]["density_kg_m3"]
    pipes[tag] = {
      "role": group,
      "leg": leg,
      "nodes": [start, stop],
      "points_m": [a, b],
      "length_m": length,
      "hydraulic_section": {"inside_m": bore, "outside_m": od, "insulation_m": 0.0},
      "material": spec["material"],
      "sdl_links": [start, stop],
      "minor_k": positive(spec["k"]),
      "dry_kg": metal,
      "litres": volume * 1000,
      "wet_kg": wet,
    }
    if group == "header":
      count = ceil(length / positive(water["bearing_spacing_m"]))
      for idx in range(count):
        center = [u + (v - u) * (idx + 0.5) / count for u, v in zip(a, b, strict=True)]
        load = wet * 9.80665 / count + positive(water["support_hardware_n"])
        margin = min(positive(water["hanger_rating_n"]) - load, 2 * positive(water["anchor_rating_n"]) - load)
        sid = tag + f"/H{idx + 1}"
        supports[sid] = {
          "parent": tag,
          "position_m": center,
          "tributary_m": length / count,
          "weight_n": load,
          "reaction_per_rod_n": load / 2,
          "pair_margin_n": margin,
        }
        if margin < 0:
          failures.append("hanger:" + sid)

  for leg in ("supply", "return"):
    y0 = objects[slots[0].split("/")[0]]["at"][1]
    line_y = y0 + positive(water["offsets_y_m"][leg])
    for point in slots:
      t = taps[point]
      body = objects[t["asset"]]
      y = body["at"][1]
      if not y < line_y < y + body["size"][1]:
        raise ValueError("直连接管的柜顶接口与主管不对位")
      if t["top"] + positive(cfg["placement"]["top_m"]) > level:
        failures.append("top:" + point)
      node = f"{leg}/{point}"
      nodes[node] = {"point": [t["x"], line_y, level], "owner": None}
      nodes[node + "/top"] = {"point": [t["x"], line_y, t["top"]], "owner": t["asset"]}
      pipe(node + "/drop", leg, "rack" if t["kind"] == "rack" else "unit", node, node + "/top")
    for i, (a, b) in enumerate(pairwise(slots)):
      if taps[b]["x"] - taps[a]["x"] < water["pipe"]["header"]["od_mm"] * 0.001 + gap:
        failures.append("tap-spacing:" + a)
      pipe(f"{leg}/H{i + 1:02d}", leg, "header", leg + "/" + a, leg + "/" + b)
  if (
    abs(water["offsets_y_m"]["supply"] - water["offsets_y_m"]["return"])
    < gap + water["pipe"]["header"]["od_mm"] * 0.001
  ):
    failures.append("leg-spacing")
  for tag, seg in pipes.items():
    a, b = seg["points_m"]
    radius = seg["hydraulic_section"]["outside_m"] / 2
    bbox = {
      "at": [min(u, v) - radius for u, v in zip(a, b, strict=True)],
      "size": [abs(u - v) + 2 * radius for u, v in zip(a, b, strict=True)],
    }
    for key, obj in objects.items():
      if key != nodes[seg["nodes"][1]]["owner"] and _overlap(bbox, obj, gap):
        failures.append(f"pipe:{tag}:{key}")
  return {
    "objects": objects,
    "floor": floor,
    "pipes": pipes,
    "nodes": nodes,
    "taps": taps,
    "order": slots,
    "supports": supports,
    "failures": sorted(set(failures)),
    "state": "assumed",
    "limits": "柜顶接口及管材为试配。仅按主管分摊直管自重和充液重，未验证阀件集中力、立管支承、框架、锚固基材、抗震和楼板局部反力。",
  }
