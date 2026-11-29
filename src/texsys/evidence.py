"""Deterministic artifact and evidence helpers."""

import hashlib
import json
import os
from pathlib import Path
import tempfile
from typing import Any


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
  return f"sha256:{hashlib.sha256(path.read_bytes()).hexdigest()}"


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
