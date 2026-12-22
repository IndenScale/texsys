"""Closed, auditable engineering reviews over an immutable assessment scope and a data-only candidate."""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import product
import json
import math
from pathlib import Path
from typing import Any

from texsys.evidence import canonical_json_digest, file_digest
from texsys.package_runtime import load_project_provider
from texsys.project import ProjectError
from texsys.status import ERROR, FAIL, INDETERMINATE, PASS, combine_statuses
from texsys.strict_json import load

VERSION = "texsys.assessment/1"
CORE = ("__init__", "assessment", "strict_json", "status", "evidence", "package_runtime", "dependencies",
        "project", "registry", "component_exports", "distribution", "library")
RELATIONS = {"<=": lambda a, b: b - a, ">=": lambda a, b: a - b, "==": lambda a, b: -abs(a - b)}


class MissingEvidence(ValueError):
  """A value or applicability domain is unknown. It must never be filled from another design."""


class InvalidDesign(ValueError):
  """An unambiguous violation of the submitted design contract."""


def require(condition: bool, reason: str) -> None:
  if not condition:
    raise InvalidDesign(reason)


def finite(value: Any) -> bool:
  return type(value) in (float, int) and -1e100 <= value <= 1e100


def fields(obj, required, where, *, optional=()):
  """Fail closed on extra fields and preserve absent observations as unknown."""
  if not isinstance(obj, dict):
    raise ValueError(f"{where} 应为对象")
  extra = set(obj) - set(required) - set(optional)
  require(not extra, f"{where} 含未许可字段 {sorted(extra)}")
  missing = [key for key in required if obj.get(key) is None]
  if missing:
    raise MissingEvidence(f"{where} 缺少 {sorted(missing)}")
  return obj


def number(value, where, *, minimum=None, maximum=None):
  if value is None:
    raise MissingEvidence(f"{where} 缺值")
  if not finite(value):
    raise ValueError(f"{where} 应为有限数值")
  if minimum is not None:
    require(value >= minimum, f"{where} 低于 {minimum}")
  if maximum is not None:
    require(value <= maximum, f"{where} 超过 {maximum}")
  return value


def choice(mapping, key, where):
  if not isinstance(key, str):
    raise ValueError(f"{where} 型号应为字符串")
  if key not in mapping:
    raise MissingEvidence(f"{where} 无适用的型号数据 {key!r}")
  return mapping[key]


def scope(contract: dict) -> dict[tuple[str, str, str], dict]:
  """Expand the authority's required matrix independently of which rows a solver happens to return."""
  if contract.get("format") != "texsys.brief/1":
    raise ProjectError("Unsupported assessment brief.")
  sources = contract["provenance"]
  if (not isinstance(sources, list) or not sources
      or any(not isinstance(s, dict) or not all(isinstance(s.get(k), str) and s[k].strip()
             for k in ("id", "source", "fields")) for s in sources)):
    raise ProjectError("Missing provenance in assessment brief.")
  known = {s["id"] for s in sources}
  if len(known) != len(sources):
    raise ProjectError("Duplicate assessment basis.")
  for field_name in ("assumptions", "obligations"):
    entries = contract[field_name]
    if not isinstance(entries, list) or not entries or not all(isinstance(s, str) and s.strip() for s in entries):
      raise ProjectError("Missing review boundary: " + field_name)
  expected = {}
  groups = contract["groups"]
  for name, values in groups.items():
    if (not isinstance(values, list) or not values or not all(isinstance(x, str) and x for x in values)
        or len(values) != len(set(values))):
      raise ProjectError(f"Invalid or empty assessment group {name}.")
  for rule, item in contract["criteria"].items():
    if item["op"] not in RELATIONS or not item["unit"] or item["basis"] not in known or not item["title"]:
      raise ProjectError(f"Incomplete review criterion: {rule}")
    for target, case in product(groups[item["objects"]], groups[item["cases"]]):
      expected[rule, target, case] = item
  if not expected:
    raise ProjectError("Review scope must contain at least one criterion.")
  return expected


def bind(contract, signatures, model):
  """Check the provider's supported units and predicates independently of a mutable brief."""
  if model != contract["model"]:
    raise ProjectError("Unsupported provider model revision.")
  required = {}
  for (objects, cases, op, unit), names in signatures.items():
    for name in names.split():
      if name in required:
        raise ProjectError("Duplicate provider criterion " + name)
      required[name] = (objects, cases, op, unit)
  actual = {k: tuple(v[x] for x in ("objects", "cases", "op", "unit")) for k, v in contract["criteria"].items()}
  if actual != required:
    bad = sorted(k for k in actual.keys() | required.keys() if actual.get(k) != required.get(k))
    raise ProjectError(f"Provider criterion semantics mismatch: {bad}")


@dataclass
class Review:
  expected: dict
  entries: dict = field(default_factory=dict)
  facts: dict = field(default_factory=dict)
  quantities: list = field(default_factory=list)
  shapes: list = field(default_factory=list)
  metrics: dict = field(default_factory=dict)

  def measure(self, rule, target, case, value, limit, *, detail=None, uncertainty=0, missing=None):
    key = rule, target, case
    if key not in self.expected or key in self.entries:
      raise ProjectError(f"Undeclared or duplicate observation: {key!r}")
    criterion = self.expected[key]
    margin = None
    if value is None or limit is None:
      if not missing:
        raise ProjectError(f"Missing observation has no explanation: {key!r}")
      status = INDETERMINATE
    else:
      if not all(finite(v) for v in (value, limit, uncertainty)) or uncertainty < 0:
        raise ArithmeticError(f"Invalid observation at {key!r}")
      margin = RELATIONS[criterion["op"]](value, limit)
      status = PASS if margin >= uncertainty else FAIL if margin < -uncertainty else INDETERMINATE
      if status == INDETERMINATE:
        missing = "误差区间跨越限值"
    self.entries[key] = dict(status=status, value=value, limit=limit, margin=margin,
                             uncertainty=uncertainty, detail=detail, reason=missing)

  def item(self, target, part, qty, unit, unit_cost, **dimensions):
    if not finite(qty) or qty <= 0 or not finite(unit_cost) or unit_cost < 0:
      raise ArithmeticError(f"Invalid material quantity or price for {target}")
    self.quantities.append(dict(target=target, part=part, quantity=qty, unit=unit, unit_cost=unit_cost,
                                cost=unit_cost * qty, dimensions=dimensions))

  def box(self, target, layer, center, size, **extra):
    if len(center) != 3 or len(size) != 3 or not all(finite(v) for v in (*center, *size)) or min(size) <= 0:
      raise ArithmeticError(f"Invalid box for {target}")
    self.shapes.append(dict(target=target, layer=layer, center_mm=list(center), size_mm=list(size), **extra))

  def finish(self, issue=None):
    rows = []
    for key, criterion in self.expected.items():
      rule, target, case = key
      row = self.entries.get(key, dict(status=INDETERMINATE, value=None, limit=None, margin=None,
                                      uncertainty=None, detail=None, reason="未得到要求的观测"))
      rows.append(dict(rule=rule, target=target, case=case, title=criterion["title"], op=criterion["op"],
                       unit=criterion["unit"], basis=criterion["basis"], **row))
    statuses = [r["status"] for r in rows]
    if issue:
      statuses.append(issue["status"])
    status = combine_statuses(statuses)
    if self.quantities and not issue:
      self.metrics["cost"] = math.fsum(row["cost"] for row in self.quantities)
    if any(not finite(value) for value in self.metrics.values()):
      raise ArithmeticError("Invalid quality metric.")
    return dict(status=status, checks=rows, issue=issue, facts=self.facts,
                bom=self.quantities, geometry=self.shapes, metrics=self.metrics,
                eligible_for_ranking=status == PASS and bool(self.quantities), observed=len(self.entries), required=len(rows))


def evaluate(contract: dict, design: Any, provider) -> dict:
  review = Review(scope(contract))
  issue = None
  try:
    # Canonical iteration order keeps projections invariant under harmless JSON key permutations.
    provider(contract, json.loads(json.dumps(design, ensure_ascii=False, sort_keys=True, allow_nan=False)), review)
  except (InvalidDesign, MissingEvidence, ArithmeticError, ValueError, TypeError, KeyError, IndexError) as exc:
    status = FAIL if isinstance(exc, InvalidDesign) else INDETERMINATE if isinstance(exc, MissingEvidence) else ERROR
    issue = {"status": status, "reason": str(exc), "type": type(exc).__name__}
  return review.finish(issue)


def implementation() -> dict:
  here = Path(__file__).parent
  return {**{name: file_digest(here / f"{name}.py") for name in CORE},
          "policy": file_digest(here / "assets" / "distribution-policy.json")}


def assess(project: Path, candidate: Path | None = None, *, contract_file: Path | None = None) -> dict:
  """The project and brief are controlled by the examiner. The submission is a single JSON file."""
  root = project.resolve()
  contract_file = contract_file or root / "src/brief.json"
  source = candidate or root / "src/design.json"
  for file in [root / "texsys.toml", root / "texsys.lock", contract_file]:
    if not file.is_file() or file.is_symlink():
      raise ProjectError(f"Missing or linked assessment basis: {file.name}")
  contract = load(contract_file)
  authority = {
    "contract": file_digest(contract_file),
    "manifest": file_digest(root / "texsys.toml"),
    "lock": file_digest(root / "texsys.lock"),
    "engine": canonical_json_digest(implementation()),
    "model": contract["model"], "profile": contract["id"], "domain": contract["domain"],
  }
  provider = load_project_provider(root, "texsys.assessment", contract["domain"])
  checksum = None
  design = None
  if not source.exists() and not source.is_symlink():
    result = Review(scope(contract)).finish({"status": INDETERMINATE, "reason": "未提交设计"})
  else:
    try:
      design = load(source, max_bytes=512 * 1024)
    except (ValueError, OSError) as exc:
      result = Review(scope(contract)).finish({"status": ERROR, "reason": str(exc)})
    else:
      checksum = canonical_json_digest(design)
      result = evaluate(contract, design, provider)
  identity = {"basis": authority, "candidate": checksum}
  obligations = contract["obligations"]
  payload = {
    "format": VERSION, **identity, "input_digest": canonical_json_digest(identity),
    "scope": contract["title"], "provenance": contract["provenance"], "assumptions": contract["assumptions"],
    **result, "product": {"status": combine_statuses([result["status"], INDETERMINATE]),
                         "pending": obligations, "released": False},
  }
  # Catch invalid solver outputs before the reward writer or a presentation can consume them.
  json.dumps(payload, ensure_ascii=False, allow_nan=False)
  return {**payload, "digest": canonical_json_digest(payload)}
