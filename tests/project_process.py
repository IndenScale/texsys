"""Read real project results after executing outside pytest's host imports."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace

from texsys.dependencies import lock_project
from texsys.project_operations import get_worker_pool, run_project_operation


def _run_operation(root: Path, action: str, options: dict | None = None) -> dict:
  if os.environ.get("TEXSYS_PERSISTENT_WORKER", "1") == "0":
    return run_project_operation(root, action, options)
  return get_worker_pool().run(root, action, options)


def build_project(root, **options):
  root = Path(root).resolve()
  result = _run_operation(root, "build", options)
  report = Path(result.pop("report"))
  document = json.loads(report.read_text())
  artifacts = {root / item["path"] for item in document["artifacts"]}
  diagnostics = "\n".join(
    f"{target['id']}: {json.dumps(item, ensure_ascii=False, sort_keys=True)}"
    for target in [{"id": "build", "diagnostics": document["diagnostics"]}, *document["targets"]]
    for item in target["diagnostics"]
  )
  return SimpleNamespace(**result, report=report, items=tuple(sorted(artifacts)), diagnostics=diagnostics)


def check_project(root):
  return SimpleNamespace(**_run_operation(Path(root), "check"))


def _clone_tree(src: Path, dst: Path) -> None:
  """Copy a directory tree, using copy-on-write reflinks when supported."""
  if sys.platform == "darwin":
    if subprocess.run(["cp", "-c", "-R", str(src), str(dst)], check=False, capture_output=True).returncode == 0:
      return
  elif sys.platform.startswith("linux"):
    if subprocess.run(["cp", "--reflink=auto", "-a", str(src), str(dst)], check=False, capture_output=True).returncode == 0:
      return
  shutil.copytree(src, dst)


def checkout_cached_example(
  tmp_path: Path,
  example_dir: Path,
  repo_root: Path,
  name: str,
  *,
  warm_targets: tuple[str, ...] = (),
  ignore: tuple[str, ...] = ("build", ".texsys-write.lock"),
) -> Path:
  """Checkout an example project pre-populated with a session-local build/.cache.

  Within a single pytest (or pytest-xdist) run, the clean example is built once
  into a session-scoped seed directory and stripped down to ``build/.cache`` so
  each test starts with no published build outputs while reusing unchanged target
  caches.
  """
  example_dir = Path(example_dir).resolve()
  repo_root = Path(repo_root).resolve()
  run_uid = os.environ.get("PYTEST_XDIST_TESTRUNUID") or f"pid-{os.getpid()}"
  key_src = json.dumps([str(example_dir), str(repo_root), list(warm_targets)], sort_keys=True)
  digest = hashlib.sha256(key_src.encode("utf-8")).hexdigest()[:16]
  seed_parent = Path(tempfile.gettempdir()) / f"texsys-pytest-seed-{run_uid}"
  seed_parent.mkdir(parents=True, exist_ok=True)
  seed_dir = seed_parent / f"{name}-{digest}"
  ready_marker = seed_parent / f"{name}-{digest}.ready"
  lock_file = seed_parent / f"{name}-{digest}.lock"

  if not ready_marker.exists():
    with lock_file.open("w") as handle:
      try:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
      except ImportError:
        pass
      if not ready_marker.exists():
        staging = seed_parent / f".staging-{name}-{digest}-{os.getpid()}"
        if staging.exists():
          shutil.rmtree(staging)
        shutil.copytree(example_dir, staging, ignore=shutil.ignore_patterns(*ignore))
        manifest = staging / "texsys.toml"
        manifest.write_text(
          manifest.read_text(encoding="utf-8").replace("../../packages/", f"{repo_root.as_posix()}/packages/"),
          encoding="utf-8",
        )
        lock_project(staging)
        build_project(staging, targets=list(warm_targets))
        build_dir = staging / "build"
        if build_dir.is_dir():
          for entry in list(build_dir.iterdir()):
            if entry.name == ".cache":
              continue
            if entry.is_dir() and not entry.is_symlink():
              shutil.rmtree(entry)
            else:
              entry.unlink()
        if seed_dir.exists():
          shutil.rmtree(seed_dir)
        staging.rename(seed_dir)
        ready_marker.write_text("ok", encoding="utf-8")

  dest = Path(tmp_path) / name
  _clone_tree(seed_dir, dest)
  lock_project(dest)
  return dest
