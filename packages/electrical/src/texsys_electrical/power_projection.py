"""Assemble a power study by joining an SDL single-line diagram and its analysis settings."""

from __future__ import annotations

from pathlib import Path

from texsys.evidence import canonical_digest
from texsys.formal import _load_json, check_sdl_sources
from texsys.sdl_catalog import read_sdl_catalog


def _index(records, name):
  table = {}
  for row in records:
    key = row.get("id")
    if not isinstance(key, str) or not key.strip() or key in table:
      raise ValueError(f"{name}: missing or duplicate identity {key}")
    table[key] = row
  return table


def load_study(root: Path, study_file: str):
  """Preserve standalone v1 studies. In SDL mode every endpoint has exactly one owner."""
  path = root / study_file
  if path.resolve() != path or not path.is_relative_to(root):
    raise ValueError("Study must be a direct project file")
  study = _load_json(path.read_text(encoding="utf-8"))
  if "topology_source" not in study:
    return study
  if study["topology_source"] != "system.sdl.json":
    raise ValueError("Expected adjacent system.sdl.json")
  catalog = read_sdl_catalog(path.parent, root)
  diagnostics = list(catalog.diagnostics) + check_sdl_sources(catalog.documents, path.parent.name)
  if diagnostics:
    raise ValueError(str(diagnostics[0]))
  doc = catalog.documents.get("system.sdl.json")
  if not doc or doc["schema_version"] != 2:
    raise ValueError("Missing SDL v2 single-line diagram")
  graph = doc["components"][doc["root"]]
  instances = graph["instances"]
  links = _index(graph["connections"], "connection")
  buses = _index(study["buses"], "bus")
  trays = _index(study.get("cable_trays", []), "tray")
  if set(buses) != {k for k, v in instances.items() if v["component"] == "PowerBus"}:
    raise ValueError("Mismatch between SDL bus inventory and analysis settings")

  def module(name):
    component = instances[name]["component"]
    loc = doc.get("imports", {}).get(component, "")
    if not loc.startswith("@") or "/library/modules/" not in loc:
      raise ValueError(f"Missing imported PDK module for {name}")
    return Path(loc).parent.name

  for key, t in trays.items():
    if key not in instances or module(key) != t["module_slug"]:
      raise ValueError(f"Mismatched tray {key}")
  for section in ("transformers", "branches", "loads"):
    for key, row in _index(study[section], section).items():
      if {"bus", "hv_bus", "lv_bus", "from_bus", "to_bus", "length_m", "tray_id", "module_slug"} & row.keys():
        raise ValueError(f"{key}: duplicate authoring of an SDL topology fact")
      if key not in links:
        raise ValueError(f"Missing SDL connection {key}")
      link = links.pop(key)
      start, port = link["from"].split(".")
      end, terminal = link["to"].split(".")
      if start not in buses or port != "bar":
        raise ValueError(f"Invalid source terminal for {key}")
      roles = link.get("bindings", {})
      if section == "loads":
        if (
          end != key
          or terminal != "power"
          or instances[end]["component"] != "PodLoad"
          or roles
          or link.get("parameters")
        ):
          raise ValueError(f"Invalid load {key}")
        row["bus"] = start
        continue
      if end not in buses or terminal != "bar" or start == end:
        raise ValueError(f"Invalid destination for {key}")
      cable = section == "branches" and row["kind"] == "cable"
      if set(roles) != ({"equipment", "tray"} if cable else {"equipment"}):
        raise ValueError(f"Missing or unexpected binding for {key}")
      row["module_slug"] = module(roles["equipment"])
      if section == "transformers":
        if link.get("parameters"):
          raise ValueError(f"{key}: unexpected transformer link facts")
        row.update(hv_bus=start, lv_bus=end)
      else:
        length = link.get("parameters", {}).get("length", {})
        if (
          set(link.get("parameters", {})) != {"length"}
          or length.get("state") != "known"
          or length.get("unit") != "m"
          or length["value"] <= 0
        ):
          raise ValueError(f"{key}: a known positive length in m is required")
        row.update(from_bus=start, to_bus=end, length_m=length["value"])
        if cable:
          if roles["tray"] not in trays:
            raise ValueError(f"{key}: unknown cable tray {roles['tray']}")
          row["tray_id"] = roles["tray"]
  if links:
    raise ValueError(f"Unscheduled SDL connections: {sorted(links)}")
  study["sdl_digest"] = canonical_digest(doc)
  return study
