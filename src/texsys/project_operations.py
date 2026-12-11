"""Execute project tools in a fresh interpreter, independently of the IDE host."""

import atexit
from collections import OrderedDict
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import selectors
import subprocess
import sys
import threading
import tomllib

from texsys.build_records import BuildBusy
from texsys.project import ProjectError, inspect_project

_MAX_POOLED_WORKERS = 4


def _file_sha256(path: Path) -> str:
  digest = hashlib.sha256()
  with path.open("rb") as handle:
    while chunk := handle.read(65536):
      digest.update(chunk)
  return digest.hexdigest()


def _env_fingerprint() -> str:
  relevant = {
    k: v
    for k, v in os.environ.items()
    if k.startswith("TEXSYS_") or k in {"PATH", "PYTHONDONTWRITEBYTECODE"}
  }
  return hashlib.sha256(json.dumps(relevant, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def _closure_key(root: Path) -> tuple[str, str] | None:
  """Return a process-isolation key matching ADR-0025 locked dependency closures."""
  manifest_path = root / "texsys.toml"
  try:
    manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
  except (OSError, tomllib.TOMLDecodeError):
    return None
  deps = manifest.get("dependencies", {})
  if not isinstance(deps, dict):
    return None
  env_tag = _env_fingerprint()
  if not deps:
    return ("no-deps", env_tag)
  lock_path = root / "texsys.lock"
  try:
    if not lock_path.is_file():
      return None
    lock_digest = _file_sha256(lock_path)
  except OSError:
    return None
  return ("locked", f"{lock_digest}:{env_tag}")


def _loaded_sources_changed() -> bool:
  loaded = getattr(sys, "_texsys_loaded_sources", None)
  if not isinstance(loaded, dict):
    return False
  for raw_path, expected_digest in loaded.items():
    path = Path(raw_path)
    try:
      current = "sha256:" + _file_sha256(path)
    except OSError:
      return True
    if current != expected_digest:
      return True
  return False


class _WorkerHandle:
  def __init__(self, key: tuple[str, str]) -> None:
    self.key = key
    env = {**os.environ, "PYTHONUNBUFFERED": "1"}
    self.proc = subprocess.Popen(
      [sys.executable, "-m", "texsys.project_operations", "--worker"],
      stdin=subprocess.PIPE,
      stdout=subprocess.PIPE,
      stderr=subprocess.DEVNULL,
      text=True,
      encoding="utf-8",
      bufsize=1,
      env=env,
    )

  @property
  def pid(self) -> int:
    return self.proc.pid

  def alive(self) -> bool:
    return self.proc.poll() is None

  def close(self) -> None:
    if self.proc.poll() is not None:
      return
    try:
      if self.proc.stdin:
        self.proc.stdin.close()
      self.proc.wait(timeout=2)
    except Exception:
      self.proc.kill()
      self.proc.wait()

  def request(self, payload: dict, *, timeout: float | None) -> dict:
    assert self.proc.stdin is not None and self.proc.stdout is not None
    self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
    self.proc.stdin.flush()
    if timeout is not None:
      selector = selectors.DefaultSelector()
      try:
        selector.register(self.proc.stdout, selectors.EVENT_READ)
        ready = selector.select(timeout=timeout)
      finally:
        selector.close()
      if not ready:
        raise TimeoutError(f"Worker timed out after {timeout:g}s")
    line = self.proc.stdout.readline()
    if not line:
      raise EOFError("Worker exited unexpectedly")
    return json.loads(line)


class ProjectWorkerPool:
  """LRU pool of persistent workers isolated strictly by locked closure digest (ADR-0025)."""

  def __init__(self, max_workers: int = _MAX_POOLED_WORKERS) -> None:
    self._max_workers = max(1, max_workers)
    self._lock = threading.Lock()
    self._workers: OrderedDict[tuple[str, str], _WorkerHandle] = OrderedDict()

  def worker_pid_for(self, root: Path) -> int | None:
    key = _closure_key(root.expanduser().resolve())
    if key is None:
      return None
    with self._lock:
      handle = self._workers.get(key)
      return handle.pid if handle and handle.alive() else None

  def close_all(self) -> None:
    with self._lock:
      while self._workers:
        _, handle = self._workers.popitem(last=False)
        handle.close()

  def _checkout_unlocked(self, key: tuple[str, str]) -> _WorkerHandle:
    handle = self._workers.get(key)
    if handle is not None:
      if handle.alive():
        self._workers.move_to_end(key)
        return handle
      self._workers.pop(key, None)
      handle.close()
    while len(self._workers) >= self._max_workers:
      _, evicted = self._workers.popitem(last=False)
      evicted.close()
    handle = _WorkerHandle(key)
    self._workers[key] = handle
    return handle

  def _evict_unlocked(self, key: tuple[str, str], handle: _WorkerHandle) -> None:
    if self._workers.get(key) is handle:
      self._workers.pop(key, None)
    handle.close()

  def run(
    self,
    root: Path,
    action: str,
    options: dict | None = None,
    *,
    timeout: float | None = 180,
  ) -> dict:
    root = root.expanduser().resolve()
    if inspect_project(root) is None:
      raise ProjectError("Initialize a project before executing engineering tools.")
    key = _closure_key(root)
    if key is None:
      return _run_oneshot(root, action, options, timeout=timeout)

    request = {"root": str(root), "action": action, "options": options or {}}
    with self._lock:
      for attempt in range(2):
        handle = self._checkout_unlocked(key)
        try:
          envelope = handle.request(request, timeout=timeout)
        except TimeoutError as error:
          self._evict_unlocked(key, handle)
          raise ProjectError(f"Project operation exceeded the {timeout:g} second limit.") from error
        except (EOFError, OSError, ValueError):
          self._evict_unlocked(key, handle)
          if attempt == 0:
            continue
          return _run_oneshot(root, action, options, timeout=timeout)

        if envelope.get("_reload"):
          self._evict_unlocked(key, handle)
          if attempt == 0:
            continue
          return _run_oneshot(root, action, options, timeout=timeout)
        break

    stderr_text = envelope.get("_stderr", "")
    if stderr_text:
      print(stderr_text, end="", file=sys.stderr)
    returncode = int(envelope.get("_returncode", 1))
    response = envelope.get("response")
    if not isinstance(response, dict):
      raise ProjectError("Project worker returned an invalid response; inspect its log.")
    if returncode:
      error_type = BuildBusy if response.get("code") == "build_busy" else ProjectError
      raise error_type(response.get("message", "Project operation failed."))
    return response


_WORKER_POOL = ProjectWorkerPool()
atexit.register(_WORKER_POOL.close_all)


def get_worker_pool() -> ProjectWorkerPool:
  return _WORKER_POOL


def _run_oneshot(
  root: Path, action: str, options: dict | None = None, *, timeout: float | None = 180,
) -> dict:
  request = {"root": str(root), "action": action, "options": options or {}}
  try:
    completed = subprocess.run(
      [sys.executable, "-B", "-m", "texsys.project_operations"],
      input=json.dumps(request), capture_output=True, text=True, check=False,
      env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}, timeout=timeout,
    )
  except subprocess.TimeoutExpired as error:
    raise ProjectError(f"Project operation exceeded the {timeout:g} second limit.") from error
  if completed.stderr:
    print(completed.stderr, end="", file=sys.stderr)
  try:
    response = json.loads(completed.stdout)
  except ValueError as error:
    raise ProjectError("Project worker returned an invalid response; inspect its log.") from error
  if completed.returncode:
    error_type = BuildBusy if response.get("code") == "build_busy" else ProjectError
    raise error_type(response.get("message", "Project operation failed."))
  return response


def run_project_operation(
  root: Path, action: str, options: dict | None = None, *, timeout: float | None = 180,
) -> dict:
  """Invoke one project operation without importing its packages into the caller.

  The subprocess inherits the caller's process group so Studio cancellation also
  stops its engineering operation. This isolates Python module selection; it is
  not an operating-system sandbox or an external dependency installer.
  """
  root = root.expanduser().resolve()
  if inspect_project(root) is None:
    raise ProjectError("Initialize a project before executing engineering tools.")
  if os.environ.get("TEXSYS_PERSISTENT_WORKER") == "1":
    return _WORKER_POOL.run(root, action, options, timeout=timeout)
  return _run_oneshot(root, action, options, timeout=timeout)


def _execute(root: Path, action: str, options: dict) -> dict:
  from texsys.packages import project_packages
  from texsys.formal import check_project
  from texsys.execution import build_project, evaluate_project

  if action == "check":
    if options:
      raise ProjectError("Project check does not accept options.")
    checked = check_project(root).as_dict()
    try:
      runtime = [package._texsys_locked_runtime for package in project_packages(root)]
    except (ImportError, OSError, TypeError, ValueError, ProjectError):
      # check_project has already recorded unavailable project dependencies as
      # diagnostics. Preserve that public check result, without inventing tools.
      runtime = []
    return {**checked, "runtime": runtime}
  packages = project_packages(root)
  runtime = [package._texsys_locked_runtime for package in packages]
  if action == "package-check":
    if set(options) != {"packages"} or not isinstance(options["packages"], list):
      raise ProjectError("Package check requires explicit project package names.")
    names = options["packages"]
    if not names or any(not isinstance(name, str) or not name for name in names):
      raise ProjectError("Package check requires non-empty package names.")
    selected = {package.name: package for package in packages}
    missing = set(names) - selected.keys()
    if missing:
      raise ProjectError("Required project capability is not declared: " + ", ".join(sorted(missing)))
    diagnostics = [item.as_dict() for name in names for item in selected[name].check(root)]
    statuses = {item["status"] for item in diagnostics}
    status = next((value for value in ("error", "fail", "indeterminate") if value in statuses), "pass")
    return {"status": status, "diagnostics": diagnostics, "runtime": runtime}
  if action == "build":
    if set(options) - {"targets", "profile", "scope"}:
      raise ProjectError("Unsupported build options.")
    result = build_project(root, targets=tuple(options.get("targets", ())),
                           profile=options.get("profile"), scope=options.get("scope"))
  elif action == "evaluate":
    if set(options) - {"scenario", "backend"} or not isinstance(options.get("scenario"), str):
      raise ProjectError("Evaluation requires a project-relative scenario.")
    scenario = Path(options["scenario"])
    if scenario.is_absolute() or ".." in scenario.parts:
      raise ProjectError("Scenario must be inside the project.")
    result = evaluate_project(root, scenario, options.get("backend", "scipy"))
  else:
    raise ProjectError(f"Unsupported project operation: {action}")
  return {"status": result.status, "report": str(result.report), "runtime": runtime}


def _worker_loop() -> int:
  for raw_line in sys.stdin:
    line = raw_line.strip()
    if not line:
      continue
    if _loaded_sources_changed():
      print(json.dumps({"_reload": True}), flush=True)
      return 0
    buf = io.StringIO()
    try:
      request = json.loads(line)
      if not isinstance(request, dict) or not isinstance(request.get("options"), dict):
        raise ProjectError("Invalid project operation request.")
      root = Path(request["root"]).expanduser().resolve()
      with redirect_stdout(buf), redirect_stderr(buf):
        response = _execute(root, request["action"], request["options"])
      envelope = {"_returncode": 0, "_stderr": buf.getvalue(), "response": response}
    except BuildBusy as error:
      envelope = {
        "_returncode": 1,
        "_stderr": buf.getvalue(),
        "response": {"status": "error", "code": "build_busy", "message": str(error)},
      }
    except Exception as error:
      envelope = {
        "_returncode": 1,
        "_stderr": buf.getvalue(),
        "response": {"status": "error", "message": str(error)},
      }
    print(json.dumps(envelope, ensure_ascii=False), flush=True)
  return 0


def main() -> int:
  if "--worker" in sys.argv[1:]:
    return _worker_loop()
  try:
    request = json.load(sys.stdin)
    if not isinstance(request, dict) or not isinstance(request.get("options"), dict):
      raise ProjectError("Invalid project operation request.")
    root = Path(request["root"]).expanduser().resolve()
    with redirect_stdout(sys.stderr):
      response = _execute(root, request["action"], request["options"])
    print(json.dumps(response, ensure_ascii=False))
    return 0
  except BuildBusy as error:
    print(json.dumps({"status": "error", "code": "build_busy", "message": str(error)}))
    return 1
  except Exception as error:
    print(json.dumps({"status": "error", "message": str(error)}, ensure_ascii=False))
    return 1


if __name__ == "__main__":
  raise SystemExit(main())
