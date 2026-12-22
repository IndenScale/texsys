"""在独立的 Open CASCADE / ezdxf 工具环境生成、回读定位板并与 KiCad 板件交叉检查。"""

import argparse
import csv
from importlib.metadata import version
import json
import math
from pathlib import Path
import re

import ezdxf
from OCP.Bnd import Bnd_Box
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.BRepGProp import BRepGProp
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Reader, STEPControl_Writer
from OCP.TopAbs import TopAbs_IN, TopAbs_OUT, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt


def require(condition, message):
  if not condition:
    raise ValueError(message)


def rectangle(x, y, w, h):
  return [(x+i*w/2,-y+j*h/2) for i,j in ((-1,-1),(1,-1),(1,1),(-1,1))]


def trim(shape, tool):
  operator = BRepAlgoAPI_Cut(shape, tool)
  require(operator.IsDone() and not operator.Shape().IsNull(), "Boolean cut failed.")
  return operator.Shape()


def make(plate, design, output):
  t = plate["thickness_mm"]
  x, y = plate["center_mm"]
  width, height = plate["size_mm"]
  solid = BRepPrimAPI_MakeBox(gp_Pnt(x-width/2, -y-height/2, -t), width, height, t).Shape()
  ezdxf.options.write_fixed_meta_data_for_testing = True
  drawing = ezdxf.new("R2010", units=ezdxf.units.MM)
  drawing.header["$MEASUREMENT"] = 1
  m = drawing.modelspace()
  for layer, color in (("OUTSIDE",7), ("SWITCH",4), ("M2",1)):
    drawing.layers.add(layer, color=color)
  m.add_lwpolyline(rectangle(x,y,width,height), close=True, dxfattribs={"layer": "OUTSIDE"})
  for key, item in sorted(design["keys"].items()):
    x,y = item["xy_mm"]
    a = item["cut_mm"]
    cut = BRepPrimAPI_MakeBox(gp_Pnt(x-a/2,-y-a/2,-t-1),a,a,t+2)
    solid = trim(solid,cut.Shape())
    m.add_lwpolyline(rectangle(x,y,a,a), close=True, dxfattribs={"layer":"SWITCH"})
  for x,y,r in plate["mounts"]:
    bore = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(x,-y,-t-1),gp_Dir(0,0,1)),r,t+2)
    solid = trim(solid,bore.Shape())
    m.add_circle((x,-y), r, dxfattribs={"layer":"M2"})
  require(BRepCheck_Analyzer(solid).IsValid(), "Invalid plate boundary representation.")
  writer = STEPControl_Writer()
  require(writer.Transfer(solid, STEPControl_AsIs) == IFSelect_RetDone, "Cannot transfer plate into STEP.")
  path = output / "plate.step"
  require(writer.Write(str(path)) == IFSelect_RetDone, "Cannot write STEP.")
  # The wall clock in the STEP header is unrelated to dimensions. Keep the geometry untouched.
  content = path.read_bytes()
  boundary = content.index(b"DATA;")
  content = re.sub(rb"'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d'", b"'2000-01-01T00:00:00'", content[:boundary]) + content[boundary:]
  path.write_bytes(content)
  drawing.saveas(output / "plate.dxf")


def read_step(file):
  reader = STEPControl_Reader()
  require(reader.ReadFile(str(file)) == IFSelect_RetDone and reader.TransferRoots() > 0, "STEP import failed.")
  return reader.OneShape()


def solids(shape):
  explorer = TopExp_Explorer(shape, TopAbs_SOLID)
  while explorer.More():
    yield explorer.Current()
    explorer.Next()


def bbox(shape):
  box = Bnd_Box()
  BRepBndLib.AddOptimal_s(shape, box, False, False)
  return box.Get()


def volume(shape):
  props = GProp_GProps()
  BRepGProp.VolumeProperties_s(shape, props)
  return props.Mass()


def check_plate(folder, bundle, source, brief, report):
  plate = report["facts"]["plate"]
  w, h = plate["size_mm"]
  cx, cy = plate["center_mm"]
  thick = source["plate"]["thickness_mm"]
  holes = [(*point,brief["requirements"]["assembly"]["hole_radius_mm"]) for point in source["assembly"]["holes_mm"]]
  with (bundle / "cutouts.csv").open(newline="") as stream:
    coords = list(csv.DictReader(stream))
  by_key = {c["key"]: (float(c["center_x_mm"]),float(c["center_y_mm"]),float(c["square_mm"])) for c in coords}
  require(by_key == {k: (*v["xy_mm"],v["cut_mm"]) for k,v in source["keys"].items()} and len(by_key) == len(coords),
          "Switch machining table changed.")
  dxf = ezdxf.readfile(folder / "plate.dxf")
  issues = dxf.audit()
  require(not issues.errors and not issues.fixes and dxf.units == ezdxf.units.MM, "DXF invalid or not millimetres.")
  paths, circles = [], []
  for entity in dxf.modelspace():
    if entity.dxftype() == "CIRCLE" and entity.dxf.layer == "M2":
      circles.append((entity.dxf.center.x,-entity.dxf.center.y,entity.dxf.radius))
    elif entity.dxftype() == "LWPOLYLINE" and entity.closed and not entity.has_arc:
      paths.append([entity.dxf.layer, sorted(entity.get_points("xy"))])
    else:
      raise ValueError("Unexpected or open DXF entity.")
  expected_paths = [["OUTSIDE",sorted(rectangle(cx,cy,w,h))]]
  expected_paths.extend(["SWITCH",sorted(rectangle(x,y,a,a))] for x,y,a in by_key.values())
  require(sorted(expected_paths) == sorted(paths) and sorted(circles) == sorted(holes), "DXF contours changed.")
  shape = read_step(folder / "plate.step")
  require(len(list(solids(shape))) == 1 and BRepCheck_Analyzer(shape).IsValid(), "Not a single valid solid.")
  expected_box = (cx-w/2,-cy-h/2,-thick,cx+w/2,-cy+h/2,0)
  bound_error = max(abs(x-y) for x,y in zip(expected_box,bbox(shape), strict=True))
  area = w*h - sum(a**2 for _,_,a in by_key.values()) - sum(math.pi*r**2 for _,_,r in holes)
  v = volume(shape)
  error = abs(area*thick-v)
  require(bound_error < 1e-6 and error < 1e-5, "STEP size or volume mismatch.")
  classifier = BRepClass3d_SolidClassifier(shape)
  samples = 0
  # Probe both sides of every cut and mounting-hole edge at mid-thickness.
  for x,y,r in [*( (x,y,a/2) for x,y,a in by_key.values() ),*holes]:
    for i,j in ((1,0),(-1,0),(0,1),(0,-1)):
      for delta,expected in ((-0.01, TopAbs_OUT),(0.01, TopAbs_IN)):
        classifier.Perform(gp_Pnt(x+i*(r+delta),-y+j*(r+delta),-thick/2),1e-7)
        require(classifier.State()==expected,"STEP bore position or contour mismatch.")
        samples += 1
  return {"status":"pass", "dxf_closed":len(paths)+len(circles), "through_checks":samples,
          "probe_offset_mm":0.01, "bounds_mm":list(bbox(shape)), "max_dim_error_mm":bound_error,
          "volume_mm3":v, "volume_error_mm3":error, "windows":len(coords), "mounting_holes":len(holes),
          "frame":"XY=(x,-y) from case datum, top z=0 mm"}


def check_board(board, source, spec):
  shape = read_step(board / "matrix.step")
  require(BRepCheck_Analyzer(shape).IsValid(), "Invalid KiCad STEP BRep.")
  elements = list(solids(shape))
  body = max(elements,key=volume)
  bounds = bbox(body)
  x, y = spec["plate"]["center_mm"]
  w, h = spec["pcb_mm"]
  error = max(abs(a-b) for a,b in zip([bounds[i] for i in (0,1,3,4)], [x-w/2, -y-h/2, x+w/2,-y+h/2], strict=True))
  require(error < 1e-5, "PCB STEP frame differs from plate.")
  classifier = BRepClass3d_SolidClassifier(body)
  for a,b in [*source["assembly"]["holes_mm"], *(k["xy_mm"] for k in source["keys"].values())]:
    classifier.Perform(gp_Pnt(a,-b,(bounds[2]+bounds[5])/2),1e-7)
    require(classifier.State()==TopAbs_OUT,"STEP hole blocked on PCB.")
  low = min(bbox(s)[2] for s in elements)
  top = max(bbox(s)[5] for s in elements)
  total = top-low
  req = spec["assembly"]
  # The solid substrate excludes mask and outer copper. Keep the full library envelope in the gate.
  socket = read_step(next((board / "lib").rglob("SW_Hotswap_Kailh_MX.stp")))
  socket_z = -bbox(socket)[2]
  require(req["socket_depth_mm"]-0.001 < socket_z <= req["socket_depth_mm"], "Socket depth not covered by spec.")
  require(total <= req["socket_depth_mm"]+req["socket_allowance_mm"], "Board stack exceeds design envelope.")
  return {"status":"pass", "solids":len(elements), "pcb_envelope_mm":list(bounds),
          "pcb_step_body_mm":bounds[5]-bounds[2], "nominal_pcb_mm":req["pcb_thickness_mm"],
          "xy_error_mm":error, "library_depth_mm":socket_z, "step_total_z_mm":total,
          "registration_checks":len(source["assembly"]["holes_mm"])+len(source["keys"])}


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("bundle",type=Path)
  parser.add_argument("--board",type=Path)
  parser.add_argument("--output",type=Path,required=True)
  parser.add_argument("--verify", action="store_true")
  args = parser.parse_args()
  bundle = args.bundle
  output = args.output
  design = json.loads((bundle / "inputs/design.json").read_text())
  contract = json.loads((bundle / "inputs/brief.json").read_text())
  report = json.loads((bundle / "report.json").read_text())
  require(report["status"] == "pass" and report["basis"]["domain"] == "keyboard", "Only assessed plates supported.")
  if not args.verify:
    output.mkdir(exist_ok=False, parents=True)
    make(report["facts"]["plate"],design,output)
  data = {"format":"texsys.plate.exchange/1","input":report["input_digest"],"release":False,
          "OCP":version("cadquery-ocp"),"ezdxf":version("ezdxf"),
          "plate":check_plate(output, bundle, design, contract, report)}
  if args.board:
    import xml.etree.ElementTree as ET
    native = ET.parse(args.board / "nets.xml").find("./design/sheet/title_block/comment[@number='1']")
    require(native is not None and native.attrib["value"] == report["input_digest"], "Stale electrical design.")
    data["board"] = check_board(args.board,design,contract["requirements"])
  if not args.verify:
    (output / "readback.json").write_text(json.dumps(data,indent=2,sort_keys=True,allow_nan=False)+"\n")
  else:
    require(json.loads((output / "readback.json").read_text()) == data, "Read-back receipt mismatch.")
  print(json.dumps(data))
