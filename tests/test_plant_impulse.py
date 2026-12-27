"""The design duty determines pressure polarity even if branches or rows are reversed."""

import pytest
from test_plant_drafting import data
from texsys_plant_drafting.graph import Invalid, check_book
from texsys_plant_drafting.layout import project
from texsys_plant_drafting.pagination import paginate
from texsys_plant_drafting.review import review


def paired(n=1, pump=True, reverse=False):
  book = data(n)
  sheet = book["sheets"][1]
  for _, _, tag in sheet["taps"]:
    del book["objects"][tag]
  sheet["taps"] = []
  for i in range(1, n + 1):
    tag = f"PDT-{100 + i}"
    book["objects"][tag] = dict(kind="PDT", name="泵压差" if pump else "过滤压差", detail="", basis="?", schedule=False)
    paths = [f"HV-P{i}A", f"YS-P{i}", f"P{i}", f"NR-P{i}"]
    a, b, c = paths[1:] if pump else paths[:-1]
    sheet["taps"].extend([[b, c, tag], [a, b, tag]])
  if reverse:
    sheet["headers"].reverse()
  return book


@pytest.mark.parametrize("pump", [True, False])
@pytest.mark.parametrize("reverse", [True, False])
@pytest.mark.parametrize("count", [1, 3, 5, 8])
def test_dp_across_parallel_runs(count, pump, reverse):
  book, overlay = paginate(paired(count, pump, reverse))
  pages = project(book, overlay)
  review(book, pages)
  seen = {}
  for p in pages:
    if p["profile"] != "PID":
      continue
    legs = [e for e in p["routes"] if e["medium"] == "SENSE"]
    dps = [n for n in p["nodes"] if n["kind"] == "PDT"]
    assert len(legs) == 2 * len(dps) and 1 <= len(dps) <= 3
    for n in dps:
      tag = n["id"]
      assert tag not in seen
      i = int(tag.split("-")[1]) - 100
      seen[tag] = {e["ports"][-1]: e["src"] for e in legs if e["dst"] == tag}
      assert seen[tag] == {"high": f"P{i}:NR-P{i}" if pump else f"HV-P{i}A:YS-P{i}", "low": f"YS-P{i}:P{i}"}
      assert not any(n["ports"][port]["optional"] for port in ("high", "low"))
      assert {op["text"] for op in p["items"] if op.get("takeoff") and op["owner"] == tag} == {"H", "L"}
  assert len(seen) == count


@pytest.mark.parametrize("fault", ["missing", "extra", "different", "nonadjacent", "same", "duplicate-pi"])
def test_incomplete_or_ambiguous_measurement_is_rejected(fault):
  book = paired(2)
  taps = book["sheets"][1]["taps"]
  if fault == "missing":
    taps.pop(0)
  elif fault == "extra":
    taps.append(["NR-P1", "HV-P1B", "PDT-101"])
  elif fault == "different":
    taps[0][2], taps[2][2] = taps[2][2], taps[0][2]
  elif fault == "nonadjacent":
    taps[0][:2] = ["NR-P1", "HV-P1B"]
  elif fault == "same":
    taps[0] = taps[1]
  else:
    book = data(1)
    t = book["sheets"][1]["taps"]
    t[1][2] = t[0][2]
  with pytest.raises(Invalid, match=r"PID\.(TAP|DP)"):
    check_book(book)


@pytest.mark.parametrize("fault", ["swap", "duplicate", "label", "omit"])
def test_paper_pressure_sign_must_follow_design(fault):
  book = paired()
  pages = project(book)
  sheet = pages[1]
  leg = next(e for e in sheet["routes"] if e["medium"] == "SENSE" and e["ports"][-1] == "high")
  mark = next(op for op in sheet["items"] if op.get("takeoff") == leg["id"])
  if fault == "swap":
    leg["ports"][-1] = "low"
  elif fault == "duplicate":
    sheet["items"].append(mark)
  elif fault == "label":
    mark["text"] = "L"
  else:
    sheet["items"].remove(mark)
  with pytest.raises(Invalid, match=r"PID\.DP"):
    review(book, pages)


@pytest.mark.parametrize("valve", ["control-valve", "diaphragm-valve", "motor-valve", "solenoid-valve"])
def test_twin_pressure_takeoff_and_control_signal_columns(valve):
  from test_plant_drafting import simple

  command = "DO" if valve == "solenoid-valve" else "AO"
  source = simple(
    "CTRL",
    {"PDT-101": "PDT", "PIC-101": "controller", "CV": valve},
    [["PDT-101", "PIC-101", "AI"], ["PIC-101", "CV", command]],
    points={"PDT-101>PIC-101": dict(id="X01", name="差压"), "PIC-101>CV": dict(id="Y01", name="控制")},
  )
  pages = project(source)
  review(source, pages)
  assert {t["text"] for t in pages[0]["items"] if t.get("owner") == "PDT-101" and t["op"] == "text"} >= {"H", "L"}
  if valve == "solenoid-valve":
    source["sheets"][0]["links"][-1][-1] = "AO"
    with pytest.raises(Invalid, match="CTRL.IO"):
      project(source)


def test_pump_discharge_and_arrow_follow_the_tangential_nozzle():
  from texsys_plant_drafting.catalog import CATALOG

  source = paired(1)
  source["objects"]["TR"]["kind"] = "transformer-dy"
  source["objects"]["NR-P1"]["kind"] = "swing-check"
  pages = project(source)
  review(source, pages)
  for sheet in pages[:2]:
    su = next(r for r in sheet["routes"] if r["dst"] == "P1")
    dx = next(r for r in sheet["routes"] if r["src"] == "P1")
    assert su["points"][-1][1] - dx["points"][0][1] == 4
    assert dx["points"][0][1] == dx["points"][-1][1]
    assert len(dx["points"]) == 2
  assert len(CATALOG["bypass"]["primitives"]) == 1
  assert CATALOG["control-valve"]["primitives"] != CATALOG["diaphragm-valve"]["primitives"]


@pytest.mark.parametrize("reverse", [False, True])
def test_mirrored_arc_orientation_in_editable_exports(reverse):
  from io import StringIO
  from math import cos, sin, radians
  from xml.etree import ElementTree
  import ezdxf
  from texsys_plant_drafting.export import cad, svg

  page = project(paired(reverse=reverse))[1]
  pump = next(n for n in page["nodes"] if n["id"] == "P1")
  f = pump["flip"]
  assert f == (-1 if reverse else 1)
  paths = [
    p.attrib["d"].split() for p in ElementTree.fromstring(svg(page)).findall("{*}path") if p.get("data-owner") == "P1"
  ]
  doc = ezdxf.read(StringIO(cad([page])))
  curves = list(doc.blocks["TX_PUMP_REV" if reverse else "TX_PUMP"].query("ARC"))
  assert len(curves) == len(paths) == 3
  for e, p, (start, end, r) in zip(curves, paths, [(190, 270, 6), (-19.47122, 170, 6), (-145, 145, 1.7)], strict=True):
    assert e.dxf.radius == r
    assert (e.dxf.end_angle - e.dxf.start_angle) % 360 == pytest.approx(end - start)
    assert p[0] == "M" and p[3] == "A" and int(p[7]) == int(end - start > 180) and int(p[8]) == int(f > 0)
    for a, pt, xy in [
      (start, e.start_point if reverse else e.end_point, p[1:3]),
      (end, e.end_point if reverse else e.start_point, p[9:]),
    ]:
      x = f * r * cos(radians(a))
      y = r * sin(radians(a))
      assert (pt.x, pt.y) == pytest.approx((x, -y), abs=1e-6)
      assert tuple(map(float, xy)) == pytest.approx((pump["x"] + x, pump["y"] + y), abs=1e-6)


@pytest.mark.parametrize("r,a,b", [(0, 0, 45), (5, 90, 90), (4, 180, 0), (3, 15, 375)])
def test_degenerate_arcs_rejected(r, a, b):
  from texsys_plant_drafting.catalog import arc

  with pytest.raises(ValueError, match="invalid circular arc"):
    arc(0, 0, r, a, b)
