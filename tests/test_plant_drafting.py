"""Exercise typed projections and real publication, including changes to SDL alone."""

import csv
import io
import json
import os
import subprocess
import sys
from copy import deepcopy
from pathlib import Path
import shutil
from xml.etree import ElementTree as ET

import ezdxf
import pytest

from project_process import build_project
from texsys.dependencies import lock_project
from texsys_plant_drafting import CATALOG, equipment_csv, connection_csv
from texsys_plant_drafting.export import cad, svg
from texsys_plant_drafting.graph import Invalid, Network, chain
from texsys_plant_drafting.layout import project
from texsys_plant_drafting.projection import project_sdl
from texsys_plant_drafting.review import review

ROOT = Path(__file__).resolve().parents[1]
EX = ROOT / "examples" / "plant-drafting"


def read(path):
  return json.loads(path.read_text())


def write(path, obj):
  path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def copied(tmp_path, name="plant-drafting"):
  target = tmp_path / name
  shutil.copytree(ROOT / "examples" / name, target, ignore=shutil.ignore_patterns("build"))
  manifest = target / "texsys.toml"
  manifest.write_text(manifest.read_text().replace("../../packages/", str(ROOT / "packages") + "/"))
  lock_project(target)
  return target


def station(count=3):
  """Modify instances and electrical/hydraulic wiring, never touch the drawing recipe."""
  model = read(EX / "src/system.sdl.json")
  plant = model["components"]["Plant"]
  for key in ["P1", "P2", "P3"]:
    del plant["instances"][key]
  plant["connections"] = []
  for n in range(1, count + 1):
    name = f"P{n}"
    plant["instances"][name] = {"component": "Pump"}
    for uid, a, b in [
      (f"IN{n}", "HDR1.pipe", name + ".inlet"),
      (f"OUT{n}", name + ".outlet", "HDR2.pipe"),
      (f"F{n}", "LV.bus", name + ".power"),
    ]:
      plant["connections"].append({"id": uid, "from": a, "to": b})
  return model


def recipe():
  return read(EX / "assets/book.json")


def layout():
  return read(EX / "assets/placement.json")


def data(count=3):
  return project_sdl(recipe(), station(count))


def build(project):
  result = build_project(project)
  assert result.status == "pass", result.report.read_text()
  return read(result.report)["targets"][0]


def test_native_target_tracks_model_and_placement_without_touching_the_kernel(tmp_path):
  root = copied(tmp_path)
  output = root / "build/plant"
  build(root)
  stable = (output / "plant.dxf").read_bytes()
  assert build(root)["execution"] == "cached"
  assert (output / "plant.dxf").read_bytes() == stable
  write(root / "src/system.sdl.json", station(4))
  assert build(root)["execution"] != "cached"
  scene = read(output / "drawing.json")
  assert len(scene["pages"][0]["nodes"]) == 4
  assert (output / "connections.csv").read_text() == connection_csv(scene["source"], scene["pages"])
  assert scene["pages"][0]["nodes"][0]["x"] == 180
  assert read(output / "system.sdl.json") == station(4)
  assert len(list(csv.reader(io.StringIO((output / "equipment.csv").read_text())))) == 5
  assert (output / "plant.dxf").read_bytes() != stable
  locks = layout()
  locks["PFD-01"]["pins"]["P1"] = {"x": 130}
  write(root / "assets/placement.json", locks)
  assert build(root)["execution"] != "cached"
  updated = read(output / "drawing.json")
  assert updated["source"] == scene["source"]
  assert updated["pages"][0]["nodes"][0]["x"] == 130
  locks["PFD-01"]["pins"]["P0"] = {"x": 5}
  write(root / "assets/placement.json", locks)
  result = build_project(root)
  assert result.status == "error"
  assert "LAYOUT.PIN" in (root / "build/diagnostics.json").read_text()
  write(root / "assets/placement.json", layout())
  build(root)


@pytest.mark.parametrize("count", range(1, 6))
def test_resize_station_from_one_to_five_pumps_with_no_drawing_changes(count):
  book = data(count)
  pages = project(book, layout())
  stats = review(book, pages)
  assert [p["objects"] for p in stats["checks"]] == [count, 7 * count, 3 * count + 2, 0]
  assert [len(p["routes"]) for p in pages] == [2 * count, 8 * count, 3 * count + 3, 0]
  assert all(s["status"] == "indeterminate" for s in stats["checks"][:3])
  assert stats["engineering_acceptance"] == "indeterminate"
  assert pages[0]["nodes"][0]["x"] == 180
  assert len({n["y"] for n in pages[0]["nodes"]}) == count
  assert [t[0] for t in list(csv.reader(io.StringIO(equipment_csv(book))))[1:]] == [f"P{i + 1}" for i in range(count)]
  source = station(count)
  source["components"]["Plant"]["connections"].reverse()
  reordered = project_sdl(recipe(), source)
  assert project(reordered, layout()) == pages


def test_manual_waypoints_and_branch_order_recompute_terminals_but_never_change_connectivity():
  source = data(2)
  original = deepcopy(source)
  changes = {
    "PFD-01": {
      "pins": {"P2": {"y": 75}},
      "order": ["P2"],
      "labels": {"P2": [5, 0]},
      "routes": {"HDR1>P2": [[62, 83.75], [62, 75]]},
    }
  }
  view = project(source, changes)
  review(source, view)
  assert source == original
  assert view[0]["nodes"][0]["id"] == "P2"
  assert view[0]["routes"][0]["points"][1:3] == [(62, 83.75), (62, 75)]
  assert view[0]["routes"][0]["points"][-1][1] == 75


@pytest.mark.parametrize(
  "edits,code",
  [
    ({"xyz": {}}, "LAYOUT.PIN"),
    ({"PFD-01": {"order": ["P1", "P1"]}}, "LAYOUT.PIN"),
    ({"PFD-01": {"pins": {"P1": {"y": 122.5}}}}, "PAPER.CLASH"),
    ({"PFD-01": {"pins": {"P2": {"x": 25}}}}, "LAYOUT.PIN"),
    ({"PFD-01": {"labels": {"P1": [0, -12]}}}, "PAPER.CLASH"),
    ({"PFD-01": {"routes": {"HDR1>P1": [[60, 99]]}}}, "PAPER.PORT"),
    ({"PID-01": {"routes": {"P1>missing": []}}}, "LAYOUT.PIN"),
    ({"PFD-01": {"labels": {"missing": [0, 0]}}}, "LAYOUT.PIN"),
    ({"PFD-01": {"objects": {}}}, "LAYOUT.PIN"),
  ],
)
def test_invalid_layout_never_silently_resets(edits, code):
  book = data()
  with pytest.raises(Invalid, match=code):
    review(book, project(book, edits))


def test_full_symbol_example_round_trips_all_block_types_and_ports(tmp_path):
  root = copied(tmp_path, "plant-symbols")
  build(root)
  out = root / "build/plant"
  doc = ezdxf.readfile(out / "plant.dxf")
  refs = [r for lay in doc.layouts for r in lay.query("INSERT")]
  assert len(refs) == len(CATALOG) == len({r.dxf.name for r in refs})
  assert {r.get_attrib_text("KIND") for r in refs} == set(CATALOG)
  for ref in refs:
    key = ref.get_attrib_text("KIND")
    item = CATALOG[key]
    assert item["version"] and item["reference"] and item["family"] and item["ports"]
    for name, port in item["ports"].items():
      att = ref.get_attrib("PORT_" + name.upper())
      assert att.dxf.text == port["kind"] + "/" + port["direction"]
      assert att.is_invisible
      assert tuple(att.dxf.insert - ref.dxf.insert)[:2] == pytest.approx((port["x"], -port["y"]))
  assert not doc.audit().has_errors


def test_dxf_bytes_reproducible_across_interpreters():
  pages = project(data())
  rendered = cad(pages).encode()
  code = (
    "import json, sys\n"
    "from texsys_plant_drafting.export import cad\n"
    "sys.stdout.buffer.write(cad(json.load(sys.stdin)).encode())\n"
  )
  for seed in ("0", "1", "2", "42"):
    output = subprocess.check_output(
      [sys.executable, "-c", code],
      input=json.dumps(pages).encode(),
      env={**os.environ, "PYTHONHASHSEED": seed},
      cwd=ROOT,
    )
    assert output == rendered, seed


def test_deterministic_dxf_and_attribute_bearing_evidence_views():
  pages = project(data())
  assert cad(pages) == cad(pages)
  evidence = ET.fromstring(svg(pages[1], review=True))
  assert {t.get("data-owner") for t in evidence if t.get("data-basis") == "?"} >= {"P1", "P1>NR-P1"}
  assert "data-basis" not in svg(pages[1])


@pytest.mark.parametrize(
  "error,code",
  [
    ("pump_missing", "BOOK.SDL"),
    ("tap", "PID.TAP"),
    ("edge_end", "LINK.END"),
    ("media", "LINK.MEDIA"),
    ("train", "PID.TRAIN"),
    ("act", "PID.ACT"),
    ("unreferenced", "LIST.COVER"),
    ("unverified", "BOOK.SOURCE"),
    ("reference", "BOOK.REF"),
    ("total", "SLD.TABLE"),
    ("wrong_protection", "SLD.PROTECT"),
    ("limits", "SLD.TABLE"),
    ("no_return", "PFD.RETURN"),
    ("wrong_terminal", "SLD.RADIAL"),
    ("legend", "LEGEND.COVER"),
    ("duplicate", "BOOK.ID"),
    ("unsupported", "LINK.PORT"),
    ("sensor", "PID.TAP"),
    ("basis", "BOOK.SOURCE"),
    ("recirculation", "PFD.PATH"),
    ("repeat", "LINK.END"),
  ],
)
def test_rejects_semantic_faults(error, code):
  book = data()
  pfd, pid, sld, eq = book["sheets"]
  obj = book["objects"]
  if error == "pump_missing":
    pfd["project"] = {"medium": "water"}
  if error == "tap":
    pid["taps"][0][0] = "HDR2"
  if error == "sensor":
    obj["PI-P1B"]["kind"] = "PT"
  if error == "edge_end":
    pfd["links"][0][0] = "missing"
  if error == "media":
    pfd["links"][0][2] = "AC"
  if error == "train":
    obj["NR-P1"]["kind"] = "gate"
  if error == "act":
    obj["CV1"] = dict(name="调节", kind="control-valve", basis="?")
    pid["links"].remove(["NR-P1", "HV-P1B", "W"])
    pid["links"].extend(chain(["NR-P1", "CV1", "HV-P1B"], "W"))
  if error == "unreferenced":
    eq["tags"].pop()
  if error == "unverified":
    obj["P2"]["basis"] = "X"
  if error == "reference":
    pid["refs"].append("ZZ")
  if error == "total":
    sld["feeders"]["QF-P1"].update(current=20, limit=10)
  if error == "limits":
    sld["feeders"]["QF-P1"].update(current=-2)
  if error == "wrong_protection":
    obj["QF-P1"]["kind"] = "isolator"
  if error == "no_return":
    pfd["closed"] = True
  if error == "wrong_terminal":
    obj["M-P3"]["kind"] = "vfd"
  if error == "legend":
    book["sheets"].append(dict(id="L", title="图例", caption="说明", profile="LEGEND", symbols=["pump"]))
  if error == "duplicate":
    eq["id"] = "pfd-01"
  if error == "unsupported":
    obj["P3"]["kind"] = "ct"
  if error == "basis":
    pfd["link_basis"] = "X"
  if error == "recirculation":
    next(r for r in pfd["links"] if r[0] == "P1")[1] = "HDR1"
  if error == "repeat":
    pfd["links"].append(pfd["links"][0])
  with pytest.raises(Invalid, match=code):
    review(book, project(book))


@pytest.mark.parametrize(
  "scenario", ["duplicate", "no_match", "provenance", "collapse", "implicit", "override", "no_supply", "excess"]
)
def test_projection_never_drops_model_connections_or_authors_evidence(scenario):
  book = recipe()
  model = station()
  instances = book["instances"][0]
  if scenario == "duplicate":
    book["objects"]["P1"] = dict(kind="pump", basis="?", name="P1")
  if scenario == "no_match":
    instances["component"] = "Foreign"
  if scenario == "provenance":
    instances["objects"]["HV-{id}A"]["basis"] = "A"
  if scenario == "collapse":
    book["sheets"][0]["project"]["contract"] = ["P1"]
  if scenario == "implicit":
    book["sheets"][0]["links"] = []
  if scenario == "override":
    book["sheets"][0]["project"]["media"] = {"P0>X": "CHWR"}
  if scenario == "no_supply":
    model["components"]["Plant"]["connections"].pop()
  if scenario == "excess":
    model = station(6)
  with pytest.raises(Invalid):
    result = project_sdl(book, model)
    review(result, project(result))


def simple(profile, kinds, links, **kwargs):
  b = recipe()
  b.pop("instances")
  b["objects"] = {t: dict(kind=k, name=t, basis="?") for t, k in kinds.items()}
  b["sheets"] = [dict(id="T01", profile=profile, title="专业对照", caption="研究试排", links=links, **kwargs)]
  return b


@pytest.mark.parametrize("media,profile", [("FH", "FIRE"), ("W", "WATER")])
def test_non_station_holdout_and_mixed_network_rejection(media, profile):
  kinds = {"A": "header", "B": "header", "V": "gate", "NR": "check", "T": "hydrant" if profile == "FIRE" else "tank"}
  book = simple(
    profile, kinds, chain(["A", "V", "NR", "T", "B"], media), headers=["A", "B"], streams={"V": dict(id="F1", flow=2.8)}
  )
  review(book, project(book))
  book["sheets"][0]["links"][0][2] = "AC"
  with pytest.raises(Invalid, match="LINK.MEDIA"):
    project(book)


def test_controller_rank_and_wrong_signal_class():
  kinds = {"TT-5": "TT", "PLC": "plc", "D": "drive"}
  book = simple(
    "CTRL",
    kinds,
    [["TT-5", "PLC", "AI"], ["PLC", "D", "AO"]],
    points={"TT-5>PLC": dict(id="T01", name="温度"), "PLC>D": dict(id="D01", name="转速")},
  )
  pages = project(book)
  report = review(book, pages)
  assert set(e["medium"] for e in pages[0]["routes"]) == {"AI", "AO"}
  assert report["checks"][0]["open_items"]
  book["sheets"][0]["links"][0][2] = "DI"
  with pytest.raises(Invalid, match="CTRL.IO"):
    project(book)


def test_functional_dag_and_cycle():
  book = simple(
    "BFD",
    dict(A="block", B="block", C="block", D="block"),
    [["A", "B", "ENERGY"], ["A", "C", "ENERGY"], ["C", "D", "HEAT"], ["B", "D", "HEAT"]],
    summary=[["用能", "设备", "待核", "研究"]],
  )
  review(book, project(book))
  book["sheets"][0]["links"].append(["D", "A", "FLOW"])
  with pytest.raises(Invalid, match="BFD.FLOW"):
    project(book)


def test_closed_loop_with_signed_bypass_and_head_reversal():
  book = simple(
    "PFD",
    dict(A="header", B="header", E="evaporator", C="coil", D="bypass"),
    [
      ["A", "E", "CHWR"],
      ["E", "B", "CHWS"],
      ["B", "C", "CHWS"],
      ["C", "A", "CHWR"],
      ["B", "D", "BP"],
      ["D", "A", "BP"],
    ],
    closed=True,
    streams={"E": dict(id="L1", flow=20), "C": dict(id="L2", flow=28), "D": dict(id="L3", flow=-8)},
  )
  p = project(book)
  review(book, p)
  assert {e["id"] for e in p[0]["routes"] if e["reverse"]} == {"B>D", "D>A"}
  b = book["sheets"][0]
  b["streams"]["D"]["flow"] = 8
  with pytest.raises(Invalid, match="PFD.RETURN"):
    Network(book, b)
  b["links"][0][2] = "CHWS"
  with pytest.raises(Invalid, match="LINK.MEDIA"):
    Network(book, b)


def test_corrupted_geometry_cannot_pass_by_count_alone():
  book = data()
  p = project(book)
  p[1]["routes"][1]["points"][0] = (9, 3)
  with pytest.raises(Invalid, match="PAPER.PORT"):
    review(book, p)


@pytest.mark.parametrize(
  "fault,rule",
  [
    (None, None),
    ("inverted", "CEM.IDENTITY"),
    ("unmatched", "CEM.COVER"),
    ("negative", "CEM.TIMING"),
    ("duplicate", "CEM.IDENTITY"),
    ("source", "CEM.IDENTITY"),
  ],
)
def test_cause_effect_maps_back_to_each_io_channel(fault, rule):
  book = read(ROOT / "examples/plant-interfaces/assets/book.json")
  matrix = next(p for p in book["sheets"] if p["profile"] == "CEM")
  rows = matrix["causes"]
  if fault == "inverted":
    rows[0]["input"] = "AO-01"
  if fault == "unmatched":
    rows[0]["actions"] = {}
  if fault == "negative":
    rows[1]["delay_s"] = -1
  if fault == "duplicate":
    rows.append(deepcopy(rows[0]))
  if fault == "source":
    matrix["control"] = "L-01"
  if fault:
    with pytest.raises(Invalid, match=rule):
      project(book)
  else:
    result = review(book, project(book))
    assert any(k["profile"] == "CEM" and k["open_items"] for k in result["checks"])


def test_eight_units_continue_on_the_same_headers_and_bus_without_dropping_manual_edits(tmp_path):
  root = copied(tmp_path)
  write(root / "src/system.sdl.json", station(8))
  write(
    root / "assets/placement.json",
    {"PFD-01": {"order": ["P3"], "pins": {"P8": {"x": 157}}}, "PID-01": {"labels": {"P8": [2, 0]}}},
  )
  build(root)
  model = read(root / "build/plant/drawing.json")
  pages = {p["id"]: p for p in model["pages"]}
  assert list(pages) == ["PFD-01", "PFD-01-2", "PID-01", "PID-01-2", "E-01", "E-01-2", "EQ-01"]
  assert pages["PFD-01"]["nodes"][0]["id"] == "P3"
  assert next(n for n in pages["PFD-01-2"]["nodes"] if n["id"] == "P8")["x"] == 157
  assert pages["PID-01-2"]["edits"]["labels"] == {"P8": [2, 0]}
  for i in ("PFD-01", "PID-01", "E-01"):
    assert i + "-2" in [r["to"] for r in pages[i]["refs"]]
    assert i in [r["to"] for r in pages[i + "-2"]["refs"]]
  for profile, count in [("PID", 16), ("SLD", 8), ("PFD", 16)]:
    src = [k for s in model["source"]["sheets"] if s["profile"] == profile for r in s["trace"] for k in r["source"]]
    assert len(src) == len(set(src)) == count
  assert len(model["source"]["sheets"][-1]["tags"]) == 8


def test_switch_requires_two_separate_feeds_and_an_explicit_destination():
  book = read(ROOT / "examples/plant-interfaces/assets/book.json")
  elec = next(s for s in book["sheets"] if s["profile"] == "SLD")
  p = next(v for v in project(book) if v["id"] == elec["id"])
  assert {e["ports"][1] for e in p["routes"] if e["dst"] == "AT-01"} == {"in_a", "in_b"}
  assert any(v["rule"] == "SLD.TRANSFER" for v in p["alerts"])
  elec["transfer"]["inputs"] = ["U-A", "U-A"]
  with pytest.raises(Invalid, match="SLD.TRANSFER"):
    project(book)
  elec["transfer"]["inputs"][1] = "G-B"
  next(e for e in elec["links"] if e[0] == "IQ-B")[1] = "BUS"
  with pytest.raises(Invalid, match="SLD.RADIAL"):
    project(book)


def test_semantic_ports_touch_the_visible_body():
  from itertools import pairwise
  from math import atan2, degrees, dist

  def gaps(point, op):
    if op["op"] == "arc":
      x, y = op["points"][0]
      if (degrees(atan2(point[1] - y, point[0] - x)) - op["start"]) % 360 <= op["sweep"] + 1e-7:
        yield abs(dist(point, (x, y)) - op["r"])
    if op["op"] == "circle":
      yield abs(dist(point, op["points"][0]) - op["r"])
    if op["op"] != "line":
      return
    for a, b in pairwise(op["points"]):
      v = [b[i] - a[i] for i in range(2)]
      along = sum((point[i] - a[i]) * v[i] for i in range(2))
      ratio = max(0, min(1, along / (sum(q * q for q in v) or 1)))
      yield dist(point, [a[i] + ratio * v[i] for i in range(2)])

  for key, symbol in CATALOG.items():
    for port, spec in symbol["ports"].items():
      gap = min(d for op in symbol["primitives"] for d in gaps([spec["x"], spec["y"]], op))
      assert gap < 0.05, (key, port, gap)


def test_auxiliary_lines_must_clear_measurements():
  book = data(5)
  pages = project(book)
  pid = pages[1]
  assert not [x for x in pid["items"] if x["layer"] == "ZONE"]
  pi = next(n for n in pid["nodes"] if n["kind"] == "PI")
  pid["items"].append(dict(op="line", layer="ZONE", w=0.13, owner="", points=[[44, pi["y"]], [370, pi["y"]]]))
  with pytest.raises(Invalid, match="PAPER.CLASH"):
    review(book, pages)


def liquid_recipe():
  example = ROOT / "examples/plant-liquid"
  return read(example / "assets/book.json"), read(example / "src/system.sdl.json")


def test_liquid_port_definitions_agree_with_reusable_hvac_modules():
  book, model = liquid_recipe()
  for name, symbol in [("liquid-cooled-rack", "liquid-rack"), ("coolant-distribution-unit", "cdu")]:
    cells = ROOT / "packages/hvac-equipment/src/library/modules"
    source = read(cells / name / f"{name}.sdl.json")
    key = source["root"]
    ports = source["components"][key]["ports"]
    wet = {name: p for name, p in ports.items() if p["kind"] in ("fws", "tcs")}
    assert model["components"][key]["ports"] == wet
    for tag, point in CATALOG[symbol]["ports"].items():
      assert point["direction"] == ports[tag]["direction"]
      assert ports[tag]["kind"] == {"ac": "ac-power"}.get(point["kind"], point["kind"])
  source = project_sdl(book, model)
  scene = project(source)
  review(source, scene)
  assert len(scene[0]["routes"]) == 16
  assert len(scene[0]["nodes"]) == 10


def test_crossed_rack_return_is_not_a_valid_loop_even_when_all_ports_are_used():
  book, model = liquid_recipe()
  edges = model["components"]["LiquidPlant"]["connections"]
  a, b = [e for e in edges if e["from"].startswith("RK1.tcs_out")]
  a["from"], b["from"] = b["from"], a["from"]
  # A type-correct graph with both ports connected is still the wrong engineering circuit.
  source = project_sdl(book, model)
  with pytest.raises(Invalid, match="LIQUID.PORT"):
    project(source)


def test_broken_wet_families_do_not_silently_relabel_to_generic_water():
  book, model = liquid_recipe()
  model["components"]["LiquidPlant"]["connections"][0]["to"] = "CDU1A.tcs_return"
  with pytest.raises(Invalid, match="BOOK.SDL"):
    project_sdl(book, model)


def test_field_evidence_does_not_inherit_function_for_spec_or_duty():
  source = data()
  source["sources"] = {"REF": "现场用途证据", "SPEC": "选型工况"}
  pump = source["objects"]["P1"]
  pump.update(basis="REF", name_basis="?", detail="Q 48 m3/h", process="Q 48 m3/h")
  pages = project(source)
  pump_view = ET.fromstring(svg(pages[0], review=True))
  marks = [n for n in pump_view if n.get("data-owner") == "P1"]
  assert {n.get("data-basis") for n in marks if not n.get("data-field")} == {"REF"}
  assert {(n.get("data-field"), n.get("data-basis")) for n in marks if n.get("data-field")} == {
    ("name", "?"),
    ("process", "?"),
  }
  cells = list(csv.reader(io.StringIO(equipment_csv(source))))
  assert cells[0][-2:] == ["功能依据", "参数依据"]
  assert next(row for row in cells if row[0] == "P1")[-2:] == ["REF", "?"]
  pump.update(detail_basis="SPEC", process_basis="SPEC")
  marks = ET.fromstring(svg(project(source)[0], review=True))
  assert any(
    n.get("data-owner") == "P1" and n.get("data-field") == "process" and n.get("data-basis") == "SPEC" for n in marks
  )
  assert next(row for row in csv.reader(io.StringIO(equipment_csv(source))) if row[0] == "P1")[-2:] == ["REF", "SPEC"]
  pump.update(process_basis="missing")
  with pytest.raises(Invalid, match="BOOK.SOURCE"):
    project(source)


def test_every_single_line_boundary_has_evidence():
  for p in project(data()):
    if p["profile"] != "SLD":
      continue
    evidence = ET.fromstring(svg(p, review=True))
    assert {n.get("data-owner") for n in evidence if n.get("data-basis")} == set(p["basis"]) | {
      e["id"] for e in p["routes"]
    }


def test_connection_register_distinguishes_parent_edges_from_inserted_devices():
  book = data()
  pages = project(book)
  rows = list(csv.DictReader(io.StringIO(connection_csv(book, pages).lstrip("\ufeff"))))
  by_id = {(r["图号"], r["连接标识"]): r for r in rows}
  assert len(rows) == len(by_id) == sum(len(p["routes"]) for p in pages)
  assert by_id["PFD-01", "HDR1>P1"]["图面来源"] == "直连"
  for edge in ["HDR1>HV-P1A", "HV-P1A>YS-P1", "YS-P1>P1"]:
    r = by_id["PID-01", edge]
    assert (r["SDL连接链"], r["图面来源"], r["连接依据"]) == ("IN1", "展开", "?")
  assert any(r["图面来源"] == "取样" and not r["SDL连接链"] for r in rows)


def test_tabular_lines_have_a_separate_reproducible_paper_weight():
  for page in project(data()):
    weights = {
      op["w"]
      for op in page["items"]
      if op["op"] == "line" and op["layer"] == "TABLE" and not op.get("fill") and len(op["points"]) == 2
    }
    assert min(weights) >= 0.25 and max(weights) > min(weights)


def test_lettered_devices_use_instance_attributes_and_no_inferred_control_law():
  kinds = {"TT-16A": "TT", "TIC-16A": "controller", "D": "drive"}
  b = simple(
    "CTRL",
    kinds,
    [["TT-16A", "TIC-16A", "AI"], ["TIC-16A", "D", "AO"]],
    points={"TT-16A>TIC-16A": dict(id="TI01", name="温度"), "TIC-16A>D": dict(id="OUT2", name="调节")},
  )
  pages = project(b)
  review(b, pages)
  dxf = ezdxf.read(io.StringIO(cad(pages)))
  ref = next(r for r in dxf.layouts.get("T01").query("INSERT") if r.get_attrib_text("TAG") == "TIC-16A")
  assert (ref.get_attrib_text("FUNCTION"), ref.get_attrib_text("LOOP")) == ("TIC", "16A")
  assert not ref.get_attrib("FUNCTION").is_invisible
  before = ref.get_attrib("LOOP").dxf.insert
  ref.translate(8, 3, 0)
  assert ref.get_attrib("LOOP").dxf.insert.isclose(before + (8, 3, 0))
  assert ">PID<" not in svg(pages[0])
  next(t for t in pages[0]["items"] if t.get("attribute") == "LOOP")["text"] = "17"
  with pytest.raises(Invalid, match="PAPER.FACE"):
    review(b, pages)


def test_legend_uses_only_emitted_lines_and_rejects_forged_sample():
  b = data(1)
  symbols = sorted(set(v["kind"] for v in b["objects"].values()) & CATALOG.keys())
  b["sheets"].append(dict(id="LEG", profile="LEGEND", title="设备与测量", symbols=symbols, caption="本册线型"))
  pages = project(b)
  review(b, pages)
  lines = [x for x in pages[-1]["items"] if "sample" in x]
  assert {s["sample"] for s in lines} == {"W", "AC", "SENSE"}
  lines[0]["w"] += 0.3
  with pytest.raises(Invalid, match="LEGEND.MEDIA"):
    review(b, pages)


def test_schedule_joins_electrical_and_water_on_endpoint_not_description():
  b = data(2)
  pfd, _, sld, listing = b["sheets"]
  pfd["streams"]["P1"].update(flow=45.9, head=20.0)
  sld["feeders"]["QF-P1"].update(current=25.0, limit=52, kw=15)
  listing["duties"] = {"P1": {"process": pfd["id"], "supply": sld["id"], "feeder": "F-P1"}}
  review(b, project(b))
  values = {r["位号"]: r for r in csv.DictReader(io.StringIO(equipment_csv(b).lstrip("\ufeff")))}
  assert (values["P1"]["流量 m³/h"], values["P1"]["电流 A"]) == ("45.90", "25.00")
  assert values["P2"]["电流 A"] == ""
  listing["duties"]["P1"]["feeder"] = "F-P2"
  with pytest.raises(Invalid, match="LIST.DUTY"):
    project(b)


@pytest.mark.parametrize("bad", [dict(r_ohm=0.002), dict(x_ohm=0.1), dict(voltage_v=380, nominal_v=400, drop_pct=0.5)])
def test_missing_impedance_or_stale_voltage_rejected(bad):
  b = data(2)
  b["sheets"][2]["feeders"]["QF-P1"].update(bad)
  with pytest.raises(Invalid, match="SLD.TABLE"):
    project(b)


def test_cut_flows_obey_connection_direction_and_exclude_zero_bypass():
  b = simple(
    "PFD",
    dict(R="header", S="header", E="evaporator", L="coil", X="bypass"),
    [
      ["R", "E", "CHWR"],
      ["E", "S", "CHWS"],
      ["S", "L", "CHWS"],
      ["L", "R", "CHWR"],
      ["S", "X", "BP"],
      ["X", "R", "BP"],
    ],
    headers=["R", "S"],
    closed=True,
    streams={
      "E": dict(id="H1", flow=20, order=1),
      "X": dict(id="H3", flow=0, order=2),
      "L": dict(id="H2", flow=20, order=3),
    },
  )
  p = project(b)[0]
  assert not any(r["arrow"] for r in p["routes"] if "X" in r["id"])
  st = b["sheets"][0]["streams"]
  st["X"]["flow"] = -25
  st["L"]["flow"] = 45
  p = project(b)[0]
  assert [v["header_flow"]["net_m3_h"] for v in p["items"] if "header_flow" in v] == [-20, -45, 20, 45]
  st["E"]["equivalent"] = {"tag": "E", "length_m": 15, "inside_mm": 0, "velocity_m_s": 0.6}
  with pytest.raises(Invalid, match="PFD.VALUE"):
    project(b)
