"""A skid pad may bear on one zone or cross a physical joint between zones."""

import math

from pxr import Gf, Usd, UsdGeom
from texsys.evidence import file_digest
from texsys_domain_rc.bearing_contacts import bearing_contacts


def test_full_contact_and_split_bearing(tmp_path):
  path = tmp_path / "skid.usda"
  stage = Usd.Stage.CreateNew(str(path))
  UsdGeom.SetStageMetersPerUnit(stage, 1)
  UsdGeom.SetStageUpAxis(stage, "Z")
  root = UsdGeom.Xform.Define(stage, "/Plant").GetPrim()
  root.SetCustomDataByKey("frame", "Plant")
  stage.SetDefaultPrim(root)

  def box(name, center, size):
    cube = UsdGeom.Cube.Define(stage, "/Plant/" + name)
    cube.CreateSizeAttr(1)
    shift = cube.AddTranslateOp()
    shift.Set(Gf.Vec3d(*center))
    cube.AddScaleOp(UsdGeom.XformOp.PrecisionDouble).Set(Gf.Vec3d(*size))
    return shift

  box("Unit", (0, 0, 1.5), (4, 2, 1))
  pad = box("Pad", (-.5, 0, .5), (.4, .5, 1))
  box("West", (-1, 0, -.5), (2, 2, 1))
  box("East", (1, 0, -.5), (2, 2, 1))
  stage.GetRootLayer().Save()
  layout = {"schema_version": 1, "kind": "bearing-layout", "frame": "Plant", "scene_digest": file_digest(path),
            "assets": {"skid": "/Plant/Unit"}, "zones": {"A": "/Plant/West", "B": "/Plant/East"},
            "pads": {"foot": {"prim": "/Plant/Pad", "asset": "skid"}}}
  placed = bearing_contacts(path, layout)
  assert not placed["unresolved"] and placed["contacts"]["foot"]["zone"] == "A"
  assert math.isclose(placed["contacts"]["foot"]["area_m2"], .2)
  pad.Set(Gf.Vec3d(0, 0, .5))
  stage.GetRootLayer().Save()
  stale = bearing_contacts(path, layout)
  assert not stale["contacts"] and stale["unresolved"][0]["reason"] == "layout-baseline-mismatch"
  layout["scene_digest"] = file_digest(path)
  split = bearing_contacts(path, layout)
  assert not split["contacts"] and split["unresolved"][0]["candidate_zones"] == ["A", "B"]
