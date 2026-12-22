"""Add day samples to the published, flattened multidisciplinary USD in its original coordinate frame."""

from pathlib import PurePosixPath

from pxr import Sdf, Usd, UsdGeom

from texsys.evidence import file_digest

SCENE = "build/scenes/aidc-fuel-coordinated.usda"


def _binding(prim, scene, models, config):
  _, _, system, part, *rest = str(prim.GetPath()).split("/")
  source = scene.GetPrimAtPath(f"/AIDC/{system}/{part}").GetAttribute("texsys:identity").Get()
  if system == "Structure":
    member = models["structure"]["members"][source]
    return ("footing" if member["kind"] == "foundation" else "frame"), None, None
  if system == "Architecture":
    return ("floor" if part == "L01_SLAB" else "shell"), None, None
  if system == "FWSNetwork":
    return "water", None, "fws/pipe/" + source
  if system == "FWSBuffers":
    if part.endswith(("_foundation", "_pedestal")):
      return "footing", None, None
    return "water", None, "fws/buffer/" + source
  if system == "Objects":
    family = PurePosixPath(models["layout"]["objects"][part]["module"]).parent.name
    return config["install_by_module"][family], part, "asset/" + part
  if system in ("ITPods", "Air"):
    if part not in models["pod-layout"]["pods"]:
      raise ValueError(f"舱内图元无对应装配 {prim.GetPath()}")
    identity = "asset/" + part
    if system == "ITPods" and rest[:1] == ["Equipment"]:
      identity += "/" + rest[1]
    return "pods", part, identity if system == "ITPods" else None
  if system not in config["install_by_system"]:
    raise ValueError(f"综合模型缺少工序 {system}")
  return config["install_by_system"][system], None, None


def _stage(path):
  # Keep the source layer immutable, and avoid USD's filename cache across a rebuild.
  layer = Sdf.Layer.CreateAnonymous("installation.usda")
  if not layer.ImportFromString(path.read_text()) or layer.GetExternalReferences():
    raise ValueError("综合模型必须是自包含的已发布 USD")
  scene = Usd.Stage.Open(layer)
  if (not scene or not scene.GetDefaultPrim() or str(scene.GetDefaultPrim().GetPath()) != "/AIDC"
      or UsdGeom.GetStageMetersPerUnit(scene) != 1 or UsdGeom.GetStageUpAxis(scene) != UsdGeom.Tokens.z):
    raise ValueError("综合模型坐标基准不一致")
  return scene


def phase(out, models, config, plan, stamp):
  path = out / SCENE
  scene = _stage(path)
  if scene.GetRootLayer().ListAllTimeSamples():
    raise ValueError("综合模型已含时间采样，不能覆盖")
  start, end = 0, plan["duration_days"]
  scene.SetStartTimeCode(start)
  scene.SetEndTimeCode(end)
  scene.SetTimeCodesPerSecond(4)
  scene.SetFramesPerSecond(4)
  scene.GetRootLayer().customLayerData = {
    **scene.GetRootLayer().customLayerData, "snapshot": stamp, "sourceDigest": file_digest(path),
    "calendarStart": plan["activities"]["survey"]["first_date"], "timeUnit": "day",
  }
  identities = {obj["identity"]: key for key,obj in models["ifc-map"]["objects"].items()}
  schedule = []
  for prim in scene.Traverse():
    if not prim.IsA(UsdGeom.Gprim):
      continue
    name = str(prim.GetPath())
    system = name.split("/")[2]
    task, key, identity = _binding(prim, scene, models, config)
    guid = identities[identity] if identity else None
    if guid and plan["ifc_tasks"].get(guid) != task:
      raise ValueError(f"IFC 工序与综合模型不符 {identity}")
    activity = plan["activities"][task]
    day = plan["lifts"][key]["day"] if key in plan["lifts"] else activity["finish"]
    if not activity["start"] < day <= activity["finish"] <= end:
      raise ValueError(f"{name} 安装日期越界")
    imageable = UsdGeom.Imageable(prim)
    original = imageable.ComputeVisibility()
    attr = imageable.GetVisibilityAttr()
    attr.Set(UsdGeom.Tokens.invisible, start)
    attr.Set(attr.Get(Usd.TimeCode.Default()), day)
    prim.CreateAttribute("texsys:workPackage", Sdf.ValueTypeNames.String).Set(task)
    prim.CreateAttribute("texsys:installationDay", Sdf.ValueTypeNames.Int).Set(day)
    if guid:
      prim.CreateAttribute("texsys:ifcGuid", Sdf.ValueTypeNames.String).Set(guid)
    schedule.append({"path": name, "system": system, "type": prim.GetTypeName(), "activity": task, "day": day,
                     "ifc_guid": guid, "final_visibility": str(original)})
  target = out/"installation.usda"
  target.write_text(scene.GetRootLayer().ExportToString())
  check = _stage(target)
  if not schedule or len(schedule) != sum(p.IsA(UsdGeom.Gprim) for p in check.Traverse()):
    raise ValueError("综合模型图元数不一致")
  for entry in schedule:
    prim = check.GetPrimAtPath(entry["path"])
    imageable = UsdGeom.Imageable(prim)
    day = entry["day"]
    if (prim.GetTypeName() != entry["type"] or imageable.ComputeVisibility(day-1) != UsdGeom.Tokens.invisible
        or any(imageable.ComputeVisibility(t) != entry["final_visibility"] for t in (day, end))
        or prim.GetAttribute("texsys:installationDay").Get() != day):
      raise ValueError(f"施工顺序回读失败 {entry['path']}")
  plan["installation"] = {
    "source": SCENE, "scene": target.name, "schedule": "installation.csv", "primitives": len(schedule),
    "systems": len({e["system"] for e in schedule}),
    "visible_at_end": sum(e["final_visibility"] != "invisible" for e in schedule),
    "linked_ifc_objects": len({e["ifc_guid"] for e in schedule if e["ifc_guid"]}),
  }
  return schedule
