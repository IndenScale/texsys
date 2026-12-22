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

from texsys.diagnostic_types import Diagnostic
from texsys.library import LibraryEntry, can_import, import_path, library_entries
from texsys.project import ProjectError, inspect_project

_IDENTIFIER = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")
_IDENTIFIER_PATTERN = rf"^{_IDENTIFIER.pattern}$"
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


def _sdl_parameter_binding_schema() -> dict[str, Any]:
  return {
    "type": "object",
    "additionalProperties": False,
    "required": ["state", "unit", "source"],
    "properties": {
      "value": {"type": "number"},
      "unit": {"type": "string", "minLength": 1, "pattern": r"\S"},
      "state": {"type": "string", "enum": sorted(VALUE_STATES)},
      "source": {"type": "string", "minLength": 1, "pattern": r"\S"},
    },
    "allOf": [{
      "if": {"properties": {"state": {"enum": ["known", "assumed"]}}, "required": ["state"]},
      "then": {"required": ["value"]},
      "else": {"not": {"required": ["value"]}},
    }],
  }


def _sdl_geometry_budget_schema() -> dict[str, Any]:
  return {
    "type": "object",
    "propertyNames": {"type": "string", "minLength": 1, "pattern": r"\S"},
    "additionalProperties": {
      "type": "object",
      "additionalProperties": False,
      "properties": {"min": {"type": "number"}, "max": {"type": "number"}},
    },
  }


def _link_fields() -> dict[str, Any]:
  return {
    "parameters": {"$ref": "#/$defs/parameters"},
    "bindings": {
      "type": "object",
      "propertyNames": {"type": "string", "pattern": _IDENTIFIER_PATTERN},
      "additionalProperties": {"type": "string", "pattern": _IDENTIFIER_PATTERN},
    },
  }


def _sdl_component_schema(*, version: int) -> dict[str, Any]:
  behavior = {
    "type": "object",
    "additionalProperties": False,
    "required": ["reference", "state", "source", "parameters"],
    "properties": {
      "reference": {"type": "string", "minLength": 1, "pattern": r"\S"},
      "state": {"type": "string", "enum": sorted(VALUE_STATES)},
      "source": {"type": "string", "minLength": 1, "pattern": r"\S"},
      "parameters": {"$ref": "#/$defs/parameters"},
    },
  }
  connection = {
    "type": "object",
    "additionalProperties": False,
    "required": ["from", "to"],
    "properties": {
      "from": {"type": "string", "pattern": rf"^{_IDENTIFIER.pattern}\.{_IDENTIFIER.pattern}$"},
      "to": {"type": "string", "pattern": rf"^{_IDENTIFIER.pattern}\.{_IDENTIFIER.pattern}$"},
      **({"id": {"type": "string", "pattern": _IDENTIFIER_PATTERN}, **_link_fields()} if version == 2 else {}),
    },
  }
  if version == 2:
    connection["allOf"] = [{"if": {"required": [field]}, "then": {"required": ["id"]}} for field in _link_fields()]
  return {
    "type": "object",
    "additionalProperties": False,
    "properties": {
      "ports": {
        "type": "object",
        "propertyNames": {"type": "string", "pattern": _IDENTIFIER_PATTERN},
        "additionalProperties": {
          "type": "object",
          "additionalProperties": False,
          "required": ["kind", "direction"],
          "properties": {
            "kind": {"type": "string", "minLength": 1},
            "direction": {"type": "string", "enum": sorted(_DIRECTIONS)},
            "max_connections": {"type": "integer", "minimum": 1},
          },
        },
      },
      "instances": {
        "type": "object",
        "propertyNames": {"type": "string", "pattern": _IDENTIFIER_PATTERN},
        "additionalProperties": {
          "type": "object",
          "additionalProperties": False,
          "required": ["component"],
          "properties": {
            "component": {"type": "string", "pattern": _IDENTIFIER_PATTERN},
            "parameters": {"$ref": "#/$defs/parameters"},
            "geometry_budget": {"$ref": "#/$defs/geometry_budget"},
          },
        },
      },
      "connections": {"type": "array", "items": connection},
      "behavior": behavior,
      "geometry_budget": {"$ref": "#/$defs/geometry_budget"},
      **({"nets": {"$ref": "#/$defs/nets"}} if version == 2 else {}),
    },
  }


def sdl_exchange_schema() -> dict[str, Any]:
  """Return the single SDL exchange contract used by export and formal checking.

  v1 keeps identifier-free connections. v2 optionally adds connection identifiers
  and named nets; behavior source and parameters are required in both versions.
  """
  identifier = {"type": "string", "pattern": _IDENTIFIER_PATTERN}
  import_path = {
    "type": "string",
    "minLength": 1,
    "allOf": [
      {"pattern": r"\.sdl\.json$"},
      {"not": {"pattern": r"\\|\x00"}},
      {"not": {"pattern": r"^/"}},
      {"not": {"pattern": r"//|(?:^|/)\.{1,2}(?:/|$)"}},
      {
        "if": {"pattern": "^@"},
        "then": {"pattern": r"^@[A-Za-z0-9][A-Za-z0-9._-]*/library/.+"},
      },
    ],
  }
  document = {
    "type": "object",
    "additionalProperties": False,
    "required": ["schema_version", "root", "components"],
    "properties": {
      "$schema": {"type": "string"},
      "schema_version": {"const": 1},
      "root": identifier,
      "imports": {
        "type": "object",
        "propertyNames": identifier,
        "additionalProperties": import_path,
      },
      "components": {
        "type": "object",
        "minProperties": 1,
        "propertyNames": identifier,
        "additionalProperties": {"$ref": "#/$defs/component_v1"},
      },
    },
  }
  document_v2 = {
    **document,
    "properties": {
      **document["properties"],
      "schema_version": {"const": 2},
      "components": {
        "type": "object",
        "minProperties": 1,
        "propertyNames": identifier,
        "additionalProperties": {"$ref": "#/$defs/component_v2"},
      },
    },
  }
  return {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://indenscale.github.io/texsys/schemas/sdl.schema.json",
    "title": "Texsys SDL JSON Exchange Document",
    "description": "Single v1/v2 exchange contract. v2 adds named connections and nets with parameters and instance bindings.",
    "type": "object",
    "oneOf": [document, document_v2],
    "$defs": {
      "parameters": {
        "type": "object",
        "propertyNames": identifier,
        "additionalProperties": {"$ref": "#/$defs/parameter_binding"},
      },
      "parameter_binding": _sdl_parameter_binding_schema(),
      "geometry_budget": _sdl_geometry_budget_schema(),
      "nets": {
        "type": "object",
        "propertyNames": identifier,
        "additionalProperties": {
          "type": "object",
          "additionalProperties": False,
          "required": ["kind", "connections"],
          "properties": {
            "kind": {"type": "string", "minLength": 1, "pattern": r"\S"},
            "connections": {"type": "array", "items": identifier},
            **_link_fields(),
          },
        },
      },
      "component_v1": _sdl_component_schema(version=1),
      "component_v2": _sdl_component_schema(version=2),
    },
  }


def _json_type_matches(value: Any, expected: str) -> bool:
  if expected == "object":
    return isinstance(value, dict)
  if expected == "array":
    return isinstance(value, list)
  if expected == "string":
    return isinstance(value, str)
  if expected == "integer":
    return type(value) is int or (
      type(value) is float and math.isfinite(float(value)) and value.is_integer()
    )
  if expected == "number":
    return type(value) in (int, float) and math.isfinite(float(value))
  if expected == "boolean":
    return type(value) is bool
  if expected == "null":
    return value is None
  raise ValueError(f"Unsupported SDL schema type: {expected}")


def _validate_sdl_schema(value: Any, schema: dict[str, Any], path: str = "") -> list[tuple[str, str]]:
  """Evaluate the standard JSON Schema subset emitted by sdl_exchange_schema.

  Keeping the runtime evaluator on the exported schema prevents formal checking
  and editor/CI validation from maintaining separate field allowlists.
  """
  errors: list[tuple[str, str]] = []
  if "$ref" in schema:
    target: Any = sdl_exchange_schema()
    for part in schema["$ref"].removeprefix("#/").split("/"):
      target = target[part]
    return _validate_sdl_schema(value, target, path)
  if "type" in schema:
    expected = schema["type"]
    alternatives = expected if isinstance(expected, list) else [expected]
    if not any(_json_type_matches(value, item) for item in alternatives):
      return [(path, f"Expected {' or '.join(alternatives)}.")]
  if "const" in schema and (type(value) is bool or value != schema["const"]):
    errors.append((path, f"schema_version must be {schema['const']}."))
  if "enum" in schema and value not in schema["enum"]:
    errors.append((path, f"Value must be one of {schema['enum']}."))
  if isinstance(value, str):
    if len(value) < schema.get("minLength", 0):
      errors.append((path, "String must not be empty."))
    if "pattern" in schema and re.search(schema["pattern"], value) is None:
      errors.append((path, f"String does not match {schema['pattern']}."))
  if type(value) in (int, float) and "minimum" in schema and value < schema["minimum"]:
    errors.append((path, f"Value must be at least {schema['minimum']}."))
  if isinstance(value, dict):
    for name in schema.get("required", []):
      if name not in value:
        errors.append((f"{path}.{name}" if path else name, "Required field is missing."))
    if len(value) < schema.get("minProperties", 0):
      errors.append((path, "Object must not be empty."))
    properties = schema.get("properties", {})
    for name, item in value.items():
      item_path = f"{path}.{name}" if path else str(name)
      if "propertyNames" in schema:
        errors.extend(_validate_sdl_schema(name, schema["propertyNames"], item_path))
      if name in properties:
        errors.extend(_validate_sdl_schema(item, properties[name], item_path))
      elif schema.get("additionalProperties") is False:
        errors.append((item_path, "Unknown field."))
      elif isinstance(schema.get("additionalProperties"), dict):
        errors.extend(_validate_sdl_schema(item, schema["additionalProperties"], item_path))
  if isinstance(value, list) and "items" in schema:
    for index, item in enumerate(value):
      errors.extend(_validate_sdl_schema(item, schema["items"], f"{path}[{index}]"))
  for subschema in schema.get("allOf", []):
    errors.extend(_validate_sdl_schema(value, subschema, path))
  if "oneOf" in schema:
    candidates = [_validate_sdl_schema(value, candidate, path) for candidate in schema["oneOf"]]
    matches = sum(not candidate for candidate in candidates)
    if matches == 0:
      errors.extend(min(candidates, key=len))
    elif matches > 1:
      errors.append((path, "Value matches multiple mutually exclusive SDL forms."))
  if "if" in schema:
    branch = "then" if not _validate_sdl_schema(value, schema["if"], path) else "else"
    if branch in schema:
      errors.extend(_validate_sdl_schema(value, schema[branch], path))
  if "not" in schema and not _validate_sdl_schema(value, schema["not"], path):
    errors.append((path, "Value matches a prohibited SDL form."))
  return errors


def _check_schema(data: Any, file: str) -> tuple[Diagnostic, ...]:
  return tuple(
    Diagnostic("S002", "fail", file, message, object_path or None)
    for object_path, message in _validate_sdl_schema(data, sdl_exchange_schema())
  )


def _check_semantics(data: Any, file: str, imported: dict | None = None) -> tuple[Diagnostic, ...]:
  if not isinstance(data, dict) or not isinstance(data.get("components"), dict):
    return ()
  diagnostics: list[Diagnostic] = []
  local = data["components"]
  imports = data.get("imports", {})
  if isinstance(imports, dict):
    for alias in imports:
      if alias in local:
        diagnostics.append(Diagnostic(
          "S002", "fail", file, "Import alias must be distinct from local Components.", f"imports.{alias}"
        ))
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
    if data.get("schema_version") == 2 and component_name != root and "nets" in component:
      diagnostics.append(Diagnostic(
        "S002", "fail", file, "Named nets are only valid on the root Component.",
        f"components.{component_name}.nets",
      ))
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

    def check_bindings(owner, path):
      for role, target in owner.get("bindings", {}).items():
        if target not in instances:
          diagnostics.append(Diagnostic("L016", "fail", file, f"Undefined bound Instance: {target}",
                                        f"{path}.bindings.{role}"))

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
      check_bindings(connection, connection_path)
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
      check_bindings(net, f"components.{component_name}.nets.{name}")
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
