from texsys.diagnostic_types import (
  Diagnostic, EngineeringDiagnostic, EntityAnchor, RelatedLocation, SourceSpan, severity_from_status,
)


def test_diagnostic_severity_preserves_historical_status_mapping() -> None:
  assert severity_from_status("FAIL") == "error"
  assert severity_from_status("mandatory") == "error"
  assert severity_from_status("project_rule") == "warning"
  assert severity_from_status("advisory") == "warning"
  assert severity_from_status("info") == "info"
  assert severity_from_status("unknown") == "warning"


def test_formal_and_canonical_diagnostics_share_core_identity() -> None:
  from texsys.formal import Diagnostic as FormalDiagnostic

  assert FormalDiagnostic is Diagnostic


def test_lsp_and_legacy_views_preserve_locations() -> None:
  span = SourceSpan(2, 3, 2, 8, "/components/Root")
  item = EngineeringDiagnostic(
    rule_id="E_LOCATION", tier="tier1", severity="error", status="fail",
    file="src/root.sdl.json", message="bad location", span=span,
    anchor=EntityAnchor(entity_id="Root"),
    related=(RelatedLocation("src/other.sdl.json", SourceSpan(1, 1, 1, 2), "related"),),
  )
  legacy = Diagnostic("E_LOCATION", "fail", "src/root.sdl.json", "bad location", "Root", 2, 3).as_dict()
  assert legacy["line"] == 2 and legacy["column"] == 3
  lsp = item.to_lsp_diagnostic(uri_resolver=lambda path: f"file:///{path}")
  assert lsp["range"]["start"] == {"line": 1, "character": 2}
  assert lsp["data"]["entity_id"] == "Root"
  assert lsp["relatedInformation"][0]["location"]["uri"] == "file:///src/other.sdl.json"
