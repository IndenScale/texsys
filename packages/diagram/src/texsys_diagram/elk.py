"""Versioned local ELK worker adapter; never downloads at build time."""

import json
import hashlib
from pathlib import Path


OPTIONS = {
  "elk.algorithm": "layered",
  "elk.direction": "RIGHT",
  "elk.edgeRouting": "ORTHOGONAL",
  "elk.randomSeed": "1",
  "elk.spacing.nodeNode": "90",
  "elk.layered.spacing.nodeNodeBetweenLayers": "150",
  "elk.spacing.edgeNode": "35",
  "elk.spacing.edgeEdge": "25",
  "elk.padding": "[top=40,left=40,bottom=40,right=40]",
  "elk.layered.considerModelOrder.strategy": "NODES_AND_EDGES",
}


class BackendUnavailable(ValueError):
  pass


def runtime_root(module: Path, package: str) -> Path:
  """只由已锁定的源码包定位工作区，不按工作目录或宿主搜索。"""
  file = module.resolve()
  if len(file.parents) < 5:
    raise BackendUnavailable(f"Cannot locate {package} workspace.")
  root = file.parents[4]
  if file.parent != root / "packages" / package / "src" / ("texsys_" + package):
    raise BackendUnavailable(f"Unsupported graphics package layout: {package}.")
  lock = root / "bun.lock"
  if not lock.is_file() or lock.resolve() != lock:
    raise BackendUnavailable("Missing or linked workspace bun.lock.")
  return root


def verified_backend() -> tuple[Path, bytes, dict]:
  """返回已验字节，调用方在隔离目录中消费同一份内容。"""
  base = runtime_root(Path(__file__), "diagram") / "node_modules" / "elkjs"
  try:
    lock = json.loads(Path(__file__).with_name("backend-lock.json").read_bytes())
    metadata, bundle = base / "package.json", base / "lib/elk.bundled.js"
    if any(not p.is_file() or p.resolve() != p for p in (metadata, bundle)):
      raise BackendUnavailable("Missing or linked workspace ELK backend.")
    version = json.loads(metadata.read_bytes())
    if version["name"] != "elkjs" or version["version"] != lock["version"]:
      raise BackendUnavailable("ELK version mismatch.")
    payload = bundle.read_bytes()
    if "sha256:" + hashlib.sha256(payload).hexdigest() != lock["bundle_digest"]:
      raise BackendUnavailable("ELK bundle digest mismatch.")
    return base, payload, lock
  except (OSError, KeyError, TypeError, json.JSONDecodeError, UnicodeError) as exc:
    raise BackendUnavailable("ELK unavailable or malformed.") from exc


def resolve_backend() -> Path:
  return verified_backend()[0]
