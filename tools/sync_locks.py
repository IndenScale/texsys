"""Batch-verify or refresh texsys.lock files across workspace examples, packages, and Harbor tasks."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile

import tomlkit

from texsys.dependencies import LOCK_NAME, _dependency_specs, _lock_text, lock_project
from texsys.project import ProjectError

REPO_ROOT = Path(__file__).resolve().parents[1]
HARBOR_TASKS_DIR = REPO_ROOT / "benchmarks" / "harbor" / "tasks"
SKIP_PARTS = frozenset({"build", "runs", "node_modules", ".venv", ".git", "__pycache__", "fixtures"})


def _sha256_file(path: Path) -> str:
  digest = hashlib.sha256()
  with path.open("rb") as handle:
    while chunk := handle.read(65536):
      digest.update(chunk)
  return digest.hexdigest()


def discover_locked_projects(roots: tuple[Path, ...] = (REPO_ROOT / "examples", REPO_ROOT / "packages")) -> list[Path]:
  """Find all projects under examples/ and packages/ that already track a texsys.lock."""
  projects: list[Path] = []
  for base in roots:
    if not base.is_dir():
      continue
    for manifest in sorted(base.rglob("texsys.toml")):
      rel_parts = set(manifest.relative_to(REPO_ROOT).parts)
      if rel_parts & SKIP_PARTS:
        continue
      project_root = manifest.parent
      if (project_root / LOCK_NAME).is_file():
        projects.append(project_root)
  return projects


def discover_harbor_tasks(tasks_root: Path = HARBOR_TASKS_DIR) -> list[Path]:
  if not tasks_root.is_dir():
    return []
  return sorted(p for p in tasks_root.iterdir() if p.is_dir() and (p / "task.toml").is_file())


def _process_project(project_root: Path, *, write: bool) -> tuple[Path, str | None]:
  try:
    lock_project(project_root, check=not write)
    return project_root, None
  except ProjectError as error:
    return project_root, str(error)


def _harbor_lock(task_dir: Path) -> str:
  """Resolve real package bytes, serialize paths relative to the container's /workspace."""
  source = task_dir / "environment" / "workspace"
  manifest = tomlkit.parse((source / "texsys.toml").read_text(encoding="utf-8"))
  container = Path("/workspace")
  specs = _dependency_specs(manifest, container)
  with tempfile.TemporaryDirectory(prefix="sync-harbor-") as tmp:
    workspace = Path(tmp) / "workspace"
    shutil.copytree(source, workspace, ignore=shutil.ignore_patterns("build", ".texsys", "__pycache__"))
    path = workspace / "texsys.toml"
    path.write_text(path.read_text(encoding="utf-8").replace(
      "/opt/texsys/packages/", f"{REPO_ROOT}/packages/"
    ), encoding="utf-8")
    locked = lock_project(workspace)
    relocated = []
    for package in locked.packages:
      if package.source != "path" or package.root != REPO_ROOT / "packages" / package.name:
        raise ProjectError(f"Unexpected Harbor package location: {package.name}")
      relocated.append(replace(package, root=Path("/opt/texsys/packages") / package.name))
    return _lock_text(specs, tuple(relocated), container, manifest["project"].get("pdk_sources"))


def _process_harbor_task(task_dir: Path, *, write: bool) -> tuple[Path, str | None]:
  try:
    text = _harbor_lock(task_dir)
    workspace = task_dir / "environment" / "workspace"
    lock_path = workspace / LOCK_NAME
    spec_path = task_dir / "tests" / "grader_spec.json"
    spec_doc = json.loads(spec_path.read_text(encoding="utf-8"))
    manifest = tomlkit.parse((workspace / "texsys.toml").read_text(encoding="utf-8"))
    expected = spec_doc["expected_manifest"]
    if any(expected.get(k) != manifest.get(k) for k in ("project", "dependencies")):
      return task_dir, "Harbor manifest declarations disagree with the verifier."
    digests = {entry["name"]: entry["digest"] for entry in tomlkit.parse(text)["packages"]}
    hashes = spec_doc["initial_file_hashes"]
    if hashes["texsys.toml"] != _sha256_file(workspace / "texsys.toml"):
      return task_dir, "Unexpected change to Harbor project manifest."
    if not write:
      if lock_path.read_text(encoding="utf-8") != text or expected["locked_packages"] != digests:
        return task_dir, "Harbor lock or exact verifier package closure is out of date."
      if hashes[LOCK_NAME] != _sha256_file(lock_path):
        return task_dir, "Harbor grader_spec.json lock hash is out of date."
      return task_dir, None
    lock_path.write_text(text, encoding="utf-8")
    expected["locked_packages"] = digests
    hashes[LOCK_NAME] = _sha256_file(lock_path)
    spec_path.write_text(json.dumps(spec_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return task_dir, None
  except Exception as error:
    return task_dir, str(error)


def main(argv: list[str] | None = None) -> int:
  parser = argparse.ArgumentParser(description=__doc__)
  mode = parser.add_mutually_exclusive_group()
  mode.add_argument("--check", action="store_true", help="Fail if any tracked texsys.lock is stale or missing.")
  mode.add_argument("--write", action="store_true", help="Regenerate all tracked texsys.lock files.")
  parser.add_argument(
    "--include-harbor",
    action="store_true",
    help="Also verify or sync Harbor task texsys.lock digests and grader_spec.json expectations.",
  )
  parser.add_argument("--workers", type=int, default=8, help="Concurrent worker threads.")
  args = parser.parse_args(argv)
  write_mode = bool(args.write)

  projects = discover_locked_projects()
  harbor_tasks = discover_harbor_tasks() if args.include_harbor else []
  if not projects and not harbor_tasks:
    print("No locked projects found under examples/ or packages/.", file=sys.stderr)
    return 1

  total = len(projects) + len(harbor_tasks)
  workers = max(1, min(args.workers, total))
  with ThreadPoolExecutor(max_workers=workers) as pool:
    proj_futures = [pool.submit(_process_project, p, write=write_mode) for p in projects]
    harbor_futures = [pool.submit(_process_harbor_task, t, write=write_mode) for t in harbor_tasks]
    results = [f.result() for f in proj_futures] + [f.result() for f in harbor_futures]

  failures = [(proj, err) for proj, err in results if err is not None]
  action = "Updated" if write_mode else "Verified"
  if failures:
    for proj, err in failures:
      print(f"[FAIL] {proj.relative_to(REPO_ROOT)}: {err}", file=sys.stderr)
    print(f"{len(failures)}/{total} locked target(s) failed.", file=sys.stderr)
    return 1

  print(f"{action} {len(projects)} project lock(s) and {len(harbor_tasks)} Harbor task lock(s) successfully.")
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
