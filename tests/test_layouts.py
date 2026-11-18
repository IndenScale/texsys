import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from texsys import api
from texsys.cli import app
from texsys.layouts import LayoutGenerator, GeneratedLayout, resolve_poses
from texsys.packages import TexsysPackage
from texsys.project import initialize_project

runner = CliRunner()

SYSTEM = {
  "schema_version": 2,
  "root": "Room",
  "components": {
    "Pump": {"ports": {
      "inlet": {"kind": "water", "direction": "in"},
      "outlet": {"kind": "water", "direction": "out"},
    }},
    "Room": {
      "instances": {"P1": {"component": "Pump"}, "P2": {"component": "Pump"}, "P3": {"component": "Pump"}},
      "connections": [{"id": "feed", "from": "P1.outlet", "to": "P2.inlet"}],
    },
  },
}
FRAME = {"reference": "L01/Plant", "units": "m", "up_axis": "Z"}


def project(tmp_path: Path, layout: dict | None = None) -> Path:
  initialize_project(tmp_path)
  write(tmp_path / "src" / "system.sdl.json", SYSTEM)
  if layout is not None:
    write(tmp_path / "src" / "plant.placement.json", layout)
  return tmp_path


def write(path: Path, data) -> None:
  path.parent.mkdir(parents=True, exist_ok=True)
  path.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def layout(**placements) -> dict:
  return {"schema_version": 1, "component": "system.sdl.json#Room", "frame": FRAME, "placements": placements}


def rules(root: Path) -> list[tuple[str, str]]:
  return [(item.rule, item.status) for item in api.check(root).diagnostics]


def edit(root: Path, source: str, operations: list) -> dict:
  state = api.read_design(root, source)
  request = {"version": 1, "source": source, "revision": state["revision"], "operations": operations}
  planned = api.plan_edit(root, request)
  if planned["status"] != "pass":
    return planned
  return api.apply_edit(root, request, planned["plan"])


def test_valid_layout_passes_check_and_resolves_relative_poses(tmp_path):
  root = project(tmp_path, layout(
    P1={"state": "fixed", "position": [2, 1, 0], "rotation_deg": 90},
    P2={"state": "fixed", "position": [1, 0, 0], "relative_to": "P1", "rotation_deg": 90},
    P3={"state": "unplaced"},
  ))
  result = api.check(root)
  assert result.status == "pass", result.as_dict()
  assert result.files == 2
  poses = resolve_poses(json.loads((root / "src/plant.placement.json").read_text()))
  assert poses["P2"] == {"state": "fixed", "position": [2.0, 2.0, 0.0], "rotation_deg": 180.0, "free": []}
  assert "P3" not in poses


@pytest.mark.parametrize(("placement", "message"), [
  ({"state": "unplaced", "position": [0, 0, 0]}, "unplaced record cannot declare position"),
  ({"state": "partial", "position": [0, 0, 0]}, "open degrees of freedom"),
  ({"state": "fixed", "position": [0, 0]}, "three finite numbers"),
  ({"state": "fixed", "position": [0, 0, 0], "free": ["x"]}, "Only partial"),
  ({"state": "moving"}, "fixed, partial or unplaced"),
  ({"state": "fixed", "position": [0, 0, 0], "origin": {"generator": "x"}}, "generator, files and inputs"),
])
def test_layout_schema_rejects_invalid_records(tmp_path, placement, message):
  root = project(tmp_path, layout(P1=placement))
  diagnostics = api.check(root).diagnostics
  assert any(item.rule == "S003" and message in item.message for item in diagnostics), diagnostics


def test_layout_references_owner_instances_and_acyclic_relatives(tmp_path):
  root = project(tmp_path, {**layout(Ghost={"state": "fixed", "position": [0, 0, 0]}), "component": "system.sdl.json#Room"})
  assert ("L017", "fail") in rules(root)
  write(root / "src/plant.placement.json", {**layout(), "component": "system.sdl.json#Missing"})
  assert ("L016", "fail") in rules(root)
  write(root / "src/plant.placement.json", layout(
    P1={"state": "fixed", "position": [0, 0, 0], "relative_to": "P2"},
    P2={"state": "fixed", "position": [0, 0, 0], "relative_to": "P1"},
    P3={"state": "fixed", "position": [0, 0, 0], "relative_to": "P3"},
  ))
  messages = [item.message for item in api.check(root).diagnostics if item.rule == "L018"]
  assert any("cycle" in message for message in messages)
  assert any("itself" in message for message in messages)
  write(root / "src/plant.placement.json", layout(
    P1={"state": "unplaced"}, P2={"state": "fixed", "position": [0, 0, 0], "relative_to": "P1"},
  ))
  assert any("unplaced" in item.message for item in api.check(root).diagnostics if item.rule == "L018")


def test_layout_files_share_canonical_formatting(tmp_path):
  root = project(tmp_path, layout())
  (root / "src/plant.placement.json").write_text(json.dumps(layout()), encoding="utf-8")
  assert api.lint(root).status == "fail"
  result = runner.invoke(app, ["format", "-p", str(root)])
  assert result.exit_code == 0, result.output
  assert api.lint(root).status == "pass"


def test_manual_layout_edits_place_move_and_remove(tmp_path):
  root = project(tmp_path)
  created = edit(root, "plant.placement.json", [
    {"op": "create-layout", "component": "system.sdl.json#Room", "frame": FRAME},
    {"op": "place", "id": "P1", "placement": {"state": "fixed", "position": [1, 2, 0]}},
    {"op": "unplace", "id": "P3"},
  ])
  assert created["applied"] is True, created
  assert "+++ b/src/plant.placement.json" in created["diff"]
  moved = edit(root, "plant.placement.json", [
    {"op": "place", "id": "P1", "placement": {"state": "partial", "position": [1.5, 2, 0], "free": ["x"]}},
  ])
  assert moved["applied"] is True
  document = api.read_design(root, "plant.placement.json")["document"]
  assert document["placements"]["P1"]["free"] == ["x"]
  assert api.check(root).status == "pass"

  unknown = edit(root, "plant.placement.json", [
    {"op": "place", "id": "Ghost", "placement": {"state": "fixed", "position": [0, 0, 0]}},
  ])
  assert unknown["status"] == "fail"
  assert unknown["diagnostics"][0]["rule"] == "L017"
  bad = edit(root, "plant.placement.json", [{"op": "place", "id": "P2", "placement": {"state": "unplaced"}}])
  assert bad["status"] == "fail" and bad["diagnostics"][0]["rule"] == "A_OPERATION"


def test_manual_topology_edits_import_connect_and_remove(tmp_path):
  root = project(tmp_path, layout(P2={"state": "fixed", "position": [0, 0, 0]}))
  blocked = edit(root, "system.sdl.json", [{"op": "remove-instance", "id": "P2"}])
  assert blocked["status"] == "fail"
  assert "connections of P2" in blocked["diagnostics"][0]["message"]

  still_placed = edit(root, "system.sdl.json", [
    {"op": "remove-connection", "id": "feed"}, {"op": "remove-instance", "id": "P2"},
  ])
  assert still_placed["status"] == "fail"
  assert still_placed["diagnostics"][0]["rule"] == "L017"
  assert edit(root, "plant.placement.json", [{"op": "remove-placement", "id": "P2"}])["applied"] is True
  removed = edit(root, "system.sdl.json", [
    {"op": "remove-connection", "id": "feed"}, {"op": "remove-instance", "id": "P2"},
  ])
  assert removed["applied"] is True, removed
  room = api.read_design(root)["document"]["components"]["Room"]
  assert set(room["instances"]) == {"P1", "P3"} and "connections" not in room

  library = root / "src" / "library" / "devices" / "valve.sdl.json"
  write(library, {"schema_version": 1, "root": "Valve", "components": {"Valve": {"ports": {
    "a": {"kind": "water", "direction": "in"}, "b": {"kind": "water", "direction": "out"},
  }}}})
  added = edit(root, "system.sdl.json", [
    {"op": "import-component", "id": "Valve", "path": "library/devices/valve.sdl.json"},
    {"op": "import-component", "id": "Valve", "path": "library/devices/valve.sdl.json"},
    {"op": "add-instance", "id": "V1", "component": "Valve"},
    {"op": "add-connection", "id": "through", "from": "P1.outlet", "to": "V1.a"},
  ])
  assert added["applied"] is True, added
  assert api.check(root).status == "pass"
  clash = edit(root, "system.sdl.json", [{"op": "import-component", "id": "Valve", "path": "library/x.sdl.json"}])
  assert clash["status"] == "fail" and "already refers" in clash["diagnostics"][0]["message"]


class RowPackage(TexsysPackage):
  name = "demo"
  version = "1.0.0"

  def __init__(self, generators):
    self._generators = generators

  def layout_generators(self):
    return self._generators


def row_generator(name="row", instances=("P1", "P2")):
  def run(root):
    rule = json.loads((root / "src" / "row.study.json").read_text())
    return GeneratedLayout({item: {"state": "fixed", "position": [index * rule["spacing_m"], 0, 0]}
                            for index, item in enumerate(instances)}, ("src/row.study.json",))
  return LayoutGenerator(name, "plant.placement.json", "system.sdl.json#Room", FRAME, run)


def test_generator_writes_owned_records_and_respects_manual_and_detached(tmp_path, monkeypatch):
  root = project(tmp_path, layout(P2={"state": "fixed", "position": [9, 9, 0]}))
  write(root / "src" / "row.study.json", {"spacing_m": 2})
  generators = [row_generator(instances=("P1", "P2", "P3"))]
  monkeypatch.setattr("texsys.packages.project_packages", lambda root: (RowPackage(generators),))

  preview = api.plan_generation(root, "demo:row")
  assert preview["status"] == "pass", preview
  assert preview["report"]["added"] == ["P1", "P3"]
  assert preview["report"]["kept_manual"] == [{"id": "P2", "differs": True,
                                               "generated": {"state": "fixed", "position": [2, 0, 0]}}]
  applied = api.apply_generation(root, "demo:row", preview["plan"])
  assert applied["applied"] is True
  placements = api.read_design(root, "plant.placement.json")["document"]["placements"]
  assert placements["P1"]["origin"]["generator"] == "demo:row"
  assert placements["P1"]["origin"]["files"] == ["src/row.study.json"]
  assert "origin" not in placements["P2"]
  assert api.check(root).status == "pass"

  write(root / "src" / "row.study.json", {"spacing_m": 3})
  stale = [item for item in api.check(root).diagnostics if item.rule == "L019"]
  assert {item.status for item in stale} == {"warning"} and len(stale) == 2
  assert api.check(root).status == "pass"

  assert edit(root, "plant.placement.json", [
    {"op": "place", "id": "P3", "placement": {"state": "fixed", "position": [0, 5, 0]}},
  ])["status"] == "fail"
  detached = edit(root, "plant.placement.json", [
    {"op": "detach", "id": "P3"},
    {"op": "place", "id": "P3", "placement": {"state": "fixed", "position": [0, 5, 0]}},
  ])
  assert detached["applied"] is True
  record = api.read_design(root, "plant.placement.json")["document"]["placements"]["P3"]
  assert record["position"] == [0, 5, 0] and record["detached_from"]["generator"] == "demo:row"

  again = api.plan_generation(root, "demo:row")
  assert again["report"]["updated"] == ["P1"]
  assert [item["id"] for item in again["report"]["kept_detached"]] == ["P3"]
  api.apply_generation(root, "demo:row", again["plan"])
  placements = api.read_design(root, "plant.placement.json")["document"]["placements"]
  assert placements["P1"]["position"] == [0, 0, 0] and placements["P3"]["position"] == [0, 5, 0]
  assert not [item for item in api.check(root).diagnostics if item.rule == "L019"]

  generators[:] = [row_generator(instances=("P2",))]
  shrink = api.plan_generation(root, "demo:row")
  assert shrink["report"]["removed"] == ["P1"]

  generators[:] = [row_generator(), row_generator("other", ("P1",))]
  api.apply_generation(root, "demo:row", api.plan_generation(root, "demo:row")["plan"])
  conflict = api.plan_generation(root, "demo:other")
  assert conflict["status"] == "fail" and "another generator" in conflict["diagnostics"][0]["message"]

  with pytest.raises(api.ProjectError, match="Plan digest differs"):
    api.apply_generation(root, "demo:row", "sha256:stale")
  with pytest.raises(api.ProjectError, match="Available: demo:other, demo:row"):
    api.plan_generation(root, "demo:missing")


def test_cli_generates_layout_with_preview_then_apply(tmp_path, monkeypatch):
  root = project(tmp_path)
  write(root / "src" / "row.study.json", {"spacing_m": 1.5})
  monkeypatch.setattr("texsys.packages.project_packages", lambda root: (RowPackage([row_generator()]),))
  preview = runner.invoke(app, ["design", "generate", "demo:row", "-p", str(root)])
  assert preview.exit_code == 0, preview.output
  plan = json.loads(preview.output)
  assert not (root / "src/plant.placement.json").exists()
  applied = runner.invoke(app, ["design", "generate", "demo:row", "--apply", plan["plan"], "-p", str(root)])
  assert applied.exit_code == 0, applied.output
  document = json.loads((root / "src/plant.placement.json").read_text())
  assert document["placements"]["P2"]["position"] == [1.5, 0, 0]
  inspect = runner.invoke(app, ["design", "inspect", "--source", "plant.placement.json", "-p", str(root)])
  assert json.loads(inspect.output)["document"]["component"] == "system.sdl.json#Room"
