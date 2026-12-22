"""把轴线拆为净直管和阀件占位。另列支吊架试配件及单柜直出时的扫掠体。"""

from itertools import combinations
from math import dist, isclose, fsum
from .layout import _overlap, positive


def exits(layout, cfg):
  door = cfg["placement"]["rack_exit"]
  if door["wall"] != "y=0":
    raise ValueError("只支持柜前直出")
  start, end = door["opening_x_m"]
  if not 0 <= start < end <= cfg["placement"]["room_xy_m"][0]:
    raise ValueError("门洞范围无效")
  side = positive(door["side_m"])
  offset = positive(door["destination_offset_m"])
  lift = positive(door["carry_lift_m"])
  result = {}
  for key, rack in layout["objects"].items():
    if rack["role"] != "rack":
      continue
    x, y, z = rack["at"]
    w, d, h = rack["size"]
    if offset < d:
      raise ValueError("机柜未完全离开门洞")
    sweep = {"at": [x - side, -offset, z + lift], "size": [w + 2 * side, y + d + offset, h]}
    margins = [x - side - start, end - x - w - side, positive(door["clear_height_m"]) - z - lift - h]
    clashes = [other for other, obj in layout["objects"].items() if other != key and _overlap(sweep, obj, 0)]
    for pipe, item in layout["pipes"].items():
      if (
        item["role"] == "header"
        and sweep["at"][2] + h > item["points_m"][0][2] - item["hydraulic_section"]["outside_m"] / 2
      ):
        clashes.append(pipe)
    result[key] = {
      "status": "fail" if min(margins) < 0 or clashes else "pass",
      "margins_m": margins,
      "obstructions": clashes,
      "sweep": sweep,
      "precondition": "假定本柜水电落管和软接已拆，提升后沿负 Y 直行。门洞、吊装、地坪和门外通道未现场验证。",
    }
  return result


def fabricate(layout, cfg):
  water = cfg["water"]
  assumptions = water["valve"]
  parts = {}
  valves = {}
  nodes = {k: dict(v) for k, v in layout["nodes"].items()}
  fittings = {}
  instruments = {}

  def tube(tag, item, keys):
    start, stop = (nodes[k]["point"] for k in keys)
    length = positive(dist(start, stop))
    parts[tag] = {
      **item,
      "points_m": [start, stop],
      "length_m": length,
      "sdl_links": keys,
      "nodes": keys,
      **{k: item[k] * length / item["length_m"] for k in ("dry_kg", "wet_kg", "litres")},
    }
    # K applies once to the entire hydraulic edge, never to each cut piece.
    del parts[tag]["minor_k"]
    parts[tag]["edge"] = edge

  for key, node in layout["nodes"].items():
    if node["owner"] is not None:
      continue
    degree = sum(key in item["nodes"] for item in layout["pipes"].values())
    if degree not in (2, 3):
      raise ValueError("非三通或弯头节点 " + key)
    fittings[key] = {"type": "BEND" if degree == 2 else "JUNCTION", "point": node["point"]}
  for edge, item in layout["pipes"].items():
    a, b = item["nodes"]
    if item["role"] == "header":
      tube(edge, item, [a, b])
      continue
    valve = edge + "/V"
    u, v = valve + "/1", valve + "/2"
    x, y, z = item["points_m"][0]
    length = positive(assumptions[item["role"] + "_m"])
    if length >= item["length_m"]:
      raise ValueError("阀体占位长度超过立管")
    height = z - item["length_m"] / 2
    for sign, key in ((1, u), (-1, v)):
      nodes[key] = {"point": [x, y, height + sign * length / 2], "owner": valve}
    tube(edge + "/upper", item, [a, u])
    tube(edge + "/lower", item, [v, b])
    diameter = positive(assumptions["outer_factor"]) * item["hydraulic_section"]["outside_m"]
    is_trim = item["leg"] == "return" and item["role"] == "rack"
    valves[valve] = {
      "at": [x - diameter / 2, y - diameter / 2, height - length / 2],
      "size": [diameter, diameter, length],
      "edge": edge,
      "type": "REGULATING" if is_trim else "ISOLATING",
      "face_to_face_m": length,
      "nominal_od_mm": 1000 * item["hydraulic_section"]["outside_m"],
      "points": [],
    }
    if not isclose(
      length + parts[edge + "/upper"]["length_m"] + parts[edge + "/lower"]["length_m"], item["length_m"], abs_tol=1e-9
    ):
      raise ArithmeticError("净管长与阀件轴长不闭合")
    for code, quantity in (("TT", "温度"), ("PT", "表压"), ("FT", "流量")):
      if code == "FT" and item["leg"] == "return":
        continue
      tag = edge + "/" + code
      instruments[tag] = {
        "reference": valve,
        "quantity": quantity,
        "leg": item["leg"],
        "asset": nodes[b]["owner"],
        "location_m": nodes[v]["point"],
        "state": "需求点，安装方式与精度未定",
      }
      valves[valve]["points"].append(tag)
  hardware = {}
  mount = water["support"]

  def part(key, role, x, y, z, size):
    w, d, h = map(positive, size)
    hardware[key] = {"at": [x - w / 2, y - d / 2, z], "size": [w, d, h], "role": role, "support": sid}

  for sid, s in layout["supports"].items():
    x, y, z = s["position_m"]
    radius = layout["pipes"][s["parent"]]["hydraulic_section"]["outside_m"] / 2
    top = positive(mount["soffit_m"])
    pitch = positive(mount["rod_pitch_m"])
    rod = positive(mount["rod_m"])
    bar = mount["bar_m"]
    if pitch < 2 * radius + rod or pitch + rod > bar[1]:
      raise ValueError("吊杆与横担或主管尺寸矛盾")
    part(sid + "/plate", "plate", x, y, z - radius - bar[2], bar)
    for i, dy in enumerate((-pitch / 2, pitch / 2), 1):
      part(sid + f"/rod{i}", "rod", x, y + dy, z - radius, [rod, rod, top - z + radius])
      part(sid + f"/anchor{i}", "anchor", x, y + dy, top, mount["anchor_m"])
  clashes = []
  for (a, obj), (b, other) in combinations((hardware | valves).items(), 2):
    if _overlap(obj, other, 0):
      clashes.append("hardware:" + a + ":" + b)
  for a, obj in (hardware | valves).items():
    for b, other in layout["objects"].items():
      if _overlap(obj, other, 0):
        clashes.append("hardware:" + a + ":" + b)
    for b, item in layout["pipes"].items():
      if b == obj.get("edge"):
        continue
      p, q = item["points_m"]
      r = item["hydraulic_section"]["outside_m"] / 2
      box = {"at": [min(i, j) - r for i, j in zip(p, q)], "size": [abs(i - j) + 2 * r for i, j in zip(p, q)]}
      if _overlap(obj, box, 0):
        clashes.append("hardware-pipe:" + a + ":" + b)
  service = exits(layout, cfg)
  return {
    "pieces": parts,
    "nodes": nodes,
    "valves": valves,
    "fittings": fittings,
    "points": instruments,
    "hardware": hardware,
    "removal": service,
    "failures": clashes + ["door:" + k for k, v in service.items() if v["status"] != "pass"],
    "gross_m": fsum(p["length_m"] for p in layout["pipes"].values()),
    "net_m": fsum(p["length_m"] for p in parts.values()),
    "net_wet_kg": fsum(p["wet_kg"] for p in parts.values()),
    "allowance": "轴线含阀件，净管扣除阀件试配长度。三通和弯头为节点，未扣承插和焊口余量。测点仅定义功能，不另计安装几何。",
  }
