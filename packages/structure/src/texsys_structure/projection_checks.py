"""Reopen the serialized coordination model and compare it with the source takeoff."""

from __future__ import annotations

from collections import Counter
import math
from pathlib import Path

from texsys.evidence import canonical_digest, file_digest
from texsys.status import combine_statuses


def merge_projection(report: dict, key: str, check: dict) -> None:
  report[key] = check
  report["status"] = combine_statuses([report["status"], check["status"]])
  for group in ("violations", "unresolved"):
    report.setdefault(group, []).extend(check[group])


def projection_result(rule: str, domain: str, target: str, source: str, kind: str) -> dict:
  return {"kind": kind, "source_digest": source, "rule": rule, "domain": domain, "target": target,
          "status": "pass", "violations": [], "unresolved": []}


def finding(result: dict, status: str, reason: str, message: str, **details) -> dict:
  item = {k: result[k] for k in ("rule", "domain", "target")}
  item.update(status=status, reason=reason, message=message, **details)
  result["violations" if status == "fail" else "unresolved"].append(item)
  result["status"] = combine_statuses([result["status"], status])
  return result


def verify_ifc_projection(path: Path, source: str, parts: list[dict], rule: str, domain: str) -> dict:
  """Reconstruct world AABBs and solid volumes using OCCT. This is not a fabricated-shape certification."""
  import ifcopenshell
  import ifcopenshell.geom
  import ifcopenshell.util.shape
  import ifcopenshell.util.unit
  import ifcopenshell.validate

  check = projection_result(rule, domain, path.name, source, "ifc-coordination-envelopes")
  check.update(schema=None, ifc_path=path.name, entity_count=0, express_valid=None, express_errors=[],
               verified_members=0, length_tolerance_m=1e-6, volume_relative_tolerance=1e-6,
               volume_absolute_tolerance_m3=1e-12, max_corner_error_m=0.0, max_volume_error_m3=0.0)
  if not path.is_file() or not source or not parts:
    return finding(check, "indeterminate", "missing-ifc-projection", "Missing IFC, source identity or part schedule.")
  if path.is_symlink() or path.resolve() != path.absolute():
    return finding(check, "fail", "linked-ifc", "IFC must be a regular build artifact.")
  check["schedule_digest"] = canonical_digest(parts)
  expected = {p["id"]: p for p in parts}
  if len(expected) != len(parts):
    return finding(check, "error", "ambiguous-part-identity", "Duplicate identities in source part schedule.")
  try:
    check["artifact_digest"] = file_digest(path)
    with path.open("rb") as stream:
      if not stream.read(128).lstrip().startswith(b"ISO-10303-21;"):
        return finding(check, "error", "ifc-validation-error", "Missing ISO-10303-21 exchange header.")
    doc = ifcopenshell.open(str(path))
    check["schema"] = doc.schema
    if doc.schema != "IFC4X3":
      return finding(check, "fail", "ifc-schema", f"Expected IFC4X3, got {doc.schema}.")
    logger = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(str(path), logger, express_rules=True)
    errors = [str(stmt) for stmt in logger.statements]
    check.update(express_valid=not errors, express_errors=errors)
    if errors:
      finding(check, "fail", "ifc-express", f"IFC4X3 EXPRESS validation failed: {errors[:3]}")
    projects = doc.by_type("IfcProject")
    if len(projects) != 1 or projects[0].Description != source:
      finding(check, "fail", "ifc-source-drift", "IFC project does not match current source digest.")
    if ifcopenshell.util.unit.calculate_unit_scale(doc) != 1.0:
      finding(check, "fail", "ifc-unit-drift", "Expected metre-based shape and placement coordinates.")
    elements = doc.by_type("IfcElement")
    check["entity_count"] = len(elements)
    counts = Counter(e.Name for e in elements)
    if counts != Counter(expected.keys()):
      finding(check, "fail", "ifc-inventory-drift", "IFC member identities differ from the source schedule.",
              missing=sorted(expected.keys() - counts.keys()), extra=sorted(str(k) for k in counts.keys() - expected.keys()),
              duplicates=sorted(str(k) for k, v in counts.items() if v > 1))
    settings = ifcopenshell.geom.settings()
    settings.set(settings.USE_WORLD_COORDS, True)
    for element in elements:
      row = expected.get(element.Name)
      if not row or counts[element.Name] != 1:
        continue
      if element.is_a() != row["ifc_class"] or element.Tag != row["sku"]:
        finding(check, "fail", "ifc-class-or-sku", f"{element.Name}: IFC class or SKU drift.", member=element.Name)
        continue
      if element.Representation is None or element.ObjectPlacement is None:
        finding(check, "indeterminate", "missing-ifc-body", f"{element.Name}: body or placement missing.", member=element.Name)
        continue
      shape = ifcopenshell.geom.create_shape(settings, element)
      vertices = ifcopenshell.util.shape.get_vertices(shape.geometry)
      measured = [*vertices.min(axis=0).tolist(), *vertices.max(axis=0).tolist()]
      expected_bounds = [*row["origin_m"], *(a + b for a, b in zip(row["origin_m"], row["size_m"], strict=True))]
      volume = float(ifcopenshell.util.shape.get_volume(shape.geometry))
      target_volume = math.prod(row["size_m"])
      if len(measured) != 6 or not all(math.isfinite(x) for x in (*measured, volume, *expected_bounds, target_volume)):
        return finding(check, "error", "invalid-ifc-measurement", f"{element.Name}: non-finite world geometry.")
      error = max(abs(a - b) for a, b in zip(measured, expected_bounds, strict=True))
      check["max_corner_error_m"] = max(check["max_corner_error_m"], error)
      check["max_volume_error_m3"] = max(check["max_volume_error_m3"], abs(volume - target_volume))
      if error > check["length_tolerance_m"] or not math.isclose(
        volume, target_volume, rel_tol=check["volume_relative_tolerance"], abs_tol=check["volume_absolute_tolerance_m3"]
      ):
        finding(check, "fail", "ifc-envelope-drift", f"{element.Name}: serialized envelope differs from source.",
                member=element.Name, expected_bounds_m=expected_bounds, observed_bounds_m=measured,
                source_envelope_m3=target_volume, observed_m3=volume)
      else:
        check["verified_members"] += 1
    if check["artifact_digest"] != file_digest(path):
      finding(check, "error", "ifc-changed-during-validation", "IFC changed during verification.")
  except Exception as exc:
    finding(check, "error", "ifc-validation-error", f"{type(exc).__name__}: {exc}")
  return check
