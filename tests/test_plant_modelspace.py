"""Prove that every sheet is also editable, plotted once, and traceable by CAD object ID."""

import csv
import io

import ezdxf
import pytest

from test_plant_drafting import build, copied, read, write, station, layout
from texsys_plant_drafting.graph import Invalid
from texsys_plant_drafting.modelspace import modelspace, validate


@pytest.fixture(scope="module")
def source(tmp_path_factory):
  return copied(tmp_path_factory.mktemp("model"))


@pytest.fixture(scope="module")
def book(source):
  write(source / "src/system.sdl.json", station(8))
  build(source)
  folder = source / "build/plant"
  return (
    (folder / "plant.dxf").read_text(),
    (folder / "model.dxf").read_text(),
    read(folder / "drawing.json")["pages"],
    (folder / "windows.csv").read_text(),
  )


def test_named_views_occurrences_and_print_windows(book):
  raw, editable, pages, index = book
  rows = list(csv.reader(io.StringIO(index)))[1:]
  assert len(rows) == len(pages) > 4
  assert modelspace(raw, pages) == (editable, index)
  doc = ezdxf.read(io.StringIO(editable))
  assert doc.header["$TILEMODE"] == 1 and doc.header["$LWDISPLAY"] == 1
  assert tuple(doc.header["$EXTMIN"]) == (0.0, 0.0, 0.0) and doc.header["$EXTMAX"][1] > 297
  assert len(doc.modelspace()) == sum(int(r[7]) for r in rows)
  assert sum(int(r[8]) for r in rows) == len(doc.modelspace().query("INSERT"))
  for row, scene in zip(rows, pages, strict=True):
    sid = scene["id"]
    assert row[:2] == [sid, sid]
    dx, dy, u, v = map(int, row[2:6])
    assert (u - dx, v - dy) == (420, 297)
    assert row[6] == "1:1"
    paper = doc.layout(sid)
    assert len(paper) == len(paper.query("VIEWPORT")) == 2
    (vp,) = paper.query("VIEWPORT[id>1]")
    assert vp.dxf.view_center_point == doc.views.get(sid).dxf.center == (dx + 210, dy + 148.5, 0)
    assert vp.get_scale() == 1.0
    assert not doc.layers.get(vp.dxf.layer).dxf.plot
    refs = {e.get_attrib_text("TAG"): e for e in doc.modelspace().query("INSERT") if e.get_attrib_text("SHEET") == sid}
    assert int(row[8]) == len(scene["nodes"]) == len(refs)
    assert int(row[10]) == sum(len(n["ports"]) for n in scene["nodes"])
    for n in scene["nodes"]:
      ref = refs[n["id"]]
      assert tuple(ref.dxf.insert) == pytest.approx((dx + n["x"], v - n["y"], 0))
      for tag, port in n["ports"].items():
        attr = ref.get_attrib("PORT_" + tag.upper())
        assert tuple(attr.dxf.insert) == pytest.approx((dx + port["x"], v - port["y"], 0), abs=1e-4)
        assert attr.dxf.text == port["kind"] + "/" + port["direction"]


@pytest.mark.parametrize(
  "damage",
  [
    "layer",
    "viewport",
    "stop",
    "start",
    "port",
    "xdata",
    "sheet",
    "text",
    "extra",
    "definition",
    "style",
    "zoom",
    "swap",
  ],
)
def test_nonempty_insert_counts_do_not_prove_fidelity(book, damage):
  raw, editable, pages, _ = book
  paper = ezdxf.read(io.StringIO(raw))
  doc = ezdxf.read(io.StringIO(editable))
  m = doc.modelspace()
  vp = doc.layout(pages[0]["id"]).query("VIEWPORT[id>1]")[0]
  ref = m.query("INSERT")[0]
  if damage == "layer":
    ref.dxf.layer = "0"
  elif damage == "viewport":
    vp.dxf.view_center_point = doc.views.get(pages[-1]["id"]).dxf.center
  elif damage == "stop":
    vp.dxf.flags = 0
  elif damage == "start":
    doc.header["$EXTMIN"] = (1e20,) * 3
  elif damage == "port":
    next(a for a in ref.attribs if a.dxf.tag.startswith("PORT_")).translate(0.02, 0, 0)
  elif damage == "xdata":
    for ent in m:
      ent.discard_xdata("TXSYS")
  elif damage == "sheet":
    ref.discard_xdata("TXPAGE")
  elif damage == "text":
    m.query("TEXT")[0].dxf.text = "removed"
  elif damage == "extra":
    m.add_circle((0, 0), 1)
  elif damage == "definition":
    doc.blocks[ref.dxf.name].add_circle((0, 0), 1)
  elif damage == "style":
    doc.layers.get("TX-DEVICE").off()
  elif damage == "zoom":
    vp.dxf.view_height += 0.1
  else:
    ref.dxf.name = next(r.dxf.name for r in m.query("INSERT") if r.dxf.name != ref.dxf.name)
  assert len(m.query("INSERT")) == sum(len(page["nodes"]) for page in pages)
  with pytest.raises(Invalid, match="CAD.MODEL"):
    validate(paper, doc, pages)


def test_pinning_updates_model_and_paper_together(tmp_path):
  root = copied(tmp_path)
  folder = root / "build/plant"
  build(root)

  def position():
    doc = ezdxf.readfile(folder / "model.dxf")
    row = next(r for r in csv.reader((folder / "windows.csv").read_text().splitlines()) if r[0] == "PFD-01")
    pump = next(
      x
      for x in doc.modelspace().query("INSERT")
      if x.get_attrib_text("SHEET") == "PFD-01" and x.get_attrib_text("TAG") == "P1"
    )
    paper = ezdxf.readfile(folder / "plant.dxf").entitydb[pump.dxf.handle]
    local = pump.dxf.insert.x - int(row[2])
    assert paper.dxf.insert.x == local
    return local

  before = position()
  overlay = layout()
  overlay["PFD-01"]["pins"]["P1"] = {"x": 130}
  write(root / "assets/placement.json", overlay)
  build(root)
  assert position() == 130 != before
