"""Backend-neutral build, behavior-test and simulation orchestration."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import tomllib
from typing import Any
from uuid import uuid4

from texsys.build_records import (
  artifact_path, build_lock, cache_environment, previous_run_id, publish_artifacts, restore_cache,
  seed_stage, snapshot, store_cache, target_cache_key, timestamp, toolchain,
)

from texsys.dependencies import LOCK_NAME, lock_project
from texsys.evidence import canonical_digest, file_digest, write_json
from texsys.formal import check_project
from texsys.hooks import HookDeclaration, load_hooks, run_hook
from texsys.packages import project_packages
from texsys.project import ProjectError, inspect_project
from texsys.snapshots import input_records
from texsys.solver import TestResult
from texsys.status import combine_statuses
from texsys.targets import BuildContext, OutputPaths, ResolvedTarget, TargetResult, resolve_targets


@dataclass(frozen=True)
class ExecutionResult:
  status: str
  report: Path
  items: tuple[Any, ...] = ()
  targets: tuple[ResolvedTarget, ...] = ()


def _project(root: Path):
  project = inspect_project(root)
  if project is None:
    raise ProjectError(f"Project is not initialized: {root}")
  return project


def _manifest(root: Path) -> dict[str, Any]:
  try:
    with (root / "texsys.toml").open("rb") as stream:
      return tomllib.load(stream)
  except (OSError, tomllib.TOMLDecodeError) as error:
    raise ProjectError(f"Cannot read texsys.toml: {error}") from error


def _artifact_records(
  root: Path,
  build_root: Path,
  stage: Path,
  target: str,
  declared_artifacts,
  existing_ids: set[str],
) -> list[dict[str, Any]]:
  records: list[dict[str, Any]] = []
  for declared in declared_artifacts:
    if declared.id in existing_ids:
      raise ProjectError(f"Target {target} declared duplicate artifact: {declared.id}")
    existing_ids.add(declared.id)
    artifact = root / declared.path
    if ".." in Path(declared.path).parts:
      raise ProjectError(f"Artifact cannot use symlinks or parent traversal: {declared.path}")
    if artifact.is_relative_to(stage):
      public = build_root / artifact.relative_to(stage)
    else:
      public = artifact
    public = artifact_path(root, build_root, public)
    artifact = stage / public.relative_to(build_root)
    if artifact.resolve() != artifact:
      raise ProjectError(f"Artifact cannot use symlinks or parent traversal: {declared.path}")
    if not artifact.is_file():
      raise ProjectError(f"Target {target} did not create artifact: {declared.path}")
    records.append(
      {
        "target": target,
        "id": declared.id,
        "kind": declared.kind,
        "path": public.relative_to(root).as_posix(),
        "digest": file_digest(artifact),
        "complete": declared.complete,
        "partial": not declared.complete,
        **({"publish_partial": True} if declared.publish_partial else {}),
        "preview": dict(declared.preview) if declared.preview is not None else None,
      }
    )
  return records


def build_project(
  path: Path,
  targets: tuple[str, ...] = (),
  profile: str | None = None,
  scope: dict[str, Any] | None = None,
) -> ExecutionResult:
  root = path.expanduser().resolve()
  project = _project(root)
  with build_lock(root, project.build) as build_root:
    with TemporaryDirectory(prefix=".stage-", dir=build_root) as temporary:
      return _build_project(root, project, build_root, Path(temporary), targets, profile, scope)


def _resolve_build_jobs() -> int:
  raw = os.environ.get("TEXSYS_BUILD_JOBS", "").strip()
  if not raw:
    return max(1, min(8, os.cpu_count() or 1))
  try:
    value = int(raw)
  except ValueError:
    return 1
  return 1 if value <= 0 else value


@dataclass
class _TargetRun:
  """One target owns its result from scheduling through publication."""

  target: ResolvedTarget
  context: BuildContext
  parents: tuple["_TargetRun", ...]
  declarations: tuple[HookDeclaration, ...] = ()
  blocked_by: list[str] = field(default_factory=list)
  status: str = "pass"
  patterns: tuple[str, ...] | None = None
  cache_key: str | None = None
  cache_enabled: bool = False
  reused_from: str | None = None
  diagnostics: list[dict[str, Any]] = field(default_factory=list)
  open_items: list[dict[str, Any]] = field(default_factory=list)
  details: dict[str, Any] = field(default_factory=dict)
  hooks: list[dict[str, Any]] = field(default_factory=list)
  artifacts: list[dict[str, Any]] = field(default_factory=list)

  def resolution(self):
    target = self.target
    record = {"id": target.id, "profile": target.profile, "scope": dict(target.scope),
              "resolution_source": target.resolution_source, "dependencies": list(target.dependencies)}
    if target.output is not None:
      public = self.context.public_build_path / target.output
      record.update(using=target.definition.id, output=public.relative_to(self.context.root).as_posix())
    return record

  def record(self):
    definition = self.target.definition
    record = {
      **self.resolution(), "package": {"name": definition.package_name, "version": definition.package_version},
      "status": self.status, "execution": "blocked" if self.blocked_by else "executed",
      "cache_key": self.cache_key, "blocked_by": self.blocked_by, "diagnostics": self.diagnostics,
      "open_items": self.open_items, "details": self.details, "hooks": self.hooks,
    }
    if not self.blocked_by:
      record["cache_enabled"] = self.cache_enabled
    if self.patterns is not None or self.cache_key is not None:
      record["input_patterns"] = list(self.patterns) if self.patterns is not None else None
    if self.reused_from is not None:
      record.update(execution="cached", reused_from=self.reused_from)
    return record

  def dependency_key(self):
    return {"id": self.target.id, "cache_key": self.cache_key, "status": self.status,
            "artifacts": [{"id": a["id"], "digest": a["digest"], "complete": a["complete"]}
                          for a in self.artifacts]}

  def dependency_artifacts(self):
    """Visit each ancestor once, and only when a cache miss needs its files."""
    pending = list(reversed(self.parents))
    seen = set()
    while pending:
      parent = pending.pop()
      if parent.target.id not in seen:
        seen.add(parent.target.id)
        yield from parent.artifacts
        pending.extend(reversed(parent.parents))

  def fail(self, error: Exception) -> None:
    self.status = "error"
    self.diagnostics.append({"rule": "E001", "status": "error", "message": str(error)})
    # Exceptions leave no verified snapshot to publish or pass downstream.
    self.artifacts.clear()

  def execute(self, tools_digest: str, authority_paths: tuple[Path, ...]) -> None:
    definition = self.target.definition
    ctx = self.context
    try:
      self.patterns = definition.select_inputs(ctx)
      upstream = [parent.dependency_key() for parent in self.parents]
      self.cache_key = target_cache_key(self.target, ctx.inputs, tools_digest, upstream, self.patterns)
      policy = definition.cache(ctx) if callable(definition.cache) else definition.cache
      if not isinstance(policy, bool):
        raise ProjectError(f"Target {definition.id} returned an invalid cache policy.")
      self.cache_enabled = policy and not self.declarations
      if self.cache_enabled:
        cached = restore_cache(ctx.root, ctx.public_build_path, ctx.build_path, self.cache_key)
        if cached:
          previous = cached["target"]
          self.status = previous["status"]
          self.diagnostics = previous["diagnostics"]
          self.open_items = previous["open_items"]
          self.details = previous["details"]
          self.artifacts = cached["artifacts"]
          self.reused_from = cached["run_id"]
          return
      ctx.build_path.mkdir(exist_ok=True)
      seed_stage(ctx.root, ctx.public_build_path, ctx.build_path, self.dependency_artifacts())
      self._build(authority_paths)
    except Exception as error:
      self.fail(error)

  def _build(self, authority_paths: tuple[Path, ...]) -> None:
    ctx = self.context
    artifact_ids: set[str] = set()

    def collect(result):
      self.diagnostics.extend(result.diagnostics)
      self.open_items.extend(result.open_items)
      self.artifacts.extend(_artifact_records(ctx.root, ctx.public_build_path, ctx.build_path,
                                              self.target.id, result.artifacts, artifact_ids))

    def hooks(phase):
      for declaration in self.declarations:
        if declaration.phase != phase:
          continue
        run = run_hook(declaration, ctx, self.artifacts, authority_paths, public_build=ctx.public_build_path)
        self.hooks.append(run.evidence)
        collect(run)
        if run.affects_target and run.status != "pass":
          self.status = run.status
          break

    hooks("pre")
    if self.status != "pass":
      return
    result = self.target.definition.builder(ctx)
    if not isinstance(result, TargetResult):
      raise TypeError(f"Target {ctx.target} returned an invalid result.")
    self.status, self.details = result.status, result.details
    collect(result)
    if self.status == "pass":
      hooks("post")

  def preserve(self, run_root: Path, claimed: OutputPaths) -> None:
    """Claim paths only after the entire target has a verified snapshot."""
    ctx = self.context
    pending = OutputPaths()
    sources = {}
    try:
      for record in self.artifacts:
        public = ctx.root / record["path"]
        relative = public.relative_to(ctx.public_build_path).as_posix()
        if pending.conflict(relative) or claimed.conflict(relative, reserved_for=self.target.id):
          raise ProjectError(f"Target {self.target.id} conflicts with another artifact at {record['path']}.")
        pending.add(relative, self.target.id)
        sources[record["path"]] = ctx.build_path / relative
        # A failed engineering check can still produce a complete report.
        if self.status == "error":
          record["complete"] = False
        if self.status != "pass":
          record.pop("publish_partial", None)
        record.update(partial=not record["complete"], published=False)
      output = self.target.output
      if output is not None and self.status == "pass" and ctx.build_path / output not in sources.values():
        raise ProjectError(f"Target {self.target.id} did not declare its configured output: {output}")
      self.artifacts = snapshot(ctx.root, run_root, self.artifacts, sources)
      for path in sources.values():
        claimed.add(path.relative_to(ctx.build_path).as_posix(), self.target.id)
    except Exception as error:
      self.fail(error)


def _execute_targets(project, selection, manifest, build_root, staging, run_root, inputs, tools_digest):
  root = project.root
  authority_paths = (root / project.source, root / project.assets, root / "texsys.toml", root / LOCK_NAME)
  claimed = OutputPaths()
  for output, owner in selection.named_outputs.items():
    claimed.add(output, owner)

  # Resolution order determines reports and publication. Depth determines parallelism only.
  runs: dict[str, _TargetRun] = {}
  depths: dict[str, int] = {}
  waves: list[list[_TargetRun]] = []
  for index, target in enumerate(selection.resolved):
    parents = tuple(runs[name] for name in target.dependencies)
    depth = 1 + max((depths[name] for name in target.dependencies), default=-1)
    depths[target.id] = depth
    if depth == len(waves):
      waves.append([])
    safe_name = target.id.replace(":", "-").replace("/", "-")
    ctx = BuildContext(root=root, target=target.definition.id, profile=target.profile, scope=target.scope,
                       build_path=staging / str(index), scratch_path=build_root / ".scratch" / safe_name,
                       inputs=inputs, instance_id=target.instance_id, output=target.output, public_build_path=build_root)
    runs[target.id] = _TargetRun(target, ctx, parents)
    waves[depth].append(runs[target.id])

  def execute(run: _TargetRun) -> None:
    run.execute(tools_digest, authority_paths)

  jobs = _resolve_build_jobs()
  with ThreadPoolExecutor(max_workers=jobs) as pool:
    for wave in waves:
      parallel, hooked = [], []
      for run in wave:
        run.blocked_by = [parent.target.id for parent in run.parents if parent.status != "pass"]
        if run.blocked_by:
          run.status = "indeterminate"
          run.diagnostics.append({"rule": "E_DEPENDENCY_BLOCKED", "status": "indeterminate",
                                  "message": "Required build dependencies did not pass: " + ", ".join(run.blocked_by)})
          continue
        run.declarations = load_hooks(manifest, run.target.id)
        (hooked if run.declarations else parallel).append(run)

      # Hooks inspect authoritative inputs and must run alone, after all workers finish.
      dispatch = pool.map if jobs > 1 and len(parallel) > 1 else map
      list(dispatch(execute, parallel))
      for run in hooked:
        execute(run)
      for run in wave:
        if not run.blocked_by:
          run.preserve(run_root, claimed)
  return tuple(runs.values())


def _publish_targets(runs, root, build_root, staging, previous_run, run_id, diagnostics):
  generated = set()
  withheld = set()
  publication_error = False
  for index, run in enumerate(runs):
    if run.status == "error":
      continue
    unavailable = withheld.intersection(run.target.dependencies)
    if unavailable:
      publication_error = True
      withheld.add(run.target.id)
      run.diagnostics.append({"rule": "E_PUBLISH_BLOCKED", "status": "error",
                              "message": "Required outputs could not be published: " + ", ".join(sorted(unavailable))})
      continue
    try:
      published = publish_artifacts(root, build_root, staging / "publish" / str(index), run.artifacts, previous_run)
      generated.update(root / path for path in published)
      for artifact in run.artifacts:
        artifact["published"] = artifact["path"] in published
      if len(published) < len(run.artifacts):
        withheld.add(run.target.id)
        continue
    except (OSError, ProjectError) as error:
      publication_error = True
      withheld.add(run.target.id)
      run.diagnostics.append({"rule": "E_PUBLISH", "status": "error", "message": str(error)})
      continue
    if run.cache_enabled and run.reused_from is None and all(a["complete"] for a in run.artifacts):
      try:
        store_cache(root, build_root, run.cache_key, run.record(), run.artifacts, run_id)
      except (OSError, ProjectError, ValueError) as error:
        diagnostics.append({"rule": "W_CACHE_WRITE", "status": "warning", "message": str(error)})
  return generated, publication_error


def _build_project(root, project, build_root, staging, targets, profile, scope):
  manifest_path = root / "texsys.toml"
  manifest_digest = file_digest(manifest_path)
  inputs = input_records(root, project.source, project.assets)
  manifest = _manifest(root)
  if (inputs[:1] != [{"path": "texsys.toml", "digest": manifest_digest}]
      or _project(root) != project or file_digest(manifest_path) != manifest_digest):
    raise ProjectError("texsys.toml changed while preparing the build. Retry with a stable input revision.")
  packages = project_packages(root)
  selection = resolve_targets(packages, manifest, targets, profile, scope)
  definitions = [item.definition for item in selection.resolved]
  tools = toolchain(packages, definitions)
  tools_digest = canonical_digest(tools)
  environment = cache_environment(definitions)

  check = check_project(root)
  declared_dependencies = manifest.get("dependencies", {})
  lock_path = root / LOCK_NAME
  verify_lock = declared_dependencies != {} or lock_path.exists() or lock_path.is_symlink()
  if verify_lock:
    lock_project(root, check=True)
  if input_records(root, project.source, project.assets) != inputs:
    raise ProjectError("Project inputs changed while preparing the build. Retry with a stable input revision.")

  previous_run = previous_run_id(root, build_root)
  run_id = uuid4().hex
  run_root = build_root / "runs" / run_id
  run_root.mkdir(parents=True, exist_ok=False)
  started_at = timestamp()
  # Preserve inputs alongside outputs so historical relative asset references
  # never resolve against a later edit of the source project.
  snapshot(root, run_root, inputs)
  runs = _execute_targets(project, selection, manifest, build_root, staging, run_root, tuple(inputs), tools_digest)
  artifact_records = [artifact for run in runs for artifact in run.artifacts]
  statuses = {check.status, *(run.status for run in runs)}
  generated: set[Path] = set()
  build_diagnostics = []
  consistent = True
  try:
    if input_records(root, project.source, project.assets) != inputs:
      raise ProjectError("Project inputs changed during the build.")
    if canonical_digest(toolchain(packages, definitions)) != tools_digest:
      raise ProjectError("Build tools or execution environment changed during the build.")
    if cache_environment(definitions) != environment:
      raise ProjectError("Declared target environment changed during the build.")
    if verify_lock:
      lock_project(root, check=True)
  except (OSError, ProjectError) as error:
    consistent = False
    statuses.add("error")
    build_diagnostics.append({"rule": "E_INPUT_CHANGED", "status": "error", "message": str(error)})
    for record in artifact_records:
      record["complete"], record["partial"] = False, True
  if consistent:
    generated, publication_error = _publish_targets(runs, root, build_root, staging, previous_run, run_id, build_diagnostics)
    if publication_error:
      statuses.add("error")
  status = combine_statuses(statuses)
  selected_packages = {(item.definition.package_name, item.definition.package_version) for item in selection.resolved}
  report = root / project.build / "build.json"
  payload = {
    "schema_version": 3, "command": "build", "run_id": run_id, "previous_run_id": previous_run,
    "started_at": started_at,
    "created_at": timestamp(), "status": status, "inputs_consistent": consistent,
    "input_digest": canonical_digest(inputs), "toolchain": tools, "toolchain_digest": tools_digest,
    "cache_environment": environment,
    "requested_targets": list(selection.requested),
    "resolved_targets": [run.resolution() for run in runs],
    "packages": [{"name": name, "version": version} for name, version in sorted(selected_packages)],
    "inputs": inputs, "preflight": check.as_dict(), "diagnostics": build_diagnostics,
    "targets": [run.record() for run in runs],
    "artifacts": sorted(artifact_records, key=lambda item: (item["path"], item["target"], item["id"])),
  }
  payload["record_digest"] = canonical_digest(payload)
  write_json(run_root / "build.json", payload)
  write_json(report, payload)
  from texsys.diagnostics import collect_tier3_diagnostics, write_build_diagnostics

  try:
    write_build_diagnostics(root, collect_tier3_diagnostics(root), project.build)
  except OSError:
    pass
  unique = sorted(generated, key=lambda item: item.relative_to(root).as_posix())
  return ExecutionResult(status, report, tuple(unique), selection.resolved)


def test_project(path: Path) -> ExecutionResult:
  root = path.expanduser().resolve()
  project = _project(root)
  results: list[TestResult] = []
  try:
    inputs = input_records(root, project.source, project.assets)
    for package in project_packages(root):
      for result in package.test(root):
        if not isinstance(result, TestResult):
          raise TypeError(f"Package {package.name} returned an invalid test result.")
        results.append(result)
    if input_records(root, project.source, project.assets) != inputs:
      raise ProjectError("Project inputs changed during tests. Retry with a stable input revision.")
    # Path dependencies can change without changing the consumer's lock file.
    if _manifest(root).get("dependencies") or (root / LOCK_NAME).exists():
      lock_project(root, check=True)
  except (OSError, TypeError, ValueError) as error:
    raise ProjectError(f"Test execution failed: {error}") from error
  status = combine_statuses({item.status for item in results})
  report = root / project.build / "tests" / "results.json"
  write_json(
    report,
    {
      "schema_version": 1,
      "command": "test",
      "input_digest": canonical_digest(inputs),
      "inputs": inputs,
      "status": status,
      "results": [item.as_dict() for item in results],
    },
  )
  return ExecutionResult(status, report, tuple(results))


def evaluate_project(
  path: Path,
  scenario: str | Path,
  backend: str = "scipy",
  *,
  pex_mode: str = "auto",
) -> ExecutionResult:
  """Evaluate one fixed design-time scenario through its owning domain package."""
  import inspect as _inspect

  root = path.expanduser().resolve()
  project = _project(root)
  source = (root / scenario).resolve()
  if not source.is_relative_to((root / project.assets).resolve()) or not source.is_file():
    raise ProjectError("Scenario must be an existing file inside the project assets directory.")
  check = check_project(root)
  if check.status != "pass":
    raise ProjectError(f"Cannot evaluate while check status is {check.status}; run texsys check.")
  manifest = _manifest(root)
  if manifest.get("dependencies"):
    lock_project(root, check=True)
  results = []
  for package in project_packages(root):
    sig = _inspect.signature(package.evaluate)
    if "pex_mode" in sig.parameters:
      result = package.evaluate(root, source, backend, pex_mode=pex_mode)
    else:
      result = package.evaluate(root, source, backend)
    if result is not None:
      if not isinstance(result, ExecutionResult):
        raise ProjectError(f"Package {package.name} returned an invalid scenario result.")
      results.append(result)
  if len(results) != 1:
    raise ProjectError(f"Expected exactly one scenario owner, found {len(results)}.")
  return results[0]


def simulate_project(path: Path, kind: str) -> ExecutionResult:
  if kind == "field":
    raise ProjectError("sim(field) is not implemented; no finite-element backend is available.")
  if kind != "event":
    raise ProjectError(f"Unsupported simulation kind: {kind}")
  root = path.expanduser().resolve()
  project = _project(root)
  results: list[dict[str, Any]] = []
  try:
    for package in project_packages(root):
      result = package.simulate(root, kind)
      if result is not None:
        if not isinstance(result, dict):
          raise TypeError(f"Package {package.name} returned an invalid simulation result.")
        results.append(result)
  except (OSError, TypeError, ValueError) as error:
    raise ProjectError(f"Simulation execution failed: {error}") from error
  status = combine_statuses({str(item.get("status")) for item in results})
  report = root / project.build / "simulations" / f"{kind}.json"
  write_json(
    report,
    {
      "schema_version": 1,
      "command": "sim",
      "kind": kind,
      "status": status,
      "results": results,
    },
  )
  return ExecutionResult(status, report, tuple(results))


def digest_result(result: TestResult) -> str:
  payload = json.dumps(result.as_dict(), sort_keys=True).encode("utf-8")
  return hashlib.sha256(payload).hexdigest()
