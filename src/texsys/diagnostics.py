"""Unified dual-anchored engineering diagnostics across Tier 1/2/3 checks.

Every diagnostic carries both:
- Source location (file + line/column span + optional JSON Pointer) for editors / LSP
- Model anchor (entity_id / object_path / USD prim_path) for 2D/3D views and agents
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
import tomllib
from typing import Any

from texsys.evidence import write_json
from texsys.formal import (
  Diagnostic as FormalDiagnostic,
  DuplicateKeyError,
  _check_schema,
  _load_json,
  check_sdl_sources,
)
from texsys.layouts import check_layouts
from texsys.packages import project_packages
from texsys.project import ProjectError, inspect_project
from texsys.sdl_catalog import read_sdl_catalog

DIAGNOSTICS_SCHEMA_VERSION = 1

_LSP_SEVERITY = {
  "error": 1,
  "warning": 2,
  "info": 3,
  "hint": 4,
}


@dataclass(frozen=True)
class SourceSpan:
  """1-based inclusive start / exclusive end source span."""

  line: int
  column: int
  end_line: int
  end_column: int
  json_pointer: str | None = None

  def as_dict(self) -> dict[str, Any]:
    data: dict[str, Any] = {
      "line": self.line,
      "column": self.column,
      "end_line": self.end_line,
      "end_column": self.end_column,
    }
    if self.json_pointer:
      data["json_pointer"] = self.json_pointer
    return data

  def to_lsp_range(self) -> dict[str, Any]:
    start_line = max(0, self.line - 1)
    start_char = max(0, self.column - 1)
    end_line = max(start_line, self.end_line - 1)
    end_char = max(start_char + 1 if end_line == start_line else 0, self.end_column - 1)
    return {
      "start": {"line": start_line, "character": start_char},
      "end": {"line": end_line, "character": end_char},
    }


@dataclass(frozen=True)
class EntityAnchor:
  """Model-level anchor for 2D layouts, 3D OpenUSD scenes and engineering agents."""

  entity_id: str | None = None
  object_path: str | None = None
  prim_path: str | None = None

  def as_dict(self) -> dict[str, Any]:
    data: dict[str, Any] = {}
    if self.entity_id:
      data["entity_id"] = self.entity_id
    if self.object_path:
      data["object_path"] = self.object_path
    if self.prim_path:
      data["prim_path"] = self.prim_path
    return data


@dataclass(frozen=True)
class RelatedLocation:
  """Secondary cross-file location (e.g. schematic budget <-> spatial routing segment)."""

  file: str
  span: SourceSpan
  message: str

  def as_dict(self) -> dict[str, Any]:
    return {
      "file": self.file,
      "span": self.span.as_dict(),
      "message": self.message,
    }


@dataclass(frozen=True)
class EngineeringDiagnostic:
  """Canonical dual-anchored diagnostic shared by CLI, CI, Agents, Studio and LSP."""

  rule_id: str
  tier: str  # "tier1" | "tier2" | "tier3"
  severity: str  # "error" | "warning" | "info" | "hint"
  status: str  # "fail" | "error" | "indeterminate" | "warning" | "pass"
  file: str
  message: str
  source: str = "texsys"
  span: SourceSpan | None = None
  anchor: EntityAnchor | None = None
  standard_clause: str | None = None
  category: str | None = None
  evidence_ref: str | None = None
  suggested_fix: str | None = None
  related: tuple[RelatedLocation, ...] = ()

  def as_dict(self) -> dict[str, Any]:
    data: dict[str, Any] = {
      "rule_id": self.rule_id,
      "tier": self.tier,
      "severity": self.severity,
      "status": self.status,
      "file": self.file,
      "message": self.message,
      "source": self.source,
    }
    if self.span is not None:
      data["span"] = self.span.as_dict()
    if self.anchor is not None:
      anchor_dict = self.anchor.as_dict()
      if anchor_dict:
        data["anchor"] = anchor_dict
    if self.standard_clause:
      data["standard_clause"] = self.standard_clause
    if self.category:
      data["category"] = self.category
    if self.evidence_ref:
      data["evidence_ref"] = self.evidence_ref
    if self.suggested_fix:
      data["suggested_fix"] = self.suggested_fix
    if self.related:
      data["related"] = [item.as_dict() for item in self.related]
    return data

  def to_lsp_diagnostic(self, *, uri_resolver: Any = None) -> dict[str, Any]:
    span = self.span or SourceSpan(1, 1, 1, 2)
    extra: dict[str, Any] = {
      "rule_id": self.rule_id,
      "tier": self.tier,
      "status": self.status,
    }
    if self.anchor is not None:
      extra.update(self.anchor.as_dict())
    if self.standard_clause:
      extra["standard_clause"] = self.standard_clause
    if self.category:
      extra["category"] = self.category
    if self.evidence_ref:
      extra["evidence_ref"] = self.evidence_ref
    if self.suggested_fix:
      extra["suggested_fix"] = self.suggested_fix
    message = self.message
    if self.suggested_fix and self.suggested_fix not in message:
      message = f"{message}\n建议修复：{self.suggested_fix}"
    diag_dict: dict[str, Any] = {
      "range": span.to_lsp_range(),
      "severity": _LSP_SEVERITY.get(self.severity, 1),
      "code": self.rule_id,
      "source": self.source,
      "message": message,
      "data": extra,
    }
    if self.related:
      related_info = []
      for item in self.related:
        uri = uri_resolver(item.file) if callable(uri_resolver) else item.file
        related_info.append(
          {
            "location": {
              "uri": uri,
              "range": item.span.to_lsp_range(),
            },
            "message": item.message,
          }
        )
      diag_dict["relatedInformation"] = related_info
    return diag_dict


def _line_offsets(text: str) -> list[int]:
  offsets = [0]
  idx = 0
  while True:
    nl = text.find("\n", idx)
    if nl < 0:
      break
    offsets.append(nl + 1)
    idx = nl + 1
  return offsets


def offset_to_line_col(offsets: list[int], pos: int) -> tuple[int, int]:
  """Convert a 0-based character offset to 1-based (line, column)."""
  lo, hi = 0, len(offsets) - 1
  while lo < hi:
    mid = (lo + hi + 1) // 2
    if offsets[mid] <= pos:
      lo = mid
    else:
      hi = mid - 1
  return lo + 1, (pos - offsets[lo]) + 1


def _escape_pointer_token(token: str) -> str:
  return token.replace("~", "~0").replace("/", "~1")


class JsonSourceIndex:
  """Exact source-span index for JSON documents (dotted paths, JSON Pointers and entity IDs)."""

  def __init__(self, text: str) -> None:
    self.text = text
    self.offsets = _line_offsets(text)
    self.by_dotted: dict[str, SourceSpan] = {}
    self.by_pointer: dict[str, SourceSpan] = {}
    self.by_key_dotted: dict[str, SourceSpan] = {}
    self.by_entity_id: dict[str, SourceSpan] = {}
    self._n = len(text)
    self._i = 0
    try:
      self._skip_ws()
      if self._i < self._n:
        self._parse_value("", "")
    except ValueError:
      pass

  def _span(self, start: int, end: int, pointer: str) -> SourceSpan:
    sl, sc = offset_to_line_col(self.offsets, start)
    el, ec = offset_to_line_col(self.offsets, max(start + 1, end))
    return SourceSpan(sl, sc, el, ec, pointer or "/")

  def _skip_ws(self) -> None:
    text, n, i = self.text, self._n, self._i
    while i < n and text[i] in " \t\r\n":
      i += 1
    self._i = i

  def _parse_string(self) -> tuple[str, int, int]:
    text, n, i = self.text, self._n, self._i
    if i >= n or text[i] != '"':
      raise ValueError("Expected string")
    start = i
    i += 1
    chars: list[str] = []
    while i < n:
      ch = text[i]
      if ch == '"':
        i += 1
        self._i = i
        return "".join(chars), start, i
      if ch == "\\":
        i += 1
        if i >= n:
          raise ValueError("Unterminated escape")
        esc = text[i]
        if esc == "u" and i + 4 < n:
          try:
            chars.append(chr(int(text[i + 1 : i + 5], 16)))
          except ValueError:
            chars.append("?")
          i += 5
        else:
          chars.append({"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\", "/": "/"}.get(esc, esc))
          i += 1
      else:
        chars.append(ch)
        i += 1
    raise ValueError("Unterminated string")

  def _parse_value(self, dotted: str, pointer: str) -> tuple[Any, int, int]:
    self._skip_ws()
    if self._i >= self._n:
      raise ValueError("Unexpected EOF")
    ch = self.text[self._i]
    if ch == "{":
      val, start, end = self._parse_object(dotted, pointer)
    elif ch == "[":
      val, start, end = self._parse_array(dotted, pointer)
    elif ch == '"':
      val, start, end = self._parse_string()
    else:
      start = self._i
      while self._i < self._n and self.text[self._i] not in " \t\r\n,}]":
        self._i += 1
      end = self._i
      raw = self.text[start:end]
      if raw == "true":
        val = True
      elif raw == "false":
        val = False
      elif raw == "null":
        val = None
      else:
        val = raw
    span = self._span(start, end, pointer)
    if dotted:
      self.by_dotted.setdefault(dotted, span)
    if pointer:
      self.by_pointer.setdefault(pointer, span)
    return val, start, end

  def _parse_object(self, dotted: str, pointer: str) -> tuple[dict[str, Any], int, int]:
    start = self._i
    self._i += 1  # '{'
    self._skip_ws()
    result: dict[str, Any] = {}
    entity_id_span: tuple[str, SourceSpan] | None = None
    if self._i < self._n and self.text[self._i] == "}":
      self._i += 1
      return result, start, self._i
    while self._i < self._n:
      self._skip_ws()
      key, kstart, kend = self._parse_string()
      self._skip_ws()
      if self._i >= self._n or self.text[self._i] != ":":
        raise ValueError("Expected ':'")
      self._i += 1
      child_dotted = f"{dotted}.{key}" if dotted else key
      child_pointer = f"{pointer}/{_escape_pointer_token(key)}"
      self.by_key_dotted.setdefault(child_dotted, self._span(kstart, kend, child_pointer))
      val, vstart, vend = self._parse_value(child_dotted, child_pointer)
      result[key] = val
      if key == "id" and isinstance(val, str) and val:
        entity_id_span = (val, self._span(vstart, vend, child_pointer))
      self._skip_ws()
      if self._i < self._n and self.text[self._i] == ",":
        self._i += 1
        continue
      if self._i < self._n and self.text[self._i] == "}":
        self._i += 1
        end = self._i
        if entity_id_span is not None:
          eid, eid_span = entity_id_span
          self.by_entity_id.setdefault(eid, eid_span)
        return result, start, end
      raise ValueError("Expected ',' or '}'")
    raise ValueError("Unterminated object")

  def _parse_array(self, dotted: str, pointer: str) -> tuple[list[Any], int, int]:
    start = self._i
    self._i += 1  # '['
    self._skip_ws()
    result: list[Any] = []
    if self._i < self._n and self.text[self._i] == "]":
      self._i += 1
      return result, start, self._i
    index = 0
    while self._i < self._n:
      child_dotted = f"{dotted}[{index}]" if dotted else f"[{index}]"
      child_pointer = f"{pointer}/{index}"
      val, _, _ = self._parse_value(child_dotted, child_pointer)
      result.append(val)
      index += 1
      self._skip_ws()
      if self._i < self._n and self.text[self._i] == ",":
        self._i += 1
        continue
      if self._i < self._n and self.text[self._i] == "]":
        self._i += 1
        return result, start, self._i
      raise ValueError("Expected ',' or ']'")
    raise ValueError("Unterminated array")

  def resolve(
    self,
    *,
    object_path: str | None = None,
    json_pointer: str | None = None,
    entity_id: str | None = None,
    prefer_key: bool = True,
  ) -> SourceSpan | None:
    if json_pointer and json_pointer in self.by_pointer:
      return self.by_pointer[json_pointer]
    if object_path:
      candidates = [object_path]
      if not object_path.startswith("components."):
        parts = object_path.split(".")
        if len(parts) == 1:
          candidates.append(f"components.{parts[0]}")
        elif len(parts) == 2:
          candidates.extend([
            f"components.{parts[0]}.instances.{parts[1]}",
            f"components.{parts[0]}.ports.{parts[1]}",
            f"components.{parts[0]}.{parts[1]}",
          ])
        elif len(parts) >= 3:
          candidates.extend([
            f"components.{parts[0]}.instances.{parts[1]}",
            f"components.{parts[0]}.ports.{parts[1]}",
            f"components.{parts[0]}.ports.{parts[2]}",
            f"components.{parts[0]}",
          ])
      for candidate in candidates:
        if prefer_key and candidate in self.by_key_dotted:
          return self.by_key_dotted[candidate]
        if candidate in self.by_dotted:
          return self.by_dotted[candidate]
      # Try stripping trailing segments until a parent anchor matches.
      cursor = object_path
      while "." in cursor or "[" in cursor:
        if cursor.endswith("]") and "[" in cursor:
          cursor = cursor[: cursor.rfind("[")]
        elif "." in cursor:
          cursor = cursor[: cursor.rfind(".")]
        else:
          break
        if cursor in self.by_key_dotted:
          return self.by_key_dotted[cursor]
        if cursor in self.by_dotted:
          return self.by_dotted[cursor]
    if entity_id:
      if entity_id in self.by_entity_id:
        return self.by_entity_id[entity_id]
      # Also match map-keyed entities (e.g. components.Pump or instances.p1)
      suffix = f".{entity_id}"
      for key, span in self.by_key_dotted.items():
        if key == entity_id or key.endswith(suffix):
          return span
    return None


def resolve_json_span(
  text: str,
  *,
  object_path: str | None = None,
  json_pointer: str | None = None,
  entity_id: str | None = None,
) -> SourceSpan | None:
  return JsonSourceIndex(text).resolve(
    object_path=object_path,
    json_pointer=json_pointer,
    entity_id=entity_id,
  )


def resolve_toml_span(text: str, key: str | None) -> SourceSpan | None:
  if not key:
    return None
  pattern = re.compile(rf"^\s*{re.escape(key)}\s*=")
  section_pattern = re.compile(rf"^\s*\[+{re.escape(key)}\]+\s*$")
  for idx, line in enumerate(text.splitlines(), start=1):
    if pattern.match(line) or section_pattern.match(line):
      col = len(line) - len(line.lstrip()) + 1
      return SourceSpan(idx, col, idx, len(line) + 1)
  return None


def _severity_from_status(status: str) -> str:
  lowered = status.lower()
  if lowered in {"fail", "error", "mandatory"}:
    return "error"
  if lowered in {"indeterminate", "warning", "warn", "project_rule", "advisory"}:
    return "warning"
  if lowered == "info":
    return "info"
  return "warning"


def from_formal_diagnostic(
  diag: FormalDiagnostic,
  *,
  text_by_file: dict[str, str],
  index_cache: dict[str, JsonSourceIndex],
  tier: str = "tier1",
  source: str = "texsys:formal",
) -> EngineeringDiagnostic:
  span: SourceSpan | None = None
  if diag.line is not None:
    col = diag.column or 1
    span = SourceSpan(diag.line, col, diag.line, col + 1)
  elif diag.file in text_by_file:
    text = text_by_file[diag.file]
    if diag.file.endswith(".json"):
      idx = index_cache.get(diag.file)
      if idx is None:
        idx = JsonSourceIndex(text)
        index_cache[diag.file] = idx
      span = idx.resolve(object_path=diag.object)
    elif diag.file.endswith(".toml") or diag.file == "texsys.lock":
      span = resolve_toml_span(text, diag.object)
  anchor = EntityAnchor(object_path=diag.object) if diag.object else None
  suggested_fix = "Run `texsys format` to apply canonical JSON formatting." if diag.rule == "F001" else None
  return EngineeringDiagnostic(
    rule_id=diag.rule,
    tier=tier,
    severity=_severity_from_status(diag.status),
    status=diag.status,
    file=diag.file,
    message=diag.message,
    source=source,
    span=span,
    anchor=anchor,
    suggested_fix=suggested_fix,
  )


def _read_text_with_overrides(root: Path, rel_path: str, overrides: dict[str, str]) -> str | None:
  if rel_path in overrides:
    return overrides[rel_path]
  target = root / rel_path
  if target.is_file():
    try:
      return target.read_text(encoding="utf-8")
    except OSError:
      return None
  return None


def _load_overlaid_sdl_sources(
  root: Path,
  source_prefix: str,
  overrides: dict[str, str],
) -> tuple[dict[str, dict[str, Any]], list[FormalDiagnostic], dict[str, str]]:
  source_root = root / source_prefix
  sdl_rel_paths: set[str] = set()
  if source_root.is_dir():
    for path in sorted(source_root.rglob("*.sdl.json")):
      if path.is_file() and path == path.resolve():
        sdl_rel_paths.add(path.relative_to(root).as_posix())
  prefix_slash = f"{source_prefix}/"
  for rel in overrides:
    if rel.startswith(prefix_slash) and rel.endswith(".sdl.json"):
      sdl_rel_paths.add(rel)

  documents: dict[str, dict[str, Any]] = {}
  diagnostics: list[FormalDiagnostic] = []
  text_by_file: dict[str, str] = {}
  for rel in sorted(sdl_rel_paths):
    text = _read_text_with_overrides(root, rel, overrides)
    if text is None:
      continue
    text_by_file[rel] = text
    sdl_key = rel[len(prefix_slash) :] if rel.startswith(prefix_slash) else rel
    try:
      data = _load_json(text)
    except json.JSONDecodeError as error:
      diagnostics.append(FormalDiagnostic("S001", "fail", rel, error.msg, line=error.lineno, column=error.colno))
      continue
    except (UnicodeError, DuplicateKeyError, ValueError) as error:
      diagnostics.append(FormalDiagnostic("S001", "fail", rel, str(error)))
      continue
    schema_errors = _check_schema(data, rel)
    diagnostics.extend(schema_errors)
    if not schema_errors:
      documents[sdl_key] = data
  return documents, diagnostics, text_by_file


def collect_tier1_diagnostics(
  root: Path,
  *,
  overrides: dict[str, str] | None = None,
) -> list[EngineeringDiagnostic]:
  """Tier 1: Fast in-memory formal checks (texsys.toml, SDL schema/topology, layouts)."""
  root = root.expanduser().resolve()
  ov = {k.replace("\\", "/").lstrip("/"): v for k, v in (overrides or {}).items()}
  text_by_file: dict[str, str] = {}
  index_cache: dict[str, JsonSourceIndex] = {}
  results: list[EngineeringDiagnostic] = []

  manifest_text = _read_text_with_overrides(root, "texsys.toml", ov)
  if manifest_text is not None:
    text_by_file["texsys.toml"] = manifest_text
    try:
      tomllib.loads(manifest_text)
    except tomllib.TOMLDecodeError as error:
      line_match = re.search(r"line (\d+),\s*column (\d+)", str(error))
      span = (
        SourceSpan(int(line_match.group(1)), int(line_match.group(2)), int(line_match.group(1)), int(line_match.group(2)) + 1)
        if line_match
        else None
      )
      results.append(
        EngineeringDiagnostic(
          rule_id="P001",
          tier="tier1",
          severity="error",
          status="fail",
          file="texsys.toml",
          message=f"TOML syntax error: {error}",
          source="texsys:formal",
          span=span,
        )
      )
      return results

  try:
    project = inspect_project(root)
  except ProjectError as error:
    return [
      EngineeringDiagnostic(
        rule_id="P001",
        tier="tier1",
        severity="error",
        status="fail",
        file="texsys.toml",
        message=str(error),
        source="texsys:formal",
      )
    ]
  if project is None:
    return []

  formal_diags: list[FormalDiagnostic] = []
  for name in ("source", "assets", "build"):
    relative = getattr(project, name)
    target = root / relative
    if name == "build" and not target.exists() and not target.is_symlink():
      continue
    if not target.is_dir():
      formal_diags.append(
        FormalDiagnostic("P002", "fail", relative, f"Project layout directory is missing: {relative}")
      )

  if ov:
    documents, parse_diags, sdl_texts = _load_overlaid_sdl_sources(root, project.source, ov)
    text_by_file.update(sdl_texts)
    formal_diags.extend(parse_diags)
    # Include locked external libraries if referenced.
    try:
      disk_catalog = read_sdl_catalog(root / project.source, root)
      for key, doc in disk_catalog.documents.items():
        if key.startswith("@") and key not in documents:
          documents[key] = doc
    except Exception:
      pass
    formal_diags.extend(check_sdl_sources(documents, project.source))
  else:
    catalog = read_sdl_catalog(root / project.source, root)
    documents = catalog.documents
    for key, file_path in catalog.files.items():
      if not key.startswith("@") and file_path.is_file():
        rel = file_path.relative_to(root).as_posix()
        try:
          text_by_file[rel] = file_path.read_text(encoding="utf-8")
        except OSError:
          pass
    formal_diags.extend(catalog.diagnostics)
    formal_diags.extend(check_sdl_sources(documents, project.source))

  # Layout checks
  layout_diags, _ = check_layouts(root, project.source, documents)
  for diag in layout_diags:
    if diag.file not in text_by_file:
      content = _read_text_with_overrides(root, diag.file, ov)
      if content is not None:
        text_by_file[diag.file] = content
  formal_diags.extend(layout_diags)

  for diag in formal_diags:
    results.append(
      from_formal_diagnostic(
        diag,
        text_by_file=text_by_file,
        index_cache=index_cache,
        tier="tier1",
        source="texsys:formal",
      )
    )
  return results


def collect_tier2_diagnostics(root: Path) -> list[EngineeringDiagnostic]:
  """Tier 2: Lightweight static capability package rules (e.g. hvac-linter, static GRC/EEO-RC/DRC)."""
  root = root.expanduser().resolve()
  try:
    project = inspect_project(root)
  except ProjectError:
    return []
  if project is None:
    return []

  text_by_file: dict[str, str] = {}
  index_cache: dict[str, JsonSourceIndex] = {}
  results: list[EngineeringDiagnostic] = []
  try:
    packages = project_packages(root)
  except (ImportError, OSError, TypeError, ValueError, ProjectError) as error:
    return [
      EngineeringDiagnostic(
        rule_id="P003",
        tier="tier2",
        severity="error",
        status="error",
        file="texsys.toml",
        message=str(error),
        source="texsys:rules",
      )
    ]

  for package in packages:
    try:
      pkg_diags = package.check(root)
    except Exception as error:
      results.append(
        EngineeringDiagnostic(
          rule_id="P003",
          tier="tier2",
          severity="error",
          status="error",
          file="texsys.toml",
          message=f"Package {package.name} check failed: {error}",
          source=f"texsys:rules:{package.name}",
        )
      )
      continue
    for diag in pkg_diags:
      if diag.file not in text_by_file:
        target = root / diag.file
        if target.is_file():
          try:
            text_by_file[diag.file] = target.read_text(encoding="utf-8")
          except OSError:
            pass
      results.append(
        from_formal_diagnostic(
          diag,
          text_by_file=text_by_file,
          index_cache=index_cache,
          tier="tier2",
          source=f"texsys:rules:{package.name}",
        )
      )
  return results


def _candidate_source_files(root: Path, source_dir: str) -> list[tuple[str, JsonSourceIndex]]:
  """Load and index candidate JSON source files for projecting build/DRC violations back to source."""
  src = root / source_dir
  if not src.is_dir():
    return []
  ordered: list[Path] = []
  for pattern in ("*.ir.json", "*.sdl.json", "*.placement.json", "*.json"):
    for path in sorted(src.rglob(pattern)):
      if path.is_file() and path not in ordered:
        ordered.append(path)
  indexed: list[tuple[str, JsonSourceIndex]] = []
  for path in ordered[:16]:
    try:
      rel = path.relative_to(root).as_posix()
      indexed.append((rel, JsonSourceIndex(path.read_text(encoding="utf-8"))))
    except OSError:
      continue
  return indexed


def _extract_violation_anchor(violation: Any) -> tuple[str | None, str | None, str | None]:
  """Return (entity_id, prim_path, object_path) from a PV/DRC violation dict."""
  if not isinstance(violation, dict):
    return None, None, None
  entity_id: str | None = None
  for key in ("entity_id", "rack", "rack_id", "aisle", "aisle_id", "device", "device_id", "equipment", "id", "node"):
    val = violation.get(key)
    if isinstance(val, str) and val.strip():
      entity_id = val.strip()
      break
  prim_path: str | None = None
  for key in ("prim_path", "prim_a", "prim"):
    val = violation.get(key)
    if isinstance(val, str) and val.strip():
      prim_path = val.strip()
      if entity_id is None and "/" in prim_path:
        entity_id = prim_path.rsplit("/", 1)[-1]
      break
  object_path = violation.get("object") if isinstance(violation.get("object"), str) else None
  return entity_id, prim_path, object_path


def _project_to_source(
  candidates: list[tuple[str, JsonSourceIndex]],
  *,
  preferred_file: str | None,
  entity_id: str | None,
  object_path: str | None,
  json_pointer: str | None,
  fallback_file: str,
) -> tuple[str, SourceSpan | None]:
  if preferred_file:
    for rel, idx in candidates:
      if rel == preferred_file:
        span = idx.resolve(object_path=object_path, json_pointer=json_pointer, entity_id=entity_id)
        return rel, span
  for rel, idx in candidates:
    span = idx.resolve(object_path=object_path, json_pointer=json_pointer, entity_id=entity_id)
    if span is not None:
      return rel, span
  if preferred_file:
    return preferred_file, None
  if candidates:
    return candidates[0][0], None
  return fallback_file, None


def _parse_drc_check_report(
  report_path: Path,
  root: Path,
  candidates: list[tuple[str, JsonSourceIndex]],
) -> list[EngineeringDiagnostic]:
  try:
    payload = json.loads(report_path.read_text(encoding="utf-8"))
  except (OSError, ValueError):
    return []
  if not isinstance(payload, dict):
    return []
  rel_report = report_path.relative_to(root).as_posix()
  results: list[EngineeringDiagnostic] = []

  rules = payload.get("rules")
  if isinstance(rules, list):
    for rule in rules:
      if not isinstance(rule, dict):
        continue
      status = str(rule.get("status", "")).lower()
      if status in {"pass", "ok", "skipped"}:
        continue
      rule_id = str(rule.get("rule_id") or rule.get("id") or "DRC")
      category = rule.get("category") if isinstance(rule.get("category"), str) else None
      clause = rule.get("standard_clause") if isinstance(rule.get("standard_clause"), str) else None
      if clause is None and category:
        m = re.search(r"(GB\s*\d[\d-]*|TIA[\w-]*|IEC[\w-]*)", category)
        if m:
          clause = m.group(1)
      raw_sev = str(rule.get("severity", "MANDATORY"))
      severity = _severity_from_status(raw_sev if raw_sev else status)
      summary = str(rule.get("summary") or rule.get("message") or f"Rule {rule_id} failed.")
      suggested_fix = rule.get("suggested_fix") if isinstance(rule.get("suggested_fix"), str) and rule.get("suggested_fix") else None
      violations = rule.get("violations")
      if isinstance(violations, list) and violations:
        for violation in violations:
          entity_id, prim_path, obj_path = _extract_violation_anchor(violation)
          target_file, span = _project_to_source(
            candidates,
            preferred_file=violation.get("file") if isinstance(violation, dict) and isinstance(violation.get("file"), str) else None,
            entity_id=entity_id,
            object_path=obj_path,
            json_pointer=violation.get("json_pointer") if isinstance(violation, dict) and isinstance(violation.get("json_pointer"), str) else None,
            fallback_file=rel_report,
          )
          detail = ""
          if isinstance(violation, dict):
            pairs = [f"{k}={v}" for k, v in violation.items() if k not in {"file", "json_pointer"}]
            if pairs:
              detail = " (" + ", ".join(pairs[:5]) + ")"
          results.append(
            EngineeringDiagnostic(
              rule_id=rule_id,
              tier="tier3",
              severity=severity,
              status="fail" if severity == "error" else "warning",
              file=target_file,
              message=f"[{category or rule_id}] {summary}{detail}",
              source="texsys:drc",
              span=span,
              anchor=EntityAnchor(entity_id=entity_id, object_path=obj_path, prim_path=prim_path),
              standard_clause=clause,
              category=category,
              evidence_ref=rel_report,
              suggested_fix=suggested_fix,
            )
          )
      else:
        target_file, span = _project_to_source(
          candidates,
          preferred_file=None,
          entity_id=None,
          object_path=None,
          json_pointer=None,
          fallback_file=rel_report,
        )
        results.append(
          EngineeringDiagnostic(
            rule_id=rule_id,
            tier="tier3",
            severity=severity,
            status="fail" if severity == "error" else "warning",
            file=target_file,
            message=f"[{category or rule_id}] {summary}",
            source="texsys:drc",
            span=span,
            standard_clause=clause,
            category=category,
            evidence_ref=rel_report,
            suggested_fix=suggested_fix,
          )
        )
  return results


def _parse_canonical_diagnostics_file(path: Path) -> list[EngineeringDiagnostic]:
  try:
    payload = json.loads(path.read_text(encoding="utf-8"))
  except (OSError, ValueError):
    return []
  if not isinstance(payload, dict) or payload.get("schema_version") != DIAGNOSTICS_SCHEMA_VERSION:
    return []
  items = payload.get("diagnostics")
  if not isinstance(items, list):
    return []
  parsed: list[EngineeringDiagnostic] = []
  for item in items:
    if not isinstance(item, dict):
      continue
    span_data = item.get("span")
    span = (
      SourceSpan(
        line=int(span_data["line"]),
        column=int(span_data["column"]),
        end_line=int(span_data.get("end_line", span_data["line"])),
        end_column=int(span_data.get("end_column", int(span_data["column"]) + 1)),
        json_pointer=span_data.get("json_pointer"),
      )
      if isinstance(span_data, dict) and "line" in span_data and "column" in span_data
      else None
    )
    anchor_data = item.get("anchor")
    anchor = (
      EntityAnchor(
        entity_id=anchor_data.get("entity_id"),
        object_path=anchor_data.get("object_path"),
        prim_path=anchor_data.get("prim_path"),
      )
      if isinstance(anchor_data, dict)
      else None
    )
    parsed.append(
      EngineeringDiagnostic(
        rule_id=str(item.get("rule_id", "DIAG")),
        tier=str(item.get("tier", "tier3")),
        severity=str(item.get("severity", "error")),
        status=str(item.get("status", "fail")),
        file=str(item.get("file", "texsys.toml")),
        message=str(item.get("message", "")),
        source=str(item.get("source", "texsys:build")),
        span=span,
        anchor=anchor,
        standard_clause=item.get("standard_clause"),
        category=item.get("category"),
        evidence_ref=item.get("evidence_ref"),
        suggested_fix=item.get("suggested_fix"),
      )
    )
  return parsed


def _split_source_ref(ref: str | None) -> tuple[str | None, str | None]:
  if not isinstance(ref, str) or not ref:
    return None, None
  if "#" in ref:
    file_part, ptr_part = ref.split("#", 1)
    return (file_part or None), (ptr_part if ptr_part.startswith("/") else None)
  return ref, None


def _parse_pex_diagnostics(
  root: Path,
  build_root: Path,
  candidates: list[tuple[str, JsonSourceIndex]],
) -> list[EngineeringDiagnostic]:
  """Convert build/pex/*.pex.json LVS and geometry budget violations into dual-anchored Tier 3 diagnostics."""
  pex_dir = build_root / "pex"
  if not pex_dir.is_dir():
    return []
  diagnostics: list[EngineeringDiagnostic] = []

  for pex_file in sorted(pex_dir.glob("*.pex.json")):
    if not pex_file.is_file():
      continue
    try:
      payload = json.loads(pex_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
      continue
    if not isinstance(payload, dict):
      continue
    rel_pex = pex_file.relative_to(root).as_posix()
    discipline = str(payload.get("discipline", "pex"))
    sdl_file = str(payload.get("provenance", {}).get("sdl_file") or "src/system.sdl.json")
    root_name = str(payload.get("root", ""))

    # 1. Unrouted SDL instances (LVS PEX101)
    lvs = payload.get("lvs") or {}
    for inst_name in lvs.get("unrouted", []):
      if not isinstance(inst_name, str):
        continue
      ptr = f"/components/{root_name}/instances/{inst_name}" if root_name else None
      target_file, span = _project_to_source(
        candidates,
        preferred_file=sdl_file,
        entity_id=inst_name,
        object_path=f"{root_name}.{inst_name}" if root_name else inst_name,
        json_pointer=ptr,
        fallback_file=sdl_file,
      )
      diagnostics.append(
        EngineeringDiagnostic(
          rule_id="PEX101",
          tier="tier3",
          severity="warning",
          status="indeterminate",
          file=target_file,
          message=f"[PEX:{discipline}] 原理图实例 `{inst_name}` 尚未在空间路由中布线，当前仿真仍使用原理图假设预算。",
          source="texsys:pex",
          span=span,
          anchor=EntityAnchor(
            entity_id=f"{root_name}.{inst_name}" if root_name else inst_name,
            object_path=f"{root_name}.{inst_name}" if root_name else inst_name,
          ),
          category="pex-lvs",
          evidence_ref=rel_pex,
          suggested_fix=f"在空间路由文件中补充 `{inst_name}` 的三维路径后重新执行 `texsys pex extract`。",
        )
      )

    # 2. Per-net LVS errors & budget checks
    for net_id, net in (payload.get("nets") or {}).items():
      if not isinstance(net, dict):
        continue
      lvs_status = str(net.get("lvs_status", "matched"))
      entity_id = str(net.get("entity_id") or net_id)
      short_inst = str(net.get("target_instance") or net_id)
      prim_path = str(net.get("prim_path") or "")
      first_seg_prim = ""
      segments = net.get("segments") or []
      if segments and isinstance(segments[0], dict):
        first_seg_prim = str(segments[0].get("prim_path") or prim_path)
      anchor_prim = first_seg_prim or prim_path or None

      route_file, route_ptr = _split_source_ref(net.get("route_ref"))
      sdl_ref_file, sdl_ref_ptr = _split_source_ref(net.get("sdl_ref"))
      route_loc_file, route_loc_span = _project_to_source(
        candidates,
        preferred_file=route_file,
        entity_id=net_id,
        object_path=entity_id,
        json_pointer=route_ptr,
        fallback_file=route_file or sdl_file,
      )

      if lvs_status == "orphan":
        diagnostics.append(
          EngineeringDiagnostic(
            rule_id="PEX103",
            tier="tier3",
            severity="error",
            status="fail",
            file=route_loc_file,
            message=f"[PEX:{discipline}] 空间路由 `{net_id}` 引用的目标实例 `{short_inst}` 在原理图 `{sdl_file}` 中不存在（LVS 孤立路由）。",
            source="texsys:pex",
            span=route_loc_span,
            anchor=EntityAnchor(entity_id=entity_id, object_path=entity_id, prim_path=anchor_prim),
            category="pex-lvs",
            evidence_ref=rel_pex,
            suggested_fix=f"检查路由 `{net_id}` 的 target 字段，或在 `{sdl_file}` 中声明实例 `{short_inst}`。",
          )
        )
        continue

      if lvs_status == "open":
        gap_detail = "；".join(str(g) for g in (net.get("open_gaps") or []))
        diagnostics.append(
          EngineeringDiagnostic(
            rule_id="PEX102",
            tier="tier3",
            severity="error",
            status="fail",
            file=route_loc_file,
            message=f"[PEX:{discipline}] 空间路由 `{net_id}` 存在几何断路：{gap_detail}",
            source="texsys:pex",
            span=route_loc_span,
            anchor=EntityAnchor(entity_id=entity_id, object_path=entity_id, prim_path=anchor_prim),
            category="pex-lvs",
            evidence_ref=rel_pex,
            suggested_fix="连接相邻路由段端点（允许容差 50 mm 内）后重新提取 PEX。",
          )
        )

      for check in net.get("budget_checks", []):
        if not isinstance(check, dict) or check.get("status") != "fail":
          continue
        param = str(check.get("parameter", "parameter"))
        unit = str(check.get("unit", ""))
        actual = check.get("actual")
        bmax = check.get("budget_max")
        ratio = check.get("budget_ratio_pct")
        chk_file = str(check.get("source_file") or sdl_ref_file or sdl_file)
        chk_ptr = check.get("source_pointer") or sdl_ref_ptr
        target_file, span = _project_to_source(
          candidates,
          preferred_file=chk_file,
          entity_id=short_inst,
          object_path=entity_id,
          json_pointer=chk_ptr,
          fallback_file=sdl_file,
        )
        related_locs: list[RelatedLocation] = []
        if route_loc_span is not None and route_loc_file != target_file:
          related_locs.append(
            RelatedLocation(
              file=route_loc_file,
              span=route_loc_span,
              message=f"对应空间路由 `{net_id}`（实测提取 {actual} {unit}，共 {len(segments)} 段）",
            )
          )
        ratio_txt = f"（占用率 {ratio}%）" if ratio is not None else ""
        diagnostics.append(
          EngineeringDiagnostic(
            rule_id="PEX201",
            tier="tier3",
            severity="error",
            status="fail",
            file=target_file,
            message=(
              f"[PEX:{discipline}] `{entity_id}.{param}` 空间提取值 {actual} {unit} "
              f"超出原理图几何预算上限 {bmax} {unit}{ratio_txt}。"
            ),
            source="texsys:pex",
            span=span,
            anchor=EntityAnchor(entity_id=entity_id, object_path=entity_id, prim_path=anchor_prim),
            category="pex-budget",
            evidence_ref=rel_pex,
            suggested_fix=f"优化 `{route_loc_file}` 中 `{net_id}` 的空间路径以缩短长度/减少弯头，或评审后调整原理图预算并重新仿真。",
            related=tuple(related_locs),
          )
        )
  return diagnostics


def _parse_simulation_diagnostics(
  root: Path,
  build_root: Path,
  candidates: list[tuple[str, JsonSourceIndex]],
) -> list[EngineeringDiagnostic]:
  """Project failed post-layout/transient simulation assertions into dual-anchored Tier 3 diagnostics."""
  scenarios_dir = build_root / "tests" / "scenarios"
  if not scenarios_dir.is_dir():
    return []
  diagnostics: list[EngineeringDiagnostic] = []

  for results_file in sorted(scenarios_dir.rglob("results.json")):
    if not results_file.is_file():
      continue
    try:
      payload = json.loads(results_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
      continue
    if not isinstance(payload, dict):
      continue
    rel_res = results_file.relative_to(root).as_posix()
    pex_info = payload.get("pex") or {}
    pex_annotations = pex_info.get("back_annotations") or []
    is_post_layout = pex_info.get("mode") == "post-layout"
    mode_tag = "Post-Layout" if is_post_layout else "Pre-Layout"

    # Build related locations from PEX back-annotations
    pex_related: list[RelatedLocation] = []
    first_prim: str | None = None
    for ann in pex_annotations:
      if not isinstance(ann, dict):
        continue
      prims = ann.get("prim_paths") or []
      if prims and first_prim is None:
        first_prim = str(prims[0])
      rfile, rptr = _split_source_ref(ann.get("route_ref"))
      if rfile:
        rf, rspan = _project_to_source(
          candidates,
          preferred_file=rfile,
          entity_id=ann.get("entity_id"),
          object_path=ann.get("entity_id"),
          json_pointer=rptr,
          fallback_file=rfile,
        )
        if rspan is not None:
          pex_related.append(
            RelatedLocation(
              file=rf,
              span=rspan,
              message=(
                f"PEX 反注 `{ann.get('entity_id')}.{ann.get('parameter')}`: "
                f"{ann.get('budgeted_value')} → {ann.get('extracted_value')} {ann.get('unit', '')}"
              ),
            )
          )
    # Deduplicate related locations by (file, line)
    seen_rel: set[tuple[str, int]] = set()
    unique_pex_related: list[RelatedLocation] = []
    for rl in pex_related:
      key = (rl.file, rl.span.line)
      if key not in seen_rel:
        seen_rel.add(key)
        unique_pex_related.append(rl)

    for assertion in payload.get("assertions", []):
      if not isinstance(assertion, dict) or assertion.get("status") not in {"fail", "error"}:
        continue
      var_name = str(assertion.get("variable", ""))
      entity_prefix = var_name.rsplit(".", 1)[0] if "." in var_name else var_name
      short_inst = entity_prefix.split("#", 1)[0].split(".")[-1] if entity_prefix else None
      target_file, span = _project_to_source(
        candidates,
        preferred_file="src/system.sdl.json",
        entity_id=short_inst,
        object_path=entity_prefix,
        json_pointer=None,
        fallback_file="src/system.sdl.json",
      )
      op = assertion.get("operator", "")
      limit = assertion.get("value")
      actual = assertion.get("actual")
      unit = assertion.get("unit", "")
      diagnostics.append(
        EngineeringDiagnostic(
          rule_id="SIM301",
          tier="tier3",
          severity="error",
          status="fail",
          file=target_file,
          message=(
            f"[{mode_tag} 仿真] 断言失败：`{var_name}` 实算极值 {actual} {unit} "
            f"不满足约束 `{op} {limit} {unit}`。"
          ),
          source="texsys:sim",
          span=span,
          anchor=EntityAnchor(
            entity_id=entity_prefix or None,
            object_path=entity_prefix or None,
            prim_path=first_prim,
          ),
          category="simulation-assertion",
          evidence_ref=rel_res,
          suggested_fix="检查 PEX 寄生管阻/路径长度或调整设备选型参数后重新运行仿真。",
          related=tuple(unique_pex_related[:3]),
        )
      )
  return diagnostics


def _parse_requirements_diagnostics(
  root: Path,
  build_root: Path,
  candidates: list[tuple[str, JsonSourceIndex]],
) -> list[EngineeringDiagnostic]:
  """Project requirements traceability and budget margin findings into Tier 3 diagnostics."""
  trace_file = build_root / "reports" / "requirements-trace.json"
  if not trace_file.is_file():
    return []
  try:
    payload = json.loads(trace_file.read_text(encoding="utf-8"))
  except (OSError, ValueError):
    return []
  if not isinstance(payload, dict):
    return []

  rel_trace = trace_file.relative_to(root).as_posix()
  diagnostics: list[EngineeringDiagnostic] = []
  for req in payload.get("requirements", []):
    if not isinstance(req, dict):
      continue
    req_id = str(req.get("id") or "REQ")
    eff = str(req.get("effective_status") or "").lower()
    budget = req.get("budget") if isinstance(req.get("budget"), dict) else None
    b_status = str(budget.get("budget_status") or "") if budget else ""
    waiver_diag = req.get("waiver_diagnostic") if isinstance(req.get("waiver_diagnostic"), dict) else None

    if eff not in {"fail", "indeterminate", "error"} and b_status != "warning" and waiver_diag is None:
      continue

    src_file = str(req.get("source_file") or "src/requirements.json")
    ptr = req.get("json_pointer") if isinstance(req.get("json_pointer"), str) else None
    objs = [str(o) for o in (req.get("objects") or []) if isinstance(o, str) and o]
    first_obj = objs[0] if objs else None
    short_ent = first_obj.split("#", 1)[0].split(".")[-1] if first_obj else None

    target_file, span = _project_to_source(
      candidates,
      preferred_file=src_file,
      entity_id=short_ent,
      object_path=first_obj,
      json_pointer=ptr,
      fallback_file=src_file,
    )
    anchor = EntityAnchor(entity_id=first_obj, object_path=first_obj) if first_obj else None
    source_ref = req.get("source_ref") if isinstance(req.get("source_ref"), str) else None
    ev_ref = req.get("evidence_ref") if isinstance(req.get("evidence_ref"), str) else rel_trace

    if eff in {"fail", "indeterminate", "error"}:
      sev = "error" if (eff in {"fail", "error"} and req.get("priority", "mandatory") == "mandatory") else "warning"
      msg = str(req.get("message") or f"Requirement {req_id} status={eff}")
      if waiver_diag and waiver_diag.get("message"):
        msg = f"{msg} ({waiver_diag['message']})"
      diagnostics.append(
        EngineeringDiagnostic(
          rule_id=req_id,
          tier="tier3",
          severity=sev,
          status=eff,
          file=target_file,
          message=f"[{req.get('tier', 'pr')}] {req.get('title', req_id)}: {msg}",
          source="texsys:requirements",
          span=span,
          anchor=anchor,
          standard_clause=source_ref,
          category="requirements",
          evidence_ref=ev_ref,
        )
      )
    elif b_status == "warning" and budget is not None:
      diagnostics.append(
        EngineeringDiagnostic(
          rule_id=f"{req_id}:BUDGET",
          tier="tier3",
          severity="warning",
          status="warning",
          file=target_file,
          message=(
            f"[{req_id}] 性能预算裕量偏低：actual={budget.get('actual')} {budget.get('unit', '')}，"
            f"margin={budget.get('margin')} ({budget.get('margin_pct')}%)"
          ),
          source="texsys:requirements",
          span=span,
          anchor=anchor,
          standard_clause=source_ref,
          category="performance-budget",
          evidence_ref=ev_ref,
        )
      )
  return diagnostics


def collect_tier3_diagnostics(root: Path) -> list[EngineeringDiagnostic]:
  """Tier 3: Project build-derived heavy PV/DRC (GRC/EEO-RC/SRC/FRC/TRC/TSRC), PEX, and simulation evidence back into source files."""
  root = root.expanduser().resolve()
  try:
    project = inspect_project(root)
  except ProjectError:
    return []
  if project is None:
    return []

  build_root = root / project.build
  if not build_root.is_dir():
    return []

  candidates = _candidate_source_files(root, project.source)
  collected: list[EngineeringDiagnostic] = []

  # 1. Canonical build/diagnostics.json (if written by build or engineering runner)
  canonical_file = build_root / "diagnostics.json"
  if canonical_file.is_file():
    collected.extend(
      item for item in _parse_canonical_diagnostics_file(canonical_file) if item.tier == "tier3"
    )

  # 1b. build/pex/*.pex.json (PEX LVS & geometry budget checks)
  collected.extend(_parse_pex_diagnostics(root, build_root, candidates))

  # 1c. build/tests/scenarios/**/results.json (Pre-Layout / Post-Layout simulation assertions)
  collected.extend(_parse_simulation_diagnostics(root, build_root, candidates))

  # 2. build/checks/*.json (PV / DRC sign-off reports)
  checks_dir = build_root / "checks"
  if checks_dir.is_dir():
    for check_file in sorted(checks_dir.glob("*.json")):
      if check_file.is_file():
        collected.extend(_parse_drc_check_report(check_file, root, candidates))

  # 3. build/build.json target & build diagnostics
  build_report = build_root / "build.json"
  if build_report.is_file():
    try:
      payload = json.loads(build_report.read_text(encoding="utf-8"))
    except (OSError, ValueError):
      payload = None
    if isinstance(payload, dict):
      rel_build = build_report.relative_to(root).as_posix()
      for diag in payload.get("diagnostics", []):
        if not isinstance(diag, dict):
          continue
        status = str(diag.get("status", "error"))
        if status == "pass":
          continue
        collected.append(
          EngineeringDiagnostic(
            rule_id=str(diag.get("rule", "B001")),
            tier="tier3",
            severity=_severity_from_status(status),
            status=status,
            file=str(diag.get("file", "texsys.toml")),
            message=str(diag.get("message", "Build diagnostic")),
            source="texsys:build",
            evidence_ref=rel_build,
          )
        )
      for target in payload.get("targets", []):
        if not isinstance(target, dict):
          continue
        target_id = str(target.get("id", "target"))
        for diag in target.get("diagnostics", []):
          if not isinstance(diag, dict):
            continue
          status = str(diag.get("status", "fail"))
          if status == "pass":
            continue
          pref = diag.get("file") if isinstance(diag.get("file"), str) else None
          obj = diag.get("object") if isinstance(diag.get("object"), str) else None
          target_file, span = _project_to_source(
            candidates,
            preferred_file=pref,
            entity_id=None,
            object_path=obj,
            json_pointer=None,
            fallback_file="texsys.toml",
          )
          collected.append(
            EngineeringDiagnostic(
              rule_id=str(diag.get("rule", target_id)),
              tier="tier3",
              severity=_severity_from_status(status),
              status=status,
              file=target_file,
              message=f"[{target_id}] {diag.get('message', 'Target check failed')}",
              source=f"texsys:build:{target_id}",
              span=span,
              anchor=EntityAnchor(object_path=obj) if obj else None,
              evidence_ref=rel_build,
              suggested_fix=diag.get("suggested_fix") if isinstance(diag.get("suggested_fix"), str) else None,
            )
          )

  # 4. build/engineering/**/result.json (failed or indeterminate engineering evaluations)
  eng_dir = build_root / "engineering"
  if eng_dir.is_dir():
    for result_file in sorted(eng_dir.rglob("*.json")):
      if not result_file.is_file():
        continue
      try:
        payload = json.loads(result_file.read_text(encoding="utf-8"))
      except (OSError, ValueError):
        continue
      if not isinstance(payload, dict):
        continue
      assessment = str(payload.get("assessment", "")).lower()
      if assessment not in {"fail", "indeterminate"}:
        continue
      adapter_id = str(payload.get("adapter", {}).get("id") or result_file.stem)
      rel_eng = result_file.relative_to(root).as_posix()
      summary = payload.get("summary") or payload.get("conclusion") or f"Engineering check {adapter_id}: {assessment}"
      target_file, span = _project_to_source(
        candidates,
        preferred_file=None,
        entity_id=None,
        object_path=None,
        json_pointer=None,
        fallback_file="texsys.toml",
      )
      collected.append(
        EngineeringDiagnostic(
          rule_id=adapter_id,
          tier="tier3",
          severity="error" if assessment == "fail" else "warning",
          status=assessment,
          file=target_file,
          message=f"[{adapter_id}] {summary}",
          source="texsys:engineering",
          span=span,
          evidence_ref=rel_eng,
        )
      )

  # 5. build/reports/requirements-trace.json (requirements & performance budget findings)
  collected.extend(_parse_requirements_diagnostics(root, build_root, candidates))

  return deduplicate_diagnostics(collected)


def deduplicate_diagnostics(diagnostics: list[EngineeringDiagnostic]) -> list[EngineeringDiagnostic]:
  seen: set[tuple[str, str, str, str, str]] = set()
  unique: list[EngineeringDiagnostic] = []
  for item in diagnostics:
    eid = item.anchor.entity_id if item.anchor and item.anchor.entity_id else ""
    key = (item.tier, item.rule_id, item.file, eid, item.message)
    if key in seen:
      continue
    seen.add(key)
    unique.append(item)
  return unique


def collect_project_diagnostics(
  root: Path,
  *,
  tiers: tuple[str, ...] = ("tier1", "tier2", "tier3"),
  overrides: dict[str, str] | None = None,
) -> list[EngineeringDiagnostic]:
  results: list[EngineeringDiagnostic] = []
  if "tier1" in tiers:
    results.extend(collect_tier1_diagnostics(root, overrides=overrides))
  if "tier2" in tiers:
    results.extend(collect_tier2_diagnostics(root))
  if "tier3" in tiers:
    results.extend(collect_tier3_diagnostics(root))
  return deduplicate_diagnostics(results)


def write_build_diagnostics(
  root: Path,
  diagnostics: list[EngineeringDiagnostic],
  build_dir: str = "build",
) -> Path:
  """Write canonical dual-anchored build/diagnostics.json for LSP, CLI, Agents and Studio."""
  target = root.expanduser().resolve() / build_dir / "diagnostics.json"
  payload = {
    "schema_version": DIAGNOSTICS_SCHEMA_VERSION,
    "count": len(diagnostics),
    "diagnostics": [item.as_dict() for item in diagnostics],
  }
  write_json(target, payload)
  return target


_SARIF_LEVEL = {
  "error": "error",
  "warning": "warning",
  "info": "note",
  "hint": "note",
}


def diagnostics_to_sarif(
  diagnostics: list[EngineeringDiagnostic],
  *,
  tool_version: str = "0.1.1",
) -> dict[str, Any]:
  """Convert dual-anchored engineering diagnostics into standard SARIF 2.1.0."""
  rules_by_id: dict[str, dict[str, Any]] = {}
  results: list[dict[str, Any]] = []

  for item in diagnostics:
    level = _SARIF_LEVEL.get(item.severity, "warning")
    if item.rule_id not in rules_by_id:
      rule_entry: dict[str, Any] = {
        "id": item.rule_id,
        "shortDescription": {"text": item.category or item.rule_id},
        "defaultConfiguration": {"level": level},
        "properties": {"tier": item.tier, "source": item.source},
      }
      if item.standard_clause:
        rule_entry["properties"]["standard_clause"] = item.standard_clause
      rules_by_id[item.rule_id] = rule_entry

    rel_uri = item.file.replace("\\", "/").lstrip("/")
    physical: dict[str, Any] = {"artifactLocation": {"uri": rel_uri}}
    if item.span is not None:
      start_line = max(1, item.span.line)
      start_col = max(1, item.span.column)
      end_line = max(start_line, item.span.end_line)
      end_col = max(start_col + 1 if end_line == start_line else 1, item.span.end_column)
      physical["region"] = {
        "startLine": start_line,
        "startColumn": start_col,
        "endLine": end_line,
        "endColumn": end_col,
      }

    location: dict[str, Any] = {"physicalLocation": physical}
    if item.anchor is not None:
      logical_locations: list[dict[str, Any]] = []
      if item.anchor.entity_id:
        logical_locations.append(
          {
            "name": item.anchor.entity_id,
            "fullyQualifiedName": item.anchor.object_path or item.anchor.entity_id,
            "kind": "engineeringEntity",
          }
        )
      if item.anchor.prim_path:
        logical_locations.append(
          {
            "name": item.anchor.prim_path.rsplit("/", 1)[-1] or item.anchor.prim_path,
            "fullyQualifiedName": item.anchor.prim_path,
            "kind": "usdPrim",
          }
        )
      if logical_locations:
        location["logicalLocations"] = logical_locations

    props: dict[str, Any] = {
      "tier": item.tier,
      "status": item.status,
      "source": item.source,
    }
    if item.category:
      props["category"] = item.category
    if item.standard_clause:
      props["standard_clause"] = item.standard_clause
    if item.evidence_ref:
      props["evidence_ref"] = item.evidence_ref
    if item.suggested_fix:
      props["suggested_fix"] = item.suggested_fix
    if item.span and item.span.json_pointer:
      props["json_pointer"] = item.span.json_pointer
    if item.anchor is not None:
      anchor_dict = item.anchor.as_dict()
      if anchor_dict:
        props["anchor"] = anchor_dict

    result_entry: dict[str, Any] = {
      "ruleId": item.rule_id,
      "level": level,
      "message": {"text": item.message},
      "locations": [location],
      "properties": props,
    }

    if item.related:
      related_entries: list[dict[str, Any]] = []
      for idx, rel in enumerate(item.related, start=1):
        rel_start_line = max(1, rel.span.line)
        rel_start_col = max(1, rel.span.column)
        rel_end_line = max(rel_start_line, rel.span.end_line)
        rel_end_col = max(rel_start_col + 1 if rel_end_line == rel_start_line else 1, rel.span.end_column)
        related_entries.append(
          {
            "id": idx,
            "message": {"text": rel.message},
            "physicalLocation": {
              "artifactLocation": {"uri": rel.file.replace("\\", "/").lstrip("/")},
              "region": {
                "startLine": rel_start_line,
                "startColumn": rel_start_col,
                "endLine": rel_end_line,
                "endColumn": rel_end_col,
              },
            },
          }
        )
      result_entry["relatedLocations"] = related_entries

    results.append(result_entry)

  return {
    "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
    "version": "2.1.0",
    "runs": [
      {
        "tool": {
          "driver": {
            "name": "texsys",
            "version": tool_version,
            "informationUri": "https://github.com/IndenScale/texsys",
            "rules": list(rules_by_id.values()),
          }
        },
        "results": results,
      }
    ],
  }


def write_sarif_diagnostics(
  target: Path,
  diagnostics: list[EngineeringDiagnostic],
  *,
  tool_version: str = "0.1.1",
) -> Path:
  """Write standard SARIF 2.1.0 diagnostics to target path."""
  resolved = target.expanduser().resolve()
  write_json(resolved, diagnostics_to_sarif(diagnostics, tool_version=tool_version))
  return resolved


def _infer_candidate_operations(item: EngineeringDiagnostic) -> list[dict[str, Any]]:
  """Map a diagnostic to structured candidate operations or parameter freedoms for agents."""
  file_path = item.file.replace("\\", "/")
  msg_lower = item.message.lower()
  rule_upper = item.rule_id.upper()
  ops: list[dict[str, Any]] = []

  if file_path.endswith(".sdl.json"):
    if "component" in msg_lower and ("unknown" in msg_lower or "missing" in msg_lower or "undeclared" in msg_lower):
      ops.append(
        {
          "tool": "texsys_design_apply_and_check",
          "op": "declare-component",
          "reason": "Declare the missing component definition in SDL before referencing it.",
        }
      )
      ops.append(
        {
          "tool": "texsys_design_apply_and_check",
          "op": "import-component",
          "reason": "Or import the component definition from a project/library SDL file.",
        }
      )
    elif "connection" in msg_lower or "port" in msg_lower or "direction" in msg_lower:
      ops.append(
        {
          "tool": "texsys_design_apply_and_check",
          "op": "remove-connection",
          "reason": "Remove the invalid or mismatched connection endpoint pair.",
        }
      )
      ops.append(
        {
          "tool": "texsys_design_apply_and_check",
          "op": "add-connection",
          "reason": "Reconnect compatible ports with matching media kind and direction.",
        }
      )
    elif "net" in msg_lower:
      ops.append(
        {
          "tool": "texsys_design_apply_and_check",
          "op": "set-net-members",
          "reason": "Update net membership to reference existing named connections.",
        }
      )
    elif "instance" in msg_lower:
      ops.append(
        {
          "tool": "texsys_design_apply_and_check",
          "op": "add-instance",
          "reason": "Add or correct the referenced component instance.",
        }
      )
    else:
      ops.append(
        {
          "tool": "texsys_design_apply_and_check",
          "op": "inspect-and-patch-sdl",
          "reason": "Inspect the SDL source at json_pointer and apply a validated semantic edit.",
        }
      )
  elif file_path.endswith(".placement.json"):
    if "detach" in msg_lower or "origin" in msg_lower or "belongs to" in msg_lower:
      ops.append(
        {
          "tool": "texsys_design_apply_and_check",
          "op": "detach",
          "reason": "Detach generated placement ownership before manual override.",
        }
      )
    ops.append(
      {
        "tool": "texsys_design_apply_and_check",
        "op": "place",
        "freedoms": ["x", "y", "z", "rotation"],
        "reason": "Adjust instance position/rotation or partial degrees of freedom in layout source.",
      }
    )
  else:
    if "pex" in rule_upper or "budget" in rule_upper or item.category in {"hydraulic", "electrical", "thermal", "structural", "airflow"}:
      ops.append(
        {
          "tool": "texsys_design_inspect",
          "op": "adjust-upstream-parameter",
          "category": item.category or "engineering",
          "reason": item.suggested_fix or "Adjust upstream sizing, routing, or boundary parameters at edit_target/related_locations.",
        }
      )
    if item.status == "indeterminate":
      ops.append(
        {
          "tool": "texsys_design_inspect",
          "op": "provide-missing-evidence",
          "reason": "Supply the missing input, rating, or study reference rather than assuming pass.",
        }
      )

  return ops


def diagnostics_to_agent_feedback(
  root: Path,
  diagnostics: list[EngineeringDiagnostic],
) -> dict[str, Any]:
  """Project dual-anchored diagnostics into compact, actionable feedback for LLM agents / RLVR."""
  by_status: dict[str, int] = {}
  by_tier: dict[str, int] = {}
  items: list[dict[str, Any]] = []

  has_fail = False
  has_indeterminate = False

  for diag in diagnostics:
    by_status[diag.status] = by_status.get(diag.status, 0) + 1
    by_tier[diag.tier] = by_tier.get(diag.tier, 0) + 1
    if diag.status in {"fail", "error"} or diag.severity == "error":
      has_fail = True
    elif diag.status == "indeterminate":
      has_indeterminate = True

    rel_file = diag.file.replace("\\", "/")
    edit_target: dict[str, Any] = {
      "file": rel_file,
      "is_structured_sdl": rel_file.endswith(".sdl.json"),
      "is_layout": rel_file.endswith(".placement.json"),
    }
    if diag.span is not None:
      edit_target["line"] = diag.span.line
      edit_target["column"] = diag.span.column
      if diag.span.json_pointer:
        edit_target["json_pointer"] = diag.span.json_pointer

    actionable: dict[str, Any] = {
      "blocking": diag.status in {"fail", "error", "indeterminate"} or diag.severity == "error",
      "edit_target": edit_target,
      "candidate_operations": _infer_candidate_operations(diag),
      "next_verification": "texsys_run_task" if diag.tier == "tier3" else "texsys_diagnostics",
    }
    if diag.anchor is not None:
      anchor_dict = diag.anchor.as_dict()
      if anchor_dict:
        actionable["entity_scope"] = anchor_dict
    if diag.suggested_fix:
      actionable["suggested_fix"] = diag.suggested_fix
    if diag.related:
      actionable["related_locations"] = [rel.as_dict() for rel in diag.related]

    entry = diag.as_dict()
    entry["actionable"] = actionable
    items.append(entry)

  verdict = "fail" if has_fail else ("indeterminate" if has_indeterminate else "pass")
  return {
    "schema_version": DIAGNOSTICS_SCHEMA_VERSION,
    "root": str(root.expanduser().resolve()),
    "verdict": verdict,
    "is_blocking": verdict != "pass",
    "summary": {
      "total": len(diagnostics),
      "by_status": by_status,
      "by_tier": by_tier,
    },
    "items": items,
  }
