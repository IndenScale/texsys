"""用 KiCad 原生裁判重建板图，从焊盘网络而非提交者声明推导扫描行为。"""

from __future__ import annotations

import argparse
import csv
import re
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

from texsys.assessment import assess
from texsys.assessment_delivery import deliver
from texsys.evidence import canonical_json_digest, file_digest, write_json
from texsys.status import status_exit_code
from texsys.strict_json import load, loads

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BRIDGE = HERE / "kicad"
IMAGE = "localhost/texsys/kicad:9.0.2-fr2.6.0"
SOURCES = ("matrix.kicad_pro", "matrix.kicad_pcb", "matrix.kicad_sch")


def files(directory):
  data = {}
  for path in sorted(directory.rglob("*")):
    if path.is_symlink() or not (path.is_file() or path.is_dir()):
      raise ValueError("Unexpected link or special file.")
    if path.is_file():
      if path.stat().st_nlink != 1:
        raise ValueError("Unexpected hard link.")
      data[path.relative_to(directory).as_posix()] = file_digest(path)
  return data


def execute(bundle, folder, mode, source):
  folder.mkdir(parents=True, exist_ok=False)
  cmd = ["podman", "run", "--rm", "--pull=never", "--network=none", "--memory=4g", "--cpus=4",
         "--security-opt=no-new-privileges", "--cap-drop=all", "-e", "HOME=/tmp/home",
         "-v", f"{BRIDGE}:/bridge:ro", "-v", f"{bundle}:/input:ro", "-v", f"{folder}:/work"]
  if source:
    if any((source / file).is_symlink() or not (source / file).is_file() or (source / file).stat().st_size > 4*1024*1024
           for file in SOURCES):
      raise ValueError("Inspect only small, regular KiCad input files.")
    cmd.extend(["-v", f"{source}:/source:ro"])
  cmd.extend([IMAGE, "sh", "/bridge/run.sh", mode])
  result = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=240)
  if result.returncode != 0:
    raise ValueError(f"KiCad process failed with {result.returncode}: " + (result.stderr+result.stdout)[-500:])


def verify_grid(project, bundle, folder, report):
  """Reconstruct polarity from the two real pads. A name or the continuity count alone is insufficient."""
  board = load(folder / "readback.json")
  erc, drc = load(folder / "erc.json"), load(folder / "drc.json")
  if not erc["sheets"] or erc["kicad_version"] != "9.0.2" or drc["kicad_version"] != "9.0.2":
    raise ValueError("Missing ERC sheet or unsupported native toolchain.")
  counts = {"erc": sum(len(s["violations"]) for s in erc["sheets"]),
            "drc": len(drc["violations"]), "unconnected": len(drc["unconnected_items"]),
            "parity": len(drc["schematic_parity"])}
  cfg = load(folder / "matrix.kicad_pro")["board"]["design_settings"]
  required = {"min_clearance": 0.2, "min_track_width": 0.2, "min_hole_clearance": 0.25,
              "min_copper_edge_clearance": 0.5, "min_via_diameter": 0.6, "min_through_hole_diameter": 0.3}
  if cfg["rules"] != required or cfg["drc_exclusions"] or cfg.get("rule_severities"):
    raise ValueError("Untrusted rule settings.")
  spec = load(bundle / "inputs/brief.json")["requirements"]
  candidate = load(bundle / "inputs/design.json")
  parts = board["components"]
  findings = []
  def check(ok, code, item):
    if not ok:
      findings.append({"code": code, "target": item})

  x, y = spec["plate"]["center_mm"]
  w, h = spec["pcb_mm"]
  corners = [(x+i*w/2, y+j*h/2) for i, j in ((-1,-1), (1,-1), (1,1), (-1,1))]
  lines = {frozenset((a,b)) for a,b in zip(corners,corners[1:]+corners[:1])}
  observed = {frozenset(map(tuple, e)) for e in board["outline"]}
  check(len(board["outline"]) == 4 and observed == lines, "PCB-OUTLINE", "PCB")
  check(board["board_thickness_mm"] == spec["assembly"]["pcb_thickness_mm"], "PCB-THICKNESS", "PCB")
  xml = ET.parse(folder / "nets.xml")
  nets = {}
  for net in xml.findall("./nets/net"):
    for item in net.findall("node"):
      key = item.attrib["ref"], item.attrib["pin"]
      if key in nets:
        raise ValueError("Duplicate pin in netlist.")
      nets[key] = net.attrib["name"]
  check(len(xml.findall("./design/sheet")) == 1 and
        xml.find("./design/sheet/title_block/comment[@number='1']").attrib["value"] == report["input_digest"],
        "PCB-BASIS", "PCB")
  actual = {}
  for name, component in parts.items():
    for pad in component["pads"]:
      if not pad["pin"]:
        continue
      if (name, pad["pin"]) in actual:
        raise ValueError("Duplicate pin in native read-back.")
      actual[name,pad["pin"]] = pad["net"]
  check(actual == nets, "PCB-NETLIST", "PCB")
  check(board["tracks"] > 0, "PCB-UNROUTED", "PCB")
  expected = set()
  for i, center in enumerate(candidate["assembly"]["holes_mm"], 1):
    hole = f"H{i}"
    expected.add(hole)
    component = parts[hole]
    check(component["position"] == center and len(component["pads"]) == 1 and
          component["pads"][0]["drill_mm"] == 2*spec["assembly"]["hole_radius_mm"] and
          component["pads"][0]["point"] == center, "PCB-MOUNT", hole)
  fw = candidate["firmware"]
  interfaces = {}
  for i, pin in enumerate([*fw["rows"], *fw["cols"]], 1):
    target = f"TP{i}"
    expected.add(target)
    interfaces[actual[target, "1"]] = pin
    check(actual[target, "1"] == "/" + pin and parts[target]["value"] == pin, "PCB-ADAPTER", target)
  matrix = {}
  for i, (key, item) in enumerate(sorted(candidate["keys"].items()), 1):
    sw, diode = f"SW{i}", f"D{i}"
    expected.update((sw, diode))
    socket = parts[sw]
    check(socket["position"] == item["xy_mm"] and socket["footprint"] == spec["socket"] and
          any(p["point"] == item["xy_mm"] and p["drill_mm"] == 4 for p in socket["pads"]), "PCB-SWITCH", key)
    check(parts[diode]["value"] == spec["diode"] and parts[diode]["footprint"] == "D_SOD-123"
          and parts[diode]["flip"], "PCB-DIODE", key)
    # Device:D pad 1 is the cathode. Trace the switch's local contact through that component.
    col_net, common = actual[sw, "1"], actual[sw, "2"]
    k, a = actual[diode, "1"], actual[diode, "2"]
    if (k == common) == (a == common) or list(actual.values()).count(common) != 2:
      raise ValueError(f"Cannot identify the diode on {key}.")
    row_net, direction = (k, "col-row") if a == common else (a, "row-col")
    pin_pair = [interfaces[row_net], interfaces[col_net]]
    check(pin_pair == item["pins"] and direction == item["diode"], "PCB-INTENT", key)
    item.update(pins=pin_pair, diode=direction)
    matrix[key] = {"pins": pin_pair, "diode": direction, "reference": [sw,diode]}
  check(set(parts) == expected, "PCB-PARTS", "PCB")
  with (folder / "electrical.csv").open(newline="") as stream:
    bom = list(csv.DictReader(stream))
  mounted = {k for k in parts if k.startswith(("SW", "D"))}
  check(len(bom) == len(mounted) and {i["Refs"] for i in bom} == mounted and
        all(i["Qty"] == "1" and i["Value"] == parts[i["Refs"]]["value"] and not i["DNP"] for i in bom),
        "PCB-BOM", "PCB")
  for tag in matrix:
    models = {v["part"] for v in report["bom"] if v["target"] == tag}
    check({spec["diode"], spec["socket"]} <= models, "PCB-PROCUREMENT", tag)
  if counts["unconnected"] or counts["drc"] or counts["parity"] or counts["erc"]:
    functional, witnesses = "indeterminate", []
  else:
    with TemporaryDirectory() as tmp:
      path = Path(tmp) / "readback.json"
      write_json(path, candidate)
      scanned = assess(project, path)
    witnesses = [{k: r[k] for k in ("target","rule","value","limit","detail")} for r in scanned["checks"]
                 if r["status"] != "pass" and r["rule"] in ("K-READ","K-GHOST")]
    functional = scanned["status"]
  ok = not findings and not any(counts.values()) and functional == "pass"
  return {"status": "pass" if ok else "fail", "input": report["input_digest"], "model": board["kicad"],
          "native": counts, "design_conflicts": findings, "functional": functional,
          "witnesses": witnesses, "pads": len(actual), "matrix": matrix,
          "pcb": {k: board[k] for k in ("tracks", "vias", "trace_length_mm", "board_thickness_mm")},
          "parts": len(parts), "nets": len(set(actual.values())), "engineering_release": False}


def toolchain():
  scripts = [*sorted(p for p in BRIDGE.iterdir() if p.is_file()),
             HERE/"exchange/fabrication.py", HERE/"exchange/uv.lock", Path(__file__)]
  return {str(p.relative_to(HERE)):file_digest(p) for p in scripts}


def image_id():
  return subprocess.check_output(["podman","image","inspect",IMAGE,"--format","{{.Id}}"],text=True).strip()


def fabrication(folder, extra):
  cmd = ["uv","run","--locked","--project",str(HERE/"exchange"),"python",str(HERE/"exchange/fabrication.py"),
         str(folder)]
  if extra:
    cmd.append("--faults")
  proc = subprocess.run(cmd,capture_output=True,text=True,timeout=80)
  if proc.returncode != 0:
    raise ValueError("Fabrication read-back failed: "+proc.stderr[-420:])
  return loads(proc.stdout)


def native_manufacturing(folder):
  """Keep tool headers and commands. Ignore only the native export timestamp fields."""
  layers = folder / "manufacturing"
  job = {}
  stamp = r"20[0-9]{2}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}:[0-9]{2}\+00:?00"
  for key in files(layers):
    data = (layers/key).read_text()
    if key.endswith(".gbrjob"):
      config = loads(data)
      del config["Header"]["CreationDate"]
      job[key] = config
    else:
      data = re.sub(r"(?m)^(%TF.CreationDate,|; #@! TF.CreationDate,|; DRILL file \{KiCad [^}\n]+\} date )"+stamp+
                    r"(?=\*%$|$)",r"\1",data)
      data = re.sub(r"(?m)^(G04 Created by KiCad \([^\n)]+\) date )"+stamp.split(r"\+")[0]+r"(?=\*$)",r"\1",data)
      job[key] = data
  job["bom"] = (folder / "electrical.csv").read_text()
  return canonical_json_digest(job)


def export_warnings(folder):
  messages = (folder / "create.log").read_text().splitlines()
  if any("non-closed outline added to SHAPE_POLY_SET" not in line for line in messages):
    raise ValueError("Unexpected KiCad DSN diagnostic.")
  return {"dsn_open_arc_warnings": len(messages)}


def check_again(project,bundle,out,receipt,candidate):
  """The expected receipt comes from the experiment owner, outside the review bundle."""
  report = assess(project,candidate)
  if report["status"]!="pass" or deliver(project,candidate,report,None,bundle)["status"]!="pass":
    raise ValueError("Assessment missing or obsolete.")
  evidence = load(out/"result.json")
  if receipt != canonical_json_digest(evidence) or evidence["status"] != "pass":
    raise ValueError("Unexpected receipt or original failure.")
  if (evidence["tool"] != toolchain() or evidence["image"] != image_id() or evidence["project"]!=report["basis"]
      or evidence["artifacts"] != {k:v for k,v in files(out).items() if k!="result.json"}):
    raise ValueError("Changed toolchain, project or native evidence.")
  board = out/"build"
  extra = "cut" in evidence["results"]
  if fabrication(board, extra) != evidence["fabrication"]:
    raise ValueError("Independent read-back differs.")
  with TemporaryDirectory(dir=out.parent) as tmp:
    folder = Path(tmp)/"inspect"
    execute(bundle,folder,"inspect",board)
    result = verify_grid(project,bundle,folder,report)
    if result!=evidence["results"]["build"] or result["status"]!="pass":
      raise ValueError("Reopened native design differs.")
    if native_manufacturing(folder)!=native_manufacturing(board):
      raise ValueError("Fabrication data does not match native re-export.")
  return evidence


def experiment(project, bundle, out, extra, candidate=None):
  report = assess(project, candidate)
  if report["status"] != "pass" or deliver(project, candidate, report, None, bundle)["status"] != "pass":
    raise ValueError("Require a current, complete assessment before fabrication exchange.")
  results = {}
  for name in ("build", "inspect", "cut", "reversed") if extra else ("build", "inspect"):
    target = out / name
    execute(bundle, target, name, out / "build" if name in ("cut", "inspect") else None)
    result = verify_grid(project, bundle, target, report)
    results[name] = result
    print(name, result["status"], result["native"], result["functional"], result["design_conflicts"][:3], flush=True)
  board = results["build"]
  ready = board["status"] == "pass" and board == results["inspect"]
  if extra:
    cut = results["cut"]
    reverse = results["reversed"]
    ready = (ready and cut["status"] == "fail" and cut["native"]["unconnected"] > 0
             and cut["functional"] == "indeterminate" and reverse["status"] == "fail"
             and not any(reverse["native"].values()) and reverse["functional"] == "fail"
             and any(r["target"] == "k0" and r["rule"] == "K-READ" for r in reverse["witnesses"]))
  board_files = files(out / "build")
  for log in ("step.log", "glb.log"):
    text = (out / "build" / log).read_text()
    if "not found" in text or "Could not add" in text or text.count("Adding component") != len(board["matrix"])*2:
      raise ValueError("Incomplete 3D component exchange in " + log)
  generated = [f"manufacturing/matrix-{n}.gbr" for n in
               ("F_Cu","B_Cu","F_Mask","B_Mask","B_Paste","F_Silkscreen","B_Silkscreen","Edge_Cuts")]
  for item in [*generated, "manufacturing/matrix-PTH.drl", "manufacturing/matrix-NPTH.drl",
               "manufacturing/matrix.d356", "matrix.step", "matrix.glb", "vector/back.png"]:
    if item not in board_files or (out / "build" / item).stat().st_size == 0:
      raise ValueError("Missing fabrication exchange " + item)
  fab = fabrication(out/"build",extra)
  if native_manufacturing(out/"build") != native_manufacturing(out/"inspect"):
    raise ValueError("Independent production export differs.")
  evidence = dict(format="texsys.kicad-test/2", status="pass" if ready else "fail", results=results,
                  image=image_id(), tool=toolchain(), project=report["basis"], engineering_release=False,
                  artifacts=files(out), fabrication=fab, diagnostics=export_warnings(out/"build"),
                  manufacturing=native_manufacturing(out/"build"))
  write_json(out / "result.json", evidence)
  return evidence


if __name__ == "__main__":
  p = argparse.ArgumentParser(description=__doc__)
  p.add_argument("bundle", type=Path)
  p.add_argument("--project", type=Path, default=ROOT / "examples/keyboard-matrix")
  p.add_argument("--candidate", type=Path)
  p.add_argument("--faults", action="store_true")
  dest = p.add_mutually_exclusive_group(required=True)
  dest.add_argument("--output", type=Path)
  dest.add_argument("--verify", type=Path)
  p.add_argument("--receipt")
  args = p.parse_args()
  if args.bundle.is_symlink() or (args.verify and (args.verify.is_symlink() or not args.receipt or args.faults)):
    p.error("Require a real input directory and external receipt in verification mode.")
  try:
    if args.output:
      if args.output.exists() or args.output.is_symlink() or args.receipt:
        p.error("Require a new output destination.")
      args.output.mkdir(parents=True)
      evidence = experiment(args.project.resolve(), args.bundle.resolve(), args.output.resolve(), args.faults, args.candidate)
    else:
      evidence = check_again(args.project.resolve(), args.bundle.resolve(), args.verify.resolve(), args.receipt,
                             args.candidate)
  except (ValueError, OSError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as exc:
    print(type(exc).__name__, str(exc))
    raise SystemExit(2) from exc
  print(evidence["status"], canonical_json_digest(evidence))
  raise SystemExit(status_exit_code(evidence["status"]))
