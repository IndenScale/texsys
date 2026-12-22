"""Command-line interface for texsys."""

from importlib.metadata import version as package_version
import json
from math import isfinite
from pathlib import Path
import sys
from typing import Annotated

import typer

from texsys.dependencies import (
  add_dependency,
  lock_project,
  remove_dependency,
  sync_project,
)
from texsys.editing import apply_edit, apply_generation, plan_edit, plan_generation, read_design
from texsys.execution import build_project, evaluate_project, simulate_project, test_project
from texsys.formal import CheckResult, _load_json, check_project, format_project, lint_project
from texsys.project import (
  DEPENDENCY_FILES,
  LOCK_FILES,
  MANIFEST_NAME,
  ProjectError,
  initialize_project,
  inspect_project,
)

app = typer.Typer(
  name="texsys",
  help="Reference implementation, toolchain and ecosystem for SDL.",
  add_completion=False,
  no_args_is_help=True,
)
design_app = typer.Typer(help="Inspect, preview and apply SDL design edits.", no_args_is_help=True)
app.add_typer(design_app, name="design")
engineering_app = typer.Typer(help="Inspect engineering inputs and evaluate them with reproducible evidence.", no_args_is_help=True)
app.add_typer(engineering_app, name="engineering")
package_app = typer.Typer(help="Publish, inspect and manage versioned engineering capability packages.", no_args_is_help=True)
app.add_typer(package_app, name="package")
pex_app = typer.Typer(help="Parasitic extraction (PEX), post-layout simulation, and CAE field overlay.", no_args_is_help=True)
app.add_typer(pex_app, name="pex")
sysda_app = typer.Typer(help="Multi-view PDK, FMI/FMU grey-box inspection, and dual-loop AIDC synthesis.", no_args_is_help=True)
app.add_typer(sysda_app, name="sysda")
ide_app = typer.Typer(help="Synchronize standard cross-IDE (VS Code / Antigravity) and CI configurations.", no_args_is_help=True)
app.add_typer(ide_app, name="ide")
schema_app = typer.Typer(help="Export standard JSON Schemas for SDL, layouts, routing, intent, and IR files.", no_args_is_help=True)
app.add_typer(schema_app, name="schema")
scene_app = typer.Typer(help="Inspect OpenUSD (.usda/.usd) scenes headlessly for cross-IDE ViewBridge viewers and MCP.", no_args_is_help=True)
app.add_typer(scene_app, name="scene")
requirements_app = typer.Typer(help="Trace and verify declarative requirements and performance budgets.", no_args_is_help=True)
app.add_typer(requirements_app, name="requirements")
signoff_app = typer.Typer(
  help="Pack, attest, verify, and diff immutable engineering Sign-Off Decks (.txdeck).",
  no_args_is_help=True,
)
app.add_typer(signoff_app, name="signoff")
shell_app = typer.Typer(
  help="Building shell three-tier assets, SimReady AIF inspection, tolerance chains, IFC4, fire and structural checks.",
  no_args_is_help=True,
)
app.add_typer(shell_app, name="shell")
power_app = typer.Typer(
  help="Power domain & electrical ancillaries (pandapower load flow/short-circuit, TCC, arc flash, OCCT/IFC4X3, SimReady).",
  no_args_is_help=True,
)
app.add_typer(power_app, name="power")
thermal_app = typer.Typer(
  help="Thermal (air & liquid cooling) domain (CoolProp, pandapipes, MOC water-hammer, NGSolve coldplate FEM, OpenFOAM 3D CFD).",
  no_args_is_help=True,
)
app.add_typer(thermal_app, name="thermal")
simready_app = typer.Typer(
  help="SimReady OpenUSD interoperability (SSOT PDK projection, controlled import, whole-station export).",
  no_args_is_help=True,
)
app.add_typer(simready_app, name="simready")
fire_lightning_app = typer.Typer(
  help="Gas fire suppression (HFC-227ea/FK-5-1-12), SPD surge coordination, and IEEE 80 grounding grid checks.",
  no_args_is_help=True,
)
app.add_typer(fire_lightning_app, name="fire-lightning")
seismic_nvh_app = typer.Typer(
  help="3g transport shock, seismic response spectrum, vibration/acoustic NVH, and NGSolve L3 corner-casting FEM.",
  no_args_is_help=True,
)
app.add_typer(seismic_nvh_app, name="seismic-nvh")

PathOption = Annotated[
  Path,
  typer.Option("--path", "-p", help="Project root; defaults to the current directory."),
]
CheckOption = Annotated[
  bool,
  typer.Option("--check", help="Check without modifying files."),
]
DiffOption = Annotated[
  bool,
  typer.Option("--diff", help="Print a unified diff without modifying files."),
]


def _version_callback(value: bool) -> None:
  if value:
    typer.echo(f"texsys {package_version('texsys')}")
    raise typer.Exit()


def _print_error(error: ProjectError, code: int = 1) -> None:
  typer.echo(f"Error: {error}", err=True)
  raise typer.Exit(code=code) from error


@app.callback()
def main(
  version: Annotated[
    bool,
    typer.Option(
      "--version",
      callback=_version_callback,
      is_eager=True,
      help="Show the version and exit.",
    ),
  ] = False,
) -> None:
  """Process SDL descriptions and support design automation."""


@app.command("init")
def init_command(path: PathOption = Path(".")) -> None:
  """Initialize a minimal texsys project without overwriting files."""
  try:
    result = initialize_project(path)
  except ProjectError as error:
    _print_error(error)

  root = result.project.root
  if not result.created:
    typer.echo(f"Project already initialized: {root}")
    typer.echo("No changes needed.")
    return

  action = "Updated" if result.manifest_existed else "Initialized"
  typer.echo(f"{action} project: {root}")
  for name in result.created:
    typer.echo(f"  created {name}")


def _print_file_states(root: Path, title: str, names: tuple[str, ...]) -> None:
  typer.echo(f"{title}:")
  for name in names:
    target = root / name
    if target.is_file():
      status = "present"
    else:
      status = "missing" if not target.exists() else "not a file"
    typer.echo(f"  {name}: {status}")


@app.command("info")
def info_command(path: PathOption = Path(".")) -> None:
  """Report project metadata, dependencies, locks and layout."""
  try:
    project = inspect_project(path)
  except ProjectError as error:
    _print_error(error)

  if project is None:
    typer.echo("Project: not initialized")
    typer.echo(f"Root: {path.expanduser().resolve()}")
    typer.echo(f"Manifest: {MANIFEST_NAME} (missing)")
    return

  typer.echo(f"Project: {project.name}")
  typer.echo(f"Root: {project.root}")
  typer.echo("Schema: 1")
  typer.echo("Layout:")
  layout_valid = True
  for key in ("source", "assets", "build"):
    relative_path = getattr(project, key)
    target = project.root / relative_path
    if target.is_dir():
      status = "present"
    else:
      status = "missing" if not target.exists() else "not a directory"
      layout_valid = False
    typer.echo(f"  {key}: {relative_path} ({status})")

  _print_file_states(project.root, "Dependency files", DEPENDENCY_FILES)
  _print_file_states(project.root, "Lock files", LOCK_FILES)
  if not layout_valid:
    raise typer.Exit(code=1)


@app.command("add")
def add_command(
  source: Annotated[str, typer.Argument(help="Local package path, or package name with --registry.")],
  path: PathOption = Path("."),
  version: Annotated[
    str | None,
    typer.Option("--version", help="Require an exact package version."),
  ] = None,
  registry: Annotated[str | None, typer.Option("--registry", help="Shared package repository directory or read-only HTTP origin.")] = None,
) -> None:
  """Add a local or released dependency, lock its graph and synchronize it."""
  try:
    if registry is None:
      result = add_dependency(path, Path(source), version)
    else:
      from texsys.dependencies import add_registry_dependency
      from texsys.registry import parse_registry
      if version is None:
        raise ProjectError("Registry packages require an explicit --version.")
      origin = parse_registry(registry)
      if isinstance(origin, Path):
        origin = origin.resolve()
      result = add_registry_dependency(path, source, version, origin)
  except ProjectError as error:
    _print_error(error)
  typer.echo(f"Added dependency; locked and synced {len(result.packages)} package(s).")


@package_app.command("pack")
def package_pack_command(
  source: Annotated[Path, typer.Argument(help="Capability package source directory.")],
  output: Annotated[Path | None, typer.Option("--output", "-o", help="Output directory for portable .texpkg releases.")] = None,
) -> None:
  """Prepare immutable package archives, including declared dependencies."""
  from texsys.registry import pack_package
  try:
    result = pack_package(source, output)
  except ProjectError as error:
    _print_error(error)
  typer.echo(json.dumps(result, ensure_ascii=False, indent=2))


@package_app.command("publish")
def package_publish_command(
  source: Annotated[Path, typer.Argument(help="Capability directory or .texpkg archive.")],
  registry: Annotated[Path, typer.Option("--registry", help="Shared package repository directory.")],
) -> None:
  """Publish immutable exact versions to a local or shared repository."""
  from texsys.registry import publish_package
  try:
    result = publish_package(source, registry)
  except ProjectError as error:
    _print_error(error)
  typer.echo(json.dumps(result, ensure_ascii=False, indent=2))


@package_app.command("list")
def package_list_command(
  registry: Annotated[Path, typer.Option("--registry", help="Shared package repository directory.")],
  query: Annotated[str, typer.Option("--query", "-q", help="Search package names and descriptions.")] = "",
) -> None:
  """Browse available package versions without changing a project."""
  from texsys.registry import search_packages
  try:
    result = search_packages(registry, query)
  except ProjectError as error:
    _print_error(error)
  typer.echo(json.dumps(result, ensure_ascii=False, indent=2))


@package_app.command("show")
def package_show_command(
  name: Annotated[str, typer.Argument(help="Released package name.")],
  version: Annotated[str, typer.Option("--version", help="Exact package version.")],
  registry: Annotated[str, typer.Option("--registry", help="Shared package repository directory or read-only HTTP origin.")],
) -> None:
  """Show package contents, capabilities, scope and runtime requirements."""
  from texsys.registry import package_details, parse_registry
  try:
    origin = parse_registry(registry)
    if isinstance(origin, Path):
      origin = origin.resolve()
    result = package_details(origin, name, version)
  except ProjectError as error:
    _print_error(error)
  typer.echo(json.dumps(result, ensure_ascii=False, indent=2))


@package_app.command("status")
def package_status_command(path: PathOption = Path(".")) -> None:
  """Report declared, locked, synchronized and runtime states separately."""
  from texsys.dependencies import dependency_status
  from texsys.packages import runtime_status
  try:
    result = dependency_status(path)
    result["runtime"] = runtime_status(path)
  except ProjectError as error:
    _print_error(error)
  typer.echo(json.dumps(result, ensure_ascii=False, indent=2))


@package_app.command("plan")
def package_plan_command(
  request: Annotated[Path, typer.Argument(help="JSON dependency change request.")],
  path: PathOption = Path("."),
) -> None:
  """Preview package version and content changes before applying them."""
  from texsys.dependencies import plan_dependency_change
  try:
    result = plan_dependency_change(path, _load_json(request.read_text(encoding="utf-8")))
  except (ProjectError, OSError, ValueError) as error:
    _print_error(error if isinstance(error, ProjectError) else ProjectError(str(error)))
  typer.echo(json.dumps(result, ensure_ascii=False, indent=2))


@package_app.command("test")
def package_test_command(
  name: Annotated[str, typer.Argument(help="Locked package whose bundled tests should run.")],
  path: PathOption = Path("."),
) -> None:
  """Run the capability's own tests; this does not accept a project design."""
  from texsys.package_tests import test_capability_package
  try:
    result = test_capability_package(path, name)
  except ProjectError as error:
    _print_error(error)
  typer.echo(json.dumps(result, ensure_ascii=False, indent=2))
  if result["status"] != "pass":
    raise typer.Exit(code=1 if result["status"] == "fail" else 2)


@package_app.command("apply")
def package_apply_command(
  request: Annotated[Path, typer.Argument(help="Previously previewed JSON dependency change request.")],
  plan: Annotated[str, typer.Option("--plan", help="Exact preview digest.")],
  path: PathOption = Path("."),
) -> None:
  """Apply only an unchanged, explicitly previewed dependency change."""
  from texsys.dependencies import apply_dependency_change
  try:
    result = apply_dependency_change(path, _load_json(request.read_text(encoding="utf-8")), plan)
  except (ProjectError, OSError, ValueError) as error:
    _print_error(error if isinstance(error, ProjectError) else ProjectError(str(error)))
  typer.echo(json.dumps(result, ensure_ascii=False, indent=2))


@app.command("remove")
def remove_command(
  name: Annotated[str, typer.Argument(help="Direct dependency name.")],
  path: PathOption = Path("."),
) -> None:
  """Remove a direct dependency, relock and synchronize."""
  try:
    result = remove_dependency(path, name)
  except ProjectError as error:
    _print_error(error)
  typer.echo(f"Removed {name}; locked and synced {len(result.packages)} package(s).")


@app.command("lock")
def lock_command(
  path: PathOption = Path("."),
  check: Annotated[
    bool,
    typer.Option("--check", help="Verify the lock without modifying it."),
  ] = False,
) -> None:
  """Resolve design dependencies and write or verify texsys.lock."""
  try:
    result = lock_project(path, check=check)
  except ProjectError as error:
    _print_error(error)
  if check:
    typer.echo("Lock file is up to date.")
  else:
    typer.echo(f"Locked {len(result.packages)} package(s): {path.expanduser().resolve()}")


@app.command("sync")
def sync_command(path: PathOption = Path(".")) -> None:
  """Restore design dependencies exactly from texsys.lock."""
  try:
    packages = sync_project(path)
  except ProjectError as error:
    _print_error(error)
  typer.echo(f"Synced {len(packages)} package(s).")


def _print_design_result(result: dict) -> None:
  typer.echo(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
  if result.get("status") in {"fail", "conflict", "error"}:
    raise typer.Exit(code={"fail": 1, "conflict": 3, "error": 2}[result["status"]])


@design_app.command("inspect")
def inspect_design_command(path: PathOption = Path("."), source: str = "system.sdl.json") -> None:
  """Return the current SDL or layout document and input revision as JSON."""
  try:
    result = read_design(path, source)
  except (OSError, ValueError, ProjectError) as error:
    result = {"status": "error", "message": str(error)}
  _print_design_result(result)


@design_app.command("index")
def design_index_command(
  path: PathOption = Path("."),
  json_output: Annotated[bool, typer.Option("--json", help="Emit full library & instance index JSON.")] = True,
) -> None:
  """Inspect project template library definitions, module manifests, and instance hierarchy."""
  from texsys.studio.library_sources import library_index

  root = path.expanduser().resolve()
  project = inspect_project(root)
  if project is None:
    _print_error(ProjectError(f"Project is not initialized: {root}"), code=2)
    return
  try:
    payload = library_index(root, project.source, [])
  except (ProjectError, OSError, ValueError) as error:
    _print_error(error if isinstance(error, ProjectError) else ProjectError(str(error)), code=2)
    return
  if json_output:
    typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
    return
  typer.echo(
    f"Design index ({project.name}): definitions={len(payload.get('definitions') or {})}, "
    f"library={len(payload.get('library') or [])}, layouts={len(payload.get('layouts') or [])}"
  )


def _run_design_edit(path: Path, request: str, plan: str | None) -> None:
  try:
    text = sys.stdin.read() if request == "-" else Path(request).read_text(encoding="utf-8")
    payload = _load_json(text)
    result = plan_edit(path, payload) if plan is None else apply_edit(path, payload, plan)
  except (OSError, ValueError, ProjectError) as error:
    result = {"status": "error", "message": str(error)}
  _print_design_result(result)


@design_app.command("plan")
def plan_design_command(request: str, path: PathOption = Path(".")) -> None:
  """Preview a JSON request from a file or - for stdin."""
  _run_design_edit(path, request, None)


@design_app.command("apply")
def apply_design_command(
  request: str,
  plan: Annotated[str, typer.Option(help="Digest returned by design plan.")],
  path: PathOption = Path("."),
) -> None:
  """Apply a previewed JSON request to the same input revision."""
  _run_design_edit(path, request, plan)


@design_app.command("generate")
def generate_design_command(
  generator: Annotated[str, typer.Argument(help="Layout generator as <package>:<generator>.")],
  apply: Annotated[str | None, typer.Option("--apply", help="Plan digest returned by a previous preview.")] = None,
  path: PathOption = Path("."),
) -> None:
  """Write generator output into a layout source as explicit, owned records."""
  try:
    result = plan_generation(path, generator) if apply is None else apply_generation(path, generator, apply)
  except (OSError, ValueError, ProjectError) as error:
    result = {"status": "error", "message": str(error)}
  _print_design_result(result)


def _engineering_result(action, *args, **kwargs):
  try:
    result = action(*args, **kwargs)
  except (ProjectError, OSError, ValueError) as error:
    result = {"status": "error", "message": str(error)}
  _print_design_result(result)
  if result.get("execution") == "error":
    raise typer.Exit(code=2)
  assessment = result.get("result", {}).get("assessment")
  if assessment in {"fail", "indeterminate"}:
    raise typer.Exit(code=1 if assessment == "fail" else 3)


@engineering_app.command("inspect")
def inspect_engineering_command(path: PathOption = Path("."), adapter: str | None = None):
  """Show engineering inputs, current evidence and run history as JSON."""
  from texsys.engineering import inspect_engineering
  _engineering_result(inspect_engineering, path, adapter)


@engineering_app.command("run")
def run_engineering_command(adapter: str, path: PathOption = Path(".")):
  """Evaluate a fixed design and preserve evidence; exit 1 means engineering failure."""
  from texsys.engineering import run_engineering
  _engineering_result(run_engineering, path, adapter)


@app.command("check")
def check_command(
  path: PathOption = Path("."),
  json_output: Annotated[
    bool,
    typer.Option("--json", help="Emit machine-readable diagnostics."),
  ] = False,
) -> None:
  """Check project structure, parse and validate SDL, and run domain checks."""
  try:
    result = check_project(path)
  except ProjectError as error:
    _print_error(error, code=2)
  _print_check_result(result, json_output)


@app.command("lint")
def lint_command(
  path: PathOption = Path("."),
  json_output: Annotated[
    bool,
    typer.Option("--json", help="Emit machine-readable diagnostics."),
  ] = False,
) -> None:
  """Report SDL source style issues without modifying files."""
  try:
    result = lint_project(path)
  except ProjectError as error:
    _print_error(error, code=2)
  _print_check_result(result, json_output)


def _print_check_result(result: CheckResult, json_output: bool) -> None:
  if json_output:
    typer.echo(json.dumps(result.as_dict(), ensure_ascii=False, indent=2, sort_keys=True))
  else:
    typer.echo(f"Status: {result.status}")
    typer.echo(f"Files: {result.files}")
    for item in result.diagnostics:
      location = item.file
      if item.line is not None:
        location += f":{item.line}"
        if item.column is not None:
          location += f":{item.column}"
      object_suffix = f" [{item.object}]" if item.object else ""
      typer.echo(
        f"{location}: {item.status} {item.rule}: {item.message}{object_suffix}"
      )
  if result.status == "fail":
    raise typer.Exit(code=1)
  if result.status == "indeterminate":
    raise typer.Exit(code=3)
  if result.status == "error":
    raise typer.Exit(code=2)


def _format(path: Path, check: bool, diff: bool) -> None:
  try:
    result = format_project(path, check=check, diff=diff)
  except ProjectError as error:
    _print_error(error, code=2)
  if result.diff:
    typer.echo(result.diff, nl=False)
  for item in result.diagnostics:
    typer.echo(f"{item.file}: {item.status} {item.rule}: {item.message}", err=True)
  for name in result.changed:
    action = "Would format" if check or diff else "Formatted"
    typer.echo(f"{action} {name}")
  if not result.changed and not result.diagnostics:
    typer.echo("No changes needed.")
  if result.diagnostics or ((check or diff) and result.changed):
    raise typer.Exit(code=1)


@app.command("format")
def format_command(
  path: PathOption = Path("."),
  check: CheckOption = False,
  diff: DiffOption = False,
) -> None:
  """Format SDL JSON exchange documents without changing their values."""
  _format(path, check, diff)


@app.command("fmt", hidden=True)
def fmt_command(
  path: PathOption = Path("."),
  check: CheckOption = False,
  diff: DiffOption = False,
) -> None:
  """Alias for format."""
  _format(path, check, diff)


def _finish_execution(status: str, report: Path, root: Path) -> None:
  typer.echo(f"Status: {status}")
  typer.echo(f"Evidence: {report.relative_to(root.expanduser().resolve())}")
  if status == "fail":
    raise typer.Exit(code=1)
  if status == "indeterminate":
    raise typer.Exit(code=3)
  if status == "error":
    raise typer.Exit(code=2)


@app.command("build")
def build_command(
  path: PathOption = Path("."),
  target: Annotated[
    list[str] | None,
    typer.Option("--target", help="Build this target and its dependencies; repeatable."),
  ] = None,
  profile: Annotated[
    str | None,
    typer.Option("--profile", help="Override the selected target profile."),
  ] = None,
  scope: Annotated[
    str | None,
    typer.Option("--scope", help="Override the selected target scope with a JSON object."),
  ] = None,
  watch: Annotated[
    bool,
    typer.Option("--watch", help="Rebuild when saved project inputs settle."),
  ] = False,
  debounce: Annotated[
    float,
    typer.Option("--debounce", min=0.1, help="Quiet period in seconds for --watch."),
  ] = 2.0,
) -> None:
  """Check locked inputs and deterministically generate selected target artifacts."""
  parsed_scope = None
  if scope is not None:
    try:
      parsed_scope = json.loads(scope)
    except json.JSONDecodeError as error:
      _print_error(ProjectError(f"Invalid --scope JSON: {error}"), code=2)
    if not isinstance(parsed_scope, dict):
      _print_error(ProjectError("--scope must be a JSON object."), code=2)
  if watch:
    from texsys.build_watch import watch_build

    if not isfinite(debounce):
      _print_error(ProjectError("--debounce must be finite."), code=2)
    try:
      status = watch_build(
        path, {"targets": target or [], "profile": profile, "scope": parsed_scope}, debounce, typer.echo,
      )
    except ProjectError as error:
      _print_error(error, code=2)
    raise typer.Exit(code=status)
  try:
    result = build_project(path, tuple(target or ()), profile, parsed_scope)
  except ProjectError as error:
    _print_error(error, code=2)
  for resolved in result.targets:
    typer.echo(
      f"Target {resolved.id} (profile={resolved.profile}, "
      f"source={resolved.resolution_source})"
    )
  for item in result.items:
    typer.echo(f"Generated {item.relative_to(path.expanduser().resolve())}")
  _finish_execution(result.status, result.report, path)


@app.command("test")
def test_command(
  path: PathOption = Path("."),
  scenario: Annotated[str | None, typer.Option("--scenario", help="Fixed behavior scenario inside project assets.")] = None,
  backend: Annotated[str, typer.Option("--backend", help="Behavior backend: scipy or openmodelica.")] = "scipy",
  junit: Annotated[Path | None, typer.Option("--junit", help="Write standard JUnit XML report to this path.")] = None,
) -> None:
  """Run behavior and capacity cases as stimulus, solve and assertions."""
  try:
    result = evaluate_project(path, scenario, backend) if scenario else test_project(path)
  except ProjectError as error:
    _print_error(error, code=2)
  if junit is not None:
    from texsys.runner import write_junit_xml

    junit_target = junit if junit.is_absolute() else (path.expanduser().resolve() / junit)
    write_junit_xml(junit_target, result.items, suite_name=f"texsys:{scenario or 'test'}")
    typer.echo(f"JUnit: {junit_target}")
  if scenario:
    for item in result.items:
      typer.echo(f"Generated {item.relative_to(path.expanduser().resolve())}")
    _finish_execution(result.status, result.report, path)
    return
  for item in result.items:
    typer.echo(f"{item.name}: {item.status}")
    for assertion in item.assertions:
      typer.echo(
        f"  {assertion.status}: {assertion.assertion.metric} "
        f"{assertion.assertion.operator} {assertion.assertion.expected} "
        f"(actual: {assertion.actual})"
      )
  _finish_execution(result.status, result.report, path)


@app.command("sim")
def sim_command(
  path: PathOption = Path("."),
  kind: Annotated[
    str,
    typer.Option("--kind", help="Simulation model: event; field is reserved and unimplemented."),
  ] = "event",
) -> None:
  """Run geometric installation events and independently assert collisions."""
  try:
    result = simulate_project(path, kind)
  except ProjectError as error:
    _print_error(error, code=2)
  for item in result.items:
    typer.echo(f"{item['name']}: {item['status']}")
  _finish_execution(result.status, result.report, path)


@app.command("studio")
def studio_command(
  path: Annotated[Path | None, typer.Option("--project", "-p", help="Local folder to open in a new window.")] = None,
) -> None:
  """Open a Tex Studio desktop window, optionally bound to a local directory."""
  import os
  import shutil
  import subprocess

  folder = path.expanduser().resolve() if path is not None else None
  if folder is not None and not folder.is_dir():
    _print_error(ProjectError(f"Workspace directory does not exist: {folder}"), code=2)
  desktop = Path(__file__).resolve().parents[2] / "desktop"
  executable = os.environ.get("TEXSYS_STUDIO_DESKTOP")
  if executable:
    if not Path(executable).is_absolute() or not os.access(executable, os.X_OK) or not Path(executable).is_file():
      _print_error(ProjectError("TEXSYS_STUDIO_DESKTOP must name an absolute desktop executable."), code=2)
    command = [executable]
  else:
    node = shutil.which("node")
    launcher = desktop / "node_modules/electron/cli.js"
    if not (node and launcher.is_file() and (desktop / "dist/preload.cjs").is_file()):
      _print_error(ProjectError("Install and build the desktop host as described in README.md, "
                                "or set TEXSYS_STUDIO_DESKTOP to its installed executable."), code=2)
    command = [node, str(launcher), str(desktop)]
  if folder is not None:
    command.extend(["--workspace", str(folder)])
  try:
    result = subprocess.run(command, env={**os.environ, "TEXSYS_PYTHON": sys.executable})
  except OSError as error:
    _print_error(ProjectError(str(error)), code=2)
  else:
    if result.returncode:
      raise typer.Exit(result.returncode if result.returncode > 0 else 128 - result.returncode)


@app.command("diagnostics")
def diagnostics_command(
  path: PathOption = Path("."),
  tier: Annotated[
    str,
    typer.Option("--tier", help="Diagnostic tiers to collect: all, 1, 2, 3, or comma-separated (e.g. 1,2)."),
  ] = "all",
  output_format: Annotated[
    str,
    typer.Option("--format", help="Output format: text, json, sarif (SARIF 2.1.0), or agent (actionable feedback)."),
  ] = "text",
  output_file: Annotated[
    Path | None,
    typer.Option("--output", "-o", help="Optional output file path (relative to project root or absolute)."),
  ] = None,
  json_output: Annotated[
    bool,
    typer.Option("--json", help="Emit canonical dual-anchored diagnostics JSON (alias for --format json)."),
  ] = False,
) -> None:
  """Collect unified dual-anchored diagnostics across Tier 1 (formal), Tier 2 (rules) and Tier 3 (build/PV/DRC)."""
  from texsys.diagnostics import (
    DIAGNOSTICS_SCHEMA_VERSION,
    collect_project_diagnostics,
    diagnostics_to_agent_feedback,
    diagnostics_to_sarif,
  )

  fmt = "json" if json_output else output_format.strip().lower()
  if fmt not in {"text", "json", "sarif", "agent"}:
    _print_error(ProjectError(f"Invalid --format value: {output_format!r}. Use text, json, sarif, or agent."), code=2)

  tier_map = {"1": "tier1", "tier1": "tier1", "2": "tier2", "tier2": "tier2", "3": "tier3", "tier3": "tier3"}
  if tier.strip().lower() == "all":
    selected_tiers: tuple[str, ...] = ("tier1", "tier2", "tier3")
  else:
    parsed_tiers: list[str] = []
    for part in tier.split(","):
      key = part.strip().lower()
      if key not in tier_map:
        _print_error(ProjectError(f"Invalid --tier value: {part!r}. Use all, 1, 2, or 3."), code=2)
      if tier_map[key] not in parsed_tiers:
        parsed_tiers.append(tier_map[key])
    selected_tiers = tuple(parsed_tiers)

  diagnostics = collect_project_diagnostics(path, tiers=selected_tiers)
  has_error = any(item.severity == "error" for item in diagnostics)

  if fmt == "sarif":
    rendered = json.dumps(diagnostics_to_sarif(diagnostics), ensure_ascii=False, indent=2)
  elif fmt == "agent":
    rendered = json.dumps(diagnostics_to_agent_feedback(path, diagnostics), ensure_ascii=False, indent=2)
  elif fmt == "json":
    rendered = json.dumps(
      {
        "schema_version": DIAGNOSTICS_SCHEMA_VERSION,
        "tiers": list(selected_tiers),
        "count": len(diagnostics),
        "diagnostics": [item.as_dict() for item in diagnostics],
      },
      ensure_ascii=False,
      indent=2,
    )
  else:
    if not diagnostics:
      rendered = "Status: pass (0 diagnostics)"
    else:
      lines: list[str] = []
      for item in diagnostics:
        loc = f":{item.span.line}:{item.span.column}" if item.span else ""
        anchor_bits: list[str] = []
        if item.anchor and item.anchor.entity_id:
          anchor_bits.append(f"entity={item.anchor.entity_id}")
        if item.anchor and item.anchor.prim_path:
          anchor_bits.append(f"prim={item.anchor.prim_path}")
        anchor_text = f" [{' '.join(anchor_bits)}]" if anchor_bits else ""
        lines.append(f"[{item.tier}/{item.severity}] {item.rule_id} {item.file}{loc}{anchor_text}: {item.message}")
      rendered = "\n".join(lines)

  if output_file is not None:
    target = output_file if output_file.is_absolute() else (path.expanduser().resolve() / output_file)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(rendered + "\n", encoding="utf-8")
    typer.echo(f"Wrote {fmt} diagnostics ({len(diagnostics)}) to {target}")
  else:
    typer.echo(rendered)

  if has_error:
    raise typer.Exit(code=1)


@pex_app.command("extract")
def pex_extract_command(
  path: PathOption = Path("."),
  routing: Annotated[
    str | None,
    typer.Option("--routing", help="Optional relative path to a routing JSON file."),
  ] = None,
  discipline: Annotated[
    str | None,
    typer.Option("--discipline", help="Optional discipline filter (e.g. hvac, electrical, optical)."),
  ] = None,
  scene: Annotated[
    bool,
    typer.Option("--scene", help="Also generate a 3D OpenUSD (.usda) scene matching PEX prim_paths."),
  ] = False,
  back_annotate: Annotated[
    bool,
    typer.Option("--back-annotate", help="Run PB-05 full-loop Crane TP-410 & electrical proximity/eddy PEX back-annotation."),
  ] = False,
  trace: Annotated[
    Path | None,
    typer.Option("--trace", help="Optional *.pyrtrace.json path for --back-annotate."),
  ] = None,
  candidate: Annotated[
    str | None,
    typer.Option("--candidate", help="Candidate ID for --back-annotate (default: first candidate)."),
  ] = None,
  json_output: Annotated[
    bool,
    typer.Option("--json", help="Emit structured JSON output."),
  ] = False,
) -> None:
  """Extract physical parasitics from spatial routing geometry, run LVS/budget checks, and refresh diagnostics & overlay."""
  if back_annotate:
    from texsys.pyramid_trace import load_pyramid_trace, project_trace, select_candidate
    from texsys.status import status_exit_code

    tr = load_pyramid_trace(trace, workspace=path) if trace is not None else project_trace(path.expanduser().resolve())
    cand_obj = select_candidate(tr, candidate)
    pex_res = cand_obj["pex"]
    if json_output:
      typer.echo(json.dumps({"candidate_id": cand_obj["candidate_id"], "pex": pex_res}, ensure_ascii=False, indent=2))
    else:
      s = pex_res["summary"]
      typer.echo(
        f"PEX back-annotate [{cand_obj['candidate_id']}]: status={pex_res['status']} "
        f"dp={s['sum_branch_dp_kpa']} kPa hotspot={s['max_busbar_hotspot_c']} C "
        f"chf={s['min_coldplate_chf_margin']}"
      )
    if pex_res["status"] != "pass":
      raise typer.Exit(code=status_exit_code(pex_res["status"]))
    return

  from texsys.diagnostics import collect_project_diagnostics, write_build_diagnostics
  from texsys.pex import extract_pex
  from texsys.pex_overlay import build_field_overlay, generate_pex_scene_usda

  try:
    result = extract_pex(path, routing_file=routing, discipline=discipline)
    overlay_path, _ = build_field_overlay(path, mode="post-layout")
    scene_path = generate_pex_scene_usda(path) if scene else None
    diags = collect_project_diagnostics(path, tiers=("tier1", "tier2", "tier3"))
    write_build_diagnostics(path, diags)
  except ProjectError as error:
    _print_error(error)
    return

  root = path.expanduser().resolve()
  if json_output:
    typer.echo(
      json.dumps(
        {
          "status": result.status,
          "index": result.index_path.relative_to(root).as_posix(),
          "artifacts": [p.relative_to(root).as_posix() for p in result.artifacts],
          "overlay": overlay_path.relative_to(root).as_posix(),
          "scene": scene_path.relative_to(root).as_posix() if scene_path else None,
          "diagnostics_count": len(diags),
        },
        ensure_ascii=False,
        indent=2,
      )
    )
  else:
    typer.echo(f"PEX extract: {result.status}")
    for art in result.artifacts:
      typer.echo(f"  artifact: {art.relative_to(root).as_posix()}")
    typer.echo(f"  overlay:  {overlay_path.relative_to(root).as_posix()}")
    if scene_path:
      typer.echo(f"  scene:    {scene_path.relative_to(root).as_posix()}")
  if result.status != "pass":
    raise typer.Exit(code=1)


@pex_app.command("eval")
def pex_eval_command(
  scenario: Annotated[
    str,
    typer.Option("--scenario", "-s", help="Scenario path under assets/ to evaluate."),
  ],
  path: PathOption = Path("."),
  mode: Annotated[
    str,
    typer.Option("--mode", help="Simulation parameter mode: auto, pre-layout, or post-layout."),
  ] = "post-layout",
  backend: Annotated[
    str,
    typer.Option("--backend", help="Solver backend (scipy or openmodelica)."),
  ] = "scipy",
) -> None:
  """Run Pre-Layout or Post-Layout (PEX back-annotated) simulation and refresh Tier 3 diagnostics & CAE overlay."""
  from texsys.diagnostics import collect_project_diagnostics, write_build_diagnostics

  if mode not in {"auto", "pre-layout", "post-layout"}:
    _print_error(ProjectError(f"Unsupported --mode: {mode}. Use auto, pre-layout, or post-layout."), code=2)
  try:
    result = evaluate_project(path, scenario, backend=backend, pex_mode=mode)
    diags = collect_project_diagnostics(path, tiers=("tier1", "tier2", "tier3"))
    write_build_diagnostics(path, diags)
  except ProjectError as error:
    _print_error(error)
    return

  root = path.expanduser().resolve()
  typer.echo(f"PEX eval ({mode}): {result.status}")
  typer.echo(f"  report: {result.report.relative_to(root).as_posix()}")
  if result.status != "pass":
    raise typer.Exit(code=1)


@pex_app.command("status")
def pex_status_command(
  path: PathOption = Path("."),
  json_output: Annotated[
    bool,
    typer.Option("--json", help="Emit structured JSON output."),
  ] = False,
) -> None:
  """Show current PEX artifacts, LVS status, and budget summary."""
  from texsys.pex import load_pex_artifacts

  root = path.expanduser().resolve()
  artifacts = load_pex_artifacts(root)
  if json_output:
    typer.echo(
      json.dumps(
        {
          "count": len(artifacts),
          "artifacts": [
            {
              "path": p.relative_to(root).as_posix(),
              "discipline": d.get("discipline"),
              "status": d.get("status"),
              "lvs": d.get("lvs"),
              "nets": len(d.get("nets") or {}),
            }
            for p, d in artifacts
          ],
        },
        ensure_ascii=False,
        indent=2,
      )
    )
    return
  if not artifacts:
    typer.echo("No PEX artifacts found. Run `texsys pex extract`.")
    return
  for p, d in artifacts:
    lvs = d.get("lvs") or {}
    typer.echo(
      f"[{d.get('status')}] {d.get('discipline')} ({p.relative_to(root).as_posix()}): "
      f"matched={len(lvs.get('matched', []))} unrouted={len(lvs.get('unrouted', []))} "
      f"open={len(lvs.get('open', []))} orphan={len(lvs.get('orphan', []))}"
    )


@sysda_app.command("pdk-inspect")
def sysda_pdk_inspect_command(
  module_dir: Annotated[Path, typer.Argument(help="Path to a PDK module directory containing module.toml.")],
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Inspect a multi-view PDK module (LEF, Symbol, Liberty .lib, Behavior, FMU)."""
  from texsys.pdk import PdkError, load_pdk_module

  try:
    mod = load_pdk_module(module_dir)
  except (PdkError, ValueError, OSError) as error:
    typer.echo(f"Error: {error}", err=True)
    raise typer.Exit(code=1) from error
  summary = mod.summary()
  if json_output:
    typer.echo(json.dumps(summary, ensure_ascii=False, indent=2))
    return
  typer.echo(f"PDK Module: {summary['name']} v{summary['version']}")
  typer.echo(f"Views: {summary['views']}")
  if summary["liberty_model"]:
    typer.echo(f"Liberty: {summary['liberty_model']} axes={summary['liberty_axes']} outputs={summary['liberty_outputs']}")


@sysda_app.command("fmu-inspect")
def sysda_fmu_inspect_command(
  fmu_path: Annotated[Path, typer.Argument(help="Path to a standard FMI 2.0/3.0 .fmu archive.")],
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Inspect a standard FMI 2.0/3.0 .fmu archive without executing native binaries."""
  from texsys.fmi import FmiError, inspect_fmu

  try:
    desc = inspect_fmu(fmu_path)
  except (FmiError, OSError) as error:
    typer.echo(f"Error: {error}", err=True)
    raise typer.Exit(code=1) from error
  summary = desc.summary()
  if json_output:
    typer.echo(json.dumps(summary, ensure_ascii=False, indent=2))
    return
  typer.echo(
    f"FMU: {summary['model_name']} (FMI {summary['fmi_version']}, encrypted_ip={summary['encrypted_ip']}, "
    f"inputs={list(summary['inputs'])}, outputs={list(summary['outputs'])})"
  )


@sysda_app.command("synthesize")
def sysda_synthesize_command(
  intent_file: Annotated[Path, typer.Argument(help="Path to an aidc.intent.json file.")],
  output_dir: Annotated[
    Path | None,
    typer.Option("--output", "-o", help="Directory for synthesis deliverables (default: <intent_dir>/../build/sysda)."),
  ] = None,
  top_k: Annotated[int, typer.Option("--top-k", help="Max Pareto candidates promoted to slow-loop co-simulation.")] = 8,
  pdk_root: Annotated[
    Path | None,
    typer.Option("--pdk-root", help="Project root containing the verified texsys.lock."),
  ] = None,
  fmu: Annotated[
    Path | None,
    typer.Option("--fmu", help="Optional native FMI 2.0 .fmu grey-box attached to CDU-1 during slow-loop sign-off."),
  ] = None,
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON summary.")] = False,
) -> None:
  """Run fast-loop AIDC Pareto synthesis and slow-loop multi-grey-box dynamic sign-off."""
  from texsys.providers import load_synthesis_provider

  try:
    intent_path = intent_file.expanduser().resolve()
    repo_root = intent_path.parent.parent if intent_path.parent.name == "src" else intent_path.parent
    if pdk_root and pdk_root.expanduser().resolve() != repo_root:
      raise ProjectError("External PDK roots cannot replace the intent project.")
    synthesis_provider = load_synthesis_provider(workspace=repo_root)
  except ProjectError as error:
    typer.echo(f"Error: {error}", err=True)
    raise typer.Exit(code=1) from error

  if not intent_path.is_file():
    typer.echo(f"Error: Intent file not found: {intent_file}", err=True)
    raise typer.Exit(code=1)

  out_dir = (
    output_dir.expanduser().resolve()
    if output_dir is not None
    else (intent_path.parent.parent / "build" / "sysda").resolve()
  )
  try:
    payload = _load_json(intent_path.read_text(encoding="utf-8"))
    intent = synthesis_provider.parse_synthesis_intent(payload)
    report = synthesis_provider.run_dual_loop_synthesis(intent, repo_root=repo_root, top_k=top_k, fmu_path=fmu)
    artifacts = synthesis_provider.write_dual_loop_deliverables(intent, report, out_dir)
  except (ValueError, OSError, RuntimeError) as error:
    typer.echo(f"Error: {error}", err=True)
    raise typer.Exit(code=1) from error

  if json_output:
    typer.echo(
      json.dumps(
        {
          "status": report["status"],
          "project_name": report["project_name"],
          "fast_loop": {k: v for k, v in report["fast_loop"].items() if k not in {"feasible_points", "pareto_frontier"}},
          "slow_loop": {k: v for k, v in report["slow_loop"].items() if k != "results"},
          "recommended": report["recommended"],
          "artifacts": {k: str(v) for k, v in artifacts.items()},
        },
        ensure_ascii=False,
        indent=2,
      )
    )
  else:
    fl = report["fast_loop"]
    sl = report["slow_loop"]
    typer.echo(
      f"[{report['status']}] {report['project_name']}: evaluated={fl['evaluated_count']} "
      f"feasible={fl['feasible_count']} pareto={fl['pareto_count']} "
      f"slow_signed_off={sl['signed_off_count']}/{sl['evaluated_count']} "
      f"(rejected_by_slow={sl['rejected_by_slow_loop_count']})"
    )
    if report["recommended"]:
      rec = report["recommended"]
      typer.echo(
        f"Recommended: {rec['candidate_id']} | CAPEX={rec['ppa']['capex_musd']:.3f}M$ | "
        f"PUE={rec['ppa']['pue']:.4f} | Copper={rec['interconnect']['copper_ratio'] * 100:.1f}% | "
        f"Buffer={rec['params']['buffer_tank_m3']}m3"
      )
    typer.echo(f"Deliverables: {out_dir}")

  if report["status"] == "indeterminate":
    raise typer.Exit(code=3)
  if report["status"] != "pass":
    raise typer.Exit(code=1)


@sysda_app.command("fsm-check")
def sysda_fsm_check_command(
  fsm_file: Annotated[Path, typer.Argument(help="Path to a declarative .fsm.json specification.")],
  mermaid: Annotated[Path | None, typer.Option("--mermaid", help="Optional output path for stateDiagram-v2 Mermaid text.")] = None,
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON verification report.")] = False,
) -> None:
  """Verify a declarative FSM contract (FSM001-FSM007) and optionally export Mermaid stateDiagram-v2."""
  from texsys.fsm import FsmError, export_fsm_mermaid, load_fsm_spec, verify_fsm

  try:
    spec = load_fsm_spec(fsm_file)
    report = verify_fsm(spec)
  except (FsmError, OSError, ValueError) as error:
    typer.echo(f"Error: {error}", err=True)
    raise typer.Exit(code=2) from error

  if mermaid is not None:
    out_mmd = mermaid.expanduser().resolve()
    out_mmd.parent.mkdir(parents=True, exist_ok=True)
    out_mmd.write_text(export_fsm_mermaid(spec), encoding="utf-8")

  payload = report.as_dict()
  if json_output:
    typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
  else:
    typer.echo(f"[{payload['status']}] FSM {payload['model']}: reachable={len(payload['reachable_states'])}, fail_safe={payload['fail_safe_reachable']}")
    for diag in payload["diagnostics"]:
      typer.echo(f"  - [{diag['rule']}] {diag['message']}")
  if payload["status"] != "pass":
    raise typer.Exit(code=1)


@sysda_app.command("mpc-check")
def sysda_mpc_check_command(
  mpc_file: Annotated[Path, typer.Argument(help="Path to a declarative .mpc.json specification.")],
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON validation report.")] = False,
) -> None:
  """Validate a declarative MPC contract (MPC001-MPC006) and run nominal feasibility check."""
  from texsys.mpc import MpcError, load_mpc_spec, validate_mpc_spec

  try:
    spec = load_mpc_spec(mpc_file)
    report = validate_mpc_spec(spec)
  except (MpcError, OSError, ValueError) as error:
    typer.echo(f"Error: {error}", err=True)
    raise typer.Exit(code=2) from error

  if json_output:
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
  else:
    typer.echo(f"[{report['status']}] MPC {report['model']}: mode={report['dry_run']['mode']} solve_ms={report['dry_run']['solve_time_ms']}")
  if report["status"] != "pass":
    raise typer.Exit(code=1)


@sysda_app.command("hybrid-sim")
def sysda_hybrid_sim_command(
  target: Annotated[Path, typer.Argument(help="Project directory or .control.json file inside a texsys project.")],
  sdl: Annotated[str, typer.Option("--sdl", help="Source-relative SDL filename (default: system.sdl.json).")] = "system.sdl.json",
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON simulation report.")] = False,
) -> None:
  """Compile an SDL + PDK hybrid control graph and run multi-rate co-simulation."""
  from texsys.hybrid_sim import HybridSimError, compile_sdl_hybrid_system
  from texsys.providers import load_control_factories

  load_control_factories()

  resolved = target.expanduser().resolve()
  control_cfg: Path | None = None
  project_root: Path | None = None
  if resolved.is_file():
    control_cfg = resolved
    for parent in resolved.parents:
      if inspect_project(parent) is not None:
        project_root = parent
        break
    if project_root is None:
      typer.echo(f"Error: Could not find initialized texsys project for {target}.", err=True)
      raise typer.Exit(code=2)
  else:
    project_root = resolved

  try:
    compiled = compile_sdl_hybrid_system(project_root, sdl_file=sdl, control_config=control_cfg)
    report = compiled.run()
  except (HybridSimError, OSError, ValueError) as error:
    typer.echo(f"Error: {error}", err=True)
    raise typer.Exit(code=2) from error

  if json_output:
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
  else:
    typer.echo(f"[{report['status']}] HybridSim {report['root']} ({report['sdl_file']}): assertions={len(report['assertions'])} events={len(report['simulation']['event_log'])}")
  if report["status"] != "pass":
    raise typer.Exit(code=1)


@app.command("diff")
def diff_command(
  path: PathOption = Path("."),
  base: Annotated[str, typer.Option("--base", help="Git ref to compare against (e.g. HEAD, origin/main).")] = "HEAD",
  base_dir: Annotated[Path | None, typer.Option("--base-dir", help="Compare against another directory instead of Git.")] = None,
  output_format: Annotated[str, typer.Option("--format", help="Output format: markdown or json.")] = "markdown",
  output_file: Annotated[Path | None, typer.Option("--output", "-o", help="Optional path to write the diff report.")] = None,
) -> None:
  """Compute engineering semantic diff (SDL, IR, layouts, dependencies, and active diagnostics)."""
  from texsys.semantic_diff import compute_semantic_diff, format_semantic_diff_markdown

  fmt = output_format.strip().lower()
  if fmt not in {"markdown", "json"}:
    _print_error(ProjectError(f"Invalid --format value: {output_format!r}. Use markdown or json."), code=2)
  try:
    diff = compute_semantic_diff(path, base_ref=base, base_dir=base_dir)
  except ProjectError as error:
    _print_error(error, code=2)
    return

  rendered = json.dumps(diff, ensure_ascii=False, indent=2) if fmt == "json" else format_semantic_diff_markdown(diff)
  if output_file is not None:
    target = output_file if output_file.is_absolute() else (path.expanduser().resolve() / output_file)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(rendered + "\n", encoding="utf-8")
    typer.echo(f"Wrote semantic diff ({fmt}) to {target}")
  else:
    typer.echo(rendered)


@app.command("run")
def run_task_command(
  task_id: Annotated[str | None, typer.Argument(help="Task id or unique name from `texsys run --list`.")] = None,
  path: PathOption = Path("."),
  list_tasks: Annotated[bool, typer.Option("--list", "-l", help="List discovered project and workspace tasks.")] = False,
  dry_run: Annotated[bool, typer.Option("--dry-run", help="Print the resolved task command without executing it.")] = False,
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Discover and execute headless verification, build, PEX, SysDA, and workspace tasks."""
  from texsys.runner import RUNNER_SCHEMA_VERSION, discover_project_tasks, find_project_task, run_project_task

  try:
    if list_tasks or task_id is None:
      tasks = discover_project_tasks(path)
      if json_output:
        typer.echo(
          json.dumps(
            {
              "schema_version": RUNNER_SCHEMA_VERSION,
              "root": str(path.expanduser().resolve()),
              "count": len(tasks),
              "tasks": [t.as_dict() for t in tasks],
            },
            ensure_ascii=False,
            indent=2,
          )
        )
      else:
        for task in tasks:
          typer.echo(f"[{task.source}/{task.badge}] {task.id}  ->  {task.command}")
      return

    if dry_run:
      task = find_project_task(path, task_id)
      if json_output:
        typer.echo(json.dumps(task.as_dict(), ensure_ascii=False, indent=2))
      else:
        typer.echo(task.command)
      return

    result = run_project_task(path, task_id, capture_output=json_output)
  except ProjectError as error:
    _print_error(error, code=2)

  if json_output:
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2))
  if result["returncode"] != 0:
    raise typer.Exit(code=int(result["returncode"]))


@ide_app.command("sync")
def ide_sync_command(
  path: PathOption = Path("."),
  vscode: Annotated[bool, typer.Option("--vscode/--no-vscode", help="Generate standard .vscode/tasks.json and .vscode/launch.json.")] = True,
  mcp: Annotated[bool, typer.Option("--mcp", help="Generate standard .vscode/mcp.json for VS Code / Antigravity MCP.")] = False,
  github_actions: Annotated[bool, typer.Option("--github-actions", help="Generate headless .github/workflows/texsys-verify.yml.")] = False,
  nightly: Annotated[bool, typer.Option("--nightly", help="Generate scheduled .github/workflows/texsys-nightly.yml regression workflow.")] = False,
  git_hooks: Annotated[bool, typer.Option("--git-hooks", help="Generate fast local .githooks/pre-commit and .githooks/pre-push scripts.")] = False,
  force: Annotated[bool, typer.Option("--force", help="Overwrite existing config files.")] = False,
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON summary.")] = False,
) -> None:
  """Generate zero-lock-in VS Code / Antigravity and GitHub Actions configuration files."""
  from texsys.runner import sync_ide_configs

  try:
    result = sync_ide_configs(
      path,
      vscode=vscode,
      github_actions=github_actions,
      nightly=nightly,
      git_hooks=git_hooks,
      mcp=mcp,
      force=force,
    )
  except ProjectError as error:
    _print_error(error, code=2)

  if json_output:
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2))
    return
  for item in result["written"]:
    typer.echo(f"Written {item}")
  for item in result["skipped"]:
    typer.echo(f"Skipped {item} (already exists; pass --force to overwrite)")


@schema_app.command("export")
def schema_export_command(
  output: Annotated[Path, typer.Option("--output", "-o", help="Directory to write standard JSON Schema files.")] = Path("schemas"),
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON list of written schemas.")] = False,
) -> None:
  """Export standard JSON Schema (Draft 2020-12) files for cross-IDE validation."""
  from texsys.schemas import export_schemas

  written = export_schemas(output)
  if json_output:
    typer.echo(json.dumps({"written": [str(p) for p in written]}, ensure_ascii=False, indent=2))
    return
  for item in written:
    typer.echo(f"Exported {item}")


@scene_app.command("inspect")
def scene_inspect_command(
  scene_file: Annotated[str, typer.Argument(help="Project-relative or absolute path to a .usda/.usd scene file.")],
  path: PathOption = Path("."),
  geometry_only: Annotated[bool, typer.Option("--geometry-only", help="Omit authored prim properties for lighter payloads.")] = False,
  json_output: Annotated[bool, typer.Option("--json", help="Emit ViewBridge-compatible SceneRenderer JSON.")] = False,
) -> None:
  """Read an OpenUSD scene headlessly into SceneRenderer JSON (objects, source_map, cae_overlay)."""
  from texsys.studio.scene import ScenePreview

  root = path.expanduser().resolve()
  project = inspect_project(root)
  build_dir = project.build if project is not None else "build"
  candidate = Path(scene_file)
  if candidate.is_absolute():
    try:
      relative = candidate.resolve().relative_to(root).as_posix()
    except ValueError:
      _print_error(ProjectError("Scene file must reside inside the workspace root."), code=2)
      return
  else:
    relative = candidate.as_posix().lstrip("./")

  try:
    preview = ScenePreview(root, build_dir)
    payload = preview.read_file(relative, geometry_only=geometry_only)
  except ProjectError as error:
    _print_error(error, code=2)
    return

  if json_output:
    typer.echo(json.dumps(payload, ensure_ascii=False))
    return
  objects = payload.get("objects") or []
  has_overlay = bool(payload.get("cae_overlay"))
  typer.echo(f"Scene: {payload.get('path')} (revision={payload.get('revision', '')[:12]}, objects={len(objects)}, cae_overlay={has_overlay})")


@scene_app.command("render")
def scene_render_command(
  target: Annotated[Path | None, typer.Argument(help="Optional project root (alternative to --path).")] = None,
  path: PathOption = Path("."),
  view: Annotated[str, typer.Option("--view", help="Diagnostic view: hero, iso, corridor, top, front, closeup, or composite.")] = "composite",
  theme: Annotated[str, typer.Option("--theme", help="Visual theme: light or dark.")] = "light",
  style: Annotated[str, typer.Option("--style", help="Presentation style: diagnostic or showcase.")] = "diagnostic",
  fmt: Annotated[str, typer.Option("--format", "-f", help="Output format: png (WebGL 3D) or svg (offline vector).")] = "png",
  output: Annotated[Path | None, typer.Option("--output", "-o", help="Output file path (.png or .svg).")] = None,
  hud: Annotated[bool, typer.Option("--hud/--no-hud", help="Include engineering audit HUD card.")] = True,
  compare_before: Annotated[Path | None, typer.Option("--compare-before", help="Optional baseline project dir or scene JSON for delta HUD.")] = None,
  scene_file: Annotated[str | None, typer.Option("--scene-file", help="Optional explicit .usda/.usd scene path inside workspace.")] = None,
  judge_mode: Annotated[str, typer.Option("--judge-mode", help="Judge verification mode: full, fast, or strict-derived.")] = "full",
  fresh: Annotated[bool, typer.Option("--fresh", help="Clear build/judge-cache before rendering.")] = False,
  step_label: Annotated[str | None, typer.Option("--step-label", help="Optional step banner text for replay frames.")] = None,
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON summary.")] = False,
) -> None:
  """Render a headless 3D diagnostic or architectural showcase view to PNG or SVG."""
  from texsys.visual_diagnostics import render_diagnostic_view

  project_root = target if target is not None else path
  try:
    result = render_diagnostic_view(
      project_root,
      output_path=output,
      view=view.strip().lower(),
      theme=theme.strip().lower(),
      fmt=fmt.strip().lower(),
      style=style.strip().lower(),
      show_hud=hud,
      scene_file=scene_file,
      judge_mode=judge_mode.strip().lower(),
      compare_before=compare_before,
      fresh=fresh,
      step_label=step_label,
    )
  except ProjectError as error:
    _print_error(error, code=2)
    return

  if json_output:
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2))
    return
  kpis = result.get("kpis") or {}
  typer.echo(
    f"[{result['verdict']}] {result['project_name']} -> {result['output_path']}\n"
    f"  view={result['view']} style={result['style']} format={result['format']} objects={kpis.get('objects', 0)} "
    f"violations={kpis.get('violations', 0)} score={result['score_100']:.2f}"
  )


@scene_app.command("animate")
def scene_animate_command(
  target: Annotated[Path | None, typer.Argument(help="Optional project root (alternative to --path).")] = None,
  path: PathOption = Path("."),
  output: Annotated[Path, typer.Option("--output", "-o", help="Output .mp4 path.")] = Path("showcase.mp4"),
  mode: Annotated[
    str,
    typer.Option(
      "--mode",
      help="Animation mode: static, arch-search, detailed-design, construction-4d, trilogy, or colossus2-act1|act2|act3|trilogy.",
    ),
  ] = "static",
  view: Annotated[str, typer.Option("--view", help="Primary camera mode: hero, iso, or corridor.")] = "hero",
  theme: Annotated[str, typer.Option("--theme", help="Visual theme: light or dark.")] = "light",
  style: Annotated[str, typer.Option("--style", help="Presentation style: showcase or diagnostic.")] = "showcase",
  hud: Annotated[bool, typer.Option("--hud/--no-hud", help="Fade in engineering audit HUD at finale.")] = True,
  scene_file: Annotated[str | None, typer.Option("--scene-file", help="Optional explicit .usda/.usd scene path inside workspace.")] = None,
  duration: Annotated[float, typer.Option("--duration", help="Video duration in seconds.")] = 12.0,
  fps: Annotated[int, typer.Option("--fps", help="Frames per second.")] = 30,
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON summary.")] = False,
) -> None:
  """Render a progressive multi-discipline growth or solver-driven lifecycle 1080p MP4."""
  from texsys.providers import load_showcase_provider
  from texsys.visual_diagnostics import render_cinematic_video

  project_root = target if target is not None else path
  clean_mode = mode.strip().lower()
  try:
    if clean_mode != "static":
      showcase = load_showcase_provider()
      result = showcase.render_act_animation(
        clean_mode,
        project_root,
        output,
        scene_file=scene_file,
        theme=theme.strip().lower(),
        fps=fps,
      )
    else:
      result = render_cinematic_video(
        project_root,
        output,
        scene_file=scene_file,
        view=view.strip().lower(),
        theme=theme.strip().lower(),
        style=style.strip().lower(),
        show_hud=hud,
        duration_sec=duration,
        fps=fps,
      )
  except ProjectError as error:
    _print_error(error, code=2)
    return

  if json_output:
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2))
    return
  if clean_mode != "static":
    typer.echo(
      f"[animate:{clean_mode}] {result['frames']} frames @ {result['fps']} fps ({result['duration_sec']}s) -> {result['output_path']}"
    )
    return
  typer.echo(
    f"[animate] {result['project_name']} ({result['objects']} objects, {result['frames']} frames @ {result['fps']} fps) -> {result['output_path']}"
  )


@scene_app.command("replay")
def scene_replay_command(
  frames_dir: Annotated[Path, typer.Argument(help="Directory containing ordered step .png frames.")],
  output: Annotated[Path, typer.Option("--output", "-o", help="Output .mp4 path.")] = Path("replay.mp4"),
  fps: Annotated[float, typer.Option("--fps", help="Frames per second for step replay.")] = 1.5,
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON summary.")] = False,
) -> None:
  """Compile ordered step diagnostic PNG frames into a playable H.264 MP4 replay."""
  from texsys.visual_diagnostics import render_replay_video

  try:
    result = render_replay_video(frames_dir, output, fps=fps)
  except ProjectError as error:
    _print_error(error, code=2)
    return

  if json_output:
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2))
    return
  typer.echo(f"[replay] {result['frame_count']} frames @ {result['fps']} fps -> {result['output_path']} ({result['bytes']} bytes)")


@scene_app.command("open")
def scene_open_command(
  usd_path: Annotated[Path, typer.Argument(help="Path to an OpenUSD (.usda/.usd) scene or SimReady asset.")],
  vtu: Annotated[Path | None, typer.Option("--vtu", help="Optional NGSolve/VTK (.vtu) simulation heatmap file.")] = None,
  field_map: Annotated[Path | None, typer.Option("--field-map", help="Optional JSON mapping of simulation fields to 3D entity targets.")] = None,
  mapping_mode: Annotated[str, typer.Option("--mapping-mode", help="Heatmap mapping mode: in_situ | slice | both.")] = "in_situ",
  preset: Annotated[str, typer.Option("--preset", help="Initial visual preset: mixed | cutaway | hero | clay.")] = "mixed",
  headless_render: Annotated[Path | None, typer.Option("--headless-render", help="Render PNG headlessly instead of opening GUI.")] = None,
) -> None:
  """Open a TexSys SimReady USD scene + optional .vtu heatmap in Blender with the TexSys N-Panel controls."""
  import shutil
  import subprocess

  blender_bin = (
    shutil.which("blender")
    or ("/opt/homebrew/bin/blender" if Path("/opt/homebrew/bin/blender").is_file() else None)
    or ("/Applications/Blender.app/Contents/MacOS/Blender" if Path("/Applications/Blender.app/Contents/MacOS/Blender").is_file() else None)
  )
  if blender_bin is None:
    _print_error(ProjectError("Blender executable not found in PATH, /opt/homebrew/bin/blender, or /Applications/Blender.app."), code=2)
    return

  addon_script = Path(__file__).resolve().parents[2] / "tools" / "blender_texsys_addon.py"
  if not addon_script.is_file():
    _print_error(ProjectError(f"Blender TexSys add-on script not found: {addon_script}"), code=2)
    return

  cmd = [blender_bin]
  if headless_render is not None:
    cmd.append("--background")
  cmd.extend(
    [
      "--python",
      str(addon_script),
      "--",
      "--usd",
      str(usd_path.expanduser().resolve()),
      "--preset",
      preset,
      "--mapping-mode",
      mapping_mode,
    ]
  )
  if vtu is not None:
    cmd.extend(["--vtu", str(vtu.expanduser().resolve())])
  if field_map is not None:
    cmd.extend(["--field-map", str(field_map.expanduser().resolve())])
  if headless_render is not None:
    cmd.extend(["--headless-render", str(headless_render.expanduser().resolve())])
    res = subprocess.run(cmd, check=False)
    raise typer.Exit(code=res.returncode)

  subprocess.Popen(cmd)
  typer.echo(f"Launched Blender ({blender_bin}) with TexSys N-Panel -> {usd_path}")


@app.command("mcp")
def mcp_command(
  path: PathOption = Path("."),
) -> None:
  """Run the standard Model Context Protocol (MCP) server over stdio."""
  from texsys.mcp_server import run_stdio_mcp_server

  raise typer.Exit(code=run_stdio_mcp_server(root=path))


@app.command("lsp")
def lsp_command(
  path: Annotated[
    Path | None,
    typer.Option("--path", "-p", help="Optional default workspace root when client omits rootUri."),
  ] = None,
) -> None:
  """Run the Texsys Language Server (LSP 3.17) over stdio."""
  from texsys.lsp import run_stdio_server

  raise typer.Exit(code=run_stdio_server(root=path))


def _emit_requirements_result(
  path: Path,
  report: dict,
  *,
  output_format: str,
  output_file: Path | None,
  junit: Path | None,
) -> None:
  from texsys.requirements import (
    format_requirements_markdown,
    format_requirements_text,
    write_requirements_junit_xml,
  )

  fmt = output_format.strip().lower()
  if fmt == "json":
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
  elif fmt == "markdown":
    rendered = format_requirements_markdown(report)
  else:
    rendered = format_requirements_text(report)

  resolved_root = path.expanduser().resolve()
  if junit is not None:
    junit_target = junit if junit.is_absolute() else (resolved_root / junit)
    write_requirements_junit_xml(junit_target, report)
    typer.echo(f"JUnit: {junit_target}", err=(fmt == "json" and output_file is None))

  if output_file is not None:
    target = output_file if output_file.is_absolute() else (resolved_root / output_file)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(rendered + "\n", encoding="utf-8")
    typer.echo(f"Wrote requirements report ({fmt}) to {target}")
  else:
    typer.echo(rendered)

  status = report.get("status", "indeterminate")
  if status == "fail":
    raise typer.Exit(code=1)
  if status == "indeterminate":
    raise typer.Exit(code=3)
  if status == "error":
    raise typer.Exit(code=2)


@requirements_app.command("trace")
def requirements_trace_command(
  path: PathOption = Path("."),
  profile: Annotated[str | None, typer.Option("--profile", help="Requirements profile: fast, pr, nightly, all, or custom.")] = None,
  tier: Annotated[str | None, typer.Option("--tier", help="Filter to a specific tier: fast, pr, or nightly.")] = None,
  output_format: Annotated[str, typer.Option("--format", help="Output format: text, json, or markdown.")] = "text",
  output_file: Annotated[Path | None, typer.Option("--output", "-o", help="Optional path to write the trace report.")] = None,
  junit: Annotated[Path | None, typer.Option("--junit", help="Optional path to write standard JUnit XML.")] = None,
) -> None:
  """Trace declared requirements and budgets against existing project evidence."""
  from texsys.requirements import trace_requirements

  fmt = output_format.strip().lower()
  if fmt not in {"text", "json", "markdown"}:
    _print_error(ProjectError(f"Invalid --format value: {output_format!r}. Use text, json, or markdown."), code=2)
  try:
    report = trace_requirements(path, profile=profile, tier=tier)
  except ProjectError as error:
    _print_error(error, code=2)
    return
  _emit_requirements_result(path, report, output_format=fmt, output_file=output_file, junit=junit)


@requirements_app.command("verify")
def requirements_verify_command(
  path: PathOption = Path("."),
  profile: Annotated[str | None, typer.Option("--profile", help="Requirements profile: fast, pr, nightly, all, or custom.")] = None,
  tier: Annotated[str | None, typer.Option("--tier", help="Filter to a specific tier: fast, pr, or nightly.")] = None,
  execute: Annotated[bool, typer.Option("--execute/--no-execute", help="Run missing or stale verifiers before tracing.")] = True,
  dry_run: Annotated[bool, typer.Option("--dry-run", help="Preview execution plan and current trace without running solvers.")] = False,
  output_format: Annotated[str, typer.Option("--format", help="Output format: text, json, or markdown.")] = "text",
  output_file: Annotated[Path | None, typer.Option("--output", "-o", help="Optional path to write the trace report.")] = None,
  junit: Annotated[Path | None, typer.Option("--junit", help="Optional path to write standard JUnit XML.")] = None,
) -> None:
  """Verify requirements and budgets, executing missing/stale checks, builds, and simulations."""
  from texsys.diagnostics import collect_tier3_diagnostics, write_build_diagnostics
  from texsys.requirements import verify_requirements

  fmt = output_format.strip().lower()
  if fmt not in {"text", "json", "markdown"}:
    _print_error(ProjectError(f"Invalid --format value: {output_format!r}. Use text, json, or markdown."), code=2)
  try:
    report = verify_requirements(path, profile=profile, tier=tier, execute=execute, dry_run=dry_run)
    if not dry_run:
      proj = inspect_project(path)
      if proj is not None:
        write_build_diagnostics(path, collect_tier3_diagnostics(path), proj.build)
  except ProjectError as error:
    _print_error(error, code=2)
    return
  _emit_requirements_result(path, report, output_format=fmt, output_file=output_file, junit=junit)


def _exit_for_status(status: str) -> None:
  from texsys.status import status_exit_code

  raise typer.Exit(code=status_exit_code(status))


@signoff_app.command("init")
def signoff_init_command(
  path: PathOption = Path("."),
  deck_id: Annotated[str | None, typer.Option("--deck", help="Explicit Sign-Off Deck identifier.")] = None,
  milestone: Annotated[str, typer.Option("--milestone", help="Milestone identifier (e.g. preliminary-greybox, construction).")] = "engineering-baseline",
  output: Annotated[str | None, typer.Option("--output", "-o", help="Project-relative path inside src/ (default: src/signoff.deck.json).")] = None,
  force: Annotated[bool, typer.Option("--force", help="Overwrite existing deck spec file.")] = False,
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Initialize a declarative Sign-Off Deck specification in `src/`."""
  from texsys.signoff import init_signoff_deck_spec

  try:
    written = init_signoff_deck_spec(path, deck_id=deck_id, milestone=milestone, output_rel=output, force=force)
  except ProjectError as error:
    _print_error(error, code=2)
    return
  if json_output:
    typer.echo(json.dumps({"written": str(written)}, ensure_ascii=False, indent=2))
  else:
    typer.echo(f"Initialized Sign-Off Deck spec: {written}")


@signoff_app.command("list")
def signoff_list_command(
  path: PathOption = Path("."),
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """List and validate declarative Sign-Off Deck specs in `src/`."""
  from texsys.signoff import load_signoff_decks

  try:
    decks = load_signoff_decks(path)
  except ProjectError as error:
    _print_error(error, code=2)
    return
  if json_output:
    typer.echo(json.dumps({"count": len(decks), "decks": list(decks)}, ensure_ascii=False, indent=2))
    return
  for d in decks:
    typer.echo(f"{d['deck_id']}  [{d['milestone']}]  {d['source_file']}  —  {d['title']}")


@signoff_app.command("pack")
def signoff_pack_command(
  path: PathOption = Path("."),
  deck: Annotated[str | None, typer.Option("--deck", help="Deck ID to pack when multiple specs exist.")] = None,
  output: Annotated[Path | None, typer.Option("--output", "-o", help="Output .txdeck directory or .txdeck.tar.gz archive path.")] = None,
  archive: Annotated[bool, typer.Option("--archive", help="Also emit deterministic .txdeck.tar.gz archive.")] = False,
  mode: Annotated[str, typer.Option("--mode", help="Packaging mode: full or manifest-only.")] = "full",
  execute: Annotated[bool, typer.Option("--execute/--no-execute", help="Run missing/stale builds, checks, and adapters before sealing.")] = True,
  allow_draft: Annotated[bool, typer.Option("--allow-draft", help="Allow sealing a diagnostic-draft bundle when gate is fail/indeterminate.")] = False,
  require_clean_git: Annotated[bool | None, typer.Option("--require-clean-git/--allow-dirty-git", help="Override policy.require_clean_git.")] = None,
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON result.")] = False,
) -> None:
  """Execute or verify verification gates and seal an immutable Sign-Off Deck bundle."""
  from texsys.signoff import SignoffGateError, pack_signoff_deck

  try:
    result = pack_signoff_deck(
      path,
      deck_id=deck,
      output=output,
      archive=archive,
      mode=mode.strip().lower(),
      execute=execute,
      allow_draft=allow_draft,
      require_clean_git=require_clean_git,
    )
  except SignoffGateError as gate_error:
    typer.echo(f"Error: {gate_error}", err=True)
    _exit_for_status(gate_error.status)
    return
  except ProjectError as error:
    _print_error(error, code=2)
    return

  summary = {k: v for k, v in result.items() if k != "deck"}
  if json_output:
    typer.echo(json.dumps(summary, ensure_ascii=False, indent=2))
  else:
    loc = result["bundle_path"] or result["archive_path"]
    typer.echo(
      f"[{result['release_state']}/{result['status']}] {result['deck_id']} -> {loc}\n"
      f"  deck_digest: {result['deck_digest']}\n"
      f"  mode={result['pack_mode']} deliverables={result['deliverables_count']} bundled_files={result['bundled_files_count']}"
    )
    if result["archive_path"] and result["bundle_path"]:
      typer.echo(f"  archive: {result['archive_path']}")
  _exit_for_status(result["status"])


@signoff_app.command("keygen")
def signoff_keygen_command(
  output: Annotated[Path, typer.Option("--output", "-o", help="Directory to write Ed25519 PEM keypair.")] = Path("."),
  name: Annotated[str, typer.Option("--name", help="Key filename prefix.")] = "signoff-ed25519",
  force: Annotated[bool, typer.Option("--force", help="Overwrite existing keypair.")] = False,
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Generate an Ed25519 PEM signing keypair and SPKI SHA-256 fingerprint."""
  from texsys.signoff import generate_signoff_keypair

  try:
    info = generate_signoff_keypair(output, name=name, force=force)
  except ProjectError as error:
    _print_error(error, code=2)
    return
  if json_output:
    typer.echo(json.dumps(info, ensure_ascii=False, indent=2))
  else:
    typer.echo(
      f"Generated {info['algorithm']} keypair:\n"
      f"  private_key:     {info['private_key']}\n"
      f"  public_key:      {info['public_key']}\n"
      f"  key_fingerprint: {info['key_fingerprint']}"
    )


@signoff_app.command("attest")
def signoff_attest_command(
  deck_path: Annotated[Path, typer.Argument(help="Path to a .txdeck directory or .txdeck.tar.gz archive.")],
  role: Annotated[str, typer.Option("--role", "-r", help="Principal role slug (e.g. chief-engineer, discipline-lead).")],
  principal: Annotated[str, typer.Option("--principal", help="Signer full name or runner identity.")],
  decision: Annotated[str, typer.Option("--decision", help="Decision: approved, approved-with-waivers, or rejected.")] = "approved",
  organization: Annotated[str | None, typer.Option("--org", help="Organization or institute name.")] = None,
  discipline: Annotated[str | None, typer.Option("--discipline", help="Associated discipline identifier.")] = None,
  qualification_id: Annotated[str | None, typer.Option("--qualification-id", help="Professional license or seal number.")] = None,
  comment: Annotated[str, typer.Option("--comment", "-m", help="Sign-off review statement.")] = "",
  key: Annotated[Path | None, typer.Option("--key", "-k", help="Private key PEM file for asymmetric cryptographic signing.")] = None,
  secret_env: Annotated[str | None, typer.Option("--secret-env", help="Environment variable holding HMAC-SHA256 shared secret.")] = None,
  timestamp_token: Annotated[Path | None, typer.Option("--timestamp-token", help="Optional RFC 3161 .tsr timestamp token file.")] = None,
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Attach a detached attestation or cryptographic signature to a sealed Sign-Off Deck."""
  from texsys.signoff import attest_signoff_deck

  try:
    res = attest_signoff_deck(
      deck_path,
      role=role,
      principal=principal,
      decision=decision.strip().lower(),
      organization=organization,
      discipline=discipline,
      qualification_id=qualification_id,
      comment=comment,
      private_key_path=key,
      secret_env=secret_env,
      timestamp_token_path=timestamp_token,
    )
  except ProjectError as error:
    _print_error(error, code=2)
    return
  if json_output:
    typer.echo(json.dumps(res, ensure_ascii=False, indent=2))
  else:
    typer.echo(
      f"[attested] {res['deck_id']} ({res['verification_level']}) -> {res['attestation_file']}\n"
      f"  deck_digest: {res['deck_digest']}\n"
      f"  principal:   {res['principal']} ({res['role']}) => {res['decision']}"
    )


@signoff_app.command("verify")
def signoff_verify_command(
  deck_path: Annotated[Path, typer.Argument(help="Path to a .txdeck directory or .txdeck.tar.gz archive.")],
  require_attestations: Annotated[bool, typer.Option("--require-attestations", help="Require valid approvals for all required principal roles.")] = False,
  require_crypto: Annotated[bool, typer.Option("--require-crypto", help="Require asymmetric cryptographic signatures on required roles.")] = False,
  artifact: Annotated[Path | None, typer.Option("--artifact", help="Verify an external deliverable file against the sealed deck digests.")] = None,
  hmac_secret_env: Annotated[str | None, typer.Option("--hmac-secret-env", help="Environment variable for verifying HMAC attestations.")] = None,
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON verification report.")] = False,
) -> None:
  """Verify a Sign-Off Deck offline (digests, bundled files, signatures, and deliverable provenance)."""
  from texsys.signoff import verify_signoff_deck

  report = verify_signoff_deck(
    deck_path,
    require_attestations=require_attestations,
    require_crypto=require_crypto,
    artifact_path=artifact,
    hmac_secret_env=hmac_secret_env,
  )
  if json_output:
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
  else:
    typer.echo(
      f"[{report['status']}] Sign-Off Deck {report.get('deck_id') or deck_path.name}: "
      f"digest={report.get('deck_digest')} files={report.get('bundled_files_verified', 0)} "
      f"attestations={len(report.get('attestations', []))}"
    )
    if report.get("artifact_match"):
      am = report["artifact_match"]
      typer.echo(f"  artifact_match: matched={am['matched']} digest={am['digest']}")
    for issue in report.get("issues", []):
      typer.echo(f"  [{issue['status']}] {issue['code']}: {issue['message']}", err=(issue["status"] != "pass"))
  _exit_for_status(report["status"])


@signoff_app.command("diff")
def signoff_diff_command(
  base_deck: Annotated[Path, typer.Argument(help="Base .txdeck directory or .txdeck.tar.gz archive.")],
  target_deck: Annotated[Path, typer.Argument(help="Target .txdeck directory or .txdeck.tar.gz archive.")],
  output_format: Annotated[str, typer.Option("--format", help="Output format: markdown or json.")] = "markdown",
  output_file: Annotated[Path | None, typer.Option("--output", "-o", help="Optional file path to write the diff report.")] = None,
) -> None:
  """Compare two Sign-Off Decks and emit a structured ECN / baseline diff."""
  from texsys.signoff import diff_signoff_decks, format_signoff_diff_markdown

  fmt = output_format.strip().lower()
  if fmt not in {"markdown", "json"}:
    _print_error(ProjectError(f"Invalid --format value: {output_format!r}. Use markdown or json."), code=2)
    return
  try:
    diff = diff_signoff_decks(base_deck, target_deck)
  except ProjectError as error:
    _print_error(error, code=2)
    return
  rendered = json.dumps(diff, ensure_ascii=False, indent=2) if fmt == "json" else format_signoff_diff_markdown(diff)
  if output_file is not None:
    output_file.parent.mkdir(parents=True, exist_ok=True)
    output_file.write_text(rendered + "\n", encoding="utf-8")
    typer.echo(f"Wrote Sign-Off Deck diff ({fmt}) to {output_file}")
  else:
    typer.echo(rendered)


@app.command("assess")
def assessment_command(
  project: Annotated[Path, typer.Argument(help="Project containing the frozen review scope.")] = Path("."),
  candidate: Annotated[Path | None, typer.Option("--candidate", help="Reviewed design JSON.")] = None,
  output: Annotated[Path | None, typer.Option("--output", help="New evidence folder.")] = None,
  verify: Annotated[Path | None, typer.Option("--verify", help="Rebuild and compare the complete folder.")] = None,
  json_output: Annotated[bool, typer.Option("--json", help="Emit the full assessment.")] = False,
) -> None:
  """Evaluate one data-only design through the project's locked discipline provider."""
  from texsys.assessment import assess
  from texsys.status import status_exit_code

  try:
    if output is not None and verify is not None:
      raise ProjectError("Choose either --output or --verify.")
    report = assess(project, candidate)
    result = {k: report[k] for k in ("status", "observed", "required", "issue", "metrics", "digest")}
    if output is not None or verify is not None:
      from texsys.assessment_delivery import deliver
      result["delivery"] = deliver(project, candidate, report, output, verify)
    code = status_exit_code(report["status"])
    if result.get("delivery", {}).get("status") == "indeterminate":
      code = 3
    if json_output:
      result = {**report, **result}
  except (ProjectError, OSError, ValueError, KeyError, TypeError, ArithmeticError) as exc:
    result = {"status": "error", "issue": str(exc)}
    code = 2
  typer.echo(json.dumps(result, ensure_ascii=False, allow_nan=False))
  raise typer.Exit(code=code)


@app.command("judge")
def judge_command(
  project: Annotated[Path, typer.Argument(help="Project root directory.")] = Path("."),
  mode: Annotated[str, typer.Option("--mode", help="Verification mode: fast | full | strict-derived.")] = "strict-derived",
  pdk_overlay: Annotated[Path | None, typer.Option("--pdk-overlay", help="Optional private PDK overlay directory.")] = None,
  rule_profile: Annotated[Path | None, typer.Option("--rule-profile", help="Optional enterprise monotonic rule profile JSON.")] = None,
  cost_quota: Annotated[Path | None, typer.Option("--cost-quota", help="Optional private cost/quota JSON.")] = None,
  weights: Annotated[str | None, typer.Option("--weights", help="Preset weight profile name or JSON path.")] = None,
  weather_epw: Annotated[Path | None, typer.Option("--weather-epw", help="Optional EnergyPlus .epw weather file.")] = None,
  climate_profile: Annotated[str, typer.Option("--climate-profile", help="Synthetic TMY profile: cold-dry|temperate|hot-humid|high-altitude.")] = "temperate",
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON judge report.")] = False,
  report_md: Annotated[Path | None, typer.Option("--report-md", help="Optional output path for chief-engineer review markdown.")] = None,
) -> None:
  """Run deterministic constraint-grounded verification, anti-self-report audit, and 5D valuation."""
  from texsys.judge_engine import format_chief_engineer_review_markdown, run_judge

  try:
    report = run_judge(
      project,
      mode=mode,
      pdk_overlay=pdk_overlay,
      rule_profile=rule_profile,
      cost_quota=cost_quota,
      weights=weights,
      weather_epw=weather_epw,
      climate_profile=climate_profile,
      write_outputs=True,
    )
  except (ProjectError, ValueError, FileNotFoundError) as error:
    _print_error(ProjectError(str(error)), code=2)
    return

  if report_md is not None:
    report_md.parent.mkdir(parents=True, exist_ok=True)
    report_md.write_text(format_chief_engineer_review_markdown(report), encoding="utf-8")

  if json_output:
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
  else:
    typer.echo(
      f"[{report['verdict']}] {report['project_name']} (mode={report['mode']}) "
      f"hard_gate={report['hard_gate']} score_100={report['score_100']:.2f} "
      f"cache_hits={report['incremental_cache_hits']}"
    )
    if report.get("report_json_path"):
      typer.echo(f"  report_json: {report['report_json_path']}")
    if report.get("review_md_path"):
      typer.echo(f"  review_md:   {report['review_md_path']}")
  _exit_for_status(report["verdict"])


@shell_app.command("inspect")
def shell_inspect_command(
  module_dir: Annotated[Path, typer.Argument(help="Path to a PDK module directory containing module.toml.")],
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Inspect a three-tier Shell module (Visual / Engineering Geometry / L0-L3 Simulation)."""
  from texsys.asset_tiers import inspect_three_tier_module

  report = inspect_three_tier_module(module_dir)
  if json_output:
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
  else:
    typer.echo(
      f"[{report['status']}] {report.get('name', module_dir.name)} "
      f"(three_tier_complete={report.get('three_tier_complete')})"
    )
    for issue in report.get("issues", []):
      typer.echo(f"  issue: {issue}")
  _exit_for_status(report["status"])


@shell_app.command("inspect-simready")
def shell_inspect_simready_command(
  usd_path: Annotated[Path, typer.Argument(help="Path to a SimReady / AIF OpenUSD (.usd/.usda/.usdc) asset.")],
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Inspect an OpenUSD asset for SimReady AIF (aif:core/aif:spec), payloads, and guide ConnectionPoints."""
  from texsys.simready_adapter import inspect_simready_usd

  report = inspect_simready_usd(usd_path)
  if json_output:
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
  else:
    typer.echo(
      f"[{report['status']}] {report['path']} (aif_compliant={report['aif_compliant']}, "
      f"payloads={len(report['payloads'])}, connection_points={len(report['connection_points'])})"
    )
    for issue in report.get("issues", []):
      typer.echo(f"  issue: {issue}")
  _exit_for_status(report["status"])


@shell_app.command("check")
def shell_check_command(
  path: Annotated[Path, typer.Argument(help="Shell project root directory.")] = Path("."),
  study: Annotated[str, typer.Option("--study", help="Project-relative path to shell.study.json.")] = "src/shell.study.json",
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Evaluate a Shell engineering project (10 structural/envelope classes, fire, tolerances, B-rep clearance)."""
  from texsys.providers import load_shell_provider

  report = load_shell_provider(workspace=path).evaluate_shell_project(path, study_file=study)
  if json_output:
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
  else:
    typer.echo(
      f"[{report['engineering_gate_status']}] shell check (L3={report['l3_fem_status']}, "
      f"violations={len(report.get('violations', []))}, unresolved={len(report.get('unresolved', []))})"
    )
    for item in report.get("violations", []):
      typer.echo(f"  [{item['rule']}] {item['target']}: {item['message']}")
  _exit_for_status(report["engineering_gate_status"])


@shell_app.command("build")
def shell_build_command(
  path: Annotated[Path, typer.Argument(help="Shell project root directory.")] = Path("."),
  study: Annotated[str, typer.Option("--study", help="Project-relative path to shell.study.json.")] = "src/shell.study.json",
  output: Annotated[str, typer.Option("--output", "-o", help="Project-relative build output directory.")] = "build/shell",
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Evaluate and build Shell deliverables (report, BOM, IFC4+OCCT, visual/engineering USDs, FEM handoff)."""
  from texsys.providers import load_shell_provider

  report = load_shell_provider(workspace=path).build_shell_project(path, study_file=study, output_dir=output)
  if json_output:
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
  else:
    typer.echo(
      f"[{report['engineering_gate_status']}] shell build (L3={report['l3_fem_status']}, "
      f"ifc_express_valid={(report.get('ifc_validation') or {}).get('express_valid')})"
    )
    for key, rel in (report.get("artifacts") or {}).items():
      typer.echo(f"  {key}: {rel}")
  _exit_for_status(report["engineering_gate_status"])


@shell_app.command("check-hall")
def shell_check_hall_command(
  path: Annotated[Path, typer.Argument(help="Steel hall project root directory.")] = Path("."),
  spec: Annotated[str, typer.Option("--spec", help="Project-relative path to steel-hall.spec.json.")] = "src/steel-hall.spec.json",
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Evaluate a parametric steel-frame hall (Pynite 3D portal frame, ISO 834 fire, purlins, crane, watertight meshes)."""
  from texsys.providers import load_shell_provider

  report = load_shell_provider(workspace=path).evaluate_steel_hall(path, spec_file=spec)
  if json_output:
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
  else:
    bom_s = report.get("bom_summary") or {}
    typer.echo(
      f"[{report['status']}] steel-hall check (pieces={bom_s.get('field_pieces_excl_fasteners')}, "
      f"skus={bom_s.get('unique_sku_count')}, steel_kg={bom_s.get('steel_mass_kg')})"
    )
    for item in report.get("violations", []):
      typer.echo(f"  [{item['rule']}] {item['target']}: {item['message']}")
    for item in report.get("unresolved", []):
      typer.echo(f"  [unresolved] {item['target']}: {item['message']}")
  _exit_for_status(report["status"])


@shell_app.command("build-hall")
def shell_build_hall_command(
  path: Annotated[Path, typer.Argument(help="Steel hall project root directory.")] = Path("."),
  spec: Annotated[str, typer.Option("--spec", help="Project-relative path to steel-hall.spec.json.")] = "src/steel-hall.spec.json",
  output: Annotated[str, typer.Option("--output", "-o", help="Project-relative output directory.")] = "build/simready-shell",
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Build a SimReady OpenUSD steel-frame hall Shell package (multi-layer USD, PBR, Physics, AIF, IFC4X3, BOM)."""
  from texsys.providers import load_shell_provider

  report = load_shell_provider(workspace=path).build_steel_hall_simready(path, spec_file=spec, output_dir=output)
  if json_output:
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
  else:
    bom_s = report.get("bom_summary") or {}
    typer.echo(
      f"[{report['status']}] steel-hall build (pieces={bom_s.get('field_pieces_excl_fasteners')}, "
      f"skus={bom_s.get('unique_sku_count')}, steel_kg={bom_s.get('steel_mass_kg')}, "
      f"aif_compliant={(report.get('simready_inspection') or {}).get('aif_compliant')})"
    )
    for key, rel in (report.get("artifacts") or {}).items():
      typer.echo(f"  {key}: {rel}")
  _exit_for_status(report["status"])


@shell_app.command("check-container")
def shell_check_container_command(
  path: Annotated[Path, typer.Argument(help="Modular container project root directory.")] = Path("."),
  spec: Annotated[str, typer.Option("--spec", help="Project-relative path to container.spec.json.")] = "src/container.spec.json",
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Evaluate a modular ISO 40ft or wide-body container Shell + pluggable fit-out (Pynite, ISO 834 fire, OCCT clash)."""
  from texsys.providers import load_shell_provider

  report = load_shell_provider(workspace=path).evaluate_container_shell(path, spec_file=spec)
  if json_output:
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
  else:
    mass = report.get("mass_summary") or {}
    typer.echo(
      f"[{report['status']}] container check ({report.get('shell_preset')} + {report.get('fitout_profile')}, "
      f"gross_kg={mass.get('gross_mass_kg')}, violations={len(report.get('violations', []))})"
    )
    for item in report.get("violations", []):
      typer.echo(f"  [{item['rule']}] {item['target']}: {item['message']}")
  _exit_for_status(report["status"])


@shell_app.command("build-container")
def shell_build_container_command(
  path: Annotated[Path, typer.Argument(help="Modular container project root directory.")] = Path("."),
  spec: Annotated[str, typer.Option("--spec", help="Project-relative path to container.spec.json.")] = "src/container.spec.json",
  output: Annotated[str, typer.Option("--output", "-o", help="Project-relative output directory.")] = "build/container-simready",
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Build a modular Container Shell + Fit-Out SimReady OpenUSD package (external/internal payloads, cutaway, IFC4X3, BOM)."""
  from texsys.providers import load_shell_provider

  # Netgen writes native diagnostics to fd 1. Reserve stdout for the JSON protocol.
  import os
  saved = os.dup(1) if json_output else None
  try:
    if saved is not None:
      sys.stdout.flush()
      os.dup2(2, 1)
    report = load_shell_provider(workspace=path).build_container_shell_simready(path, spec_file=spec, output_dir=output)
  finally:
    if saved is not None:
      os.dup2(saved, 1)
      os.close(saved)
  if json_output:
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
  else:
    typer.echo(
      f"[{report['status']}] container build ({report.get('shell_preset')} + {report.get('fitout_profile')}, "
      f"ifc_express_valid={(report.get('ifc_validation') or {}).get('express_valid')}, "
      f"aif_compliant={(report.get('simready_inspection') or {}).get('aif_compliant')})"
    )
    for key, rel in (report.get("artifacts") or {}).items():
      typer.echo(f"  {key}: {rel}")
  _exit_for_status(report["status"])


@power_app.command("inspect")
def power_inspect_command(
  module_dir: Annotated[Path, typer.Argument(help="Path to a PDK module directory containing module.toml.")],
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Inspect a three-tier electrical/power PDK module (Visual / Engineering Geometry / L0-L3 Simulation)."""
  from texsys.asset_tiers import inspect_three_tier_module

  report = inspect_three_tier_module(module_dir)
  if json_output:
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
  else:
    typer.echo(
      f"[{report['status']}] {report.get('name', module_dir.name)} "
      f"(three_tier_complete={report.get('three_tier_complete')})"
    )
    for issue in report.get("issues", []):
      typer.echo(f"  issue: {issue}")
  _exit_for_status(report["status"])


@power_app.command("check")
def power_check_command(
  path: Annotated[Path, typer.Argument(help="Power project root directory.")] = Path("."),
  study: Annotated[str, typer.Option("--study", help="Project-relative path to power.study.json.")] = "src/power.study.json",
  l3_fem: Annotated[bool, typer.Option("--l3-fem/--no-l3-fem", help="Run NGSolve L3 coupled EM-thermal FEM solver.")] = True,
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Evaluate an AIDC power & electrical ancillaries project (pandapower, TCC, arc flash, GPU pulse, OCCT clash, NGSolve L3 EM-FEM)."""
  from texsys.providers import load_power_provider

  report = load_power_provider(workspace=path).evaluate_power_project(path, study_file=study, run_l3_em_fem=l3_fem)
  if json_output:
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
  else:
    typer.echo(
      f"[{report['engineering_gate_status']}] power check (L3_EM={report['l3_em_fem_status']}, "
      f"violations={len(report.get('violations', []))}, unresolved={len(report.get('unresolved', []))})"
    )
    for item in report.get("violations", []):
      typer.echo(f"  [{item['rule']}] {item['target']}: {item['message']}")
  _exit_for_status(report["engineering_gate_status"])


@power_app.command("build")
def power_build_command(
  path: Annotated[Path, typer.Argument(help="Power project root directory.")] = Path("."),
  study: Annotated[str, typer.Option("--study", help="Project-relative path to power.study.json.")] = "src/power.study.json",
  output: Annotated[str, typer.Option("--output", "-o", help="Project-relative build output directory.")] = "build/power",
  l3_fem: Annotated[bool, typer.Option("--l3-fem/--no-l3-fem", help="Run NGSolve L3 coupled EM-thermal FEM solver.")] = True,
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Evaluate and build Power Domain deliverables (report, BOM, IFC4X3+OCCT, SimReady USD, NGSolve L3 EM-FEM)."""
  from texsys.providers import load_power_provider

  report = load_power_provider(workspace=path).build_power_project(path, study_file=study, output_dir=output, run_l3_em_fem=l3_fem)
  if json_output:
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
  else:
    typer.echo(
      f"[{report['engineering_gate_status']}] power build (L3_EM={report['l3_em_fem_status']}, "
      f"ifc_express_valid={(report.get('ifc_validation') or {}).get('express_valid')})"
    )
    for key, rel in (report.get("artifacts") or {}).items():
      typer.echo(f"  {key}: {rel}")
  _exit_for_status(report["engineering_gate_status"])


@thermal_app.command("inspect")
def thermal_inspect_command(
  module_dir: Annotated[Path, typer.Argument(help="Path to a thermal PDK module directory containing module.toml.")],
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Inspect a three-tier thermal/cooling PDK module."""
  from texsys.asset_tiers import inspect_three_tier_module

  report = inspect_three_tier_module(module_dir)
  if json_output:
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
  else:
    typer.echo(
      f"[{report['status']}] {report.get('name', module_dir.name)} "
      f"(three_tier_complete={report.get('three_tier_complete')})"
    )
    for issue in report.get("issues", []):
      typer.echo(f"  issue: {issue}")
  _exit_for_status(report["status"])


@thermal_app.command("check")
def thermal_check_command(
  path: Annotated[Path, typer.Argument(help="Thermal project root directory.")] = Path("."),
  study: Annotated[str, typer.Option("--study", help="Project-relative path to thermal.study.json.")] = "src/thermal.study.json",
  l3_fem: Annotated[bool, typer.Option("--l3-fem/--no-l3-fem", help="Run NGSolve L3 coldplate CHT & thermal-stress FEM.")] = True,
  l3_cfd: Annotated[bool, typer.Option("--l3-cfd/--no-l3-cfd", help="Run OpenFOAM L3 3D data-hall airflow CFD via Podman.")] = False,
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Evaluate an AIDC air + liquid cooling study (CoolProp, pandapipes, MOC, OCCT, NGSolve, OpenFOAM)."""
  from texsys.providers import load_thermal_provider

  report = load_thermal_provider(workspace=path).evaluate_thermal_project(
    path, study_file=study, run_l3_fem=l3_fem, run_l3_cfd=l3_cfd
  )
  if json_output:
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
  else:
    typer.echo(
      f"[{report['engineering_gate_status']}] thermal check (L3_FEM={report['l3_fem_status']}, "
      f"L3_CFD={report['l3_cfd_status']}, violations={len(report.get('violations', []))})"
    )
    for item in report.get("violations", []):
      typer.echo(f"  [{item['rule']}] {item['target']}: {item['message']}")
  _exit_for_status(report["engineering_gate_status"])


@thermal_app.command("build")
def thermal_build_command(
  path: Annotated[Path, typer.Argument(help="Thermal project root directory.")] = Path("."),
  study: Annotated[str, typer.Option("--study", help="Project-relative path to thermal.study.json.")] = "src/thermal.study.json",
  output: Annotated[str, typer.Option("--output", "-o", help="Project-relative build output directory.")] = "build/thermal",
  l3_fem: Annotated[bool, typer.Option("--l3-fem/--no-l3-fem", help="Run NGSolve L3 coldplate FEM.")] = True,
  l3_cfd: Annotated[bool, typer.Option("--l3-cfd/--no-l3-cfd", help="Run OpenFOAM L3 3D airflow CFD via Podman.")] = True,
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Evaluate and build thermal deliverables (report, BOM, IFC4X3+OCCT, SimReady USD, NGSolve VTU, OpenFOAM CFD)."""
  from texsys.providers import load_thermal_provider

  report = load_thermal_provider(workspace=path).build_thermal_project(
    path, study_file=study, output_dir=output, run_l3_fem=l3_fem, run_l3_cfd=l3_cfd
  )
  if json_output:
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
  else:
    typer.echo(
      f"[{report['engineering_gate_status']}] thermal build (L3_FEM={report['l3_fem_status']}, "
      f"L3_CFD={report['l3_cfd_status']}, ifc_express_valid={(report.get('ifc_validation') or {}).get('express_valid')})"
    )
    for key, rel in (report.get("artifacts") or {}).items():
      typer.echo(f"  {key}: {rel}")
  _exit_for_status(report["engineering_gate_status"])


@fire_lightning_app.command("check")
def fire_lightning_check_command(
  path: Annotated[Path, typer.Argument(help="Fire & lightning project root directory.")] = Path("."),
  study: Annotated[str | None, typer.Option("--study", help="Optional project-relative path to fire_lightning.json.")] = None,
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Evaluate gas fire suppression, SPD surge coordination, and IEEE 80 grounding grid compliance."""
  from texsys.providers import load_fire_lightning_provider

  provider = load_fire_lightning_provider(workspace=path)
  report = provider.evaluate_fire_lightning_project(path, study_file=study) if study else provider.evaluate_fire_lightning_project(path)
  if json_output:
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
  else:
    typer.echo(
      f"[{report['status']}] fire-lightning check (violations={len(report.get('violations', []))}, "
      f"digest={str(report.get('input_digest', ''))[:12]})"
    )
    for item in report.get("violations", []):
      typer.echo(f"  [{item.get('rule')}] {item.get('message')}")
  _exit_for_status(report["status"])


@seismic_nvh_app.command("check")
def seismic_nvh_check_command(
  study_file: Annotated[Path, typer.Argument(help="Path to a seismic/NVH JSON study file.")],
  vtu_dir: Annotated[Path | None, typer.Option("--vtu-dir", help="Optional directory for NGSolve L3 corner-casting .vtu export.")] = None,
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Evaluate 3g transport shock, seismic response spectrum, vibration/acoustic NVH, and NGSolve L3 corner-casting FEM."""
  from texsys.providers import load_seismic_nvh_provider

  raw = json.loads(study_file.expanduser().resolve().read_text(encoding="utf-8"))
  file = study_file.expanduser().resolve()
  workspace = file.parent.parent if file.parent.name == "src" else file.parent
  report = load_seismic_nvh_provider(workspace=workspace).evaluate_seismic_nvh_suite(
    raw,
    output_dir=vtu_dir.expanduser().resolve() if vtu_dir is not None else None,
  )
  if json_output:
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
  else:
    typer.echo(
      f"[{report['status']}] seismic-nvh check (violations={len(report.get('violations', []))}, "
      f"digest={str(report.get('input_digest', ''))[:12]})"
    )
    for item in report.get("violations", []):
      typer.echo(f"  [{item.get('rule')}] {item.get('message')}")
  _exit_for_status(report["status"])


@seismic_nvh_app.command("corner-fem")
def seismic_nvh_corner_fem_command(
  load_kn: Annotated[float, typer.Option("--load-kn", help="Vertical lifting/3g load on corner casting (kN).")] = 150.0,
  lateral_kn: Annotated[float, typer.Option("--lateral-kn", help="Lateral shear load on corner casting (kN).")] = 15.0,
  vtu_out: Annotated[Path | None, typer.Option("--vtu-out", help="Output .vtu file path for NGSolve 3D stress field.")] = None,
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Run native NGSolve 3D solid elasticity L3 FEM on an ISO 1161 container corner casting."""
  from texsys.providers import load_seismic_nvh_provider

  params: dict[str, float] = {"vertical_load_kn": load_kn, "lateral_load_kn": lateral_kn}
  out_dir = vtu_out.expanduser().resolve().parent if vtu_out is not None else None
  report = load_seismic_nvh_provider().run_corner_casting_l3_fem(
    params,
    output_dir=out_dir,
  )
  if json_output:
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
  else:
    metrics = report.get("metrics") or {}
    typer.echo(
      f"[{report['status']}] corner-casting L3 FEM (peak_vm={metrics.get('peak_von_mises_mpa')} MPa, "
      f"SF={metrics.get('safety_factor')}, vtu={metrics.get('vtu_path')})"
    )
  _exit_for_status(report["status"])


@simready_app.command("inspect")
def simready_inspect_command(
  usd_path: Annotated[Path, typer.Argument(help="Path to a SimReady / AIF OpenUSD (.usd/.usda/.usdc) asset.")],
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Inspect a SimReady OpenUSD asset for AIF metadata, payloads, and guide ConnectionPoints."""
  from texsys.simready_adapter import inspect_simready_usd

  report = inspect_simready_usd(usd_path)
  if json_output:
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
  else:
    typer.echo(
      f"[{report['status']}] {report['path']} (aif_compliant={report['aif_compliant']}, "
      f"rep={report.get('representation')}, proj={report.get('projection_source')})"
    )
    for issue in report.get("issues", []):
      typer.echo(f"  issue: {issue}")
  _exit_for_status(report["status"])


@simready_app.command("project-pdk")
def simready_project_pdk_command(
  module_dir: Annotated[Path, typer.Argument(help="PDK module directory containing module.toml.")],
  check: Annotated[bool, typer.Option("--check", help="Check for dual-source drift without writing files.")] = False,
  update_manifest: Annotated[bool, typer.Option("--update-manifest", help="Register derived SimReady asset entries in module.toml.")] = False,
  include_visual: Annotated[bool, typer.Option("--visual/--no-visual", help="Project or check assets/visual.usda.")] = True,
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Project (or anti-drift check) a PDK module's SSOT into SimReady OpenUSD surface files."""
  from texsys.simready_adapter import check_pdk_simready_projection, project_pdk_simready_surface

  if check:
    report = check_pdk_simready_projection(module_dir, check_visual=include_visual)
  else:
    report = project_pdk_simready_surface(
      module_dir, write=True, include_visual=include_visual, update_manifest=update_manifest
    )
  if json_output:
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
  else:
    typer.echo(f"[{report['status']}] {report['slug']} (ssot_digest={report['ssot_digest']})")
    for issue in report.get("issues", []):
      typer.echo(f"  issue: {issue}")
  _exit_for_status(report["status"])


@simready_app.command("import")
def simready_import_command(
  usd_path: Annotated[Path, typer.Argument(help="External SimReady / AIF OpenUSD (.usd/.usda/.usdc) equipment asset.")],
  project: PathOption = Path("."),
  slug: Annotated[str | None, typer.Option("--slug", help="Target lowercase kebab-case PDK module slug.")] = None,
  target_parent: Annotated[str, typer.Option("--target-parent", help="Project-relative overlay root (default: pdk-overlays).")] = "pdk-overlays",
  category: Annotated[str | None, typer.Option("--category", help="Optional fallback asset class / category.")] = None,
  overwrite: Annotated[bool, typer.Option("--overwrite", help="Replace existing scaffold if present.")] = False,
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Import external SimReady USD as an uncalibrated PDK scaffold (promo_mesh isolated)."""
  from texsys.simready_adapter import import_simready_to_pdk_scaffold

  try:
    report = import_simready_to_pdk_scaffold(
      usd_path,
      project,
      slug=slug,
      target_parent=target_parent,
      category=category,
      overwrite=overwrite,
    )
  except ValueError as error:
    _print_error(ProjectError(str(error)))
  if json_output:
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
  else:
    typer.echo(
      f"[{report['status']}] {report['slug']} -> {report['relative_dir']} "
      f"(strict_qualified={report['strict_qualified']}, trust={report['source_trust']})"
    )


@simready_app.command("export")
def simready_export_command(
  source_path: Annotated[Path, typer.Argument(help="Compiled SysDA routing dir/json, Shell project, or reference build root.")],
  output: Annotated[Path, typer.Option("--output", "-o", help="Target directory for the exported SimReady OpenUSD bundle.")] = Path("build/simready"),
  shell_project: Annotated[Path | None, typer.Option("--shell-project", help="Optional companion Shell project root.")] = None,
  name: Annotated[str, typer.Option("--name", help="Root scene stem (default: station).")] = "station",
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Export a compiled TexSys design into a SimReady-compliant OpenUSD scene package."""
  from texsys.simready_adapter import export_project_to_simready

  report = export_project_to_simready(
    source_path,
    output,
    shell_project=shell_project,
    scene_name=name,
  )
  if json_output:
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
  else:
    typer.echo(
      f"[{report['status']}] {report['output_usd']} "
      f"(aif_compliant={report['aif_compliant']}, counts={report['counts']})"
    )
    for issue in report.get("issues", []):
      typer.echo(f"  issue: {issue}")
  _exit_for_status(report["status"])


trace_app = typer.Typer(help="5-Layer Representation Pyramid identity & physics field tracing.", no_args_is_help=True)
app.add_typer(trace_app, name="trace")
pnr_app = typer.Typer(help="True-beam & fire-wall aware 3D MEP place-and-route.", no_args_is_help=True)
app.add_typer(pnr_app, name="pnr")
export_app = typer.Typer(help="Compile white-background SSOT CAD sheets (SVG).", no_args_is_help=True)
app.add_typer(export_app, name="export")
harbor_app = typer.Typer(help="Analyze Harbor / RL possibility-space trajectories.", no_args_is_help=True)
app.add_typer(harbor_app, name="harbor")


@trace_app.command("resolve-id")
def trace_resolve_id_command(
  query: Annotated[str, typer.Argument(help="Any L1-L5 handle (USD prim, IFC GUID, SVG id, VTU region, diagnostic, or SDL identity).")],
  project: Annotated[Path, typer.Option("--project", "-p", help="Project root path.")] = Path("."),
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Resolve any L1-L5 handle back to its canonical L2/L3 SSOT identity and all 5-layer links."""
  from texsys.cross_layer_identity import IdentityDriftError, resolve_project_identity

  try:
    rec = resolve_project_identity(project, query)
  except (KeyError, IdentityDriftError, FileNotFoundError) as exc:
    _print_error(ProjectError(str(exc)))
    return
  if json_output:
    typer.echo(json.dumps(rec, ensure_ascii=False, indent=2))
  else:
    first = (rec.get("matches") or [{}])[0]
    layers = first.get("layers") or {}
    typer.echo(
      f"{first.get('identity')} ({first.get('discipline')}) -> "
      f"usd={layers.get('L1_visual', {}).get('usd_prim_path')} "
      f"ifc={layers.get('L2_geometry', {}).get('ifc_guid')} "
      f"vtu={layers.get('L4_physics', {}).get('vtu_region_id')}"
    )


@trace_app.command("verify")
def trace_verify_command(
  trace_path: Annotated[Path, typer.Argument(help="Path to *.pyrtrace.json.")],
  project: Annotated[Path | None, typer.Option("--project", "-p")] = None,
  fields: Annotated[Path | None, typer.Option("--fields")] = None,
  json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
  """Recompute a concept study and optional display samples. Return the engineering gate."""
  from texsys.field_overlay import verify_field_overlays
  from texsys.pyramid_trace import load_pyramid_trace
  from texsys.status import combine_statuses, status_exit_code

  tr = load_pyramid_trace(trace_path, workspace=project)
  if fields is not None:
    verify_field_overlays(fields, tr)
  cases = {c["candidate_id"]: c["engineering_status"] for c in tr["candidates"]}
  summary = {"replay": "pass", "status": combine_statuses(cases.values()), "engineering_valid": False,
             "cases": cases, "scope": tr["scope"], "trace_digest": tr["trace_digest"], "fields_checked": fields is not None}
  typer.echo(json.dumps(summary) if json_output else f"Trace replay passed. Engineering status {summary['status']}.")
  raise typer.Exit(status_exit_code(summary["status"]))


@trace_app.command("compile-fields")
def trace_compile_fields_command(
  trace_path: Annotated[Path, typer.Argument(help="Path to *.pyrtrace.json.")],
  project: Annotated[Path | None, typer.Option("--project", "-p")] = None,
  out: Annotated[Path, typer.Option("--out", "-o", help="Output uint16 sample file.")] = Path("build/fields.bin"),
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Compile replayed MOC profiles and scalar reference series."""
  from texsys.field_overlay import compile_field_overlays
  from texsys.pyramid_trace import load_pyramid_trace

  tr = load_pyramid_trace(trace_path, workspace=project)
  manifest = compile_field_overlays(tr, output_bin_path=out)
  if json_output:
    typer.echo(json.dumps(manifest, ensure_ascii=False, indent=2))
  else:
    typer.echo(f"Compiled {manifest.get('binary_bytes', 0)} bytes of field overlays -> {out}")


@sysda_app.command("explore")
def sysda_explore_command(
  project: Annotated[Path, typer.Argument(help="Project root directory.")] = Path("."),
  intent: Annotated[Path | None, typer.Option("--intent", help="Optional *.intent.json file.")] = None,
  out: Annotated[Path | None, typer.Option("--out", "-o", help="Output *.pyrtrace.json path.")] = None,
  outage_s: Annotated[float | None, typer.Option("--outage-s", help="Override S2 grid outage duration (s).")] = None,
  beam_depth_m: Annotated[float | None, typer.Option("--beam-depth-m", help="Override primary beam depth (m).")] = None,
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Explore multi-candidate x multi-scenario AIDC design space and emit a validated *.pyrtrace.json."""
  from texsys.pyramid_trace import explore_pyramid_space, save_pyramid_trace

  root = project.expanduser().resolve()
  from texsys.pyramid_source import INTENT, require

  require(intent is None or (intent.is_file() and intent.resolve() == root / INTENT), "Expected the project intent source.")
  tr = explore_pyramid_space(
    workspace=root,
    outage_duration_s=outage_s,
    primary_beam_depth_m=beam_depth_m,
  )
  target_out = out if out is not None else (root / "build" / f"{tr['project_name'].replace('-', '_')}.pyrtrace.json")
  saved = save_pyramid_trace(tr, target_out)
  summary = {
    "output_path": str(saved),
    "candidate_count": len(tr["candidates"]),
    "scenario_count": len(tr["scenarios"]),
    "scope": tr["scope"], "engineering_valid": False, "trace_digest": tr["trace_digest"],
    "engineering_status": {c["candidate_id"]: c["engineering_status"] for c in tr["candidates"]},
    "pareto_frontier": tr["pareto_frontier"],
  }
  if json_output:
    typer.echo(json.dumps(summary, ensure_ascii=False, indent=2))
  else:
    typer.echo(
      f"Explored {summary['candidate_count']} candidates x {summary['scenario_count']} scenarios -> {saved} "
      f"(pareto={summary['pareto_frontier']})"
    )


@pnr_app.command("route")
def pnr_route_command(
  project: Annotated[Path, typer.Option("--project", "-p", help="Project providing the locked routing backend.")] = Path("."),
  allow_web_openings: Annotated[bool, typer.Option("--allow-web-openings/--no-allow-web-openings", help="Allow AISC DG-2 beam web sleeves.")] = False,
  dn: Annotated[int, typer.Option("--dn", help="TCS header nominal diameter (mm).")] = 100,
  beam_depth_m: Annotated[float, typer.Option("--beam-depth-m", help="Primary structural H-beam depth (m).")] = 0.70,
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Run PB-04 true-beam & fire-wall aware 3D MEP routing on the 36x24x9m SimReady Steel Hall."""
  from texsys.providers import load_synthesis_provider
  from texsys.pyramid_trace import default_aidc_hall_structure

  if dn <= 0 or not isfinite(beam_depth_m) or beam_depth_m <= 0:
    raise typer.BadParameter("Invalid DN or beam depth.")
  synth_provider = load_synthesis_provider("datacenter", workspace=project)
  BeamAwareRouteRequest = synth_provider.BeamAwareRouteRequest
  FirePartitionWall = synth_provider.FirePartitionWall
  StructuralBeam = synth_provider.StructuralBeam
  route_beam_aware_3d = synth_provider.route_beam_aware_3d

  struct = default_aidc_hall_structure(primary_beam_depth_m=beam_depth_m)
  beams = [
    StructuralBeam(
      beam_id=b["id"], kind=b["kind"], axis=b["axis"], coord_m=b["coord_m"],
      start_m=b["start_m"], end_m=b["end_m"], top_z_m=b["top_z_m"],
      depth_m=b["depth_m"], width_m=b["width_m"],
      flange_thickness_m=b["flange_thickness_m"], web_thickness_m=b["web_thickness_m"],
    )
    for b in struct["beams"]
  ]
  walls = [
    FirePartitionWall(
      wall_id=w["id"], axis=w["axis"], coord_m=w["coord_m"],
      start_m=w["start_m"], end_m=w["end_m"], thickness_m=w["thickness_m"],
      bottom_z_m=w["bottom_z_m"], top_z_m=w["top_z_m"], fire_rating_hr=w["fire_rating_hr"],
    )
    for w in struct["fire_walls"]
  ]
  od_m = round(dn / 1000.0 + 0.014, 3)
  res = route_beam_aware_3d(
    requests=[
      BeamAwareRouteRequest(
        net_id="TCS-SUPPLY-A",
        discipline="tcs",
        start_xyz=(6.8, 7.2, 4.90),
        end_xyz=(29.4, 7.2, 4.90),
        nominal_diameter_m=od_m,
        insulation_thickness_m=0.025,
        allow_web_sleeve=allow_web_openings,
        dn_mm=dn,
      )
    ],
    beams=beams,
    fire_walls=walls,
    slab_soffit_z_m=float(struct["slab_soffit_z_m"]),
    min_headroom_z_m=float(struct["min_headroom_z_m"]),
  )
  import dataclasses

  payload = dataclasses.asdict(res)
  payload.update(scope="single-route-reference", engineering_valid=False)
  first_rt = res.routes[0] if res.routes else None
  total_ubends = sum(r.ubend_count for r in res.routes)
  total_sleeves = sum(1 for r in res.routes for c in r.compromises if c.action == "beam_web_sleeve")
  payload["total_ubends"] = total_ubends
  payload["total_web_sleeves"] = total_sleeves
  if json_output:
    typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
  else:
    typer.echo(
      f"PNR route {first_rt.net_id if first_rt else '-'}: status={res.status} clashes={res.clash_count} "
      f"ubends={total_ubends} sleeves={total_sleeves}"
    )
  if res.status != "pass":
    raise typer.Exit(code=1)


@export_app.command("cad-sheet")
def export_cad_sheet_command(
  project: Annotated[Path, typer.Argument(help="Project root directory.")] = Path("."),
  kind: Annotated[str, typer.Option("--kind", help="Sheet kind: mep-plan, sld, or pid.")] = "mep-plan",
  candidate: Annotated[str | None, typer.Option("--candidate", help="Candidate ID (default: first candidate).")] = None,
  out: Annotated[Path, typer.Option("--out", "-o", help="Output SVG file path.")] = Path("build/mep_plan.svg"),
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Compile a PB-06 concept SVG with identity anchors and a construction exclusion."""
  from texsys.cad_sheet_projector import export_project_cad_sheet

  rep = export_project_cad_sheet(project, kind=kind, output_path=out, candidate_id=candidate)
  if json_output:
    typer.echo(json.dumps(rep, ensure_ascii=False, indent=2))
  else:
    typer.echo(f"Exported CAD sheet ({rep['kind']}) -> {rep['output_path']} (ids={rep['data_texsys_id_count']})")


@simready_app.command("dress")
def simready_dress_command(
  project: Annotated[Path, typer.Argument(help="Project root directory.")] = Path("."),
  candidate: Annotated[str | None, typer.Option("--candidate", help="Candidate ID to dress.")] = None,
  out: Annotated[Path, typer.Option("--out", "-o", help="Output dressed OpenUSD (.usda) path.")] = Path("build/dressed.usda"),
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Expand PB-07 SSOT-controlled terminal construction details (hangers, flanges, UQDs) into OpenUSD."""
  from texsys.detail_dresser import dress_project_simready

  rep = dress_project_simready(project, out, candidate_id=candidate)
  if json_output:
    typer.echo(json.dumps(rep, ensure_ascii=False, indent=2))
  else:
    typer.echo(f"Dressed {rep['instance_count']} SimReady instances -> {rep['output_path']} (representation={rep['representation']})")


@simready_app.command("export-space")
def simready_export_space_command(
  trace_path: Annotated[Path, typer.Argument(help="Path to *.pyrtrace.json.")],
  project: Annotated[Path | None, typer.Option("--project", "-p")] = None,
  candidate: Annotated[str | None, typer.Option("--candidate")] = None,
  scenario: Annotated[str | None, typer.Option("--scenario")] = None,
  out: Annotated[Path, typer.Option("--out", "-o", help="Output OpenUSD VariantSet space (.usda) path.")] = Path("build/space.usda"),
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Export PB-03 multi-candidate OpenUSD VariantSet + scenario SubLayer package."""
  from texsys.pyramid_trace import load_pyramid_trace
  from texsys.pyramid_usd import export_pyramid_space_usd

  tr = load_pyramid_trace(trace_path, workspace=project)
  rep = export_pyramid_space_usd(tr, out, default_candidate=candidate, default_scenario=scenario)
  if json_output:
    typer.echo(json.dumps(rep, ensure_ascii=False, indent=2))
  else:
    typer.echo(f"Exported Pyramid Space USD -> {rep['output_path']} (variants={len(rep['candidates'])}, sublayers={len(rep['scenario_sublayers'])})")


@harbor_app.command("analyze-trace")
def harbor_analyze_trace_command(
  trace_path: Annotated[Path, typer.Argument(help="Path to *.pyrtrace.json.")],
  project: Annotated[Path | None, typer.Option("--project", "-p")] = None,
  report: Annotated[Path | None, typer.Option("--report", "-r", help="Optional Markdown diagnostic report path.")] = None,
  json_output: Annotated[bool, typer.Option("--json", help="Emit structured JSON output.")] = False,
) -> None:
  """Analyze PB-10 Harbor / RL possibility-space trajectories (Pareto, coverage, failure attribution)."""
  from texsys.pyramid_rl_analyzer import analyze_pyramid_trace_file

  rep = analyze_pyramid_trace_file(trace_path, report_path=report, workspace=project)
  if json_output:
    typer.echo(json.dumps(rep, ensure_ascii=False, indent=2))
  else:
    typer.echo(
      f"Harbor trace analysis: candidates={rep['candidate_count']} pareto={rep['pareto_frontier']} "
      f"eco_survival_rate={rep['eco_survival_rate']}"
    )


def run() -> None:
  from texsys.pyramid_source import PyramidTraceValidationError

  try:
    app()
  except PyramidTraceValidationError as exc:
    missing = exc.code in {"PYRTRACE-MISSING-SOURCE", "PYRTRACE-STALE", "PYRTRACE-UNBOUND", "PYRTRACE-LEGACY"}
    typer.echo(json.dumps({"status": "indeterminate" if missing else "fail", "code": exc.code, "reason": str(exc)}), err=True)
    raise SystemExit(3 if missing else 1) from exc
  except (OSError, ValueError, ProjectError, RuntimeError) as exc:
    if tuple(sys.argv[1:3]) not in {("trace","verify"), ("trace","compile-fields"), ("sysda","explore"),
                                   ("export","cad-sheet"), ("simready","export-space"), ("simready","dress"),
                                   ("pnr","route"), ("harbor","analyze-trace")}:
      raise
    missing = isinstance(exc, (ProjectError, FileNotFoundError))
    typer.echo(json.dumps({"status": "indeterminate" if missing else "error", "reason": str(exc)}), err=True)
    raise SystemExit(3 if missing else 2) from exc
