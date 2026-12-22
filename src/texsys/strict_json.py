"""Data-only JSON for engineering evidence. Reject ambiguous fields and non-finite numbers."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
  result = {}
  for key, value in pairs:
    if key in result:
      raise ValueError(f"Duplicate JSON field: {key!r}")
    result[key] = value
  return result


def _finite(text: str) -> float:
  value = float(text)
  if not math.isfinite(value):
    raise ValueError(f"Non-finite JSON number: {text!r}")
  return value


def loads(text: str) -> Any:
  try:
    doc = json.loads(text, object_pairs_hook=_unique, parse_float=_finite, parse_constant=_finite)
    # An unpaired UTF-16 surrogate is legal to the stdlib parser but cannot enter UTF-8 evidence.
    json.dumps(doc, ensure_ascii=False, allow_nan=False).encode("utf-8")
    return doc
  except RecursionError as exc:
    raise ValueError("JSON nesting exceeds the supported depth.") from exc


def load(path: Path, *, max_bytes: int = 16 * 1024 * 1024) -> Any:
  if path.is_symlink() or not path.is_file():
    raise ValueError(f"Expected a regular file: {path.name}")
  with path.open("rb") as stream:
    data = stream.read(max_bytes + 1)
  if len(data) > max_bytes:
    raise ValueError(f"{path.name} exceeds {max_bytes} bytes.")
  return loads(data.decode("utf-8"))
