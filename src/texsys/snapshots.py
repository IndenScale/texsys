"""Authoritative project input enumeration shared by build, Studio and judge."""

from dataclasses import dataclass
import os
from pathlib import Path

from texsys.evidence import canonical_digest, file_digest
from texsys.project import ProjectError, inspect_project


@dataclass(frozen=True)
class InputPolicy:
  allow_internal_symlinks: bool = False


STRICT_INPUTS = InputPolicy()
STUDIO_INPUTS = InputPolicy(allow_internal_symlinks=True)


def build_input_paths(root: Path, source: str, assets: str, policy: InputPolicy = STRICT_INPUTS):
  root = root.resolve()
  for name in ("texsys.toml", "texsys.lock"):
    path = root / name
    if path.is_file():
      if path.is_symlink() and not policy.allow_internal_symlinks:
        raise ProjectError(f"Build inputs cannot use symlinks: {name}")
      _check_input(root, path, policy)
      yield path
  for directory in (source, assets):
    paths = []
    for parent, directories, names in os.walk(root / directory, followlinks=False):
      current = Path(parent)
      _check_input(root, current, policy)
      directories[:] = sorted(name for name in directories if name != ".git")
      for name in names:
        path = current / name
        if name == ".gitkeep":
          continue
        _check_input(root, path, policy)
        if path.is_file():
          paths.append(path)
    yield from sorted(paths, key=lambda path: path.relative_to(root).as_posix())


def _check_input(root: Path, path: Path, policy: InputPolicy) -> None:
  if path.is_symlink() and not policy.allow_internal_symlinks:
    raise ProjectError(f"Build inputs cannot use symlinks: {path.relative_to(root)}")
  if not path.resolve().is_relative_to(root):
    raise ProjectError("Studio inputs must remain inside the project." if policy.allow_internal_symlinks
                       else "Build inputs must remain inside the project.")


def input_records(root: Path, source: str, assets: str,
                  policy: InputPolicy = STRICT_INPUTS) -> list[dict[str, str]]:
  return [{"path": path.relative_to(root.resolve()).as_posix(), "digest": file_digest(path)}
          for path in build_input_paths(root, source, assets, policy)]


def studio_input_records(root: Path) -> list[dict[str, str]]:
  project = inspect_project(root)
  if project is None:
    raise ProjectError("Initialize a texsys project before opening Studio.")
  return sorted(input_records(root, project.source, project.assets, STUDIO_INPUTS),
                key=lambda item: item["path"])


def summarize_studio_inputs(root: Path, previous: dict[Path, tuple[tuple, str]]) -> tuple[str, dict]:
  root = root.resolve()
  project = inspect_project(root)
  if project is None:
    raise ProjectError("Initialize a texsys project before opening Studio.")
  updated: dict[Path, tuple[tuple, str]] = {}
  records = []
  for path in build_input_paths(root, project.source, project.assets, STUDIO_INPUTS):
    try:
      info = path.stat()
      stamp = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
      entry = previous.get(path)
      digest = entry[1] if entry and entry[0] == stamp else file_digest(path)
    except FileNotFoundError:
      continue
    updated[path] = stamp, digest
    records.append({"path": path.relative_to(root).as_posix(), "digest": digest})
  records.sort(key=lambda item: item["path"])
  return canonical_digest(records), updated
