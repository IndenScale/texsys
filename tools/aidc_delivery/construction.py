"""Work-package sequencing and read-only 4D projection for the reference design."""

from datetime import date, timedelta
import math
from pathlib import PurePosixPath

from .transient import positive


# Independent of the proposed programme. Test transitive precedence before levelling.
HOLD_POINTS = {
  "footing": ["survey"], "cure": ["footing"], "frame": ["cure"], "floor": ["frame"],
  "plant": ["cure"], "supply": ["cure"], "standby": ["cure"], "pods": ["floor"],
  "shell": ["pods"], "water": ["plant", "shell"], "distribution": ["supply", "standby", "shell"],
  "hydro": ["water"], "energize": ["hydro", "distribution"], "fiber": ["shell"],
  "integrate": ["fiber", "energize"], "witness": ["integrate"]
}


def schedule(config):
  """Serial schedule generation respecting one crew per resource, plus backward float."""
  start = date.fromisoformat(config["start"])
  target = positive(config["target_days"], "target_days")
  definitions = {}
  for code, title, crew, days, predecessors in config["activities"]:
    if (not code or not title or code in definitions or crew not in config["crews"]
        or type(days) is not int or not 0 < days <= 365 or not isinstance(predecessors, list)
        or len(set(predecessors)) != len(predecessors)):
      raise ValueError(f"施工活动无效 {code}")
    definitions[code] = (title, crew, days, predecessors)
  if set(definitions) != {"survey", *HOLD_POINTS}:
    raise ValueError("施工任务不全或有未定义活动")
  tasks, previous, upstream = {}, {}, {}
  while len(tasks) < len(definitions):
    ready = [k for k, (_, _, _, pred) in definitions.items() if k not in tasks and set(pred) <= tasks.keys()]
    if not ready:
      raise ValueError("工序依赖成环或缺少前序")
    # Active crew available time is taken into account before choosing a ready task.
    def earliest(k):
      _, crew, _, pred = definitions[k]
      return max([tasks[v]["finish"] for v in pred] + [tasks.get(previous.get(crew), {}).get("finish", 0)])
    k = min(ready, key=earliest)
    title, crew, days, pred = definitions[k]
    upstream[k] = set(pred).union(*(upstream[v] for v in pred))
    missing = set(HOLD_POINTS.get(k, [])) - upstream[k]
    if missing:
      raise ValueError(f"{k} 未绑定必要前序 {sorted(missing)}")
    begins = earliest(k)
    ends = begins + days
    extra = [previous[crew]] if crew in previous and previous[crew] not in upstream[k] else []
    tasks[k] = dict(id=k, name=title, crew=crew, resource=config["crews"][crew], days=days, start=begins,
                    finish=ends, predecessors=pred, resource_predecessors=extra,
                    first_date=str(start + timedelta(days=begins)), last_date=str(start + timedelta(days=ends - 1)))
    previous[crew] = k
  length = max(x["finish"] for x in tasks.values())
  for k, task in reversed(tasks.items()):
    latest = min((t["start"] + t["float_days"] for t in tasks.values()
                  if k in t["predecessors"] + t["resource_predecessors"]), default=length)
    task["float_days"] = latest - task["finish"]
  return {"activities": tasks, "duration_days": length, "target_days": target, "deadline_margin_days": target-length,
          "critical": [k for k, v in tasks.items() if not v["float_days"]],
          "basis": "固定班组串行调平，日历天，左闭右开。关键工序含班组顺序。工序的完成表示演示进度，不代表实物验收。"}


def _bounds(row):
  return row["minimum_m"], row["maximum_m"]


def _route(points, size):
  a, b = points
  return ([min(a[i], b[i]) - size[i]/2 for i in range(3)], [max(a[i], b[i]) + size[i]/2 for i in range(3)])


def site_box(record, placement):
  """Transform an axis-aligned pod part by a published quadrant rotation and origin."""
  angle = placement["rotation_deg"]
  if angle not in (0, 90, 180, 270):
    raise ValueError("舱体投影仅支持直角旋转")
  def point(x, y, z):
    for _ in range(int(angle/90)):
      x, y = -y, x
    return [a + b for a,b in zip(placement["origin_m"], (x, y, z), strict=True)]
  return _route([point(*p) for p in _bounds(record)], [0, 0, 0])


def construction(models, mapping, config):
  result = schedule(config)
  tasks = result["activities"]
  rig = positive(config["rigging_kg"], "rigging_kg", zero=True)
  capacity = positive(config["assumed_lift_limit_kg"], "assumed_lift_limit_kg")
  layout = models["layout"]["objects"]
  lifts, assignments, shapes = {}, {}, []
  for key, row in layout.items():
    family = PurePosixPath(row["module"]).parent.name
    task = config["install_by_module"][family]
    if task not in tasks:
      raise ValueError(f"{key} 未定义工序")
    assignments[key] = task
    if family in {"it-container", "power-container", "cooling-container", "generator-container", "cooling-tower",
                  "condenser-water-pump"}:
      if tasks[task]["crew"] != "lift":
        raise ValueError(f"{key} 整体吊装未分配起重班组")
      mass = positive(row["nominal_mass_kg"], key)
      lifts[key] = {"object": key, "activity": task, "mass_kg": mass, "hook_kg": mass+rig,
                    "margin_kg": capacity-mass-rig, "status": "fail" if mass+rig > capacity else "indeterminate"}
  for task in set(assignments.values()):
    batch = sorted(key for key, row in lifts.items() if row["activity"] == task)
    for pos, key in enumerate(batch):
      lifts[key]["day"] = tasks[task]["start"] + 1 + pos*tasks[task]["days"]//len(batch)

  def add(name, group, task, bounds, *, guid=None, date_key=None):
    lo, hi = bounds
    if (len(lo) != 3 or len(hi) != 3 or any(not math.isfinite(a + b) or a >= b
                                            for a, b in zip(lo, hi, strict=True))):
      raise ValueError(f"{name} 缺少有效三维范围")
    shapes.append({"id": name, "layer": group, "activity": task, "guid": guid,
                   "day": lifts[date_key]["day"] if date_key in lifts else tasks[task]["finish"],
                   "min": lo, "max": hi})

  links = {}
  for guid, record in mapping["objects"].items():
    name = record["identity"]
    geometry = record.get("geometry")
    if name.startswith("asset/") and "owner" not in record:
      key = name.split("/")[1]
      task = assignments[key]
      links[guid] = task
      if not geometry or layout[key]["discipline"] == "structure":
        continue  # frame bays are envelopes, replaced in the view by physical members
      layer = {"it": "rack", "mechanical": "plant", "electrical": "power",
               "architecture": "shell"}[layout[key]["discipline"]]
      add(name, layer, task, _bounds(geometry), guid=guid, date_key=key)
    elif name.startswith("fws/") and geometry:
      links[guid] = "water"
      group = "plant"
      if geometry["kind"] == "pipe":
        a, b = geometry["points_m"]
        box = _route([a, b], [geometry["outside_m"] if x == y else 0 for x, y in zip(a, b, strict=True)])
        group = models["fws-network"]["segments"][name.split("/")[-1]]["leg"]
      else:
        box = _bounds(geometry)
      add(name, group, "water", box, guid=guid)
  if not {"asset/"+k for k in layout} <= {mapping["objects"][g]["identity"] for g in links}:
    raise ValueError("顶层 IFC 对象与布置清单不符")
  for key, pod in models["pod-layout"]["pods"].items():
    for part, envelope in pod["local_shell"].items():
      layer = "roof" if part == "ROOF" else "shell"
      add("pod/"+key+"/"+part, layer, assignments[key], site_box(envelope, layout[key]), date_key=key)
  for key, row in models["structure"]["members"].items():
    base = row["kind"] == "foundation"
    for item in row["parts"]:
      lo = item["origin"]
      hi = [a+b for a, b in zip(lo, item["size"], strict=True)]
      add(key+"/"+item["identity"], "base" if base else "steel", "footing" if base else "frame", (lo, hi))
  for key, row in models["equipment-foundations"]["foundations"].items():
    add(key, "base", "footing", _bounds(row["pad"]))
  arch = models["architecture"]
  add("slab", "base", "floor", _bounds(arch["slab"]))
  for key, row in arch["walls"].items():
    if key not in layout:
      add(key, "shell", "shell", _bounds(row))
  roof = models["roof-assembly"]
  level = roof["section"]["deck_base_m"]
  depth = roof["section"]["layers"]["deck"]["eave_thickness_m"]
  for key, row in roof["purlins"].items():
    add(key, "roof", "shell", _bounds(row))
  for key, row in roof["panels"].items():
    for i, (x, y, u, v) in enumerate(row["tiles_xy_m"]):
      add(f"{key}/{i}", "roof", "shell", ([x, y, level], [u, v, level+depth]))
  for plane in models["telecom"]["planes"].values():
    for key, row in plane["runs"].items():
      add(key, "fiber", "fiber", _route(row["points_m"], row["section_m"]))
  for train in models["power-routing"]["trains"].values():
    for key, row in train["segments"].items():
      add(key, "power", "distribution", _bounds(row["envelope"]))
  if len({s["id"] for s in shapes}) != len(shapes):
    raise ValueError("施工对象标识重复")
  for k, task in tasks.items():
    task["shape_count"] = sum(s["activity"] == k for s in shapes)
  result.update({"shapes": shapes, "ifc_tasks": links, "lifts": lifts, "assumed_limit_kg": capacity,
                 "rigging_kg": rig, "boundary_m": models["site"]["boundary_m"],
                 "limits": "吊重只筛名义质量加索具。缺少吊车曲线、站位地耐力、风限及扫掠试验，吊装一律待审。视图用实体包围盒与屋面钢承板切片，发电机采用原方舱，备选场坪独立复核。"})
  return result

def usd_projection(plan):
  """Static geometry with installation-day visibility samples in the site coordinate frame."""
  import json
  palette = {
    "base": (.46, .54, .58), "steel": (.21, .31, .4), "plant": (.08, .56, .53),
    "power": (.98, .5, .12), "supply": (.05, .48, .8), "return": (.8, .22, .12),
    "fiber": (.47, .32, .73), "shell": (.68, .78, .85), "roof": (.61, .72, .79), "rack": (.15, .34, .47)
  }
  body = [f'''#usda 1.0
(
    defaultPrim = "Facility"
    metersPerUnit = 1
    upAxis = "Z"
    startTimeCode = 0
    endTimeCode = {plan["duration_days"]}
    timeCodesPerSecond = 4
    framesPerSecond = 4
)
def Xform "Facility"
{{''']
  for index, shape in enumerate(plan["shapes"]):
    day = shape["day"]
    size = tuple(b-a for a,b in zip(shape["min"], shape["max"], strict=True))
    center = tuple((a+b)/2 for a,b in zip(shape["min"], shape["max"], strict=True))
    body.append(f'''    def Cube "Object_{index:05d}"
    {{
        double size = 1
        double3 xformOp:translate = {center}
        double3 xformOp:scale = {size}
        uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]
        color3f[] primvars:displayColor = [{palette[shape["layer"]]}]
        token visibility.timeSamples = {{
            0: "invisible",
            {day}: "inherited",
        }}
        custom string texsys:object = {json.dumps(shape["id"], ensure_ascii=False)}
        custom string texsys:activity = {json.dumps(shape["activity"])}
        custom string texsys:ifcGuid = {json.dumps(shape["guid"] or "")}
        custom int texsys:day = {day}
    }}''')
  return "\n".join(body) + "\n}\n"

