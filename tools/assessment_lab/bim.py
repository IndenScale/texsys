"""用 DC05 锁定的 IfcOpenShell 后端交换服务区包络，独立核对对象编号与源几何。"""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from texsys.assessment_delivery import compare
from texsys.evidence import file_digest, write_json
from texsys.locked_assets import locked_package_roots
from texsys.packages import project_packages
from texsys.strict_json import load

ROOT = Path(__file__).resolve().parents[2]
HOST = ROOT / "examples/aidc-density-unit"
CLASSES = {
  "rack":"IfcBuildingElementProxy", "cdu":"IfcUnitaryEquipment", "ups":"IfcElectricFlowStorageDevice",
  "tank":"IfcTank", "supply":"IfcBuildingElementProxy", "return":"IfcBuildingElementProxy",
  "power":"IfcBuildingElementProxy",
}


def export(bundle, destination):
  # The host is a separate exporter project with its own pinned provider and executable checks.
  roots = locked_package_roots(HOST)
  project_packages(HOST)
  from texsys_datacenter_reference import ifc_backend
  import ifcopenshell

  if not Path(ifc_backend.__file__).resolve().is_relative_to(roots["datacenter-reference"]):
    raise ValueError("IFC exporter is not part of the locked exporter project.")
  report = load(bundle / "report.json")
  if report["basis"]["domain"] != "aidc" or report["status"] != "pass":
    raise ValueError("Require a passing service area study.")
  writer = ifc_backend.IfcWriter(ifcopenshell, report["basis"]["profile"], report["basis"]["profile"])
  level = writer.storey("Service", 0, "report.json#/geometry")
  data = []
  sequence = Counter()
  mapping = {}
  destination.mkdir(parents=True, exist_ok=False)
  for i, row in enumerate(report["geometry"]):
    tag, layer = row["target"], row["layer"]
    sequence[tag,layer] += 1
    key = f"{tag}/{layer}/{sequence[tag,layer]}"
    corners = [[(c + sign*s/2)/1000 for c,s in zip(row["center_mm"],row["size_mm"], strict=True)] for sign in (-1,1)]
    uri = f"report.json#/geometry/{i}"
    element = writer.box(CLASSES[layer], key, *corners, uri)
    role = "BundleAxisEnvelope" if layer in ("supply","return","power") else "EquipmentEnvelope"
    writer.properties(element, key, {"Target":tag, "Layer":layer, "Role":role,
                                     "InputDigest":report["input_digest"], "Source":uri,"EngineeringRelease":False})
    mapping[element.GlobalId] = {"target":tag,"layer":layer,"name":key,"geometry":i,"class":CLASSES[layer]}
    data.append(element)
  writer.contain("service",level,data)
  output = destination / "service.ifc"
  writer.file.write(str(output))
  receipt = ifc_backend.validate_exchange(output, writer)
  if (receipt["status"] != "pass" or receipt["geometry_checked"] != len(data)
      or receipt["properties_checked"] != len(data)):
    raise ValueError(str(receipt["diagnostics"][:3]))
  model = ifcopenshell.open(str(output))
  for guid, entry in mapping.items():
    obj = model.by_guid(guid)
    if obj.Name != entry["name"] or obj.is_a()!=entry["class"]:
      raise ValueError("IFC object identity drift.")
  receipt.update({"input":report["input_digest"], "source":file_digest(bundle/"report.json"),
                  "host_lock":file_digest(HOST/"texsys.lock"), "file":file_digest(output),
                  "mapping":mapping, "tool":file_digest(Path(__file__)), "released":False})
  write_json(destination/"readback.json", receipt)
  return receipt


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("bundle",type=Path)
  parser.add_argument("--project",type=Path, default=ROOT / "examples/aidc-service")
  parser.add_argument("--candidate",type=Path)
  destination = parser.add_mutually_exclusive_group(required=True)
  destination.add_argument("--output",type=Path)
  destination.add_argument("--verify",type=Path)
  args = parser.parse_args()
  command = [sys.executable,"-m","texsys","assess",str(args.project),"--verify",str(args.bundle)]
  if args.candidate:
    command.extend(("--candidate",str(args.candidate)))
  # Verify in a distinct process. Never load the DC05 and service project graphs together.
  subprocess.run(command,check=True)  # The module entry point must run the actual CLI.
  with TemporaryDirectory() as tmp:
    directory = args.output or Path(tmp) / "regenerated"
    report = export(args.bundle, directory)
    if args.verify:
      diff = compare({p.name:p.read_bytes() for p in directory.iterdir()},args.verify)
      if diff:
        print("Drift:",diff)
        return 3
  print(report["schema"],report["geometry_checked"],report["properties_checked"],report["status"],report["file"])
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
