from pathlib import Path

from domain_context import attached_domain
import pytest
from preview_records import preview_record
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade

from texsys.geometry import Box
from texsys.project import ProjectError, initialize_project
from texsys.studio.resources import file_version
from texsys.studio.runtime import Conflict
from texsys.studio.scene import ScenePreview
from texsys.usd_brep import write_box_scene

pytestmark = pytest.mark.studio


def _cube(path: Path, size: float) -> None:
  path.parent.mkdir(parents=True, exist_ok=True)
  stage = Usd.Stage.CreateNew(str(path))
  UsdGeom.SetStageMetersPerUnit(stage, 1)
  UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
  cube = UsdGeom.Cube.Define(stage, "/Cube")
  cube.CreateSizeAttr(size)
  cube.GetPrim().SetCustomDataByKey("identity", "Plant.Pump")
  stage.Save()


def test_inspection_reads_inherited_facets_materials_and_assembly_from_composed_layers(tmp_path):
  initialize_project(tmp_path)
  build = tmp_path / "build"
  build.mkdir(exist_ok=True)
  geometry = Usd.Stage.CreateNew(str(build / "parts.usda"))
  owner = UsdGeom.Xform.Define(geometry, "/Bridge/Deck").GetPrim()
  for key, value in (("assembly", "Deck-01"), ("discipline", "structure"), ("level", "L02"), ("zone", "East")):
    owner.CreateAttribute(f"texsys:{key}", Sdf.ValueTypeNames.String).Set(value)
  slab = UsdGeom.Cube.Define(geometry, "/Bridge/Deck/Slab").GetPrim()
  shell = UsdShade.Material.Define(geometry, "/Materials/Concrete")
  UsdShade.MaterialBindingAPI.Apply(slab).Bind(shell)
  bar_geom = UsdGeom.Cube.Define(geometry, "/Bridge/Deck/Bar")
  bar_geom.AddTranslateOp().Set(Gf.Vec3d(4, 0, 0))
  bar = bar_geom.GetPrim()
  bar.SetCustomDataByKey("texsys:material", "Reinforcement")
  quantity = bar.CreateAttribute("diameter", Sdf.ValueTypeNames.Double)
  quantity.Set(20)
  quantity.SetCustomDataByKey("unit", "mm")
  bar.CreateAttribute("denseSamples", Sdf.ValueTypeNames.FloatArray).Set([1.0, 2.0])
  collection = Usd.CollectionAPI.Apply(owner, "Rebar")
  collection.CreateIncludesRel().SetTargets([bar.GetPath()])
  UsdGeom.Imageable(UsdGeom.Cube.Define(geometry, "/Bridge/Hidden")).MakeInvisible()
  geometry.Save()
  root = Usd.Stage.CreateNew(str(build / "inspection.usda"))
  root.GetRootLayer().subLayerPaths = ["parts.usda"]
  root.Save()
  original = (build / "inspection.usda").read_bytes()

  scene = ScenePreview(tmp_path, "build").read_file("build/inspection.usda")
  objects = {row["id"]: row for row in scene["objects"]}
  assert set(objects) == {"/Bridge/Deck/Slab", "/Bridge/Deck/Bar"}
  assert objects["/Bridge/Deck/Slab"]["facets"]["material"] == "/Materials/Concrete"
  part = objects["/Bridge/Deck/Bar"]
  assert part["facets"] == {"discipline": "structure", "level": "L02", "zone": "East", "material": "Reinforcement"}
  assert part["owner_path"] == "/Bridge/Deck"
  assert part["collections"] == ["/Bridge/Deck.collection:Rebar"]
  assert part["properties"]["diameter"] == {"value": 20, "unit": "mm", "prim": "/Bridge/Deck/Bar"}
  assert "denseSamples" not in part["properties"]
  assert (build / "inspection.usda").read_bytes() == original


def test_preview_selects_declared_scene_not_newest_file_and_preserves_identity(tmp_path):
  initialize_project(tmp_path)
  preview = ScenePreview(tmp_path, "build")
  assert preview.read() == {"status": "empty", "directory": "build"}
  layout = tmp_path / "build/usd/layout.usda"
  asset = Path(__file__).parents[1] / "src/texsys/assets/unit_brep_cube.usda"
  write_box_scene((Box("Plant.Pump", (2, 3, 0), (1, 2, 3)),), layout, asset)
  # Unregistered output is never a preview candidate.
  _cube(tmp_path / "build/unregistered.usda", 20)
  source = {"file": "src/system.sdl.json", "path": "components.Plant.instances.Pump"}
  preview_record(tmp_path, "one", (
    ("scene", "build/usd/layout.usda", {"kind": "scene", "root": "Plant", "source_map": {"Plant.Pump": source}}),
    ("asset", "build/usd/assets/unit_brep_cube.usda", None),
  ))
  first = preview.read()
  item = first["objects"][0]
  assert item["name"] == item["semantic_ref"] == "Plant.Pump"
  assert item["id"] == item["prim_path"] and item["source"] == source
  assert item["points"] == [(x, y, z) for x in (2, 3) for y in (3, 5) for z in (0, 3)]
  assert item["envelope"] and first["current"]
  assert preview.read(first["revision"]) == {"status": "unchanged"}
  _cube(tmp_path / "build/second.usdc", 4)
  preview_record(tmp_path, "two", (("other-scene", "build/second.usdc", {"kind": "scene", "root": "Plant"}),), previous="one")
  selected = preview.read(run="two", target="test:preview", artifact="other-scene")
  assert selected["objects"][0]["points"][0] == (-2, -2, -2)
  assert selected["objects"][0]["semantic_ref"] == "Plant.Pump"  # customData identity
  previous = preview.read(run="one", target="test:preview", artifact="scene")
  assert previous["objects"][0]["points"] == item["points"]
  assert previous["artifact"]["fallback"] and not previous["current"]


def test_preview_transforms_mesh_and_rejects_external_layer(tmp_path):
  root = tmp_path / "project"
  initialize_project(root)
  file = root / "build/mesh.usda"
  stage = Usd.Stage.CreateNew(str(file))
  UsdGeom.SetStageMetersPerUnit(stage, 0.01)
  UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
  mesh = UsdGeom.Mesh.Define(stage, "/Triangle")
  mesh.CreatePointsAttr([Gf.Vec3f(0, 0, 0), Gf.Vec3f(100, 0, 0), Gf.Vec3f(0, 100, 0)])
  mesh.CreateFaceVertexCountsAttr([3])
  mesh.CreateFaceVertexIndicesAttr([0, 1, 2])
  stage.Save()
  preview_record(root, "one", (("scene", "build/mesh.usda", {"kind": "scene"}),))
  preview = ScenePreview(root, "build")
  assert preview.read()["objects"][0]["points"] == [(0, 0, 0), (1, 0, 0), (0, 0, 1)]
  _cube(tmp_path / "outside.usda", 4)
  stage.GetRootLayer().subLayerPaths.append(str(tmp_path / "outside.usda"))
  stage.Save()
  preview_record(root, "two", (("scene", "build/mesh.usda", {"kind": "scene"}),), previous="one")
  with pytest.raises(ProjectError, match="inside its build snapshot"):
    preview.read(run="two", target="test:preview", artifact="scene")


def test_scene_rejects_missing_or_corrupt_composition_dependencies(tmp_path):
  initialize_project(tmp_path)
  _cube(tmp_path / "build/asset.usda", 4)
  scene = Usd.Stage.CreateNew(str(tmp_path / "build/composite.usda"))
  scene.GetRootLayer().subLayerPaths.append("asset.usda")
  scene.Save()
  record = preview_record(tmp_path, "one", (
    ("scene", "build/composite.usda", {"kind": "scene"}),
    ("asset", "build/asset.usda", None),
  ))
  preview = ScenePreview(tmp_path, "build")
  assert preview.read()["objects"]
  asset = tmp_path / record["artifacts"][1]["stored_path"]
  asset.write_text(asset.read_text() + "\n")
  with pytest.raises(ProjectError, match="differs from the build manifest"):
    preview.read()
  asset.unlink()
  with pytest.raises(ProjectError, match="missing"):
    preview.read()


def test_scene_revision_changes_when_source_becomes_stale(tmp_path):
  initialize_project(tmp_path)
  _cube(tmp_path / "build/scene.usda", 4)
  preview_record(tmp_path, "one", (("scene", "build/scene.usda", {"kind": "scene"}),))
  preview = ScenePreview(tmp_path, "build")
  first = preview.read()
  (tmp_path / "src/system.sdl.json").write_text("{}")
  stale = preview.read(first["revision"])
  assert stale["status"] == "ready" and stale["freshness"] == "inputs-changed"
  assert stale["objects"] == first["objects"]


def test_multiple_scenes_require_explicit_selection(tmp_path):
  initialize_project(tmp_path)
  _cube(tmp_path / "build/one.usda", 1)
  _cube(tmp_path / "build/two.usda", 2)
  preview_record(tmp_path, "one", (
    ("one", "build/one.usda", {"kind": "scene"}), ("two", "build/two.usda", {"kind": "scene"}),
  ))
  preview = ScenePreview(tmp_path, "build")
  with pytest.raises(ProjectError, match="Multiple scene artifacts"):
    preview.read()
  assert preview.read(run="one", target="test:preview", artifact="two")["objects"][0]["points"][0] == (-1, -1, -1)


def test_current_scene_uses_edited_file_and_does_not_change_recorded_snapshot(tmp_path):
  initialize_project(tmp_path)
  file = tmp_path / "build/scene.usda"
  _cube(file, 4)
  report = preview_record(tmp_path, "one", (("scene", "build/scene.usda", {"kind": "scene"}),))
  snapshot = tmp_path / report["artifacts"][0]["stored_path"]
  original = snapshot.read_bytes()
  file.write_text(file.read_text().replace("double size = 4", "double size = 8"))
  updated_version = file_version(file)
  preview = ScenePreview(tmp_path, "build")
  current = preview.read_file("build/scene.usda", version=updated_version)
  assert current["objects"][0]["points"][0] == (-4, -4, -4)
  assert current["version"] == updated_version and "artifact" not in current
  assert "current" not in current and "freshness" not in current
  assert preview.read_file("build/scene.usda", current["revision"], version=updated_version)["status"] == "unchanged"
  assert snapshot.read_bytes() == original
  historical = preview.read(run="one", target="test:preview", artifact="scene")
  assert historical["objects"][0]["points"][0] == (-2, -2, -2)


def test_unsaved_usda_preview_uses_memory_and_relative_public_dependencies(tmp_path):

  initialize_project(tmp_path)
  _cube(tmp_path / "build/asset.usda", 4)
  scene = Usd.Stage.CreateNew(str(tmp_path / "build/main.usda"))
  UsdGeom.SetStageMetersPerUnit(scene, 1)
  UsdGeom.SetStageUpAxis(scene, UsdGeom.Tokens.z)
  scene.GetRootLayer().subLayerPaths.append("asset.usda")
  scene.Save()
  file = tmp_path / "build/main.usda"
  document = {"content": file.read_text(), "version": file_version(file)}
  unchanged = (tmp_path / "build/main.usda").read_bytes()
  content = document["content"] + '\nover "Cube" {\n  double size = 10\n}\n'
  preview = ScenePreview(tmp_path, "build")
  result = preview.read_file("build/main.usda", version=document["version"], content=content)
  assert result["objects"][0]["points"][0] == (-5, -5, -5)
  assert result["version"] == document["version"] and result["content_digest"] != document["version"]
  assert (tmp_path / "build/main.usda").read_bytes() == unchanged
  assert preview.read_file("build/main.usda", version=document["version"])["objects"][0]["points"][0] == (-2, -2, -2)
  with pytest.raises(ProjectError):
    preview.read_file("build/main.usda", content="{ incomplete USD")
  with pytest.raises(Conflict):
    preview.read_file("build/main.usda", version="stale", content=content)
  assert (tmp_path / "build/main.usda").read_bytes() == unchanged


@pytest.mark.parametrize("dependency", ["runs/secret.usda", ".cache/secret.usda", "studio/secret.usda", "dependencies/secret.usda"])
def test_current_and_unsaved_scenes_cannot_reference_private_build_storage(tmp_path, dependency):
  initialize_project(tmp_path)
  _cube(tmp_path / "build" / dependency, 20)
  scene = Usd.Stage.CreateNew(str(tmp_path / "build/main.usda"))
  scene.GetRootLayer().subLayerPaths.append(dependency)
  scene.Save()
  preview = ScenePreview(tmp_path, "build")
  with pytest.raises(ProjectError):
    preview.read_file("build/main.usda")
  with pytest.raises(ProjectError):
    preview.read_file("build/main.usda", content=(tmp_path / "build/main.usda").read_text())
  with pytest.raises(ProjectError):
    preview.read_file("build/" + dependency)


def test_scene_rpc_uses_file_version_and_previews_buffer_without_writing(tmp_path, monkeypatch):
  from texsys.studio import scene

  initialize_project(tmp_path)
  file = tmp_path / "build/scene.usda"
  _cube(file, 4)
  stage = Usd.Stage.Open(str(file))
  stage.GetPrimAtPath("/Cube").CreateAttribute("thickness", Sdf.ValueTypeNames.Double).Set(0.5)
  stage.Save()
  version = file_version(file)
  before = (tmp_path / "build/scene.usda").read_bytes()
  calls = []
  geometry = scene._geometry

  def observed_geometry(*args):
    calls.append(True)
    return geometry(*args)

  monkeypatch.setattr(scene, "_geometry", observed_geometry)
  with attached_domain(tmp_path) as request:
    query = {"path": "build/scene.usda", "version": version}
    current = request("domain.scene", query={**query, "view": "geometry"})
    assert current["status"] == "ready" and current["version"] == version
    assert current["properties_deferred"] is True
    assert "properties" not in current["objects"][0]
    expected = {**query, "revision": current["revision"], "ids": ["/Cube"]}
    details = request("domain.sceneProperties", body=expected)
    assert details["revision"] == current["revision"]
    full = request("domain.scene", query=query)
    assert details["properties"]["/Cube"] == full["objects"][0]["properties"]
    assert details["properties"]["/Cube"]["thickness"]["value"] == 0.5
    with pytest.raises(Conflict):
      request("domain.sceneProperties", body={**expected, "revision": "stale"})
    with pytest.raises(ProjectError):
      request("domain.sceneProperties", body={**expected, "ids": ["/missing"]})
    conditional = {**query, "view": "geometry", "revision": current["revision"]}
    assert request("domain.scene", query=conditional)["status"] == "unchanged"
    assert len(calls) == 1
    content = file.read_text().replace("double size = 4", "double size = 12")
    draft = request("domain.sceneDraft", body={**query, "content": content})
    assert draft["objects"][0]["points"][0] == (-6, -6, -6)
    assert draft["objects"][0]["properties"]["thickness"]["value"] == 0.5
    assert request("domain.scene", query=conditional)["status"] == "unchanged"
    assert len(calls) == 2 and file.read_bytes() == before
    with pytest.raises(Conflict):
      request("domain.scene", query={**query, "version": "stale"})


def test_cached_scene_reloads_when_only_a_sublayer_changes(tmp_path, monkeypatch):
  from texsys.studio import scene

  initialize_project(tmp_path)
  layer = tmp_path / "build/layer.usda"
  _cube(layer, 4)
  (tmp_path / "build/root.usda").write_text(
    '#usda 1.0\n(\n subLayers = [@layer.usda@]\n metersPerUnit = 1\n upAxis = "Z"\n)\n'
  )
  preview = ScenePreview(tmp_path, "build")
  baseline = preview.read_file("build/root.usda")
  reload = scene._scene_layers
  reloads = []

  def observed_reload(*args):
    reloads.append(True)
    return reload(*args)

  monkeypatch.setattr(scene, "_scene_layers", observed_reload)
  assert preview.read_file("build/root.usda", baseline["revision"])["status"] == "unchanged"
  assert reloads == []
  layer.write_text(layer.read_text().replace("double size = 4", "double size = 8"))
  updated = preview.read_file("build/root.usda", baseline["revision"], version=baseline["version"])
  assert updated["revision"] != baseline["revision"]
  assert updated["objects"][0]["points"][0] == (-4, -4, -4)
  assert len(reloads) == 1
  with pytest.raises(Conflict):
    preview.read_properties("build/root.usda", baseline["version"], baseline["revision"], ["/Cube"])
  assert preview.read_properties("build/root.usda", updated["version"], updated["revision"], ["/Cube"])["properties"] == {"/Cube": {}}
  assert len(reloads) == 1
  layer.unlink()
  with pytest.raises(ProjectError):
    preview.read_file("build/root.usda", updated["revision"])


def test_geometry_gate_enforces_clashes_coplanar_and_thin_overlays_while_allowing_solid_butt_joints(tmp_path):
  initialize_project(tmp_path)
  preview = ScenePreview(tmp_path, "build")

  def write_boxes(name: str, boxes: list[tuple[str, tuple[float, float, float], tuple[float, float, float], bool]]):
    path = tmp_path / "build" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    stage = Usd.Stage.CreateNew(str(path))
    UsdGeom.SetStageMetersPerUnit(stage, 1)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    for prim_name, lo, hi, env in boxes:
      cube = UsdGeom.Cube.Define(stage, f"/{prim_name}")
      cube.CreateSizeAttr(1)
      cube.AddTranslateOp().Set(Gf.Vec3d(*((a + b) / 2 for a, b in zip(lo, hi, strict=True))))
      cube.AddScaleOp(UsdGeom.XformOp.PrecisionDouble).Set(Gf.Vec3d(*(b - a for a, b in zip(lo, hi, strict=True))))
      if env:
        cube.GetPrim().SetCustomDataByKey("envelope", True)
    stage.Save()
    return f"build/{name}"

  # 1. Opposite-facing flush solid butt joint (>= 6mm thick, zero overlap) passes.
  rel = write_boxes("butt_ok.usda", [
    ("Body", (0, 0.012, 0), (0.6, 1.1, 2.0), False),
    ("Bezel", (0, 0.0, 0), (0.6, 0.012, 2.0), False),
  ])
  assert len(preview.read_file(rel)["objects"]) == 2

  # 2. Envelope containing an internal solid passes.
  rel = write_boxes("env_ok.usda", [
    ("Room", (0, 0, 0), (8, 5, 4), True),
    ("Rack", (1, 1, 0), (1.6, 2.2, 2.0), False),
  ])
  assert len(preview.read_file(rel)["objects"]) == 2

  # 3. 3D volume overlap (> 1mm) is rejected.
  rel = write_boxes("clash_fail.usda", [
    ("A", (0, 0, 0), (1, 1, 1), False),
    ("B", (0.95, 0, 0), (2, 1, 1), False),
  ])
  with pytest.raises(ProjectError, match="穿模/Clash"):
    preview.read_file(rel)

  # 4. Ultra-thin (< 6mm) overlay resting flush on backing face is rejected.
  rel = write_boxes("thin_fail.usda", [
    ("Floor", (0, 0, 0), (2, 2, 0.05), False),
    ("Strip", (0.2, 0.2, 0.05), (1.8, 1.8, 0.052), False),
  ])
  with pytest.raises(ProjectError, match="Z-Fighting"):
    preview.read_file(rel)
