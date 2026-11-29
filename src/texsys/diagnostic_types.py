"""Core diagnostic value objects shared by validation and host adapters."""

from dataclasses import dataclass
from typing import Any

_LSP_SEVERITY = {"error": 1, "warning": 2, "info": 3, "hint": 4}


def severity_from_status(status: str) -> str:
  lowered = status.lower()
  if lowered in {"fail", "error", "mandatory"}:
    return "error"
  if lowered in {"indeterminate", "warning", "warn", "project_rule", "advisory"}:
    return "warning"
  if lowered == "info":
    return "info"
  return "warning"


@dataclass(frozen=True)
class SourceSpan:
  line: int
  column: int
  end_line: int
  end_column: int
  json_pointer: str | None = None

  def as_dict(self) -> dict[str, Any]:
    data = {"line": self.line, "column": self.column,
            "end_line": self.end_line, "end_column": self.end_column}
    if self.json_pointer:
      data["json_pointer"] = self.json_pointer
    return data

  def to_lsp_range(self) -> dict[str, Any]:
    start_line = max(0, self.line - 1)
    start_char = max(0, self.column - 1)
    end_line = max(start_line, self.end_line - 1)
    end_char = max(start_char + 1 if end_line == start_line else 0, self.end_column - 1)
    return {"start": {"line": start_line, "character": start_char},
            "end": {"line": end_line, "character": end_char}}


@dataclass(frozen=True)
class EntityAnchor:
  entity_id: str | None = None
  object_path: str | None = None
  prim_path: str | None = None

  def as_dict(self) -> dict[str, Any]:
    data = {}
    if self.entity_id:
      data["entity_id"] = self.entity_id
    if self.object_path:
      data["object_path"] = self.object_path
    if self.prim_path:
      data["prim_path"] = self.prim_path
    return data


@dataclass(frozen=True)
class RelatedLocation:
  file: str
  span: SourceSpan
  message: str

  def as_dict(self) -> dict[str, Any]:
    return {"file": self.file, "span": self.span.as_dict(), "message": self.message}


@dataclass(frozen=True)
class Diagnostic:
  rule: str
  status: str
  file: str
  message: str
  object: str | None = None
  line: int | None = None
  column: int | None = None

  def as_dict(self) -> dict[str, Any]:
    result = {"rule": self.rule, "status": self.status, "file": self.file,
              "object": self.object, "message": self.message}
    if self.line is not None:
      result["line"] = self.line
    if self.column is not None:
      result["column"] = self.column
    return result


@dataclass(frozen=True)
class EngineeringDiagnostic:
  rule_id: str
  tier: str
  severity: str
  status: str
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
    data = {"rule_id": self.rule_id, "tier": self.tier, "severity": self.severity,
            "status": self.status, "file": self.file, "message": self.message, "source": self.source}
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
    extra: dict[str, Any] = {"rule_id": self.rule_id, "tier": self.tier, "status": self.status}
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
    result = {"range": span.to_lsp_range(), "severity": _LSP_SEVERITY.get(self.severity, 1),
              "code": self.rule_id, "source": self.source, "message": message, "data": extra}
    if self.related:
      result["relatedInformation"] = [
        {"location": {"uri": uri_resolver(item.file) if callable(uri_resolver) else item.file,
                      "range": item.span.to_lsp_range()}, "message": item.message}
        for item in self.related
      ]
    return result
