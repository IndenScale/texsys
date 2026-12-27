"""Open, explicitly bounded sheets and contracted service paths share the locked drawing target."""

import csv
from dataclasses import asdict
import io
import json

import pytest

from test_plant_drafting import build, copied, read, write, station, recipe
from project_process import build_project
from texsys.dependencies import lock_project
from texsys_datacenter.service_routes import Box, Link, Port
from texsys_datacenter.service_study import evaluate_services
from texsys_plant_drafting import connection_csv
from texsys_plant_drafting.export import cad
from texsys_plant_drafting.graph import Invalid
from texsys_plant_drafting.layout import project
from texsys_plant_drafting.projection import project_sdl
from texsys_plant_drafting.review import review
from texsys_plant_drafting.service_projection import bind_services, route_csv


def interface():
  book = recipe()
  del book["instances"]
  book["objects"] = {
    tag: dict(kind=k, basis="?", name=k) for tag, k in [("Y", "water-supply"), ("X", "pump"), ("A", "gate")]
  }
  book["sources"] = {"E": "边界表"}
  book["sheets"] = [
    dict(
      id="MAP",
      title="开式支路",
      short="开式",
      caption="回水未确认",
      profile="INTERFACE",
      discipline="PFD",
      links=[["X", "A", "W"], ["Y", "X", "W"]],
      edge_basis={"Y>X": "E", "X>A": "?"},
      open={"A.out": "接驳待核"},
      groups={"泵组": "接口延伸范围待核"},
      contracts={key: dict(flow="给水", group="泵组", ports=["out", "in"]) for key in ("Y>X", "X>A")},
    )
  ]
  return book


def test_rank_from_connectivity_and_independent_evidence_survives_cad():
  book = interface()
  pages = project(book, {})
  page = pages[0]
  assert [n["id"] for n in sorted(page["nodes"], key=lambda v: v["x"])] == ["Y", "X", "A"]
  assert {r["id"]: r["basis"] for r in page["routes"]} == book["sheets"][0]["edge_basis"]
  assert [p["cut"] for p in page["items"] if "cut" in p] == ["A.out"]
  assert "BASIS=E" in cad(pages)
  assert "E" in connection_csv(book, pages)
  assert review(book, pages)["checks"][0]["status"] == "indeterminate"
  book["sheets"][0]["links"].reverse()
  edit = {"MAP": {"bands": [{"at": 92, "tags": ["A", "Y", "X"], "span": [55, 350]}], "pins": {"X": {"x": 176}}}}
  adjusted = project(book, edit)[0]
  assert next(n["x"] for n in adjusted["nodes"] if n["id"] == "X") == 176
  assert adjusted["edits"] == edit["MAP"]
  assert all(n["y"] == 92 for n in adjusted["nodes"])


@pytest.mark.parametrize(
  ("fault", "rule"),
  [
    ("open", "MAP.CUT"),
    ("reason", "MAP.CUT"),
    ("port", "LINK.PORT"),
    ("field", "BOOK.SOURCE"),
    ("wrong", "LINK.MEDIA"),
    ("duplicate", "BOOK.SOURCE"),
    ("conflict", "BOOK.SOURCE"),
    ("stale", "LAYOUT.PIN"),
    ("bands", "LAYOUT.PIN"),
    ("hole", "MAP.CUT"),
    ("facts", "BOOK.SOURCE"),
  ],
)
def test_interface_rejects_underdeclared_or_mismatched_contracts(fault, rule):
  b = interface()
  s = b["sheets"][0]
  edit = {}
  if fault == "open":
    s["open"] = {}
  if fault == "reason":
    s["open"]["A.out"] = "  "
  if fault == "port":
    s["contracts"]["Y>X"]["ports"] = ["out", "out"]
  if fault == "field":
    s["edge_basis"]["Y>X"] = "Other"
  if fault == "wrong":
    s["links"][0][2] = "RES"
  if fault == "duplicate":
    s["edge_basis"]["A>X"] = "?"
  if fault == "conflict":
    s["link_basis"] = "E"
  if fault == "stale":
    edit = {"MAP": {"mirror": ["OLD"]}}
  if fault == "bands":
    edit = {"MAP": {"bands": [{"at": 92, "tags": ["Y", "X"], "span": [55, 350]}]}}
  if fault == "hole":
    del s["contracts"]["X>A"]
  if fault == "facts":
    s["fact_tags"] = ["A"]
  with pytest.raises(Invalid, match=rule):
    project(b, edit)


def pump_case():
  units = [
    Box("HDR1", (-1, 0, 0), (1, 2, 1)),
    Box("LV", (-1, -2, 0), (1, -0.5, 1)),
    Box("P1", (7, -2, 0), (9, 2, 1)),
    Box("HDR2", (15, -2, 0), (17, 2, 1)),
  ]
  links = [
    Link("a", Port("HDR1", "pipe", (0, 1, 1)), Port("P1", "inlet", (7.5, 1, 1)), (2,), 0.14, 0.5, 0.25),
    Link("b", Port("P1", "outlet", (8.5, 1, 1)), Port("HDR2", "pipe", (16, 1, 1)), (2,), 0.14, 0.5, 0.25),
    Link("c", Port("LV", "bus", (0, -1, 1)), Port("P1", "power", (8, -1, 1)), (2.6,), 0.06, 0.5, 0.2),
  ]
  declared = dict(
    schema_version=1,
    geometry=dict(
      world=asdict(Box("room", (-2, -4, 0), (18, 4, 4))),
      units=list(map(asdict, units)),
      links=list(map(asdict, links)),
      obstacles=[],
      x=[],
      y=[-3, 0, 3],
      clearance_m=0.1,
    ),
    branches=[
      dict(kind="water", id="P1", legs=["a", "b"], parameters=dict(inside_m=0.18, k_equipment=4, k_elbow=0.5)),
      dict(
        kind="phase",
        id="F1",
        legs=["c"],
        parameters=dict(
          area_mm2=16,
          metal_c=45,
          rho20_ohm_m=1.7e-8,
          alpha_per_k=0.004,
          ac_multiplier=1,
          x_ohm_m=0.00008,
          terminal_r_ohm=0.00025,
        ),
      ),
    ],
  )
  declared = json.loads(json.dumps(declared))
  result = json.loads(json.dumps(evaluate_services(declared)))
  model = station(1)
  root = model["components"]["Plant"]
  book = recipe()
  eq = result["branches"]["P1"]["network"]
  f = result["branches"]["F1"]["network"]
  for key, ref, values, units in [
    ("P1", root["instances"]["P1"], eq, dict(length_m="m", diameter_mm="mm", k_minor="1")),
    ("F1", root["connections"][2], f, dict(r_ohm="Ohm", x_ohm="Ohm")),
  ]:
    ref["parameters"] = {
      k: dict(state="known", value=v, unit=units[k], source="services.json#" + key) for k, v in values.items()
    }
  model["components"]["Pump"]["behavior"] = dict(
    state="known",
    reference="services.json",
    source="services.json",
    parameters={
      k: dict(source="services.json", state="unknown", unit=x["unit"])
      for k, x in root["instances"]["P1"]["parameters"].items()
    },
  )
  template = book["instances"][0]["sheets"]
  template["PFD-01"]["streams"]["{id}"]["equivalent"] = dict(
    tag="{id}", length_m=eq["length_m"], inside_mm=180, velocity_m_s=1.0
  )
  template["E-01"]["feeders"]["QF-{id}"].update(id="F1", **f)
  return book, model, declared, result


def test_locked_service_report_and_csv_recompute_on_input_change(tmp_path):
  src, model, declared, result = pump_case()
  book = project_sdl(src, model)
  bind_services(book, model, declared, result)
  assert [r[3] for r in list(csv.reader(io.StringIO(route_csv(book))))[1:]] == ["a", "b", "c"]
  folder = copied(tmp_path)
  manifest = folder / "texsys.toml"
  manifest.write_text(
    manifest.read_text().replace(
      'model="src/system.sdl.json"',
      'model="src/system.sdl.json", services="assets/report.json", service_input="assets/route.json"',
    )
  )
  write(folder / "src/system.sdl.json", model)
  for name, value in [("report", result), ("route", declared), ("book", src), ("placement", {})]:
    write(folder / f"assets/{name}.json", value)
  lock_project(folder)
  build(folder)
  out = folder / "build/plant"
  assert read(out / "drawing.json")["service_basis"] == dict(services=result, service_input=declared)
  assert (out / "service-routes.csv").read_text() == route_csv(book)
  assert build(folder)["execution"] == "cached"
  declared["geometry"]["clearance_m"] += 0.01
  write(folder / "assets/route.json", declared)
  failure = build_project(folder)
  assert failure.status != "pass"
  assert "BOOK.SERVICE" in (folder / "build/diagnostics.json").read_text()
  updated = evaluate_services(declared)
  write(folder / "assets/report.json", updated)
  assert build(folder)["execution"] != "cached"
  assert updated["input_digest"] in (out / "service-routes.csv").read_text()


@pytest.mark.parametrize(
  "fault",
  [
    "omitted",
    "stale",
    "arc",
    "port",
    "water",
    "phase",
    "duplicate",
    "terminal",
    "current",
    "diameter",
    "drawing",
    "branch",
    "alias",
    "unit",
    "kind",
    "bore",
    "network",
    "basis",
  ],
)
def test_service_series_overrides_rejected(fault):
  src, model, d, r = pump_case()
  book = project_sdl(src, model)
  root = model["components"]["Plant"]
  pipe = r["branches"]["P1"]
  f = r["branches"]["F1"]
  if fault == "omitted":
    del r["routes"]["a"]
  if fault == "stale":
    d["geometry"]["clearance_m"] += 0.1
  if fault == "arc":
    r["routes"]["b"]["points"][1][2] += 0.1
  if fault == "port":
    root["connections"][1]["from"] = "P1.inlet"
  if fault == "water":
    pipe["extracted"]["k_bends"] += 1
  if fault == "phase":
    f["network"]["r_ohm"] += 0.00025
  if fault == "duplicate":
    f["legs"].append("c")
  if fault == "terminal":
    f["extracted"]["terminal_r_ohm"] *= 2
  if fault == "current":
    f["terminal"] = dict(current_a=100, terminal_ohm=0.00025)
  if fault == "diameter":
    pipe["network"]["diameter_mm"] = 18
  if fault == "drawing":
    book["sheets"][0]["streams"]["P1"]["equivalent"]["length_m"] += 1
  if fault == "branch":
    book["sheets"][2]["feeders"]["QF-P1"]["id"] = "F3"
  if fault == "alias":
    book["sheets"][2]["trace"][0]["endpoints"] = ["LV", "other"]
  if fault == "unit":
    root["instances"]["P1"]["parameters"]["length_m"]["unit"] = "mm"
  if fault == "kind":
    f["kind"] = "water"
  if fault == "bore":
    pipe["extracted"]["volume_m3"] += 1
  if fault == "network":
    root["connections"][2]["parameters"]["r_ohm"]["value"] *= 2
  if fault == "basis":
    r["engineering_acceptance"] = "pass"
  with pytest.raises(Invalid, match="BOOK.SERVICE"):
    bind_services(book, model, d, r)


def test_paper_grid_border_and_tick_convention():
  from texsys_plant_drafting.locator import zone

  assert zone(15, 10) == "A1" and zone(410, 287) == "F8"
  assert zone(15 + 395 / 8, 10 + 277 / 6) == "B2"
  assert zone(15 + 395 / 8 - 1e-5, 10 + 277 / 6 - 1e-5) == "A1"
  with pytest.raises(Invalid, match="BOOK.ZONE"):
    zone(411, 250)


def test_index_moves_with_an_insert_and_identifies_its_electrical_alias():
  from texsys_plant_drafting.locator import location_csv
  from texsys_plant_drafting.export import svg
  import ezdxf

  book = project_sdl(recipe() | {"grid_refs": True}, station(3))

  def generate(x):
    pages = project(book, {"PFD-01": {"pins": {"P1": {"x": x}}}})
    review(book, pages)
    rows = list(csv.DictReader(io.StringIO(location_csv(book, pages).lstrip("\ufeff"))))
    entry = next(r for r in rows if r["图号"] == "PFD-01" and r["图上位号"] == "P1")
    assert next(r for r in rows if r["图上位号"] == "M-P1")["对应对象"] == "P1"
    tags = [o for o in pages[-1]["items"] if o.get("row_tag") == "P1"]
    assert [t["target_tag"] for t in tags] == ["P1", "P1", "M-P1"]
    assert tags[0]["text"] == "PFD-01 " + entry["分区"]
    assert f'data-zone="{entry["分区"]}"' in svg(pages[-1])
    dxf = ezdxf.read(io.StringIO(cad(pages)))
    text = next(t for t in dxf.layouts.get("EQ-01").query("TEXT") if t.dxf.text == tags[0]["text"])
    assert [t.value for t in text.get_xdata("TXSYS")][-3:] == ["SHEET=PFD-01", "TAG=P1", "ZONE=" + entry["分区"]]
    return entry["分区"]

  assert generate(130) != generate(180)


@pytest.mark.parametrize("corruption", ["stale", "tag", "zone", "link", "missing", "false", "anchor"])
def test_cannot_reassign_a_paper_destination(corruption):
  b = project_sdl(recipe() | {"grid_refs": True}, station(3))
  pages = project(b)
  item = next(o for o in pages[-1]["items"] if o.get("row_tag") == "P1")
  link = next(o for o in pages[-1]["refs"] if o.get("tag") == "P1")
  if corruption == "stale":
    item["text"] = "PFD-01 F8"
  if corruption == "tag":
    item["target_tag"] = "P2"
  if corruption == "zone":
    link["zone"] = "F8"
  if corruption == "link":
    link["destination"] = [0, 0]
  if corruption == "missing":
    pages[-1]["refs"].remove(link)
  if corruption == "false":
    b["grid_refs"] = "true"
  if corruption == "anchor":
    pages[0]["nodes"][0]["x"] += 50
  with pytest.raises(Invalid, match="BOOK.ZONE"):
    review(b, pages)


def test_index_retains_all_row_links_across_pagination():
  from texsys_plant_drafting.pagination import paginate

  src = project_sdl(recipe() | {"grid_refs": True}, station(8))
  book, placement = paginate(src, {"PFD-01": {"order": ["P3"]}})
  pages = project(book, placement)
  review(book, pages)
  row = {o["target"]: o["target_tag"] for o in pages[-1]["items"] if o.get("row_tag") == "P8"}
  assert row == {"PFD-01-2": "P8", "PID-01-2": "P8", "E-01-2": "M-P8"}
