"""Reveal project files in Finder from the local Mac or its development container."""

import json
from pathlib import Path
import subprocess
import sys
import time
import uuid

from texsys.project import ProjectError

from .files import workspace_path

CONTAINER_ROOT = Path("/workspace/texsys")
BRIDGE = CONTAINER_ROOT / "build/.studio-finder"


def host_project_path(root: Path) -> str | None:
  if sys.platform == "darwin":
    return str(root)
  if not root.is_relative_to(CONTAINER_ROOT):
    return None
  try:
    state = BRIDGE / "host.json"
    if time.time() - state.stat().st_mtime > 5:
      return None
    host_root = Path(json.loads(state.read_text()))
    return str(host_root / root.relative_to(CONTAINER_ROOT)) if host_root.is_absolute() else None
  except (OSError, ValueError, TypeError):
    return None


def reveal_project_file(root: Path, relative: str, build: str) -> dict:
  file = workspace_path(root, relative, build)
  if not file.is_file():
    raise ProjectError("Project file not found.")
  if sys.platform == "darwin":
    result = subprocess.run(["/usr/bin/open", "-R", str(file)], timeout=5, capture_output=True, check=False)
    if result.returncode:
      raise ProjectError("Finder could not reveal this file.")
    return {"ok": True}
  if not host_project_path(root):
    raise ProjectError("Finder is unavailable in this workspace.")
  pending = BRIDGE / (uuid.uuid4().hex + ".tmp")
  request = pending.with_suffix(".request")
  response = pending.with_suffix(".response")
  try:
    pending.write_text(json.dumps(file.relative_to(CONTAINER_ROOT).as_posix()))
    pending.replace(request)
    for _ in range(60):
      try:
        if response.read_text() == "ok":
          return {"ok": True}
        raise ProjectError("Finder could not reveal this file.")
      except FileNotFoundError:
        time.sleep(0.1)
    raise ProjectError("Finder did not respond.")
  finally:
    for path in (pending, request, response):
      path.unlink(missing_ok=True)
