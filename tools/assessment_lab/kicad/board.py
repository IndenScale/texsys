"""仅由锁定的 KiCad pcbnew 完成板对象、封装、网络、Specctra 交接与原生回读。"""

import argparse
import json
from pathlib import Path
import xml.etree.ElementTree as ET

import pcbnew as pcb

FILENAME = Path("matrix.kicad_pcb")
BASE = (80, 60)


def point(x, y):
  return pcb.VECTOR2I(pcb.FromMM(x+BASE[0]), pcb.FromMM(y+BASE[1]))


def coords(pos):
  return [round(pcb.ToMM(pos.x)-BASE[0], 6), round(pcb.ToMM(pos.y)-BASE[1], 6)]


def create(bundle):
  spec = json.loads((bundle / "inputs/brief.json").read_text())["requirements"]
  projection = json.loads(Path("placement.json").read_text())
  xml = ET.parse("nets.xml")
  board = pcb.BOARD()
  board.SetFileName(str(FILENAME.resolve()))
  board.SetCopperLayerCount(2)
  board.GetDesignSettings().SetBoardThickness(pcb.FromMM(spec["assembly"]["pcb_thickness_mm"]))
  cx, cy = spec["plate"]["center_mm"]
  width, height = spec["pcb_mm"]
  corners = [point(cx+x*width/2,cy+y*height/2) for x,y in [(-1,-1),(1,-1),(1,1),(-1,1)]]
  for a, b in zip(corners, corners[1:] + corners[:1]):
    line = pcb.PCB_SHAPE(board)
    line.SetShape(pcb.SHAPE_T_SEGMENT)
    line.SetLayer(pcb.Edge_Cuts)
    line.SetStart(a)
    line.SetEnd(b)
    line.SetWidth(pcb.FromMM(0.05))
    board.Add(line)
  pads = {}
  for net in xml.findall("./nets/net"):
    node = pcb.NETINFO_ITEM(board, net.attrib["name"])
    board.Add(node)
    for row in net.findall("node"):
      if (row.attrib["ref"], row.attrib["pin"]) in pads:
        raise ValueError("A schematic pin belongs to multiple networks.")
      pads[row.attrib["ref"], row.attrib["pin"]] = node
  if {c.attrib["ref"] for c in xml.findall("./components/comp")} != set(projection):
    raise ValueError("Placement and schematic components disagree.")
  for item in xml.findall("./components/comp"):
    tag = item.attrib["ref"]
    loc = projection[tag]
    lib, name = item.findtext("footprint").split(":")
    base = Path("lib") if lib.startswith("Switch_Keyboard_Hotswap") else Path("/usr/share/kicad/footprints")
    footprint = pcb.FootprintLoad(str((base / (lib+".pretty")).resolve()), name)
    if not footprint or item.findtext("tstamps") != loc["uuid"]:
      raise ValueError(f"Missing footprint or source link {tag}")
    footprint.SetFPIDAsString(lib+":"+name)
    footprint.SetReference(tag)
    footprint.SetValue(item.findtext("value"))
    footprint.SetPosition(point(*loc["center_mm"]))
    footprint.SetSheetfile("matrix.kicad_sch")
    footprint.SetSheetname("")
    path = pcb.KIID_PATH()
    path.push_back(pcb.KIID(loc["sheet"]))
    path.push_back(pcb.KIID(loc["uuid"]))
    footprint.SetPath(path)
    board.Add(footprint)
    if loc["back"]:
      footprint.Flip(footprint.GetPosition(), pcb.FLIP_DIRECTION_TOP_BOTTOM)
    if tag[0] == "H":
      footprint.Reference().SetVisible(False)
    if tag.startswith("TP"):
      footprint.Reference().SetTextSize(pcb.VECTOR2I(pcb.FromMM(0.8), pcb.FromMM(0.8)))
      footprint.Reference().SetTextThickness(pcb.FromMM(0.14))
      x, y = loc["center_mm"]
      footprint.Reference().SetPosition(point(x, y-2 if x < 10 else y-1.85))
    for pad in footprint.Pads():
      if pad.GetNumber():
        pad.SetNet(pads.pop((tag, pad.GetNumber())))
  if pads:
    raise ValueError("Unassigned schematic pads.")
  board.BuildListOfNets()
  board.BuildConnectivity()
  if not pcb.SaveBoard(str(FILENAME.resolve()), board, True):
    raise ValueError("PCB serialization failed.")
  # Let native PCB serialization materialize library shapes before the Specctra export.
  canonical = pcb.LoadBoard(str(FILENAME.resolve()))
  if not pcb.ExportSpecctraDSN(canonical, str(Path("matrix.dsn").resolve())):
    raise ValueError("Specctra export failed.")


def readback(board):
  result = {}
  for item in board.GetFootprints():
    key = item.GetReference()
    if key in result:
      raise ValueError("Duplicate board reference.")
    result[key] = {
      "position": coords(item.GetPosition()), "flip": item.IsFlipped(), "value": item.GetValue(),
      "footprint": str(item.GetFPID().GetLibItemName()), "symbol": item.GetPath().AsString(),
      "pads": [{"pin": pad.GetNumber(), "net": pad.GetNetname(), "point": coords(pad.GetPosition()),
                "size": [pcb.ToMM(pad.GetSize().x), pcb.ToMM(pad.GetSize().y)],
                "drill_mm": pcb.ToMM(pad.GetDrillSizeX())} for pad in item.Pads()],
    }
  wires = list(board.GetTracks())
  bounds = board.GetBoardEdgesBoundingBox()
  data = {"kicad": pcb.GetBuildVersion(), "components": result, "board_origin_mm": BASE,
          "edge_bbox_mm": [coords(bounds.GetOrigin()), coords(bounds.GetEnd())],
          "outline": [[coords(d.GetStart()), coords(d.GetEnd())] for d in board.GetDrawings()
                      if d.GetLayer() == pcb.Edge_Cuts],
          "board_thickness_mm": pcb.ToMM(board.GetDesignSettings().GetBoardThickness()),
          "holes": sorted([[coords(t.GetPosition()), pcb.ToMM(t.GetDrillValue()), t.GetNetname(),
                            pcb.ToMM(t.GetWidth())] for t in wires if isinstance(t, pcb.PCB_VIA)]),
          "segments": sorted([[board.GetLayerName(t.GetLayer()), t.GetNetname(), coords(t.GetStart()),
                               coords(t.GetEnd()), pcb.ToMM(t.GetWidth())]
                              for t in wires if not isinstance(t, pcb.PCB_VIA)]),
          "tracks": sum(isinstance(t,pcb.PCB_TRACK) and not isinstance(t,pcb.PCB_VIA) for t in wires),
          "vias": sum(isinstance(t,pcb.PCB_VIA) for t in wires),
          "trace_length_mm": sum(pcb.ToMM(t.GetLength()) for t in wires if not isinstance(t,pcb.PCB_VIA))}
  Path("readback.json").write_text(json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2)+"\n")


def edit(operation):
  board = pcb.LoadBoard(str(FILENAME.resolve()))
  if operation == "route":
    if not pcb.ImportSpecctraSES(board, str(Path("matrix.ses").resolve())):
      raise ValueError("KiCad rejected the routed session.")
  elif operation == "break":
    wires = [t for t in board.GetTracks() if not isinstance(t, pcb.PCB_VIA) and t.GetNetname() == "/GP4"]
    conductor = max(wires, key=lambda t: t.GetLength())
    Path("cut.json").write_text(json.dumps({"net": conductor.GetNetname(), "from": coords(conductor.GetStart()),
                                           "to": coords(conductor.GetEnd())}, sort_keys=True))
    board.Remove(conductor)
  if operation != "inspect":
    if not pcb.SaveBoard(str(FILENAME.resolve()), board, True):
      raise ValueError("PCB serialization failed.")
  readback(pcb.LoadBoard(str(FILENAME.resolve())))


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument("operation", choices=("create", "route", "break", "inspect"))
  p.add_argument("--bundle", type=Path, default=Path("/input"))
  args = p.parse_args()
  if args.operation == "create":
    create(args.bundle)
  else:
    edit(args.operation)
