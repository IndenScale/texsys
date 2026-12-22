"""按净管长、设备和安装试配件输出 IFC4，再由锁内阅读器重开并核验几何、端口及属性。"""

from collections import Counter
from pathlib import Path

from texsys.locked_assets import locked_package_roots
from texsys.packages import project_packages


def export(project, path, data):
  roots = locked_package_roots(project)
  project_packages(project)
  from texsys_datacenter_reference import ifc_backend
  import ifcopenshell

  if not Path(ifc_backend.__file__).resolve().is_relative_to(roots["datacenter-reference"]):
    raise ValueError("IFC 写入器不在锁内")
  writer = ifc_backend.IfcWriter(ifcopenshell, "aidc-density-unit", "S2-Hall / DC05")
  level = writer.storey("S2-Hall", 0.0, "trial.json")
  layout, assembly = data["layout"], data["assembly"]
  elements = {}
  members = []

  def add_box(key, item, kind, source, props, **extra):
    end = [x + y for x, y in zip(item["at"], item["size"], strict=True)]
    product = writer.box(kind, key, item["at"], end, source, **extra)
    writer.properties(product, key, {"State": "Assumed", "EngineeringRelease": False, **props})
    elements[key] = product
    return product

  for key, item in layout["objects"].items():
    role = item["role"]
    kind = {
      "rack": "IfcBuildingElementProxy",
      "column": "IfcColumn",
      "ups": "IfcElectricFlowStorageDevice",
      "base": "IfcBuildingElementProxy",
      "cdu": "IfcUnitaryEquipment",
    }[role]
    p = add_box(
      key, item, kind, "trial.json#/layout/objects", {"Role": role, "Model": item["model"], "Mass_kg": item.get("kg")}
    )
    if role in ("cdu", "rack"):
      members.append(p)
  for key, item in assembly["hardware"].items():
    support = item["support"]
    kind = "IfcPlate" if item["role"] == "plate" else "IfcMechanicalFastener"
    add_box(
      key,
      item,
      kind,
      "trial.json#/assembly/hardware",
      {"Role": item["role"], "Assembly": support, "AttachedPipe": layout["supports"][support]["parent"]},
    )
  for key, item in assembly["fittings"].items():
    p = writer.root(
      "IfcPipeFitting", key, Name=key, PredefinedType=item["type"], ObjectPlacement=writer.placement(item["point"])
    )
    elements[key] = writer.mark(key, p, "trial.json#/assembly/fittings")
    writer.properties(p, key, {"State": "Node only"})
    members.append(p)
  for key, item in assembly["valves"].items():
    p = add_box(
      key,
      item,
      "IfcValve",
      "trial.json#/assembly/valves",
      {"Edge": item["edge"], "FaceToFace_m": item["face_to_face_m"], "PointRequirements": ",".join(item["points"])},
      PredefinedType=item["type"],
    )
    members.append(p)
  for key, item in assembly["pieces"].items():
    p = writer.pipe(key, item, "trial.json#/assembly/pieces")
    elements[key] = p
    members.append(p)
    for index, ref in enumerate(item["nodes"]):
      node = assembly["nodes"][ref]
      owner = elements[node["owner"] or ref]
      identity = f"port/{key}/{index}"
      a = writer.port(identity + "/pipe", p, node["point"], "trial.json#/assembly/pieces")
      b = writer.port(identity + "/peer", owner, node["point"], "trial.json#/assembly/nodes")
      writer.connect(a, b)
  writer.system("TCS", members, "trial.json#/assembly")
  writer.contain("hall", level, list(elements.values()))
  writer.file.write(str(path))
  report = ifc_backend.validate_exchange(path, writer)
  model = ifcopenshell.open(str(path))
  # Verify that every port belongs to exactly one connection and that every tee/valve has the right arity.
  owners = Counter()
  use = Counter()
  for rel in model.by_type("IfcRelConnectsPorts"):
    for port in (rel.RelatingPort, rel.RelatedPort):
      use[port.GlobalId] += 1
      owners[port.Nests[0].RelatingObject.Name] += 1
  expected = Counter({k: 2 for k in assembly["valves"] | assembly["pieces"]})
  expected.update({k: 2 if i["type"] == "BEND" else 3 for k, i in assembly["fittings"].items()})
  expected.update(t["asset"] for t in layout["taps"].values() for _ in range(2))
  if expected != owners or len(use) != len(model.by_type("IfcDistributionPort")) or set(use.values()) != {1}:
    raise ValueError("串行阀、三通或设备端口重读不符")
  report["port_uses"] = dict(owners)
  return report, {k: v.GlobalId for k, v in elements.items()}
