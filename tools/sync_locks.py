"""Batch-verify or refresh texsys.lock files across workspace examples, packages, and Harbor tasks."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile

import tomlkit

from texsys.dependencies import LOCK_NAME, lock_project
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


def _compute_harbor_digests(task_dir: Path) -> tuple[str, dict[str, str]]:
  """Resolve current locked digests for a Harbor task without altering its /opt/texsys paths."""
  ws_src = task_dir / "environment" / "workspace"
  local_pkgs = (REPO_ROOT / "packages").resolve().as_posix() + "/"
  with tempfile.TemporaryDirectory(prefix=f"sync-harbor-{task_dir.name}-") as tmp:
    ws_tmp = Path(tmp) / "workspace"
    shutil.copytree(ws_src, ws_tmp, ignore=shutil.ignore_patterns("build", ".texsys", "__pycache__"))
    for filename in ("texsys.toml", "texsys.lock"):
      target = ws_tmp / filename
      if target.is_file():
        target.write_text(
          target.read_text(encoding="utf-8").replace("/opt/texsys/packages/", local_pkgs),
          encoding="utf-8",
        )
    locked = lock_project(ws_tmp)
    parsed = tomlkit.parse(locked.text)
    return str(parsed.get("manifest_digest", "")), {pkg.name: pkg.digest for pkg in locked.packages}


def _process_harbor_task(task_dir: Path, *, write: bool) -> tuple[Path, str | None]:
  try:
    manifest_digest, digests = _compute_harbor_digests(task_dir)
    lock_path = task_dir / "environment" / "workspace" / LOCK_NAME
    spec_path = task_dir / "tests" / "grader_spec.json"

    lock_doc = tomlkit.parse(lock_path.read_text(encoding="utf-8"))
    spec_doc = json.loads(spec_path.read_text(encoding="utf-8"))

    if not write:
      if str(lock_doc.get("manifest_digest", "")) != manifest_digest:
        return task_dir, "Harbor texsys.lock manifest_digest is out of date."
      for entry in lock_doc.get("packages", []):
        name = str(entry.get("name", ""))
        if name in digests and str(entry.get("digest", "")) != digests[name]:
          return task_dir, f"Harbor texsys.lock digest mismatch for {name}."
      expected_locked = (spec_doc.get("expected_manifest") or {}).get("locked_packages") or {}
      for name, expected in expected_locked.items():
        if name in digests and expected != "*" and expected != digests[name]:
          return task_dir, f"Harbor grader_spec.json locked_packages mismatch for {name}."
      init_hashes = spec_doc.get("initial_file_hashes") or {}
      if init_hashes.get(LOCK_NAME) != _sha256_file(lock_path):
        return task_dir, "Harbor grader_spec.json initial_file_hashes['texsys.lock'] is out of date."
      return task_dir, None

    lock_doc["manifest_digest"] = manifest_digest
    for entry in lock_doc.get("packages", []):
      name = str(entry.get("name", ""))
      if name in digests:
        entry["digest"] = digests[name]
    lock_path.write_text(tomlkit.dumps(lock_doc), encoding="utf-8")

    expected_manifest = spec_doc.setdefault("expected_manifest", {})
    expected_locked = expected_manifest.setdefault("locked_packages", {})
    for name in list(expected_locked):
      if name in digests and expected_locked[name] != "*":
        expected_locked[name] = digests[name]
    init_hashes = spec_doc.setdefault("initial_file_hashes", {})
    if LOCK_NAME in init_hashes:
      init_hashes[LOCK_NAME] = _sha256_file(lock_path)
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
