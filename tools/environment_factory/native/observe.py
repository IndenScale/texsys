"""Adapter executed inside an offline KiCad image. Never evaluate project scripts."""

from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED

import pcbnew
from kbplacer.key_placer import KeyMatrix

BOARD = Path("/input/design.kicad_pcb")
SWITCH = r"^(?:K|KEY|KS|S|SW|MX)(?=[0-9]){}$"
DIODE = r"^D(?=[0-9]){}$"


def digest(raw):
  return "sha256:" + sha256(raw).hexdigest()


def datum(obj):
  return json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def placement(board):
  appearances = []
  for part in board.GetFootprints():
    pos = part.GetPosition()
    pads = sorted([p.GetNumber(), p.GetNetname()] for p in part.Pads() if p.GetNumber() or p.GetNetname())
    appearances.append(
      dict(
        ref=part.GetReference(),
        value=part.GetValue(),
        part=str(part.GetFPID().GetLibItemName()),
        side=board.GetLayerName(part.GetLayer()),
        x_um=round(pos.x / 1000),
        y_um=round(pos.y / 1000),
        pads=pads,
        angle=part.GetOrientationDegrees(),
      )
    )
  return sorted(appearances, key=datum)


def matrix(board):
  m = KeyMatrix(board, SWITCH, DIODE)
  switches = sorted(r for r, _ in m.switches_by_reference())
  by_ref = {r: sorted(d.GetReference() for d in m.diodes_by_switch_reference(r)) for r in switches}
  lines = {n: sorted(m.switches_references_by_netname(n)) for n in m.matrix_nets()}
  return dict(
    switches=switches,
    by_ref=by_ref,
    lines=lines,
    ok=m.is_matrix_ok(),
    direct=m.is_likely_direct_pin(),
    invalid={k: sorted(v) for k, v in m.invalid_switches().items()},
  )


def exchange(stream):
  """Read only standard IPC-2581 component and copper PinRef records from the native export."""
  layers = set()
  components = []
  pads = defaultdict(set)
  copper = False
  net = ""
  depth = 0
  stack = []
  revision = None
  for what, e in ET.iterparse(stream, events=("start", "end")):
    tag = e.tag.rsplit("}", 1)[-1]
    if what == "start":
      if depth == 0:
        if tag != "IPC-2581" or e.get("revision") != "C":
          raise ValueError("Unsupported exchange format")
        revision = e.get("revision")
      if tag == "Layer" and e.get("layerFunction") == "CONDUCTOR":
        layers.add(e.attrib["name"])
      if tag == "LayerFeature":
        copper = e.get("layerRef") in layers
      if tag == "Component":
        components.append([e.attrib["refDes"].removeprefix("CMP:"), e.get("layerRef", "").removeprefix("LAYER:")])
      if tag == "Set":
        net = e.get("net", "").removeprefix("NET:")
      if tag == "PinRef" and copper and net:
        pads[e.attrib["componentRef"].removeprefix("CMP:")].add((e.attrib["pin"].removeprefix("PIN:"), net))
      stack.append(e)
      depth += 1
    else:
      if tag == "Set":
        net = ""
      if tag == "LayerFeature":
        copper = False
      stack.pop()
      depth -= 1
      if stack:
        stack[-1].remove(e)
      e.clear()
  return dict(
    revision=revision,
    components=sorted(components),
    copper_layers=sorted(layers),
    edges={k: sorted(v) for k, v in pads.items()},
  )


def command(args, path, log):
  try:
    with log.open("wb") as f:
      ret = subprocess.run(
        ["kicad-cli", "pcb", *args, "-o", str(path), str(BOARD)], stdout=f, stderr=subprocess.STDOUT, timeout=170
      )
  except subprocess.TimeoutExpired:
    return dict(code=124, present=False, events=["timeout"])
  return dict(
    code=ret.returncode,
    present=path.is_file(),
    events=[
      line[:240]
      for line in log.read_text(errors="replace").splitlines()
      if any(w in line.lower() for w in ("error", "warning", "fail"))
    ][:8],
  )


def inspect(temp):
  origin = digest(BOARD.read_bytes())
  doc = dict(reader=pcbnew.GetBuildVersion(), source=origin)
  board = pcbnew.LoadBoard(str(BOARD))
  if not board:
    raise ValueError("Unreadable board")
  doc["placement"] = placement(board)
  if len(doc["placement"]) > 5000:
    raise ValueError("Placement exceeds study bound")
  doc["matrix"] = matrix(board)
  del board
  drc = temp / "drc.json"
  ipc = temp / "board.xml"
  doc["check"] = command(["drc", "--severity-all", "--format", "json"], drc, temp / "drc.log")
  doc["export"] = command(["export", "ipc2581", "--units", "mm", "--version", "C"], ipc, temp / "exchange.log")
  with ZipFile("/work/outputs.zip", "x", compression=ZIP_DEFLATED, compresslevel=2) as archive:
    if doc["check"]["code"] == 0 and drc.exists():
      archive.write(drc, drc.name)
      d = json.loads(drc.read_bytes())
      findings = d["violations"] + d["unconnected_items"]
      doc["drc"] = dict(
        unconnected=len(d["unconnected_items"]),
        severity=dict(Counter(v["severity"] for v in findings)),
        categories=dict(Counter(v["type"] for v in findings)),
      )
    if doc["export"]["code"] == 0 and ipc.exists() and ipc.stat().st_size <= 456 * 1024**2:
      archive.write(ipc, ipc.name)
      with ipc.open("rb") as f:
        doc["ipc"] = exchange(f)
  return doc


if __name__ == "__main__":
  with TemporaryDirectory() as tmp:
    try:
      report = inspect(Path(tmp))
    except Exception as err:
      print(type(err).__name__, str(err)[:460], file=sys.stderr)
      raise
    Path("/work/report.json").write_bytes(datum(report) + b"\n")
