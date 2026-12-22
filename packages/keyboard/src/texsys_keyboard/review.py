"""定位板与键帽公差包络、偏心力矩和回弹筛查。按键对象与扫描电路共用标识。"""

from decimal import Decimal
from math import hypot, pi, sin
from pathlib import Path

from texsys.assessment import MissingEvidence, bind, choice, fields, number, require
from texsys.evidence import canonical_json_digest
from texsys.project import ProjectError
from texsys.strict_json import load

from .matrix import scan


SIGNATURES = {
  ("keys", "press", "==", "布尔"): "K-READ",
  ("keys", "chord", "==", "布尔"): "K-GHOST",
  ("controller", "scan", ">=", "µs"): "K-SETTLE",
  ("controller", "scan", ">=", "ms"): "K-BOUNCE",
  ("controller", "scan", "<=", "ms"): "K-DELAY",
  ("keys", "fixture", "<=", "mm"): "K-DATUM K-CLIP",
  ("keys", "fixture", ">=", "mm"): "K-INSERT K-WEB K-BRIDGE K-WALL K-GAP",
  ("keys", "edge", ">=", "mm"): "K-BOTTOM",
  ("keys", "edge", ">=", "N"): "K-RETURN",
  ("keys", "press", ">=", "mm"): "K-MAKE",
  ("keys", "press", "<=", "mJ"): "K-WORK",
  ("plate", "fixture", "<=", "mm"): "K-SHEET K-ZONE",
  ("keys", "strike", ">=", "mm"): "K-STRIKE K-MIN",
  ("keys", "strike", "==", "次"): "K-EVENT",
  ("keys", "strike", "<=", "ms"): "K-SETTLED K-TRIGGER K-RELEASE K-TIME",
  ("keys", "strike", "<=", "mm"): "K-SKEW K-MAX K-REST K-MESH K-MIRROR",
  ("keys", "strike", "<=", "mJ"): "K-ENERGY",
  ("board", "fixture", ">=", "mm"): "K-PCB",
  ("plate", "fixture", ">=", "mm"): "K-FIX K-PIN",
  ("housing", "fixture", ">=", "mm"): "K-SEAT",
  ("housing", "fixture", "<=", "mm"): "K-DEPTH",
}

IMPACT = {
  "K-STRIKE": "gap", "K-EVENT": "events", "K-SETTLED": "return", "K-SKEW": "tilt",
  "K-TRIGGER": "make", "K-RELEASE": "release", "K-MAX": "stop", "K-MIN": "depth",
  "K-REST": "rest", "K-MESH": "mesh", "K-TIME": "time", "K-ENERGY": "work", "K-MIRROR": "mirror",
}


def _dimension(value):
  # Arithmetic on declared decimal dimensions. No blanket tolerance on simulation results.
  return Decimal(str(value))


def rectangle_gap(dx, dy):
  """Signed distance between axis-aligned rectangles, with negative minimum penetration."""
  return max(dx, dy) if min(dx, dy) <= 0 else hypot(dx, dy)


def _work(points, stop):
  area = 0.0
  for left, right in zip(points, points[1:]):
    start, end = left["z_mm"], right["z_mm"]
    span = min(end, stop) - start
    if span <= 0:
      break
    force = left["down_N"] + span * (right["down_N"] - left["down_N"]) / (end - start)
    area += span * (left["down_N"] + force) / 2
  return area  # N mm = mJ


def _joint(attrs, spec, thick, review):
  fields(attrs, ("holes_mm", "floor_depth_mm"), "assembly")
  holes = attrs["holes_mm"]
  req, plate = spec["assembly"], spec["plate"]
  require(isinstance(holes, list) and len(holes) == len(req["anchor_xy_mm"]), "工装孔数不符")
  t = spec["tolerance"]
  center = plate["center_mm"]
  radius = req["hole_radius_mm"]
  extrema = []
  for i, (point, anchor) in enumerate(zip(holes, req["anchor_xy_mm"], strict=True)):
    require(isinstance(point, list) and len(point) == 2, "固定孔应提供两个坐标")
    for v in point:
      number(v, f"assembly.holes_mm[{i}]", minimum=0, maximum=2000)
    offset = max(abs(_dimension(a)-_dimension(b)) for a, b in zip(point, anchor, strict=True))
    def border(size):
      half = min(_dimension(d)/2 - abs(_dimension(x)-_dimension(y))
                 for d, x, y in zip(size, point, center, strict=True))
      return float(half - _dimension(radius) - _dimension(req["hole_tolerance_radius_mm"])
                   - _dimension(t["center_mm"]) - _dimension(req["edge_allowance_mm"]))
    extrema.append({"id": f"H{i+1}", "xy_mm": point, "offset_mm": float(offset),
                    "plate_mm": border(plate["size_mm"]), "pcb_mm": border(spec["pcb_mm"])})
  review.measure("K-PCB", "PCB", "fixture", min(r["pcb_mm"] for r in extrema), req["pcb_min_web_mm"], detail=extrema)
  review.measure("K-FIX", "PLATE", "fixture", min(r["plate_mm"] for r in extrema), t["web_mm"], detail=extrema)
  review.measure("K-ZONE", "PLATE", "fixture", max(r["offset_mm"] for r in extrema), req["zone_mm"], detail=extrema)
  available = 2 * (_dimension(radius) - _dimension(req["hole_tolerance_radius_mm"])) - _dimension(req["shank_max_mm"])
  review.measure("K-PIN", "PLATE", "fixture", float(available), req["registration_mm"])
  depth = number(attrs["floor_depth_mm"], "assembly.floor_depth_mm", minimum=1, maximum=30)
  stack = thick + req["plate_gap_mm"]
  pcb = req["pcb_thickness_mm"]
  envelope = max(pcb + req["pcb_allowance_mm"], req["socket_depth_mm"] + req["socket_allowance_mm"])
  z_clearance = (depth - req["floor_tolerance_mm"] - stack - t["sheet_mm"]
                 - req["plate_gap_allowance_mm"] - envelope)
  review.measure("K-SEAT", "CASE", "fixture", z_clearance, req["min_floor_clearance_mm"],
                 detail={"nominal_board_top_mm": stack, "max_under_board_top_mm": envelope,
                         "floor_depth_mm": depth, "socket_depth_mm": req["socket_depth_mm"]})
  review.measure("K-DEPTH", "CASE", "fixture", depth, req["inner_depth_limit_mm"])
  geometry = [[*point, radius] for point in holes]
  review.facts["assembly"] = {"holes": extrema, "axis_clearance_mm": float(available), "floor_depth_mm": depth,
                              "board_top_mm": stack, "base_clearance_mm": z_clearance}
  x, y = center
  base = req["base_thickness_mm"]
  review.box("CASE", "base", [x, y, -depth-base/2], [*spec["case_mm"], base])
  review.box("PCB", "pcb", [x, y, -stack-pcb/2], [*spec["pcb_mm"], pcb], mounts=geometry)
  return geometry


def _key(label, item, spec, review, mounts):
  fields(item, ("xy_mm", "cap", "switch", "cut_mm", "pins", "diode"), label)
  xy = item["xy_mm"]
  require(isinstance(xy, list) and len(xy) == 2, f"{label} 缺少平面坐标")
  x, y = [number(v, label, minimum=0, maximum=2000) for v in xy]
  key = spec["keys"][label]
  cap = choice(spec["caps"], item["cap"], label)
  switch = choice(spec["switches"], item["switch"], label)
  require(cap["stem"] == switch["stem"] and cap["units"] == key["units"], f"{label} 键帽接口或宽度错误")
  t = spec["tolerance"]
  cut = number(item["cut_mm"], f"{label}.cut_mm", minimum=1, maximum=60)
  w, h, height = cap["size_mm"]
  position = max(abs(_dimension(a) - _dimension(b)) for a, b in zip(xy, key["at_mm"], strict=True))
  worst = float(position + _dimension(t["center_mm"]))
  review.measure("K-DATUM", label, "fixture", worst, t["datum_mm"],
                 detail={"xy_mm": xy, "nominal": key["at_mm"], "center_mm": t["center_mm"]})
  lower = float(_dimension(cut) - _dimension(t["cut_mm"]))
  upper = float(_dimension(cut) + _dimension(t["cut_mm"]))
  review.measure("K-INSERT", label, "fixture", lower, switch["min_cut_mm"])
  review.measure("K-CLIP", label, "fixture", upper, switch["max_cut_mm"])
  # Machining and registration each contribute once per affected edge.
  cx, cy = spec["plate"]["center_mm"]
  pw, ph = spec["plate"]["size_mm"]
  edge = min(pw / 2 - abs(x - cx), ph / 2 - abs(y - cy)) - (cut + t["cut_mm"]) / 2 - t["center_mm"]
  for mx, my, radius in mounts:
    hole_gap = hypot(max(0, abs(x - mx) - (cut + t["cut_mm"]) / 2 - t["center_mm"]),
                     max(0, abs(y - my) - (cut + t["cut_mm"]) / 2 - t["center_mm"])) - radius
    hole_gap -= spec["assembly"]["hole_tolerance_radius_mm"] + t["center_mm"]
    edge = min(edge, hole_gap)
  review.measure("K-WEB", label, "fixture", edge, t["web_mm"])
  wall = min(spec["case_mm"][0] / 2 - abs(x - spec["case_mm"][0] / 2) - w / 2,
             spec["case_mm"][1] / 2 - abs(y - spec["case_mm"][1] / 2) - h / 2)
  review.measure("K-WALL", label, "fixture", wall - t["play_mm"] - t["center_mm"] - t["cap_mm"] / 2,
                 t["wall_mm"])
  guide = spec["guide"]
  # The cutter's centre error and stem play are independent lateral offsets.
  lever = max(w, h) / 2
  tilt = spec["edge_force_n"] * lever / min(guide["tilt_Nmm_rad"])
  if tilt > 0.08:
    raise MissingEvidence(f"{label} 偏转超出小角度模型")
  dip = lever * sin(tilt)
  bottom = cap["travel_clearance_mm"] - t["height_mm"] - switch["travel_mm"] - t["travel_mm"] - dip
  review.measure("K-BOTTOM", label, "edge", bottom, t["bottom_mm"],
                 detail={"lever_mm": lever, "tilt_rad": tilt, "dip_mm": dip})
  reset = min(p["up_N"] for p in switch["spring"]) - guide["return_drag_N"] - t["spring_n"]
  reset -= (switch["moving_mass_g"] + cap["mass_g"]) * 9.80665 / 1000
  review.measure("K-RETURN", label, "edge", reset, t["min_up_n"])
  actuation = switch["travel_mm"] - t["travel_mm"] - switch["make_mm"] - t["make_mm"]
  review.measure("K-MAKE", label, "press", actuation, t["overtravel_mm"])
  work = _work(switch["spring"], switch["make_mm"])
  review.measure("K-WORK", label, "press", work, spec["max_work_mj"])
  review.item(label, item["switch"], 1, "只", switch["cost"], cut_mm=cut)
  review.item(label, item["cap"], 1, "只", cap["cost"])
  review.item(label, spec["socket"], 1, "只", spec["price"]["socket"])
  review.box(label, "switch", [x, y, 1.5], [13.7, 13.7, 10])
  review.box(label, "cap", [x, y, height / 2 + cap["travel_clearance_mm"]], [w, h, height],
             travel_mm=switch["travel_mm"], legend=key["legend"])
  return dict(x=x, y=y, w=w, h=h, cut=cut, tilt_rad=tilt, dip_mm=dip, work_mj=work,
              spring=switch["spring"], make_mm=switch["make_mm"], reset_mm=switch["reset_mm"],
              travel_mm=switch["travel_mm"], name=key["legend"], bottom_mm=bottom)


def evaluate(contract, design, review):
  bind(contract, SIGNATURES, "matrix-fit/1.2")
  spec = contract["requirements"]
  if (set(contract["groups"]["keys"]) != set(spec["keys"]) or len(spec["keys"]) < 2
      or type(spec["rollover"]) is not int or not 1 <= spec["rollover"] <= len(spec["keys"])
      or any(type(v) not in (int, float) or v < 0 for v in spec["tolerance"].values())
      or len(set(spec["available_pins"])) != len(spec["available_pins"])):
    raise ProjectError("键位、容差或扫描要求不完整")
  fields(design, ("keys", "firmware", "plate", "assembly"), "design")
  keys = fields(design["keys"], spec["keys"], "keys")
  scan(keys, design["firmware"], spec, review)
  plate = fields(design["plate"], ("material", "thickness_mm"), "plate")
  material = choice(spec["materials"], plate["material"], "plate")
  thick = number(plate["thickness_mm"], "plate.thickness_mm", minimum=0.2, maximum=10)
  t = spec["tolerance"]
  sheet_error = abs(_dimension(thick) - _dimension(spec["plate"]["nominal_mm"])) + _dimension(t["sheet_mm"])
  review.measure("K-SHEET", "PLATE", "fixture", float(sheet_error), spec["plate"]["allowance_mm"])
  table = load(Path(__file__).resolve().parents[2] / "assets/strike.json")
  review.facts["contact"] = {k: table[k] for k in ("suite", "conditions", "implementation")}
  for label, item in sorted(keys.items()):
    fields(item, ("xy_mm", "cap", "switch", "cut_mm", "pins", "diode"), label)
    cap = choice(spec["caps"], item["cap"], label)
    switch = choice(spec["switches"], item.get("switch"), label)
    signature = canonical_json_digest([cap, switch, spec["guide"], spec["angle_deg"]])
    response = choice(table["responses"], signature, label)
    for code, key in IMPACT.items():
      reading = response[key]
      if not reading["n"] or reading["status"] not in ("fail", "pass"):
        raise MissingEvidence(f"{label} 瞬态响应缺少 {key} 观测")
      review.measure(code, label, "strike", reading["observed"], reading["limit"],
                     detail={"witness": reading["witness"], "component_digest": signature,
                             "samples": reading["n"], "refinement_mm": response["mesh"]["observed"]})
      if review.entries[code, label, "strike"]["status"] != reading["status"]:
        raise ProjectError("瞬态判据与锚定观测的方向不一致")
  mounts = _joint(design["assembly"], spec, thick, review)
  data = {label: _key(label, keys[label], spec, review, mounts) for label in sorted(keys)}
  for label, k in data.items():
    gaps, webs = [], []
    for name, other in data.items():
      if label == name:
        continue
      dx, dy = abs(other["x"] - k["x"]), abs(other["y"] - k["y"])
      growth = t["cap_mm"] + 2 * (t["center_mm"] + t["play_mm"])
      gaps.append((rectangle_gap(dx - (k["w"] + other["w"]) / 2 - growth,
                                 dy - (k["h"] + other["h"]) / 2 - growth), name))
      span = (k["cut"] + other["cut"]) / 2 + 2 * t["center_mm"] + t["cut_mm"]
      webs.append((rectangle_gap(dx - span, dy - span), name))
    gap, neighbor = min(gaps)
    bridge, adjacent = min(webs)
    review.measure("K-GAP", label, "fixture", gap, t["gap_mm"], detail={"neighbor": neighbor})
    review.measure("K-BRIDGE", label, "fixture", bridge, t["web_mm"], detail={"neighbor": adjacent})
  w, h = spec["plate"]["size_mm"]
  x, y = spec["plate"]["center_mm"]
  net = w * h - sum(i["cut"] ** 2 for i in data.values()) - sum(pi * m[2] ** 2 for m in mounts)
  require(net > 0, "定位板已无剩余材料")
  mass = net * thick * material["density_kg_m3"] * 1e-6
  review.metrics.update(plate_mass_g=mass, min_bottom_mm=min(k["bottom_mm"] for k in data.values()))
  review.item("PLATE", plate["material"], 1, "块", material["blank_cost"], mass_g=mass, thickness_mm=thick)
  review.item("PCB", "PCB-2L", 1, "块", spec["price"]["pcb"])
  review.item("MCU", spec["controller"], 1, "套", spec["price"]["controller"])
  depth_cost = max(0, design["assembly"]["floor_depth_mm"] - spec["assembly"]["datum_depth_mm"])
  review.item("CASE", "BASE", 1, "件", spec["price"]["base"] + depth_cost * spec["assembly"]["depth_rate_per_mm"],
              floor_depth_mm=design["assembly"]["floor_depth_mm"])
  review.item("PLATE", "M2-FIX", len(mounts), "套", spec["price"]["screw"])
  review.box("PLATE", "plate", [x, y, -thick / 2], [w, h, thick],
             cuts=[[k["x"], k["y"], k["cut"]] for k in data.values()], mounts=mounts)
  review.facts["keys"] = data
  review.facts["plate"] = dict(**spec["plate"], material=plate["material"], thickness_mm=thick,
                               area_mm2=net, mounts=mounts)
