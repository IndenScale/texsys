"""Local TypeScript geometry and React/SVG bridge with shared export inputs."""

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from texsys.evidence import canonical_digest
from texsys_diagram import digest
from texsys_diagram.elk import BackendUnavailable, OPTIONS, runtime_root, verified_backend

SOURCES = (
  "types.ts",
  "symbols.ts",
  "graphics.tsx",
  "viewer.tsx",
  "simulation.tsx",
  "analysis.ts",
  "locale.ts",
  "server.tsx",
  "style.css",
  "worker.mjs",
  "graphics-lock.json",
)
REQUIRED = {"react", "react-dom", "scheduler"}


def _stage_dependencies(root: Path, work: Path, lock: dict) -> None:
  """校验整个分发包及其实际文件集。只会执行本次读取的字节。"""
  if lock["schema_version"] != 1 or set(lock["packages"]) != REQUIRED:
    raise BackendUnavailable("Incomplete graphics package pins.")
  for name, pin in lock["packages"].items():
    package = root / "node_modules" / name
    if package.resolve() != package or not package.is_dir():
      raise BackendUnavailable(f"Missing or linked graphics dependency: {name}.")
    files = {}
    for file in package.rglob("*"):
      if file.is_symlink() or file.resolve() != file:
        raise BackendUnavailable(f"Linked graphics dependency member: {name}.")
      if file.is_dir():
        continue
      if not file.is_file():
        raise BackendUnavailable(f"Invalid graphics dependency member: {name}.")
      files[file.relative_to(package).as_posix()] = file.read_bytes()
    meta = json.loads(files["package.json"])
    if meta["name"] != name or meta["version"] != pin["version"]:
      raise BackendUnavailable(f"Graphics dependency version mismatch: {name}.")
    checks = {filename: hashlib.sha256(data).hexdigest() for filename, data in files.items()}
    if pin["file_count"] != len(files) or canonical_digest(checks) != pin["digest"]:
      raise BackendUnavailable(f"Graphics dependency digest mismatch: {name}.")
    for filename, data in files.items():
      output = work / "node_modules" / name / filename
      output.parent.mkdir(parents=True, exist_ok=True)
      output.write_bytes(data)


def _stage(work: Path) -> dict:
  root = runtime_root(Path(__file__), "hvac")
  path, content, backend = verified_backend()
  if path.parent.parent != root:
    raise BackendUnavailable("ELK and HVAC packages belong to different workspaces.")
  try:
    (work / "assets").mkdir()
    for name in SOURCES:
      source = Path(__file__).resolve().parent / "assets" / name
      if not source.is_file() or source.resolve() != source:
        raise BackendUnavailable(f"Missing or linked graphics source: {name}.")
      (work / "assets" / name).write_bytes(source.read_bytes())
    pins = json.loads((work / "assets/graphics-lock.json").read_bytes())
    _stage_dependencies(root, work, pins)
    (work / "elk.bundled.js").write_bytes(content)
    (work / "package.json").write_text('{"private":true}')
  except (FileNotFoundError, KeyError, TypeError, json.JSONDecodeError, UnicodeError) as exc:
    raise BackendUnavailable("Incomplete graphics inputs.") from exc
  return {"version": backend["version"], "bundle_digest": backend["bundle_digest"], "packages": pins["packages"]}


def _invoke(operation: str, document: dict, results=None) -> dict:
  runtime = shutil.which("bun")
  if not runtime:
    raise BackendUnavailable("Bun is required for engineering graphics.")
  payload = {
    "schema_version": 1,
    "operation": operation,
    "document": document,
    "layout_options": {**OPTIONS, "elk.layered.spacing.nodeNodeBetweenLayers": "110", "elk.spacing.nodeNode": "65"},
    "results": results,
  }
  try:
    with TemporaryDirectory() as folder:
      work = Path(folder).resolve()
      backend = _stage(work)
      result = subprocess.run(
        [
          str(Path(runtime).resolve()),
          "--bun",
          "--no-install",
          "--no-env-file",
          str(work / "assets/worker.mjs"),
          str(work),
          str(work / "elk.bundled.js"),
        ],
        cwd=work,
        env={"HOME": str(work), "TMPDIR": str(work), "PATH": str(Path(runtime).parent)},
        input=json.dumps(payload, ensure_ascii=False, allow_nan=False),
        text=True,
        capture_output=True,
        timeout=90,
        check=False,
      )
  except subprocess.TimeoutExpired as error:
    raise BackendUnavailable("Engineering graphics worker timed out.") from error
  if result.returncode:
    raise ValueError(f"Engineering graphics worker failed: {result.stderr[-2000:]}")
  response = json.loads(result.stdout)
  if response.get("schema_version") != 1:
    raise ValueError("Invalid engineering graphics worker response.")
  response["verified_backend"] = backend
  return response


def prepare_layout(document: dict) -> dict:
  response = _invoke("prepare", document)
  document.clear()
  document.update(response["document"])
  for item in document["nodes"]:
    item["symbol"]["symbol_digest"] = digest(item["symbol"]["actual"])
    item["symbol"]["catalog_digest"] = response["metadata"]["source_digest"]
  document["render_backend"] = "react-svg/1"
  return {
    "engine": "elkjs",
    **response["verified_backend"],
    "graphics": response["metadata"],
    "protocol": 1,
    "options": {**OPTIONS, "elk.layered.spacing.nodeNodeBetweenLayers": "110", "elk.spacing.nodeNode": "65"},
  }


def render(document: dict, results=None) -> dict:
  response = _invoke("render", document, results)
  if document.get("backend", {}).get("graphics") != response["metadata"]:
    raise ValueError("Graphics sources changed after layout; rebuild the drawing before rendering.")
  return {key: response[key] for key in ("svg", "html")}
