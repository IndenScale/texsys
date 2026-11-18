"""Layout sources: explicit per-instance placements and generator write-back ownership.

A layout source records where the direct instances of one project Component are
placed.  Every record is explicit; generators only produce records that carry an
``origin`` and never overwrite manual or detached records.  See
``spec/sdl/05-layout-source.md`` and ADR-0036.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
import json
import math
from pathlib import Path, PurePosixPath
from typing import Any

from texsys.evidence import canonical_digest, file_digest
from texsys.formal import Diagnostic, _load_json, _valid_identifier

LAYOUT_SUFFIX = ".placement.json"
STATES = ("fixed", "partial", "unplaced")
FREEDOMS = ("x", "y", "z", "rotation")
_PLACEMENT_FIELDS = {"state", "position", "rotation_deg", "relative_to", "free", "origin", "detached_from"}
_OWNERSHIP_FIELDS = {"generator", "files", "inputs"}


def layout_files(root: Path, source: str) -> tuple[Path, ...]:
  """Return regular, non-symlinked layout sources below the project source directory."""
  return tuple(sorted(path for path in (root / source).rglob(f"*{LAYOUT_SUFFIX}")
                      if path.is_file() and path == path.resolve()))


def is_layout_source(name: str) -> bool:
  return name.endswith(LAYOUT_SUFFIX)


def _number(value: object) -> bool:
  return type(value) in (int, float) and math.isfinite(value)


def _check_ownership(value: Any, path: str, fail) -> None:
  if not isinstance(value, dict) or set(value) != _OWNERSHIP_FIELDS:
    fail("Ownership requires generator, files and inputs.", path)
    return
  generator = value["generator"]
  if (not isinstance(generator, str) or generator.count(":") != 1
      or not all(part.strip() for part in generator.split(":"))):
    fail("generator must be written as <package>:<generator>.", f"{path}.generator")
  files = value["files"]
  if (not isinstance(files, list) or not files or len(set(map(str, files))) != len(files)
      or not all(_safe_relative(item) for item in files)):
    fail("files must be a non-empty list of distinct project-relative paths.", f"{path}.files")
  inputs = value["inputs"]
  if (not isinstance(inputs, str) or not inputs.startswith("sha256:") or len(inputs) != 71
      or any(character not in "0123456789abcdef" for character in inputs[7:])):
    fail("inputs must be a sha256 content digest.", f"{path}.inputs")


def _safe_relative(value: object) -> bool:
  if not isinstance(value, str) or not value or "\\" in value or "\0" in value:
    return False
  path = PurePosixPath(value)
  return not path.is_absolute() and all(part not in ("", ".", "..") for part in value.split("/"))


def check_placement(name: str, placement: Any, path: str, fail) -> None:
  """Validate one Placement record; ``fail`` receives (message, object path)."""
  if not _valid_identifier(name):
    fail("Placement keys must be valid instance identifiers.", path)
  if not isinstance(placement, dict):
    fail("Placement must be an object.", path)
    return
  unknown = set(placement) - _PLACEMENT_FIELDS
  if unknown:
    fail(f"Unknown placement fields: {', '.join(sorted(unknown))}.", path)
  state = placement.get("state")
  if state not in STATES:
    fail("state must be fixed, partial or unplaced.", f"{path}.state")
    return
  if state == "unplaced":
    present = sorted({"position", "rotation_deg", "relative_to", "free"} & set(placement))
    if present:
      fail(f"An unplaced record cannot declare {', '.join(present)}.", path)
  else:
    position = placement.get("position")
    if not isinstance(position, list) or len(position) != 3 or not all(map(_number, position)):
      fail("position must contain three finite numbers in metres.", f"{path}.position")
    if "rotation_deg" in placement and not _number(placement["rotation_deg"]):
      fail("rotation_deg must be a finite number.", f"{path}.rotation_deg")
    if "relative_to" in placement and not _valid_identifier(placement["relative_to"]):
      fail("relative_to must name another instance.", f"{path}.relative_to")
    free = placement.get("free")
    if state == "partial":
      if (not isinstance(free, list) or not free or len(set(map(str, free))) != len(free)
          or any(item not in FREEDOMS for item in free)):
        fail("A partial placement lists distinct open degrees of freedom: x, y, z, rotation.", f"{path}.free")
    elif "free" in placement:
      fail("Only partial placements declare free degrees of freedom.", f"{path}.free")
  if "origin" in placement and "detached_from" in placement:
    fail("A record is either generated (origin) or detached (detached_from), not both.", path)
  for key in ("origin", "detached_from"):
    if key in placement:
      _check_ownership(placement[key], f"{path}.{key}", fail)


def check_layout_schema(data: Any, file: str) -> tuple[Diagnostic, ...]:
  diagnostics: list[Diagnostic] = []

  def fail(message: str, object_path: str | None = None) -> None:
    diagnostics.append(Diagnostic("S003", "fail", file, message, object_path))

  if not isinstance(data, dict):
    fail("Layout source must be a JSON object.")
    return tuple(diagnostics)
  unknown = set(data) - {"schema_version", "component", "frame", "placements"}
  if unknown:
    fail(f"Unknown layout fields: {', '.join(sorted(unknown))}.")
  if type(data.get("schema_version")) is not int or data.get("schema_version") != 1:
    fail("schema_version must be 1.", "schema_version")
  component = data.get("component")
  if (not isinstance(component, str) or component.count("#") != 1
      or not component.split("#")[0].endswith(".sdl.json")
      or not _safe_relative(component.split("#")[0])
      or not _valid_identifier(component.split("#")[1])):
    fail("component must be <source-relative .sdl.json path>#<Component>.", "component")
  frame = data.get("frame")
  if not isinstance(frame, dict) or set(frame) != {"reference", "units", "up_axis"}:
    fail("frame requires reference, units and up_axis.", "frame")
  else:
    if not isinstance(frame["reference"], str) or not frame["reference"].strip():
      fail("frame.reference must be a non-empty string.", "frame.reference")
    if frame["units"] != "m":
      fail("frame.units must be m.", "frame.units")
    if frame["up_axis"] != "Z":
      fail("frame.up_axis must be Z.", "frame.up_axis")
  placements = data.get("placements")
  if not isinstance(placements, dict):
    fail("placements must be an object keyed by instance name.", "placements")
  else:
    for name, placement in placements.items():
      check_placement(name, placement, f"placements.{name}", fail)
  return tuple(diagnostics)


def owner(data: dict) -> tuple[str, str]:
  path, name = data["component"].split("#")
  return path, name


def inputs_digest(root: Path, files: list[str]) -> str | None:
  """Digest generator inputs in declared order; None when a file is missing or unsafe."""
  records = []
  for relative in files:
    path = root / relative
    if not _safe_relative(relative) or path.resolve() != path or not path.is_file():
      return None
    records.append({"path": relative, "digest": file_digest(path)})
  return canonical_digest(records)


def check_layout_semantics(data: dict, file: str, documents: dict[str, dict],
                           root: Path | None = None) -> list[Diagnostic]:
  """Check references against local SDL documents keyed by source-relative path."""
  diagnostics: list[Diagnostic] = []
  path, name = owner(data)
  document = documents.get(path) if not path.startswith("@") else None
  component = document["components"].get(name) if document is not None else None
  if component is None:
    diagnostics.append(Diagnostic("L016", "fail", file, f"Layout component does not exist: {data['component']}",
                                  "component"))
    return diagnostics
  instances = set(component.get("instances", {}))
  placements = data["placements"]
  for key in placements:
    if key not in instances:
      diagnostics.append(Diagnostic("L017", "fail", file, f"{data['component']} has no instance {key}.",
                                    f"placements.{key}"))
  for key, placement in placements.items():
    target = placement.get("relative_to")
    if target is None:
      continue
    if target == key:
      message = "A placement cannot be relative to itself."
    elif target not in placements:
      message = f"Reference placement does not exist: {target}"
    elif placements[target].get("state") == "unplaced":
      message = f"Reference placement is unplaced: {target}"
    else:
      continue
    diagnostics.append(Diagnostic("L018", "fail", file, message, f"placements.{key}.relative_to"))
  reported: set[str] = set()
  for start in placements:
    seen: list[str] = []
    current: str | None = start
    while current is not None and current in placements and current not in seen:
      seen.append(current)
      current = placements[current].get("relative_to")
    if current is not None and current in seen:
      cycle = seen[seen.index(current):]
      if not reported & set(cycle) and len(cycle) > 1:
        reported.update(cycle)
        diagnostics.append(Diagnostic("L018", "fail", file,
                                      f"Relative placements form a cycle: {' → '.join([*cycle, current])}",
                                      f"placements.{current}.relative_to"))
  if root is not None:
    for key, placement in placements.items():
      origin = placement.get("origin")
      if origin is not None and inputs_digest(root, origin["files"]) != origin["inputs"]:
        diagnostics.append(Diagnostic("L019", "warning", file,
                                      f"Generated placement {key} no longer matches the inputs of {origin['generator']}; "
                                      "regenerate it or detach it.", f"placements.{key}.origin"))
  return diagnostics


def read_layout_sources(root: Path, source: str) -> tuple[dict[str, dict], list[Diagnostic], int]:
  """Return schema-valid layouts keyed by source-relative path, plus diagnostics."""
  layouts: dict[str, dict] = {}
  diagnostics: list[Diagnostic] = []
  files = layout_files(root, source)
  for path in files:
    relative = path.relative_to(root).as_posix()
    try:
      data = _load_json(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
      diagnostics.append(Diagnostic("S001", "fail", relative, error.msg, line=error.lineno, column=error.colno))
      continue
    except ValueError as error:
      diagnostics.append(Diagnostic("S001", "fail", relative, str(error)))
      continue
    except OSError as error:
      diagnostics.append(Diagnostic("E001", "error", relative, str(error)))
      continue
    schema = check_layout_schema(data, relative)
    diagnostics.extend(schema)
    if not schema:
      layouts[path.relative_to(root / source).as_posix()] = data
  return layouts, diagnostics, len(files)


def check_layouts(root: Path, source: str, documents: dict[str, dict], *,
                  replacement: tuple[str, dict] | None = None) -> tuple[list[Diagnostic], int]:
  """Check every project layout; ``replacement`` substitutes one candidate layout."""
  layouts, diagnostics, count = read_layout_sources(root, source)
  if replacement is not None:
    name, document = replacement
    diagnostics = [item for item in diagnostics if item.file != (Path(source) / name).as_posix()]
    layouts[name] = document
  for name, data in sorted(layouts.items()):
    diagnostics.extend(check_layout_semantics(data, (Path(source) / name).as_posix(), documents, root))
  return diagnostics, count


def resolve_poses(data: dict) -> dict[str, dict[str, Any]]:
  """Return placed instances in the layout root frame; unplaced records are omitted.

  Raises ValueError for unresolved relative references or cycles.
  """
  placements = data["placements"]
  resolved: dict[str, dict[str, Any]] = {}

  def pose(name: str, trail: tuple[str, ...]) -> dict[str, Any]:
    if name in resolved:
      return resolved[name]
    if name in trail:
      raise ValueError(f"Relative placements form a cycle at {name}.")
    record = placements.get(name)
    if record is None or record["state"] == "unplaced":
      raise ValueError(f"Reference placement is not placed: {name}")
    x, y, z = record["position"]
    rotation = record.get("rotation_deg", 0)
    reference = record.get("relative_to")
    if reference is not None:
      parent = pose(reference, (*trail, name))
      angle = math.radians(parent["rotation_deg"])
      px, py, pz = parent["position"]
      x, y = px + x * math.cos(angle) - y * math.sin(angle), py + x * math.sin(angle) + y * math.cos(angle)
      z = pz + z
      rotation = parent["rotation_deg"] + rotation
    result = {"state": record["state"], "position": [_tidy(x), _tidy(y), _tidy(z)],
              "rotation_deg": _tidy(rotation % 360), "free": list(record.get("free", []))}
    resolved[name] = result
    return result

  for name, record in placements.items():
    if record["state"] != "unplaced":
      pose(name, ())
  return {name: resolved[name] for name in placements if name in resolved}


def _tidy(value: float) -> float:
  rounded = round(value, 9)
  if rounded == 0:
    return 0 if isinstance(value, int) else 0.0
  return rounded


def load_project_layout(root: Path, source: Path, name: str) -> dict[str, Any]:
  """Read one layout for a domain package; raise ValueError when it is invalid.

  Returns the owner component, frame, resolved poses and unplaced instance names.
  """
  path = source / name
  relative = path.relative_to(root).as_posix() if path.is_relative_to(root) else name
  try:
    data = _load_json(path.read_text(encoding="utf-8"))
  except (OSError, ValueError) as error:
    raise ValueError(f"Cannot read layout source {relative}: {error}") from error
  schema = check_layout_schema(data, relative)
  if schema:
    raise ValueError(f"{relative}: {schema[0].message}")
  poses = resolve_poses(data)
  return {"component": data["component"], "frame": dict(data["frame"]), "placements": poses,
          "unplaced": sorted(key for key, value in data["placements"].items() if value["state"] == "unplaced")}


# Structured edits -----------------------------------------------------------------

LAYOUT_OPERATIONS = {
  "create-layout": {"component", "frame"},
  "place": {"id", "placement"},
  "unplace": {"id"},
  "remove-placement": {"id"},
  "detach": {"id"},
}


class LayoutEditError(ValueError):
  pass


def apply_layout_operation(document: dict | None, operation: Any) -> dict:
  if not isinstance(operation, dict):
    raise LayoutEditError("Operation must be an object.")
  kind = operation.get("op")
  if kind not in LAYOUT_OPERATIONS:
    raise LayoutEditError("Unknown layout operation.")
  if set(operation) != LAYOUT_OPERATIONS[kind] | {"op"}:
    raise LayoutEditError(f"{kind} requires fields: {', '.join(sorted(LAYOUT_OPERATIONS[kind]))}.")
  if kind == "create-layout":
    if document is not None:
      raise LayoutEditError("The layout source already exists.")
    return {"schema_version": 1, "component": operation["component"], "frame": operation["frame"], "placements": {}}
  if document is None:
    raise LayoutEditError("Start a new layout with create-layout.")
  name = operation["id"]
  if not _valid_identifier(name):
    raise LayoutEditError(f"{kind} requires a valid instance id.")
  placements = document.setdefault("placements", {})
  current = placements.get(name)
  if kind == "detach":
    if current is None or "origin" not in current:
      raise LayoutEditError(f"Placement {name} is not a generated record.")
    current["detached_from"] = current.pop("origin")
    return document
  if current is not None and "origin" in current:
    raise LayoutEditError(f"Placement {name} belongs to {current['origin'].get('generator')}; detach it before editing.")
  if kind == "remove-placement":
    if current is None:
      raise LayoutEditError(f"Unknown placement: {name}")
    del placements[name]
    return document
  if kind == "place":
    placement = operation["placement"]
    if not isinstance(placement, dict) or {"origin", "detached_from"} & set(placement):
      raise LayoutEditError("placement cannot declare origin or detached_from.")
    if placement.get("state") not in ("fixed", "partial"):
      raise LayoutEditError("place requires a fixed or partial placement; use unplace instead.")
    record = copy.deepcopy(placement)
  else:
    record = {"state": "unplaced"}
  if current is not None and "detached_from" in current:
    record["detached_from"] = current["detached_from"]
  placements[name] = record
  return document


# Generators -----------------------------------------------------------------------

@dataclass(frozen=True)
class GeneratedLayout:
  """Placements produced by one generator run and the project files it read."""

  placements: dict[str, dict[str, Any]]
  files: tuple[str, ...]


@dataclass(frozen=True)
class LayoutGenerator:
  """A package-provided producer of placement records for one layout source."""

  name: str
  layout: str
  component: str
  frame: dict[str, str]
  run: Any = field(compare=False)
  description: str = ""

  def generate(self, root: Path) -> GeneratedLayout:
    return self.run(root)


def merge_generated(document: dict | None, identity: str, origin: dict,
                    generated: dict[str, dict], component: str, frame: dict) -> tuple[dict, dict]:
  """Merge generator output into a layout without touching manual or detached records."""
  if document is None:
    document = {"schema_version": 1, "component": component, "frame": dict(frame), "placements": {}}
  else:
    document = copy.deepcopy(document)
  if document.get("component") != component:
    raise LayoutEditError(f"Generator {identity} targets {component}, but the layout belongs to {document.get('component')}.")
  placements = document.setdefault("placements", {})
  report: dict[str, list] = {"added": [], "updated": [], "unchanged": [], "removed": [],
                             "kept_manual": [], "kept_detached": [], "conflicts": []}
  for name in sorted(generated):
    proposed = copy.deepcopy(generated[name])
    if not isinstance(proposed, dict) or {"origin", "detached_from"} & set(proposed):
      raise LayoutEditError(f"Generator {identity} returned an invalid placement for {name}.")
    current = placements.get(name)
    if current is None:
      placements[name] = {**proposed, "origin": dict(origin)}
      report["added"].append(name)
      continue
    if "origin" in current:
      if current["origin"].get("generator") != identity:
        report["conflicts"].append({"id": name, "owner": current["origin"].get("generator")})
        continue
      replacement = {**proposed, "origin": dict(origin)}
      key = "unchanged" if replacement == current else "updated"
      placements[name] = replacement
      report[key].append(name)
      continue
    bucket = "kept_detached" if "detached_from" in current else "kept_manual"
    existing = {key: value for key, value in current.items() if key != "detached_from"}
    report[bucket].append({"id": name, "differs": existing != proposed, "generated": proposed})
  for name in sorted(placements):
    record = placements[name]
    if name not in generated and record.get("origin", {}).get("generator") == identity:
      del placements[name]
      report["removed"].append(name)
  if report["conflicts"]:
    owners = ", ".join(f"{item['id']} ({item['owner']})" for item in report["conflicts"])
    raise LayoutEditError(f"Placements belong to another generator: {owners}")
  return document, report
