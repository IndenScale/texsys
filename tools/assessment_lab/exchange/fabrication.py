"""用 Gerbonara 独立回读 KiCad 光绘、孔表及测试点，与板内对象逐项比较。"""

from collections import Counter
from importlib.metadata import version
import json
import re
import shutil
from tempfile import TemporaryDirectory
import warnings
from pathlib import Path

from gerbonara import ExcellonFile, GerberFile, MM
from gerbonara.graphic_objects import Flash, Line
from gerbonara.ipc356 import Netlist


def require(test, message):
  if not test:
    raise ValueError(message)


def fixed(*values):
  return tuple(round(x, 6) for x in values)


def compare(expected, actual, name):
  want, got = Counter(expected), Counter(actual)
  require(want == got, f"{name} differs: missing {list((want-got).items())[:1]}, extra {list((got-want).items())[:1]}")


def match(expected, actual, tolerance, name):
  """Small two-layer fixture. No two coincident sites are legal, and no site may be reused."""
  unmatched = list(actual)
  error = 0.0
  for site, vector in expected:
    near = [(i, max(abs(a-b) for a,b in zip(vector, xy, strict=True)))
            for i,(key,xy) in enumerate(unmatched) if key == site]
    hits = [(i,d) for i,d in near if d <= tolerance]
    require(len(hits)==1, f"{name} missing or ambiguous site {site} at {vector}.")
    idx,diff = hits[0]
    unmatched.pop(idx)
    error = max(error, diff)
  require(not unmatched, f"{name} unexpected sites {unmatched[:1]}.")
  return round(error, 9)


def audit(directory):
  base = directory / "manufacturing"
  board = json.loads((directory / "readback.json").read_text())
  ox,oy = board["board_origin_mm"]

  def pos(point):
    return fixed(ox+point[0], -oy-point[1])

  def flash(obj):
    require(isinstance(obj, Flash) and obj.polarity_dark and obj.unit == MM, "Unexpected non-flash or unit.")
    (x,y),(x1,y1) = obj.bounding_box(unit=MM)
    return (*fixed(obj.x,obj.y), *fixed(x1-x, y1-y))

  def layer(name):
    objects = GerberFile.open(base/f"matrix-{name}.gbr").objects
    require(objects and all(o.polarity_dark and o.unit == MM for o in objects), f"{name} unsupported or empty.")
    return objects

  def track(net, a, b, width):
    return (net, *sorted([a,b]), round(width,6))

  pin_sites = {"F":[], "B":[]}
  vias, mask, paste, drills, tests = [], {"F":[], "B":[]}, [], [], []
  for ref,item in board["components"].items():
    for p in item["pads"]:
      x,y = pos(p["point"])
      d = p["drill_mm"]
      plated = bool(p["pin"])
      if d:
        drills.append((plated, (x,y,d)))
      tests.append(((ref,p["pin"] or None,p["net"].upper() or None,plated if d else None),
                    (x,y,d)))
      location = (x,y,*fixed(*p["size"]))
      for side in "FB" if d else "B":
        mask[side].append(location)
        if plated:
          pin_sites[side].append((ref,p["pin"],p["net"],*location))
      if not d:
        paste.append(location)
  for point,d,net,diam in board["holes"]:
    x,y = pos(point)
    drills.append((True,(x,y,d)))
    vias.append((net,x,y,diam,diam))
    tests.append(((None,None,net.upper(),True),(x,y,d)))
  distribution = {}
  for side in "FB":
    pads, lands, routes = [], [], []
    copper = layer(side+"_Cu")
    for item in copper:
      net, = item.attrs[".N"]
      if isinstance(item, Line):
        routes.append(track(net, fixed(item.x1,item.y1),fixed(item.x2,item.y2),item.aperture.diameter))
      elif ".P" in item.attrs:
        pads.append((*item.attrs[".P"][:2],net,*flash(item)))
      else:
        lands.append((net,*flash(item)))
    expected = [track(net,pos(a),pos(b),w) for s,net,a,b,w in board["segments"] if s==side+".Cu"]
    compare(expected,routes,side+" traces")
    compare(vias,lands,side+" vias")
    compare(pin_sites[side],pads,side+" pads")
    compare(mask[side],[flash(o) for o in layer(side+"_Mask")],side+" mask")
    distribution[side] = dict(traces=len(routes),pads=len(pads),mask=len(mask[side]),
                              silkscreen_objects=len(layer(side+"_Silkscreen")))
  compare(paste,[flash(o) for o in layer("B_Paste")],"stencil")
  outline = [sorted([pos(a),pos(b)]) for a,b in board["outline"]]
  edges = layer("Edge_Cuts")
  require(all(isinstance(o,Line) for o in edges), "Nonlinear board edge.")
  compare(map(tuple,outline),(tuple(sorted([fixed(o.x1,o.y1),fixed(o.x2,o.y2)])) for o in edges),"outline")
  # Excellon metric decimal at 0.001 mm. Account for quantization but not a missing bore.
  found = []
  with warnings.catch_warnings(record=True) as observed:
    warnings.simplefilter("always")
    for pth,name in ((False,"NPTH"),(True,"PTH")):
      data = ExcellonFile.open(base / f"matrix-{name}.drl")
      for hit in data.objects:
        require(isinstance(hit, Flash) and hit.unit==MM,"Non-circular drill or unknown unit.")
        found.append((pth,(hit.x,hit.y,hit.aperture.diameter)))
  for warning in observed:
    require("G90 header statement found after end of header" in str(warning.message), str(warning.message))
  drill_error = match(drills,found,0.0005001,"Excellon")
  ipc = Netlist.open(base / "matrix.d356")
  records = []
  for r in ipc.test_records:
    values = tuple(r.unit.convert_to(MM,v) for v in (r.x,r.y,r.hole_dia or 0))
    records.append(((r.ref_des,r.pin,r.net_name,r.is_plated),values))
  # The KiCad IPC-D-356 export is on a 0.0001 inch grid.
  ipc_error = match(tests,records,0.0012701,"D356")
  return dict(format="texsys.kicad-fabrication/1",gerbonara=version("gerbonara"),status="pass",
              layers=distribution,outline=len(edges),vias=len(vias),stencil_openings=len(paste),
              drill_points=len(found),plated=sum(i for i,_ in found),ipc_sites=len(records),
              drill_max_error_mm=drill_error,ipc_max_error_mm=ipc_error,
              g90_header_warnings=len(observed),engineering_release=False)


def defects(directory):
  failures = []
  tests = [
    ("copper", "-B_Cu.gbr", r"^X\d+Y-\d+D01\*\n", "", "B traces differs"),
    ("drill", "-NPTH.drl", r"^X[0-9.]+Y-[0-9.]+\n", "", "Excellon missing"),
    ("paste", "-B_Paste.gbr", r"^X\d+Y-\d+D03\*\n", "", "stencil differs"),
    ("legend", ".d356", r"^(3\d\d)/GP[0-9]", r"\g<1>/ZZ9", "D356 missing"),
    ("mask", "-F_Mask.gbr", r"^X\d+Y-\d+D03\*\n", "", "F mask differs"),
    ("edge", "-Edge_Cuts.gbr", r"^X\d+Y-\d+D01\*\n", "", "outline differs"),
  ]
  with TemporaryDirectory() as wd:
    temp = Path(wd)
    shutil.copy(directory/"readback.json",temp)
    shutil.copytree(directory/"manufacturing",temp/"manufacturing")
    for name,suffix,pattern,replacement,expected in tests:
      path = temp / "manufacturing" / ("matrix"+suffix)
      raw = path.read_text()
      changed,n = re.subn(pattern,replacement,raw,count=1,flags=re.M)
      require(n == 1, f"Defect not introduced for {name}.")
      path.write_text(changed)
      try:
        audit(temp)
      except ValueError as exc:
        require(str(exc).startswith(expected), str(exc))
        failures.append(dict(case=name,rejected=True,reason=expected))
      else:
        raise ValueError("Undetected fabrication change: "+name)
      finally:
        path.write_text(raw)
    audit(temp)
  return failures


if __name__ == "__main__":
  import argparse

  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument("board",type=Path)
  p.add_argument("--faults", action="store_true")
  args = p.parse_args()
  data = audit(args.board)
  if args.faults:
    data["faults"] = defects(args.board)
  print(json.dumps(data,sort_keys=True,allow_nan=False))
