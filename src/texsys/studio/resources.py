"""Project resource boundaries and document version tokens shared with domain previews."""

import hashlib
from pathlib import Path

from texsys.project import ProjectError

MAX_PREVIEW_BYTES = 1024 * 1024


def private_output(file: Path, output: Path) -> bool:
  if not file.is_relative_to(output):
    return False
  parts = file.relative_to(output).parts
  return bool(parts) and (parts[0].casefold() in {"runs", "dependencies", "studio"}
                          or any(part.startswith(".") for part in parts))


def resource_path(root: Path, relative: str, build: str, *, missing=False, denied=None) -> Path:
  if not isinstance(relative, str) or not relative or "\0" in relative:
    raise ProjectError("请输入项目内的相对路径。")
  path = Path(relative)
  if path.is_absolute() or ".." in path.parts or not path.parts or any(part.casefold() in {".git", ".hg", ".svn"} for part in path.parts):
    raise ProjectError("File must be inside the project source workspace.")
  root = root.resolve()
  candidate = root / path
  # Reject aliases even when their target happens to stay inside the workspace.
  if any((root.joinpath(*path.parts[:i])).is_symlink() for i in range(1, len(path.parts) + 1)):
    raise ProjectError("不允许通过符号链接访问项目文件。")
  candidate = candidate.resolve()
  output = (root / build).resolve()
  if (candidate == root or not candidate.is_relative_to(root)
      or candidate == output
      or private_output(candidate, output)
      or (denied is not None and denied(candidate))
      or (not missing and not candidate.exists())):
    raise ProjectError("Project file not found.")
  return candidate


def version(content: bytes) -> str:
  return "sha256:" + hashlib.sha256(content).hexdigest()


def file_version(file: Path) -> str:
  stat = file.stat()
  if stat.st_size > MAX_PREVIEW_BYTES:
    return stat_version(stat)
  return version(file.read_bytes())


def stat_version(stat) -> str:
  return "stat:" + hashlib.sha256(repr((stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)).encode()).hexdigest()
