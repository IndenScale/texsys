"""Portable, visual-only candidate and scenario projections of a replayed project."""

from __future__ import annotations

import math
from pathlib import Path
from tempfile import TemporaryDirectory

from pxr import Gf, Sdf, Usd, UsdGeom

from texsys.geometry import REPRESENTATION_PROMO_MESH
from texsys.pyramid_source import materialize_visual_assets, require
from texsys.pyramid_trace import select_candidate, validate_pyramid_trace
from texsys.usd_brep import encode_sdl_token

DESIGN_CANDIDATE_VARIANT_SET = "designCandidate"


def _attr(prim, key, value_type, value):
  prim.CreateAttribute("texsys:" + key, value_type, custom=True).Set(value)


def _visual(prim, identity):
  _attr(prim, "identity", Sdf.ValueTypeNames.String, identity)
  _attr(prim, "representation", Sdf.ValueTypeNames.Token, REPRESENTATION_PROMO_MESH)
  _attr(prim, "engineeringValid", Sdf.ValueTypeNames.Bool, False)


def _stage(path):
  stage = Usd.Stage.CreateNew(str(path))
  UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
  UsdGeom.SetStageMetersPerUnit(stage, 1.0)
  stage.SetTimeCodesPerSecond(1.0)
  return stage


def _scenario(path, trace, sid):
  stage = _stage(path)
  world = stage.OverridePrim("/World")
  _visual(world, "AidcHall")
  _attr(world, "scenarioId", Sdf.ValueTypeNames.String, sid)
  _attr(world, "traceDigest", Sdf.ValueTypeNames.String, trace["trace_digest"])
  variants = world.GetVariantSets().AddVariantSet(DESIGN_CANDIDATE_VARIANT_SET)
  last = 0.0
  for cand in trace["candidates"]:
    cid = cand["candidate_id"]
    variants.AddVariant(cid)
    variants.SetVariantSelection(cid)
    ev = trace["evaluations"][cid][sid]
    with variants.GetVariantEditContext():
      _attr(world, "screenStatus", Sdf.ValueTypeNames.String, ev["status"])
      _attr(world, "scenarioInputDigest", Sdf.ValueTypeNames.String, ev["input_digest"])
      targets = {d["target"] for d in ev["diagnostics"] if d["severity"] == "error"}
      samples = {
        "S2_grid_outage_10s": ("RACK-A12", "tempC", "coldplate_tj_c"),
        "S3_moc_water_hammer": ("TCS-SUPPLY-A", "pressureKpa", "peak_pressure_kpa_g"),
        "S4_short_circuit_tcc": ("BUS-A", "steadyHotspotC", "busbar_hotspot_c"),
      }.get(sid)
      last = max([last] + [f["t_s"] for f in ev["frames"]])
      for entry in trace["identity_indices"][cid]["entries"]:
        name = entry["identity"].rsplit(".", 1)[-1]
        if name not in targets and (not samples or samples[0] != name):
          continue
        prim = stage.OverridePrim(entry["layers"]["L1_visual"]["usd_prim_path"])
        _attr(prim, "faultActive", Sdf.ValueTypeNames.Bool, name in targets)
        if name in targets:
          prim.GetVariantSets().GetVariantSet("visualPurpose").SetVariantSelection("callout")
        if samples and samples[0] == name:
          attr = prim.CreateAttribute("texsys:" + samples[1], Sdf.ValueTypeNames.Double, custom=True)
          for f in ev["frames"]:
            attr.Set(float(f[samples[2]]), Usd.TimeCode(f["t_s"]))
  variants.ClearVariantSelection()
  stage.SetStartTimeCode(0)
  stage.SetEndTimeCode(last)
  stage.Save()
  return last


def _box(stage, path, center, size, color):
  obj = UsdGeom.Cube.Define(stage, path)
  obj.CreateSizeAttr(1.0)
  obj.AddTranslateOp().Set(Gf.Vec3d(*center))
  obj.AddScaleOp().Set(Gf.Vec3f(*size))
  obj.CreateDisplayColorAttr([Gf.Vec3f(*color)])
  return obj.GetPrim()


def _member(stage, item):
  ident = "AidcHall.structure." + item["id"]
  if item["kind"] == "column":
    center = item["x"], item["y"], item["h"]/2
    size = item["w"], item["d"], item["h"]
  else:
    along, mid = item["end_m"] - item["start_m"], (item["start_m"]+item["end_m"])/2
    width = item.get("width_m", item.get("thickness_m"))
    height = item.get("depth_m", item["top_z_m"] - item.get("bottom_z_m", 0))
    center = (*( (mid, item["coord_m"]) if item["axis"] == "x" else (item["coord_m"], mid) ), item["top_z_m"]-height/2)
    size = (along, width, height) if item["axis"] == "x" else (width, along, height)
  _visual(_box(stage, "/World/Structure/"+encode_sdl_token(ident), center, size, (0.36,0.4,0.48)), ident)


def _routes(stage, cand):
  for rt in cand["routes"]:
    ident = "AidcHall.net." + rt["net_id"]
    path = "/World/Routes/" + encode_sdl_token(ident)
    prim = UsdGeom.Xform.Define(stage, path).GetPrim()
    _visual(prim, ident)
    _attr(prim, "ubendCount", Sdf.ValueTypeNames.Int, rt["ubend_count"])
    pts = rt["waypoints"]
    w, h = rt["effective_width_m"], rt["effective_height_m"]
    for i, (a, b) in enumerate(zip(pts[:-1], pts[1:])):
      center = (Gf.Vec3d(*a) + Gf.Vec3d(*b)) * 0.5
      direction = (Gf.Vec3d(*b) - Gf.Vec3d(*a)).GetNormalized()
      length = math.dist(a, b)
      segment = f"{path}/Seg_{i:02d}"
      if rt["discipline"] in {"tcs", "drainage"}:
        obj = UsdGeom.Cylinder.Define(stage, segment)
        obj.CreateHeightAttr(length)
        obj.CreateRadiusAttr(h/2)
        obj.AddTranslateOp().Set(center)
        obj.AddOrientOp(UsdGeom.XformOp.PrecisionDouble).Set(Gf.Rotation(Gf.Vec3d.ZAxis(), direction).GetQuat())
        obj.CreateDisplayColorAttr([Gf.Vec3f(0.04, 0.55, 0.85)])
        part = obj.GetPrim()
      else:
        color = (0.88,0.54,0.08) if rt["discipline"] == "electrical" else (0.16,0.66,0.34)
        size = (length,w,h) if abs(direction[0]) > 0.99 else ((w,length,h) if abs(direction[1]) > 0.99 else (w,h,length))
        part = _box(stage, segment, center, size, color)
      _visual(part, f"{cand['candidate_id']}:{rt['net_id']}:seg:{i}")


def export_pyramid_space_usd(trace, output_usda: Path, *, include_scenario_sublayers=True, default_scenario=None,
                             default_candidate=None) -> dict:
  validate_pyramid_trace(trace)
  candidate = select_candidate(trace, default_candidate)["candidate_id"]
  ids = [s["scenario_id"] for s in trace["scenarios"]] if include_scenario_sublayers else []
  require(default_scenario is None or default_scenario in ids, "Unknown scenario or sublayers disabled.")
  active = default_scenario or ("S2_grid_outage_10s" if ids else None)
  out = output_usda.expanduser().resolve()
  require(out.suffix == ".usda", "Expected a .usda target.")
  out.parent.mkdir(parents=True, exist_ok=True)
  folder = out.with_name(out.stem + "_" + trace["trace_digest"][7:23])
  with TemporaryDirectory(dir=out.parent) as tmp:
    temp = Path(tmp).resolve()
    refs = materialize_visual_assets(trace.workspace, trace["simready_assets"], temp / "visuals")
    base = _stage(temp / "base.usda")
    world = UsdGeom.Xform.Define(base, "/World").GetPrim()
    base.SetDefaultPrim(world)
    _visual(world, "AidcHall")
    _attr(world, "sourceDigest", Sdf.ValueTypeNames.String, trace["source_digest"])
    _attr(world, "traceDigest", Sdf.ValueTypeNames.String, trace["trace_digest"])
    shell = base.DefinePrim("/World/Shell", "Xform")
    shell.GetReferences().AddReference("./" + refs["steel_hall"].relative_to(temp).as_posix())
    _visual(shell, "AidcHall.Shell")
    for member in trace["structure"]["members"]:
      _member(base, member)
    bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"])
    for eq in trace["equipment"]:
      ident = "AidcHall." + eq["id"]
      xf = UsdGeom.Xform.Define(base, "/World/Equipment/" + encode_sdl_token(ident))
      prim = xf.GetPrim()
      _visual(prim, ident)
      child = base.DefinePrim(str(prim.GetPath())+"/Visual", "Xform")
      child.GetReferences().AddReference("./" + refs[eq["kind"]].relative_to(temp).as_posix())
      box = bounds.ComputeUntransformedBound(child).ComputeAlignedRange()
      require(not box.IsEmpty(), "Empty locked visual: " + eq["id"])
      center = box.GetMidpoint()
      xf.AddTranslateOp().Set(Gf.Vec3d(eq["x"], eq["y"], eq["z"]))
      xf.AddRotateZOp().Set(eq["rot_z_deg"])
      xf.AddTranslateOp(opSuffix="pivot").Set(Gf.Vec3d(-center[0], -center[1], -box.GetMin()[2]))
    variants = world.GetVariantSets().AddVariantSet(DESIGN_CANDIDATE_VARIANT_SET)
    for c in trace["candidates"]:
      variants.AddVariant(c["candidate_id"])
      variants.SetVariantSelection(c["candidate_id"])
      with variants.GetVariantEditContext():
        _attr(world, "candidateDigest", Sdf.ValueTypeNames.String, c["input_digest"])
        _attr(world, "engineeringStatus", Sdf.ValueTypeNames.String, c["engineering_status"])
        _routes(base, c)
    variants.SetVariantSelection(candidate)
    base.Save()
    ends = {sid: _scenario(temp / f"{sid}.usda", trace, sid) for sid in ids}
    if folder.exists():
      # Source-bound outputs can be shared only if every referenced layer is identical.
      for f in temp.rglob("*.usda"):
        previous = folder / f.relative_to(temp)
        require(previous.resolve() == previous and previous.is_file() and previous.read_bytes() == f.read_bytes(),
                f"Existing layer conflicts with this export: {previous}")
    else:
      temp.rename(folder)
  with TemporaryDirectory(dir=out.parent) as tmp:
    staged = Path(tmp).resolve() / out.name
    layer = Sdf.Layer.CreateAnonymous("space.usda")
    layers = ([active + ".usda"] if active else []) + ["base.usda"]
    layer.subLayerPaths = ["./" + folder.name + "/" + name for name in layers]
    layer.defaultPrim = "World"
    layer.startTimeCode = 0
    layer.endTimeCode = ends.get(active, 0)
    layer.timeCodesPerSecond = 1.0
    layer.pseudoRoot.SetInfo("metersPerUnit", 1.0)
    layer.pseudoRoot.SetInfo("upAxis", "Z")
    layer.Export(str(staged))
    staged.replace(out)
  return {"schema_version": 2, "output_path": str(out), "base_layer_path": str(folder/"base.usda"),
          "variant_set": DESIGN_CANDIDATE_VARIANT_SET, "candidates": [c["candidate_id"] for c in trace["candidates"]],
          "engineering_valid": False, "representation": REPRESENTATION_PROMO_MESH, "source_digest": trace["source_digest"],
          "default_candidate": candidate, "scenario_sublayers": {sid: str(folder/f"{sid}.usda") for sid in ids}}
