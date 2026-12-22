"""用 kicad-sch-api 和 KiCad 原生符号库投影被动矩阵。供电与控制器由板外夹具提供。"""

import argparse
import json
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import kicad_sch_api as ksa

SWITCH = "Switch_Keyboard_Hotswap_Kailh:SW_Hotswap_Kailh_MX_1.00u"
DIODE = "Diode_SMD:D_SOD-123"
PROBE = "TestPoint:TestPoint_THTPad_2.0x2.0mm_Drill1.0mm"
HOLE = "MountingHole:MountingHole_2.2mm_M2"
GRID = 1.27


def schematic(bundle, *, reverse_one=False):
  design = json.loads((bundle / "inputs/design.json").read_text())
  brief = json.loads((bundle / "inputs/brief.json").read_text())
  report = json.loads((bundle / "report.json").read_text())
  spec = brief["requirements"]
  if report["status"] != "pass" or spec["assembly"]["hole_radius_mm"] != 1.1:
    raise ValueError("KiCad profile needs an assessed MX project with 2.2 mm holes.")
  keys, fw = design["keys"], design["firmware"]
  rows, cols = fw["rows"], fw["cols"]
  if len(rows) > 3 or len(cols) > 3 or len(keys) > 9:
    raise ValueError("This schematic profile supports up to a three by three fixture.")
  project = ksa.create_schematic("matrix")
  project.set_title_block(title="MX matrix / passive test board", company="TexSys", rev="1",
                          comments={1: report["input_digest"], 2: "External GPIO test fixture"})
  placement = {}
  root = str(project.uuid)
  namespace = uuid5(NAMESPACE_URL, report["basis"]["profile"])

  def add(symbol, tag, value, x, y, footprint, xy, *, rotation=0, back=False, owner=None):
    comp = project.components.add(symbol, tag, value, (x * GRID, y * GRID), footprint=footprint, rotation=rotation,
                                  component_uuid=str(uuid5(namespace, tag)))
    if tag.startswith(("H", "TP")):
      comp.in_bom = False
    placement[tag] = {"library": footprint, "center_mm": xy, "back": back, "value": value, "target": owner,
                      "uuid": str(comp.uuid), "sheet": root}

  def terminal(tag, index, name, side):
    p = project.get_component_pin_position(tag, str(index))
    end = (p.x + side*6*GRID, p.y)
    project.add_wire((p.x, p.y), end)
    project.add_label(name, position=end, rotation=180 if side < 0 else 0)

  project.add_text("01    KEY CONTACTS    /    SWITCH + ISOLATION DIODE", (18*GRID, 19*GRID), size=1.6)
  for i, (name, data) in enumerate(sorted(keys.items()), start=1):
    r, c = fw["map"][name]
    row, column = data["pins"]
    if data["diode"] not in ("col-row", "row-col") or data["switch"] != "linear":
      raise ValueError("Unmapped component or circuit.")
    left, y = 37 + c*62, 34 + r*23
    s, d = f"SW{i}", f"D{i}"
    x0, y0 = data["xy_mm"]
    add("Switch:SW_Push", s, "MX socket", left, y, SWITCH, [x0, y0], owner=name)
    col_row = (data["diode"] == "col-row") != (i == 1 and reverse_one)
    add("Device:D", d, "1N4148W", left+20, y, DIODE, [x0, y0+5.6],
        rotation=180 if col_row else 0, back=True, owner=name)
    inside = "2" if col_row else "1"
    a = project.get_component_pin_position(s, "2")
    b = project.get_component_pin_position(d, inside)
    if abs(a.y-b.y) > 0.001 or b.x <= a.x:
      raise ValueError("Unexpected library pin registration.")
    project.add_wire((a.x, a.y), (b.x, b.y))
    terminal(s, "1", column, -1)
    terminal(d, "1" if col_row else "2", row, 1)

  project.add_text("02    EXTERNAL GPIO    /    ROWS THEN COLUMNS", (18*GRID, 98*GRID), size=1.55)
  for idx, pin in enumerate([*rows, *cols]):
    tp = f"TP{idx+1}"
    if idx < len(rows):
      centre = [6.8, spec["keys"][next(tag for tag in keys if fw["map"][tag][0] == idx)]["at_mm"][1]]
    else:
      x = spec["keys"][next(tag for tag in keys if fw["map"][tag][1] == idx-len(rows))]["at_mm"][0]
      centre = [x, spec["plate"]["center_mm"][1]+spec["pcb_mm"][1]/2-2.2]
    add("Connector:TestPoint", tp, pin, 26 + idx*27, 113, PROBE, centre, owner="MCU")
    terminal(tp, "1", pin, 1)

  for i, point in enumerate(design["assembly"]["holes_mm"]):
    add("Mechanical:MountingHole", f"H{i+1}", "M2", 26+i*27, 137, HOLE, point, owner="PLATE")
  project.add_text("03    THROUGH-BOLT CENTRES", (18*GRID, 127*GRID), size=1.55)
  project.save("matrix.kicad_sch")
  project_base = Path("matrix.kicad_pro")
  cfg = json.loads(project_base.read_text())
  cfg["meta"]["filename"] = project_base.name
  cfg["board"]["design_settings"]["rules"] = {
    "min_clearance": 0.2, "min_track_width": 0.2, "min_hole_clearance": 0.25,
    "min_copper_edge_clearance": 0.5, "min_via_diameter": 0.6, "min_through_hole_diameter": 0.3,
  }
  project_base.write_text(json.dumps(cfg, indent=2, sort_keys=True)+"\n")
  Path("placement.json").write_text(json.dumps(placement, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("bundle", type=Path)
  parser.add_argument("--reverse-one", action="store_true")
  args = parser.parse_args()
  schematic(args.bundle, reverse_one=args.reverse_one)
