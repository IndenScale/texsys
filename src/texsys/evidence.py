"""Deterministic artifact and evidence helpers."""

from collections import OrderedDict
import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading
from typing import Any

_DIGEST_CACHE_MAX = 4096
_DIGEST_CACHE_LOCK = threading.Lock()
_DIGEST_CACHE: OrderedDict[tuple[str, int, int, int, int], str] = OrderedDict()


def _json_digest(value: Any, *, compact: bool, allow_nan: bool) -> str:
  options = {"separators": (",", ":")} if compact else {}
  content = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=allow_nan, **options)
  return "sha256:" + hashlib.sha256(content.encode("utf-8")).hexdigest()


def canonical_digest(value: Any) -> str:
  """Historical v1 content identity; retain its spaced JSON bytes for cached records."""
  return _json_digest(value, compact=False, allow_nan=False)


def canonical_json_digest(value: Any, *, version: int = 2, compact: bool = True) -> str:
  """Versioned canonical JSON digest; v2 defaults to compact, finite JSON bytes."""
  if version != 2:
    raise ValueError(f"Unsupported canonical JSON digest version: {version!r}")
  return _json_digest(value, compact=compact, allow_nan=False)


def legacy_bom_digest(value: Any) -> str:
  """Historical BOM v1 bytes: compact JSON that still permits NaN and infinity."""
  return _json_digest(value, compact=True, allow_nan=True)


def file_digest(path: Path) -> str:
  resolved = path.resolve()
  stat = resolved.stat()
  key = (str(resolved), stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)
  with _DIGEST_CACHE_LOCK:
    cached = _DIGEST_CACHE.get(key)
    if cached is not None:
      _DIGEST_CACHE.move_to_end(key)
      return cached
  digest = f"sha256:{hashlib.sha256(resolved.read_bytes()).hexdigest()}"
  with _DIGEST_CACHE_LOCK:
    _DIGEST_CACHE[key] = digest
    _DIGEST_CACHE.move_to_end(key)
    while len(_DIGEST_CACHE) > _DIGEST_CACHE_MAX:
      _DIGEST_CACHE.popitem(last=False)
  return digest


def write_json(path: Path, value: Any) -> None:
  content = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
  path.parent.mkdir(parents=True, exist_ok=True)
  descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
  temporary = Path(temporary_name)
  try:
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
      stream.write(content)
    os.replace(temporary, path)
  finally:
    temporary.unlink(missing_ok=True)
