"""Static checks and deterministic formatting for the SDL JSON exchange subset."""

from collections import Counter
from dataclasses import dataclass
import difflib
from graphlib import CycleError, TopologicalSorter
import json
import math
import os
from pathlib import Path
import re
import tempfile
from typing import Any, NoReturn

from texsys.library import LibraryEntry, can_import, import_path, library_entries
from texsys.project import ProjectError, inspect_project

_IDENTIFIER = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")
_DIRECTIONS = {"in", "out", "inout"}
VALUE_STATES = {"known", "assumed", "unknown", "missing", "not-applicable", "failed"}
_ALLOWED_DIRECTION_PAIRS = {
  ("out", "in"),
  ("out", "inout"),
  ("inout", "in"),
  ("inout", "out"),
  ("inout", "inout"),
}


@dataclass(frozen=True)
class Diagnostic:
  rule: str
  status: str
  file: str
  message: str
  object: str | None = None
  line: int | None = None
  column: int | None = None

  def as_dict(self) -> dict[str, Any]:
    result: dict[str, Any] = {
      "rule": self.rule,
      "status": self.status,
      "file": self.file,
      "object": self.object,
      "message": self.message,
    }
    if self.line is not None:
      result["line"] = self.line
    if self.column is not None:
      result["column"] = self.column
    return result


@dataclass(frozen=True)
class CheckResult:
  status: str
  files: int
  diagnostics: tuple[Diagnostic, ...]

  def as_dict(self) -> dict[str, Any]:
    return {
      "status": self.status,
      "files": self.files,
      "diagnostics": [item.as_dict() for item in self.diagnostics],
    }


@dataclass(frozen=True)
class FormatResult:
  changed: tuple[str, ...]
  diagnostics: tuple[Diagnostic, ...]
  diff: str


class DuplicateKeyError(ValueError):
  pass


def _object_without_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
  result: dict[str, Any] = {}
  for key, value in pairs:
    if key in result:
      raise DuplicateKeyError(f"Duplicate JSON key: {key}")
    result[key] = value
  return result


def _reject_constant(value: str) -> NoReturn:
  raise ValueError(f"Non-standard JSON number: {value}")


def _load_json(text: str) -> Any:
  return json.loads(
    text,
    object_pairs_hook=_object_without_duplicates,
    parse_constant=_reject_constant,
  )


def _source_files(root: Path, source: str) -> tuple[Path, ...]:
  return tuple(sorted(path for path in (root / source).rglob("*.sdl.json")
                      if path.is_file() and path == path.resolve()))


def _formatted_files(root: Path, source: str) -> tuple[Path, ...]:
  """SDL and layout sources share canonical JSON formatting."""
  from texsys.layouts import layout_files

  return tuple(sorted((*_source_files(root, source), *layout_files(root, source))))


def _relative(root: Path, path: Path) -> str:
  return path.relative_to(root).as_posix()


def _valid_identifier(value: object) -> bool:
  return isinstance(value, str) and _IDENTIFIER.fullmatch(value) is not None


def _check_geometry_budget(budget: Any, parent_path: str, fail: Any) -> None:
  b_path = f"{parent_path}.geometry_budget"
  if not isinstance(budget, dict):
    fail("geometry_budget must be an object.", b_path)
    return
  for metric, bounds in budget.items():
    m_path = f"{b_path}.{metric}"
    if not isinstance(metric, str) or not metric.strip():
      fail("geometry_budget metric name must be a non-empty string.", b_path)
      continue
    if not isinstance(bounds, dict):
      fail("geometry_budget entry must be an object.", m_path)
      continue
    unknown = set(bounds) - {"min", "max"}
    if unknown:
      fail(f"Unknown geometry_budget bound fields: {', '.join(sorted(unknown))}.", m_path)
    for bkey in ("min", "max"):
      if bkey in bounds:
        val = bounds[bkey]
        if type(val) not in (int, float) or not math.isfinite(float(val)):
          fail(f"geometry_budget.{bkey} must be a finite number.", f"{m_path}.{bkey}")


def _check_schema(data: Any, file: str) -> tuple[Diagnostic, ...]:
  diagnostics: list[Diagnostic] = []

  def fail(message: str, object_path: str | None = None) -> None:
    diagnostics.append(Diagnostic("S002", "fail", file, message, object_path))

  if not isinstance(data, dict):
    fail("SDL document must be a JSON object.")
    return tuple(diagnostics)
  unknown = set(data) - {"schema_version", "root", "components", "imports"}
  if unknown:
    fail(f"Unknown document fields: {', '.join(sorted(unknown))}.")
  version = data.get("schema_version")
  if type(version) is not int or version not in (1, 2):
    fail("schema_version must be 1 or 2.", "schema_version")
  if not _valid_identifier(data.get("root")):
    fail("root must be a valid component identifier.", "root")
  components = data.get("components")
  if not isinstance(components, dict):
    fail("components must be an object.", "components")
    return tuple(diagnostics)

  imports = data.get("imports", {})
  if not isinstance(imports, dict):
    fail("imports must map aliases to source-relative SDL paths.", "imports")
  else:
    for alias, target in imports.items():
      if not _valid_identifier(alias) or alias in components:
        fail("Import alias must be a valid identifier distinct from local Components.", f"imports.{alias}")
      if (not isinstance(target, str) or not target.endswith(".sdl.json") or "\\" in target
          or "\0" in target or any(part in {"", ".", ".."} for part in target.split("/"))):
        fail("Import must be a canonical, source-relative .sdl.json path.", f"imports.{alias}")
      elif target.startswith("@") and not re.fullmatch(r"@[A-Za-z0-9][A-Za-z0-9._-]*/library/.+", target):
        fail("Locked import must have the form @package/library/… .sdl.json.", f"imports.{alias}")

  for component_name, component in components.items():
    component_path = f"components.{component_name}"
    if not _valid_identifier(component_name):
      fail("Component name is not a valid identifier.", component_path)
    if not isinstance(component, dict):
      fail("Component must be an object.", component_path)
      continue
    fields = {"ports", "instances", "connections", "behavior", "geometry_budget"}
    if version == 2 and component_name == data.get("root"):
      fields.add("nets")
    unknown = set(component) - fields
    if unknown:
      fail(f"Unknown component fields: {', '.join(sorted(unknown))}.", component_path)
    if "geometry_budget" in component:
      _check_geometry_budget(component["geometry_budget"], component_path, fail)

    if "behavior" in component:
      behavior = component["behavior"]
      behavior_path = f"{component_path}.behavior"
      if not isinstance(behavior, dict):
        fail("behavior must be an object.", behavior_path)
      else:
        if set(behavior) != {"reference", "state", "source", "parameters"}:
          fail("behavior requires exactly reference, state, source and parameters.", behavior_path)
        for name in ("reference", "source"):
          if not isinstance(behavior.get(name), str) or not behavior[name].strip():
            fail(f"behavior.{name} must be a non-empty string.", behavior_path)
        if not isinstance(behavior.get("state"), str) or behavior["state"] not in VALUE_STATES:
          fail("Invalid behavior state.", behavior_path)
        _check_parameters(behavior.get("parameters"), behavior_path, fail)

    ports = component.get("ports", {})
    if not isinstance(ports, dict):
      fail("ports must be an object.", f"{component_path}.ports")
    else:
      for port_name, port in ports.items():
        port_path = f"{component_path}.ports.{port_name}"
        if not _valid_identifier(port_name):
          fail("Port name is not a valid identifier.", port_path)
        if not isinstance(port, dict):
          fail("Port must be an object.", port_path)
          continue
        unknown = set(port) - {"kind", "direction", "max_connections"}
        if unknown:
          fail(f"Unknown port fields: {', '.join(sorted(unknown))}.", port_path)
        if not isinstance(port.get("kind"), str) or not port.get("kind"):
          fail("Port kind must be a non-empty string.", f"{port_path}.kind")
        if not isinstance(port.get("direction"), str) or port["direction"] not in _DIRECTIONS:
          fail("Port direction must be in, out or inout.", f"{port_path}.direction")
        maximum = port.get("max_connections", 1)
        if type(maximum) is not int or maximum < 1:
          fail("max_connections must be a positive integer.", f"{port_path}.max_connections")

    instances = component.get("instances", {})
    if not isinstance(instances, dict):
      fail("instances must be an object.", f"{component_path}.instances")
    else:
      for instance_name, instance in instances.items():
        instance_path = f"{component_path}.instances.{instance_name}"
        if not _valid_identifier(instance_name):
          fail("Instance name is not a valid identifier.", instance_path)
        if not isinstance(instance, dict):
          fail("Instance must be an object.", instance_path)
          continue
        unknown = set(instance) - {"component", "parameters", "geometry_budget"}
        if unknown:
          fail(f"Unknown instance fields: {', '.join(sorted(unknown))}.", instance_path)
        if not _valid_identifier(instance.get("component")):
          fail("Instance component must be a valid identifier.", f"{instance_path}.component")
        if "parameters" in instance:
          _check_parameters(instance["parameters"], instance_path, fail)
        if "geometry_budget" in instance:
          _check_geometry_budget(instance["geometry_budget"], instance_path, fail)

    connections = component.get("connections", [])
    if not isinstance(connections, list):
      fail("connections must be an array.", f"{component_path}.connections")
    else:
      for index, connection in enumerate(connections):
        connection_path = f"{component_path}.connections[{index}]"
        if not isinstance(connection, dict):
          fail("Connection must be an object.", connection_path)
          continue
        unknown = set(connection) - ({"from", "to", "id"} if version == 2 else {"from", "to"})
        if unknown:
          fail(f"Unknown connection fields: {', '.join(sorted(unknown))}.", connection_path)
        if "id" in connection and not _valid_identifier(connection["id"]):
          fail("Connection id must be a valid identifier.", f"{connection_path}.id")
        for endpoint in ("from", "to"):
          value = connection.get(endpoint)
          if not isinstance(value, str) or len(value.split(".")) != 2:
            fail("Endpoint must have the form instance.port.", f"{connection_path}.{endpoint}")
    if "nets" in fields:
      nets = component.get("nets", {})
      if not isinstance(nets, dict):
        fail("nets must be an object.", f"{component_path}.nets")
        continue
      for name, net in sorted(nets.items()):
        path = f"{component_path}.nets.{name}"
        if not _valid_identifier(name) or not isinstance(net, dict) or set(net) != {"kind", "connections"}:
          fail("A named Net requires a valid identifier, kind and connections.", path)
          continue
        if not isinstance(net["kind"], str) or not net["kind"].strip():
          fail("Net kind must be a non-empty string.", f"{path}.kind")
        if not isinstance(net["connections"], list) or not all(map(_valid_identifier, net["connections"])):
          fail("Net connections must be an array of connection identifiers.", f"{path}.connections")
  return tuple(diagnostics)


def _check_parameters(parameters: Any, path: str, fail) -> None:
  """Validate explicit parameter bindings; unresolved states never get defaults."""
  if not isinstance(parameters, dict):
    fail("parameters must be an object.", path)
    return
  for name, value in parameters.items():
    parameter_path = f"{path}.parameters.{name}"
    if not _valid_identifier(name) or not isinstance(value, dict):
      fail("Parameter requires a valid name and an object binding.", parameter_path)
      continue
    if set(value) - {"value", "unit", "state", "source"}:
      fail("Unknown parameter binding fields.", parameter_path)
    state = value.get("state")
    if not isinstance(state, str) or state not in VALUE_STATES:
      fail("Invalid parameter state.", parameter_path)
      continue
    for field in ("unit", "source"):
      if not isinstance(value.get(field), str) or not value[field].strip():
        fail(f"Parameter {field} must be a non-empty string.", parameter_path)
    if state in {"known", "assumed"}:
      number = value.get("value")
      if isinstance(number, bool) or not isinstance(number, (int, float)) or not math.isfinite(number):
        fail("Known/assumed parameter value must be a finite number.", parameter_path)
    elif "value" in value:
      fail("Unresolved/not-applicable parameter must omit value.", parameter_path)


def _check_semantics(data: Any, file: str, imported: dict | None = None) -> tuple[Diagnostic, ...]:
  if not isinstance(data, dict) or not isinstance(data.get("components"), dict):
    return ()
  diagnostics: list[Diagnostic] = []
  local = data["components"]
  components = {**local, **(imported or {})}
  root = data.get("root")
  if isinstance(root, str) and root not in local:
    diagnostics.append(
      Diagnostic("L001", "fail", file, f"Root component does not exist: {root}", root)
    )

  for component_name, component in local.items():
    if not isinstance(component, dict):
      continue
    ports = component.get("ports", {})
    instances = component.get("instances", {})
    connections = component.get("connections", [])
    if not isinstance(ports, dict) or not isinstance(instances, dict):
      continue
    for instance_name, instance in instances.items():
      object_path = f"{component_name}.{instance_name}"
      if not isinstance(instance, dict):
        continue
      definition = instance.get("component")
      if isinstance(definition, str) and definition not in components:
        diagnostics.append(
          Diagnostic(
            "L002",
            "fail",
            file,
            f"Instance references undefined Component: {definition}",
            object_path,
          )
        )
      elif isinstance(definition, str) and isinstance(components[definition], dict):
        declared = components[definition].get("behavior", {}).get("parameters", {})
        for name in instance.get("parameters", {}):
          if name not in declared:
            diagnostics.append(
              Diagnostic("L009", "fail", file, f"Undeclared behavior parameter: {name}", object_path)
            )
    if not isinstance(connections, list):
      continue

    connection_counts: dict[tuple[str, str], int] = {}
    connection_ids = Counter(c["id"] for c in connections if "id" in c)
    for name, count in sorted(connection_ids.items()):
      if count > 1:
        diagnostics.append(Diagnostic("L010", "fail", file, "Duplicate Connection identifier.",
                                      f"components.{component_name}.connections.{name}"))
    connection_kinds: dict[str, str] = {}
    for index, connection in enumerate(connections):
      if not isinstance(connection, dict):
        continue
      connection_path = f"{component_name}.connections[{index}]"
      endpoints: dict[str, tuple[str, str, dict[str, Any]]] = {}
      for direction in ("from", "to"):
        reference = connection.get(direction)
        if not isinstance(reference, str) or len(reference.split(".")) != 2:
          continue
        instance_name, port_name = reference.split(".")
        instance = instances.get(instance_name)
        if not isinstance(instance, dict):
          diagnostics.append(
            Diagnostic(
              "L003",
              "fail",
              file,
              f"Endpoint references undefined Instance: {instance_name}",
              f"{connection_path}.{direction}",
            )
          )
          continue
        definition_name = instance.get("component")
        definition = components.get(definition_name)
        if not isinstance(definition, dict):
          continue
        definition_ports = definition.get("ports", {})
        port = definition_ports.get(port_name) if isinstance(definition_ports, dict) else None
        if not isinstance(port, dict):
          diagnostics.append(
            Diagnostic(
              "L004",
              "fail",
              file,
              f"Endpoint references undefined Port: {reference}",
              f"{connection_path}.{direction}",
            )
          )
          continue
        endpoints[direction] = (instance_name, port_name, port)
        key = (instance_name, port_name)
        connection_counts[key] = connection_counts.get(key, 0) + 1

      source = endpoints.get("from")
      target = endpoints.get("to")
      if source is None or target is None:
        continue
      if source[:2] == target[:2]:
        diagnostics.append(
          Diagnostic("L008", "fail", file, "Connection cannot join a Port to itself.", connection_path)
        )
      if source[2].get("kind") != target[2].get("kind"):
        diagnostics.append(
          Diagnostic(
            "L005",
            "fail",
            file,
            f"Port kinds differ: {source[2].get('kind')} vs {target[2].get('kind')}",
            connection_path,
          )
        )
      elif "id" in connection:
        connection_kinds[connection["id"]] = source[2]["kind"]
      pair = (source[2].get("direction"), target[2].get("direction"))
      if pair not in _ALLOWED_DIRECTION_PAIRS:
        diagnostics.append(
          Diagnostic(
            "L006",
            "fail",
            file,
            f"Directions are incompatible: {pair[0]} -> {pair[1]}",
            connection_path,
          )
        )

    owners: dict[str, str] = {}
    for name, net in sorted(component.get("nets", {}).items()):
      for member, count in sorted(Counter(net["connections"]).items()):
        path = f"components.{component_name}.nets.{name}.connections"
        if member not in connection_ids:
          diagnostics.append(Diagnostic("L011", "fail", file, f"Unknown Connection: {member}", path))
          continue
        if count > 1:
          diagnostics.append(Diagnostic("L012", "fail", file, f"Repeated Net member: {member}", path))
        previous = owners.setdefault(member, name)
        if previous != name:
          diagnostics.append(Diagnostic("L012", "fail", file, f"Connection {member} also belongs to Net {previous}.", path))
        kind = connection_kinds.get(member)
        if connection_ids[member] == 1 and kind is not None and kind != net["kind"]:
          diagnostics.append(Diagnostic("L013", "fail", file, f"Connection {member} has kind {kind}, expected {net['kind']}.", path))

    for (instance_name, port_name), count in sorted(connection_counts.items()):
      instance = instances[instance_name]
      definition = components.get(instance.get("component"), {})
      port = definition.get("ports", {}).get(port_name, {})
      maximum = port.get("max_connections", 1)
      if type(maximum) is int and count > maximum:
        diagnostics.append(
          Diagnostic(
            "L007",
            "fail",
            file,
            f"Port has {count} connections; maximum is {maximum}",
            f"{component_name}.{instance_name}.{port_name}",
          )
        )
  return tuple(diagnostics)


def read_sdl_sources(source_root: Path, project_root: Path) -> tuple[dict[str, dict], list[Diagnostic], int]:
  """Return schema-valid documents keyed by source-relative path, plus diagnostics."""
  documents: dict[str, dict] = {}
  diagnostics: list[Diagnostic] = []
  files = _source_files(project_root, source_root.relative_to(project_root).as_posix())
  for source in files:
    relative = _relative(project_root, source)
    try:
      data = _load_json(source.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
      diagnostics.append(Diagnostic("S001", "fail", relative, error.msg, line=error.lineno, column=error.colno))
    except ValueError as error:
      diagnostics.append(Diagnostic("S001", "fail", relative, str(error)))
    except OSError as error:
      diagnostics.append(Diagnostic("E001", "error", relative, str(error)))
    else:
      schema = _check_schema(data, relative)
      diagnostics.extend(schema)
      if not schema:
        documents[_relative(source_root, source)] = data
  return documents, diagnostics, len(files)


def resolve_sdl_imports(
  documents: dict[str, dict], entries: dict[str, LibraryEntry], source: str,
) -> tuple[dict[str, tuple[str, str]], dict[str, str]]:
  """Resolve explicit import aliases to library document roots in the caller's scope."""
  resolved: dict[str, tuple[str, str]] = {}
  errors: dict[str, str] = {}
  for alias, target in documents[source].get("imports", {}).items():
    target = import_path(source, target)
    entry = entries.get(target)
    root = documents.get(target, {}).get("root")
    if entry is None or root not in documents[target]["components"]:
      errors[alias] = f"Import does not identify a library definition: {target}"
    elif not can_import(source, entry, entries):
      errors[alias] = f"Import is private to another module: {target}"
    else:
      resolved[alias] = (target, root)
  return resolved, errors


def check_sdl_sources(documents: dict[str, dict], source_prefix: str) -> list[Diagnostic]:
  entries = library_entries(set(documents))
  graph: TopologicalSorter[tuple[str, str]] = TopologicalSorter()
  diagnostics: list[Diagnostic] = []
  for path, data in documents.items():
    file = path if path.startswith("@") else (Path(source_prefix) / path).as_posix()
    imports, errors = resolve_sdl_imports(documents, entries, path)
    diagnostics.extend(Diagnostic("L014", "fail", file, message, f"imports.{alias}")
                       for alias, message in errors.items())
    imported = {alias: documents[target]["components"][name] for alias, (target, name) in imports.items()}
    diagnostics.extend(_check_semantics(data, file, imported))
    for name, definition in data["components"].items():
      graph.add((path, name), *(imports.get(item["component"], (path, item["component"]))
                                for item in definition.get("instances", {}).values()))
  try:
    graph.prepare()
  except CycleError as error:
    cycle = error.args[1]
    file = (Path(source_prefix) / cycle[0][0]).as_posix()
    route = " → ".join(f"{path}#{name}" for path, name in cycle)
    diagnostics.append(Diagnostic("L015", "fail", file, f"Recursive instance composition: {route}"))
  return diagnostics


def check_project(path: Path) -> CheckResult:
  root = path.expanduser().resolve()
  diagnostics: list[Diagnostic] = []
  try:
    project = inspect_project(root)
  except ProjectError as error:
    return CheckResult("fail", 0, (Diagnostic("P001", "fail", "texsys.toml", str(error)),))
  if project is None:
    return CheckResult(
      "fail", 0, (Diagnostic("P001", "fail", "texsys.toml", "Project is not initialized."),)
    )

  for name in ("source", "assets", "build"):
    relative = getattr(project, name)
    target = root / relative
    if name == "build" and not target.exists() and not target.is_symlink():
      continue  # Generated output can be recreated from the design inputs.
    if not target.is_dir():
      diagnostics.append(
        Diagnostic("P002", "fail", relative, f"Project layout directory is missing: {relative}")
      )

  from texsys.sdl_catalog import read_sdl_catalog

  catalog = read_sdl_catalog(root / project.source, root)
  diagnostics.extend(catalog.diagnostics)
  diagnostics.extend(check_sdl_sources(catalog.documents, project.source))

  from texsys.layouts import check_layouts

  layout_diagnostics, layout_count = check_layouts(root, project.source, catalog.documents)
  diagnostics.extend(layout_diagnostics)

  from texsys.packages import project_packages

  try:
    for package in project_packages(root):
      diagnostics.extend(package.check(root))
  except (ImportError, OSError, TypeError, ValueError, ProjectError) as error:
    diagnostics.append(Diagnostic("P003", "error", "texsys.toml", str(error)))

  return CheckResult(_diagnostic_status(diagnostics), catalog.local_count + layout_count, tuple(diagnostics))


def _diagnostic_status(diagnostics: list[Diagnostic]) -> str:
  statuses = {item.status for item in diagnostics}
  if "error" in statuses:
    return "error"
  if "fail" in statuses:
    return "fail"
  if "indeterminate" in statuses:
    return "indeterminate"
  return "pass"


def _canonical_json(data: Any) -> str:
  return json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def lint_project(path: Path) -> CheckResult:
  """Report SDL source style without modifying files or validating the model."""
  project = inspect_project(path)
  if project is None:
    raise ProjectError(f"Project is not initialized: {path.expanduser().resolve()}")
  if not (project.root / project.source).is_dir():
    raise ProjectError("Source layout is not a directory.")

  files = _formatted_files(project.root, project.source)
  diagnostics: list[Diagnostic] = []
  for source in files:
    relative = _relative(project.root, source)
    try:
      original = source.read_text(encoding="utf-8")
      canonical = _canonical_json(_load_json(original))
    except ValueError:
      diagnostics.append(Diagnostic(
        "F000", "indeterminate", relative,
        "Style could not be evaluated. Run texsys check for input diagnostics.",
      ))
      continue
    except OSError as error:
      diagnostics.append(Diagnostic("E001", "error", relative, str(error)))
      continue
    if original != canonical:
      diagnostics.append(Diagnostic(
        "F001", "fail", relative,
        "Source JSON does not use canonical formatting. Run texsys format.",
      ))
  return CheckResult(_diagnostic_status(diagnostics), len(files), tuple(diagnostics))


def _atomic_write(path: Path, content: str, *, create_only: bool = False) -> None:
  descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
  temporary = Path(temporary_name)
  try:
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
      stream.write(content)
    if create_only:
      os.link(temporary, path)
    else:
      os.replace(temporary, path)
  finally:
    temporary.unlink(missing_ok=True)


def format_project(path: Path, check: bool = False, diff: bool = False) -> FormatResult:
  root = path.expanduser().resolve()
  project = inspect_project(root)
  if project is None:
    raise ProjectError(f"Project is not initialized: {root}")
  source_root = root / project.source
  if not source_root.is_dir():
    raise ProjectError(f"Source layout is not a directory: {source_root}")

  changed: list[str] = []
  diagnostics: list[Diagnostic] = []
  differences: list[str] = []
  for source in _formatted_files(root, project.source):
    relative = _relative(root, source)
    try:
      original = source.read_text(encoding="utf-8")
      formatted = _canonical_json(_load_json(original))
    except json.JSONDecodeError as error:
      diagnostics.append(
        Diagnostic("S001", "fail", relative, error.msg, line=error.lineno, column=error.colno)
      )
      continue
    except (UnicodeError, DuplicateKeyError, ValueError) as error:
      diagnostics.append(Diagnostic("S001", "fail", relative, str(error)))
      continue
    if original == formatted:
      continue
    changed.append(relative)
    if diff:
      differences.extend(
        difflib.unified_diff(
          original.splitlines(keepends=True),
          formatted.splitlines(keepends=True),
          fromfile=f"a/{relative}",
          tofile=f"b/{relative}",
        )
      )
    if not check and not diff:
      _atomic_write(source, formatted)

  from texsys.packages import project_packages

  try:
    for package in project_packages(root):
      result = package.format(root, check=check, diff=diff)
      if result is None:
        continue
      changed.extend(result.changed)
      diagnostics.extend(result.diagnostics)
      differences.append(result.diff)
  except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError, ProjectError) as error:
    diagnostics.append(Diagnostic("P003", "error", "texsys.toml", str(error)))
  return FormatResult(tuple(changed), tuple(diagnostics), "".join(differences))
