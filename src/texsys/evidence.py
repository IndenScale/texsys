"""Deterministic artifact and evidence helpers."""

from functools import lru_cache
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
from typing import Any


def finite_scalar(value: Any) -> bool:
  """Numerical gates never accept implicit booleans, strings, NaN or infinity."""
  return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def invalid_mesh_field(record: dict, *, residuals: tuple[str, ...], quantities: tuple[str, ...]) -> str | None:
  """Check completeness first. A max over the remaining entries cannot detect an omitted equation."""
  if type(record.get("mesh_elements")) is not int or record["mesh_elements"] <= 0:
    return "mesh_elements"
  data = record.get("relative_residuals")
  if not isinstance(data, dict):
    return "relative_residuals"
  for name in dict.fromkeys((*residuals, *data)):
    if not finite_scalar(data.get(name)) or data[name] < 0:
      return f"relative_residuals.{name}"
  return next((name for name in quantities if not finite_scalar(record.get(name))), None)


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


def file_stamp(info: os.stat_result) -> tuple[int, ...]:
  return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@lru_cache(maxsize=4096)
def _file_digest(path: Path, stamp: tuple[int, ...]) -> str:
  with path.open("rb") as stream:
    digest = hashlib.file_digest(stream, "sha256")
    if file_stamp(os.fstat(stream.fileno())) != stamp:
      raise OSError(f"File changed while computing digest: {path}")
  return "sha256:" + digest.hexdigest()


def file_digest(path: Path) -> str:
  path = path.absolute()
  return _file_digest(path, file_stamp(path.stat()))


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
