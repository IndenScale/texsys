"""Plan and apply structured changes to one authoritative SDL or layout source file."""

import difflib
from pathlib import Path, PurePosixPath
from typing import Any

from texsys.evidence import canonical_digest
from texsys.execution import _input_digests
from texsys.formal import (
  Diagnostic,
  _atomic_write,
  _canonical_json,
  _check_schema,
  _load_json,
  _valid_identifier,
  check_sdl_sources,
)
from texsys.layouts import (
  FREEDOMS,
  LAYOUT_OPERATIONS,
  LAYOUT_SUFFIX,
  STATES,
  LayoutEditError,
  apply_layout_operation,
  check_layout_schema,
  check_layout_semantics,
  check_layouts,
  inputs_digest,
  is_layout_source,
  layout_files,
  merge_generated,
  owner,
)
from texsys.project import ProjectError, inspect_project, project_write_lock
from texsys.sdl_catalog import read_sdl_catalog

_OPERATIONS = {
  "create-design": {"id"},
  "declare-component": {"id", "definition"},
  "add-instance": {"id", "component"},
  "add-connection": {"id", "from", "to"},
  "name-connection": {"id", "from", "to"},
  "declare-net": {"id", "kind", "connections"},
  "set-net-members": {"id", "connections"},
  "import-component": {"id", "path"},
  "remove-instance": {"id"},
  "remove-connection": {"id"},
}


def _inputs(path: Path, source: str) -> tuple[Path, Path, str]:
  root = path.expanduser().resolve()
  project = inspect_project(root)
  if project is None:
    raise ProjectError("Initialize the project before editing a design.")
  relative = PurePosixPath(source) if isinstance(source, str) else PurePosixPath()
  if (relative.is_absolute() or ".." in relative.parts or "\\" in str(relative)
      or "\0" in str(relative) or not (relative.name.endswith(".sdl.json") or relative.name.endswith(LAYOUT_SUFFIX))):
    raise ProjectError("source must be a relative .sdl.json or .placement.json path within the project source directory.")
  source_root = root / project.source
  target = source_root / relative
  if (not target.is_relative_to(source_root) or target != target.resolve()
      or not target.parent.is_dir() or (target.exists() and not target.is_file())):
    raise ProjectError("Design path must identify a regular file in an existing source directory, without symlinks.")
  return root, target, canonical_digest(_input_digests(root, project.source, project.assets))


def read_design(path: Path, source: str = "system.sdl.json") -> dict[str, Any]:
  """Read the SDL document and the revision required for a batch edit."""
  root, target, revision = _inputs(path, source)
  try:
    text = target.read_text(encoding="utf-8") if target.exists() else None
    document = _load_json(text) if text is not None else None
  except ValueError as error:
    raise ProjectError(f"Invalid SDL JSON: {error}") from error
  if _inputs(path, source)[2] != revision:
    raise ProjectError("Design inputs changed while reading. Retry with stable inputs.")
  return {"version": 1, "source": source, "file": target.relative_to(root).as_posix(),
          "revision": revision, "document": document}


def _apply_operation(document: Any, operation: Any) -> dict:
  if not isinstance(operation, dict):
    raise ProjectError("Operation must be an object.")
  kind = operation.get("op")
  if not isinstance(kind, str) or kind not in _OPERATIONS:
    raise ProjectError("Unknown design operation.")
  if set(operation) != _OPERATIONS[kind] | {"op"} or not _valid_identifier(operation.get("id")):
    raise ProjectError(f"{kind} requires a valid id and fields: {', '.join(sorted(_OPERATIONS[kind]))}.")
  name = operation["id"]
  if kind == "create-design":
    if document is not None:
      raise ProjectError("The design source already exists.")
    return {"schema_version": 1, "root": name, "components": {name: {}}}
  if document is None:
    raise ProjectError("Start a new source with create-design.")

  components = document["components"]
  root = components.get(document["root"])
  if kind == "declare-component":
    definition = operation["definition"]
    if not isinstance(definition, dict) or set(definition) - {"ports", "behavior"}:
      raise ProjectError("A component definition accepts ports and behavior.")
    if name in components:
      raise ProjectError(f"Component already exists: {name}")
    components[name] = definition
  elif root is None:
    raise ProjectError("Declare the root component before editing its topology.")
  elif kind == "import-component":
    imports = document.setdefault("imports", {})
    if name in imports and imports[name] != operation["path"]:
      raise ProjectError(f"Import alias already refers to {imports[name]}: {name}")
    imports[name] = operation["path"]
  elif kind == "add-instance":
    instances = root.setdefault("instances", {})
    if name in instances:
      raise ProjectError(f"Instance already exists: {name}")
    instances[name] = {"component": operation["component"]}
  elif kind == "remove-instance":
    instances = root.get("instances", {})
    if name not in instances:
      raise ProjectError(f"Unknown instance: {name}")
    linked = [c.get("id") or f"{c['from']} → {c['to']}" for c in root.get("connections", [])
              if any(isinstance(end, str) and end.split(".", 1)[0] == name and "." in end for end in (c["from"], c["to"]))]
    if linked:
      raise ProjectError(f"Remove the connections of {name} first: {', '.join(map(str, linked))}")
    del instances[name]
    if not instances:
      del root["instances"]
  elif kind == "remove-connection":
    connections = root.get("connections", [])
    matches = [c for c in connections if c.get("id") == name]
    if not matches:
      raise ProjectError(f"Unknown connection id: {name}")
    connections.remove(matches[0])
    if not connections:
      del root["connections"]
  elif kind in {"add-connection", "name-connection"}:
    connections = root.setdefault("connections", [])
    if any(c.get("id") == name for c in connections):
      raise ProjectError(f"Connection id already exists: {name}")
    matches = [c for c in connections if (c["from"], c["to"]) == (operation["from"], operation["to"])]
    if kind == "add-connection":
      if matches:
        raise ProjectError("Connection endpoint pair already exists.")
      connections.append({field: operation[field] for field in ("id", "from", "to")})
    else:
      if len(matches) != 1 or "id" in matches[0]:
        raise ProjectError("name-connection requires one existing, unnamed endpoint pair.")
      matches[0]["id"] = name
    document["schema_version"] = 2
  else:
    nets = root.setdefault("nets", {})
    if kind == "declare-net":
      if name in nets:
        raise ProjectError(f"Net already exists: {name}")
      nets[name] = {"kind": operation["kind"], "connections": operation["connections"]}
      document["schema_version"] = 2
    else:
      if name not in nets:
        raise ProjectError(f"Unknown Net: {name}")
      nets[name]["connections"] = operation["connections"]
  return document


def _prepare(path: Path, request: dict) -> tuple[dict[str, Any], Path, str | None]:
  if (not isinstance(request, dict) or set(request) != {"version", "source", "revision", "operations"}
      or type(request["version"]) is not int or request["version"] != 1
      or not isinstance(request["revision"], str)
      or not isinstance(request["operations"], list) or not request["operations"]):
    raise ProjectError("Edit requires version 1, a source, a base revision and a non-empty operations array.")
  root, target, revision = _inputs(path, request["source"])
  relative = target.relative_to(root).as_posix()
  result = {"status": "pass", "file": relative, "revision": revision, "diagnostics": [], "diff": "", "plan": None}
  if request["revision"] != revision:
    result.update(status="conflict", diagnostics=[Diagnostic(
      "A_CONFLICT", "error", relative, "Design inputs changed. Read the current revision and replan.",
    ).as_dict()])
    return result, target, None

  layout = is_layout_source(relative)
  schema = check_layout_schema if layout else _check_schema
  before = None
  document = None
  original = None
  diagnostics: tuple[Diagnostic, ...] = ()
  try:
    if target.exists():
      before = target.read_text(encoding="utf-8")
      document = _load_json(before)
      diagnostics = schema(document, relative)
      if not diagnostics:
        original = _canonical_json(document)
  except ValueError as error:
    diagnostics = (Diagnostic("S001", "fail", relative, str(error)),)

  if not diagnostics:
    for index, operation in enumerate(request["operations"]):
      try:
        document = apply_layout_operation(document, operation) if layout else _apply_operation(document, operation)
      except (ProjectError, LayoutEditError) as error:
        diagnostics = (Diagnostic("A_OPERATION", "fail", relative, str(error), f"operations[{index}]"),)
        break
  warnings: list[Diagnostic] = []
  if not diagnostics:
    diagnostics = schema(document, relative)
    if not diagnostics:
      source = inspect_project(root).source
      source_root = root / source
      local = target.relative_to(source_root).as_posix()
      if layout:
        catalog = read_sdl_catalog(source_root, root)
        found = check_layout_semantics(document, relative, catalog.documents, root)
      else:
        catalog = read_sdl_catalog(source_root, root, replacement=(local, document))
        found = [item for item in catalog.diagnostics + check_sdl_sources(catalog.documents, source)
                 if item.file == relative or item.rule == "L015" or item.file.startswith("@")
                 or item.file == "texsys.lock"]
        dependent, _ = check_layouts(root, source, catalog.documents)
        baseline = set(check_layouts(root, source, read_sdl_catalog(source_root, root).documents)[0])
        found += [item for item in dependent if item.status != "warning" and item not in baseline
                  and _owned_by(root, source, item.file, local)]
      diagnostics = tuple(item for item in found if item.status != "warning")
      warnings = [item for item in found if item.status == "warning"]
  if diagnostics:
    result.update(status="fail", diagnostics=[item.as_dict() for item in diagnostics])
    return result, target, None
  result["diagnostics"] = [item.as_dict() for item in warnings]

  after = _canonical_json(document)
  if before is not None and after == original:
    after = before
  diff = difflib.unified_diff((before or "").splitlines(), after.splitlines(),
                              f"a/{relative}" if before is not None else "/dev/null", f"b/{relative}", lineterm="")
  result.update(diff="\n".join(diff), plan=canonical_digest({"request": request, "file": relative, "output": after}))
  return result, target, after if after != before else None


def _owned_by(root: Path, source: str, file: str, sdl: str) -> bool:
  """Whether the layout diagnostic belongs to a layout whose component lives in ``sdl``."""
  try:
    data = _load_json((root / file).read_text(encoding="utf-8"))
    return owner(data)[0] == sdl
  except (OSError, ValueError, KeyError, AttributeError, TypeError):
    return False


def plan_edit(path: Path, request: dict) -> dict[str, Any]:
  """Return a diff and diagnostics without writing to the design repository."""
  return _prepare(path, request)[0]


def apply_edit(path: Path, request: dict, plan: str) -> dict[str, Any]:
  """Revalidate an exact plan against the current inputs and publish its SDL file."""
  root = path.expanduser().resolve()
  if inspect_project(root) is None:
    raise ProjectError("Initialize the project before editing a design.")
  with project_write_lock(root):
    result, target, after = _prepare(root, request)
    if result["status"] != "pass":
      return result
    if not isinstance(plan, str) or result["plan"] != plan:
      raise ProjectError("Plan digest differs. Preview the exact request before applying it.")
    file = target.relative_to(root).as_posix()
    exists = target.exists()
    current = _inputs(root, request["source"])[2]
    if current != result["revision"]:
      return {**result, "status": "conflict", "revision": current, "plan": None, "diff": "", "diagnostics": [
        Diagnostic("A_CONFLICT", "error", file, "Design inputs changed during validation. Replan before applying.").as_dict(),
      ]}
    if after is not None:
      _atomic_write(target, after, create_only=not exists)
    result.update(applied=after is not None, revision=_inputs(root, request["source"])[2])
    return result


def _find_generator(root: Path, identity: Any):
  from texsys.packages import project_packages

  if not isinstance(identity, str) or identity.count(":") != 1:
    raise ProjectError("Generator must be written as <package>:<generator>.")
  available = []
  for package in project_packages(root):
    hook = getattr(package, "layout_generators", None)
    for generator in (hook() if hook is not None else ()):
      name = f"{package.name}:{generator.name}"
      available.append(name)
      if name == identity:
        return package, generator
  hint = f" Available: {', '.join(sorted(available))}." if available else " The project packages declare no layout generators."
  raise ProjectError(f"Unknown layout generator: {identity}.{hint}")


def _prepare_generation(path: Path, identity: str) -> tuple[dict[str, Any], Path, str | None]:
  root = path.expanduser().resolve()
  project = inspect_project(root)
  if project is None:
    raise ProjectError("Initialize the project before generating a layout.")
  _, generator = _find_generator(root, identity)
  if not is_layout_source(generator.layout):
    raise ProjectError(f"Generator {identity} must target a .placement.json source.")
  _, target, revision = _inputs(root, generator.layout)
  relative = target.relative_to(root).as_posix()
  result: dict[str, Any] = {"status": "pass", "generator": identity, "file": relative, "revision": revision,
                            "diagnostics": [], "diff": "", "plan": None, "report": None}
  generated = generator.generate(root)
  files = list(generated.files)
  allowed = (root / project.source, root / project.assets)
  if not files or any(not (root / item).resolve().is_relative_to(allowed[0])
                      and not (root / item).resolve().is_relative_to(allowed[1]) for item in files):
    raise ProjectError(f"Generator {identity} must declare input files inside the project source or assets.")
  digest = inputs_digest(root, files)
  if digest is None:
    raise ProjectError(f"Generator {identity} declared a missing or unsafe input file.")
  before = target.read_text(encoding="utf-8") if target.exists() else None
  try:
    current = _load_json(before) if before is not None else None
  except ValueError as error:
    result.update(status="fail", diagnostics=[Diagnostic("S001", "fail", relative, str(error)).as_dict()])
    return result, target, None
  if current is not None and (schema := check_layout_schema(current, relative)):
    result.update(status="fail", diagnostics=[item.as_dict() for item in schema])
    return result, target, None
  origin = {"generator": identity, "files": files, "inputs": digest}
  try:
    document, report = merge_generated(current, identity, origin, dict(generated.placements),
                                       generator.component, generator.frame)
  except LayoutEditError as error:
    result.update(status="fail", diagnostics=[Diagnostic("A_GENERATE", "fail", relative, str(error)).as_dict()])
    return result, target, None
  result["report"] = report
  found = list(check_layout_schema(document, relative))
  if not found:
    catalog = read_sdl_catalog(root / project.source, root)
    found = check_layout_semantics(document, relative, catalog.documents, root)
  failures = [item for item in found if item.status != "warning"]
  if failures:
    result.update(status="fail", diagnostics=[item.as_dict() for item in failures])
    return result, target, None
  after = _canonical_json(document)
  if before is not None and current is not None and after == _canonical_json(current):
    after = before
  diff = difflib.unified_diff((before or "").splitlines(), after.splitlines(),
                              f"a/{relative}" if before is not None else "/dev/null", f"b/{relative}", lineterm="")
  result.update(diff="\n".join(diff), plan=canonical_digest({"generator": identity, "file": relative, "output": after}))
  return result, target, after if after != before else None


def plan_generation(path: Path, generator: str) -> dict[str, Any]:
  """Run a layout generator and return the merged diff without writing."""
  return _prepare_generation(path, generator)[0]


def apply_generation(path: Path, generator: str, plan: str) -> dict[str, Any]:
  """Rerun the generator, verify the previewed plan and write the merged layout."""
  root = path.expanduser().resolve()
  if inspect_project(root) is None:
    raise ProjectError("Initialize the project before generating a layout.")
  with project_write_lock(root):
    result, target, after = _prepare_generation(root, generator)
    if result["status"] != "pass":
      return result
    if not isinstance(plan, str) or result["plan"] != plan:
      raise ProjectError("Plan digest differs. Preview the generator output again before applying it.")
    if after is not None:
      _atomic_write(target, after, create_only=not target.exists())
    project = inspect_project(root)
    result.update(applied=after is not None,
                  revision=canonical_digest(_input_digests(root, project.source, project.assets)))
    return result


_SDL_OPERATION_DOCS: dict[str, str] = {
  "create-design": "Create a new SDL source file with root component id.",
  "declare-component": "Declare a component with ports and/or behavior in components.",
  "add-instance": "Instantiate a declared or imported component inside the root component.",
  "add-connection": "Add a named connection between two instance.port endpoints.",
  "name-connection": "Assign an explicit id to an existing unnamed endpoint pair.",
  "declare-net": "Declare a typed net grouping named connections.",
  "set-net-members": "Replace the connection id list of an existing net.",
  "import-component": "Import a component definition under an alias from another SDL file.",
  "remove-instance": "Remove an instance (must have no remaining connections).",
  "remove-connection": "Remove a named connection by id.",
}

_LAYOUT_OPERATION_DOCS: dict[str, str] = {
  "create-layout": "Create a new .placement.json layout source for a component and frame.",
  "place": "Set a fixed or partial placement record (position, rotation_deg, relative_to, free).",
  "unplace": "Mark an instance as explicitly unplaced.",
  "remove-placement": "Remove an instance placement record from the layout.",
  "detach": "Detach a generator-owned placement record so manual edits are allowed.",
}


def list_editable_sources(path: Path) -> dict[str, Any]:
  """List structured SDL and layout sources editable via semantic batch operations."""
  root = path.expanduser().resolve()
  project = inspect_project(root)
  if project is None:
    raise ProjectError("Initialize the project before inspecting editable design sources.")
  source_root = root / project.source
  sdl_files = sorted(
    p for p in source_root.rglob("*.sdl.json")
    if p.is_file() and p == p.resolve()
  ) if source_root.is_dir() else []
  placements = list(layout_files(root, project.source)) if source_root.is_dir() else []
  revision = canonical_digest(_input_digests(root, project.source, project.assets))
  sources = [
    {"source": p.relative_to(source_root).as_posix(), "file": p.relative_to(root).as_posix(), "kind": "sdl"}
    for p in sdl_files
  ] + [
    {"source": p.relative_to(source_root).as_posix(), "file": p.relative_to(root).as_posix(), "kind": "layout"}
    for p in placements
  ]
  return {"revision": revision, "source_dir": project.source, "sources": sources}


def design_edit_capabilities(path: Path | None = None) -> dict[str, Any]:
  """Return canonical semantic edit operation contracts for SDL and layout sources."""
  payload: dict[str, Any] = {
    "version": 1,
    "request_envelope": {
      "version": 1,
      "source": "<relative .sdl.json or .placement.json inside src/>",
      "revision": "<sha256 digest from read_design or list_editable_sources>",
      "operations": [{"op": "<operation name>", "...": "<required fields>"}],
    },
    "sdl_operations": [
      {
        "op": op_name,
        "required_fields": sorted(fields),
        "description": _SDL_OPERATION_DOCS.get(op_name, ""),
      }
      for op_name, fields in sorted(_OPERATIONS.items())
    ],
    "layout_operations": [
      {
        "op": op_name,
        "required_fields": sorted(fields),
        "description": _LAYOUT_OPERATION_DOCS.get(op_name, ""),
      }
      for op_name, fields in sorted(LAYOUT_OPERATIONS.items())
    ],
    "layout_placement_states": list(STATES),
    "layout_freedoms": list(FREEDOMS),
  }
  if path is not None:
    resolved = path.expanduser().resolve()
    if inspect_project(resolved) is not None:
      info = list_editable_sources(resolved)
      payload["revision"] = info["revision"]
      payload["source_dir"] = info["source_dir"]
      payload["editable_sources"] = info["sources"]
  return payload


def apply_edit_checked(
  path: Path,
  source: str,
  operations: list[dict[str, Any]],
  *,
  revision: str | None = None,
  dry_run: bool = False,
  tiers: tuple[str, ...] = ("tier1", "tier2", "tier3"),
) -> dict[str, Any]:
  """Plan, optionally apply, and immediately return diagnostic deltas + agent feedback.

  Never writes to disk if schema/semantic validation fails.
  """
  from texsys.diagnostics import collect_project_diagnostics, diagnostics_to_agent_feedback

  root = path.expanduser().resolve()
  if inspect_project(root) is None:
    raise ProjectError("Initialize the project before editing a design.")
  if not isinstance(operations, list) or not operations:
    raise ProjectError("operations must be a non-empty list of semantic edit objects.")

  _, _, current_revision = _inputs(root, source)
  base_revision = revision if isinstance(revision, str) and revision else current_revision
  request = {
    "version": 1,
    "source": source,
    "revision": base_revision,
    "operations": operations,
  }

  before_diags = collect_project_diagnostics(root, tiers=tiers)
  before_keys = {
    (d.tier, d.rule_id, d.file, d.anchor.entity_id if d.anchor and d.anchor.entity_id else "", d.message): d
    for d in before_diags
  }

  preview = plan_edit(root, request)
  if preview["status"] != "pass":
    return {
      "status": preview["status"],
      "applied": False,
      "dry_run": dry_run,
      "file": preview["file"],
      "revision": preview["revision"],
      "diff": preview["diff"],
      "plan": preview["plan"],
      "plan_diagnostics": preview["diagnostics"],
      "diagnostic_delta": {
        "before_count": len(before_diags),
        "after_count": len(before_diags),
        "resolved_count": 0,
        "introduced_count": 0,
        "resolved_rules": [],
        "introduced_rules": [],
      },
      "agent_feedback": diagnostics_to_agent_feedback(root, before_diags),
    }

  applied_result: dict[str, Any]
  if dry_run:
    applied_result = {**preview, "applied": False}
  else:
    applied_result = apply_edit(root, request, preview["plan"])

  after_diags = collect_project_diagnostics(root, tiers=tiers)
  after_keys = {
    (d.tier, d.rule_id, d.file, d.anchor.entity_id if d.anchor and d.anchor.entity_id else "", d.message): d
    for d in after_diags
  }
  resolved = [before_keys[k] for k in before_keys if k not in after_keys]
  introduced = [after_keys[k] for k in after_keys if k not in before_keys]

  return {
    "status": applied_result["status"],
    "applied": bool(applied_result.get("applied", False)),
    "dry_run": dry_run,
    "file": applied_result["file"],
    "revision": applied_result["revision"],
    "diff": applied_result["diff"],
    "plan": applied_result["plan"],
    "plan_diagnostics": applied_result["diagnostics"],
    "diagnostic_delta": {
      "before_count": len(before_diags),
      "after_count": len(after_diags),
      "resolved_count": len(resolved),
      "introduced_count": len(introduced),
      "resolved_rules": sorted({d.rule_id for d in resolved}),
      "introduced_rules": sorted({d.rule_id for d in introduced}),
    },
    "agent_feedback": diagnostics_to_agent_feedback(root, after_diags),
  }
