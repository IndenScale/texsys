"""A typed inventory and an independently scoped, line-oriented observation channel."""

from __future__ import annotations
from dataclasses import dataclass
import re
import tomllib
import unicodedata

from texsys.strict_json import loads
from allocation import allocation, attach
from scope import AMBIGUOUS


@dataclass(frozen=True)
class Frame:
  name: str
  marker: bytes
  max_bytes: int
  fields: dict
  available: frozenset
  optional: dict
  scope: str

  @classmethod
  def read(cls, path):
    raw = tomllib.loads(path.read_text())
    if raw["version"] != 1 or not raw["observation_marker"]:
      raise ValueError("Invalid vocabulary")
    names = [*raw["fields"].values(), *raw["optional"]["total"], *raw["optional"]["mixtures"]]
    if not all(isinstance(v, str) and v and v.isidentifier() for v in names) or len(names) != len(set(names)):
      raise ValueError("Ambiguous role mapping")
    return cls(
      raw["name"],
      raw["observation_marker"].encode("ascii"),
      raw["max_bytes"],
      raw["fields"],
      frozenset(x.casefold() for x in raw["available"]),
      raw["optional"],
      raw["scope"],
    )


class Unresolved(ValueError):
  pass


def count(value, role):
  if isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,7}", value.strip()):
    return int(value)
  if type(value) is int and 0 < value < 100_000_000:
    return value
  raise Unresolved("invalid_" + role)


def label(value, role):
  if (
    not isinstance(value, str)
    or not value.strip()
    or len(value) > 350
    or any(unicodedata.category(c) in ("Cc", "Cf") for c in value)
  ):
    raise Unresolved("missing_" + role)
  text = value.strip()
  if re.search(
    r"\b(?:n/?a|tbd|unknown|none|null|unspecified|todo|pending|placeholder|redacted)\b", text, re.I
  ) or text.casefold().startswith("unknown_"):
    raise Unresolved("unknown_" + role)
  if role in ("device_model", "cpu_model"):
    if not re.search(r"[a-z]", text, re.I) or not re.search(r"[0-9]", text):
      raise Unresolved("generic_" + role)
    comparable_text = unicodedata.normalize("NFKC", text)
    if AMBIGUOUS.search(comparable_text) or re.search(
      r"(?:\b(?:mig|vgpu|virtual|virtuali[sz]ed|slices?|partitioned|logical|emulated|shared|simulated|mixture|mixed|multiple|or|and|peak|prototype|max|fractional)\b|[;|/,]|\+(?=.+)|\b(?:\d+\s*[x×]|x\s+\d+|×\s*\d+)\b)",
      comparable_text,
      re.I,
    ):
      raise Unresolved("ambiguous_" + role)
  return text


def declaration(frame, raw):
  if len(raw) > frame.max_bytes:
    raise Unresolved("oversize")
  data = loads(raw.decode("utf-8"))
  if not isinstance(data, dict):
    raise Unresolved("object_required")
  if any(k in data for k in frame.optional["mixtures"]):
    raise Unresolved("heterogeneous")
  parsed = {}
  for key in ("owner", "model", "availability", "cpu_model", "device_model", "units", "devices", "cpus"):
    field = frame.fields[key]
    parsed[key] = (count if key in ("units", "devices", "cpus") else label)(data.get(field), key)
  if parsed["availability"].casefold() not in frame.available:
    raise Unresolved("outside_availability")
  if parsed["units"] > 100_000 or parsed["devices"] > 32 or parsed["cpus"] > 128:
    raise Unresolved("outside_numeric_scope")
  reported = {k: count(data[k], "total") for k in frame.optional["total"] if k in data}
  if any(v != parsed["units"] * parsed["devices"] for v in reported.values()):
    raise Unresolved("declared_total_conflict")
  return parsed, reported


def comparable(s):
  return tuple(re.findall(r"[a-z]+[0-9]+[a-z0-9]*|[a-z]+|[0-9]+", s.casefold()))


def match_models(a, b):
  first, second = comparable(a), comparable(b)
  if first == second and a.casefold().strip() == b.casefold().strip():
    return "exact"

  # A shared model token is evidence for review, never proof of identical variants.
  def codes(values):
    return {i for i in values if re.search("[a-z]", i) and re.search("[0-9]", i)}

  if codes(first) and codes(second) and codes(first).isdisjoint(codes(second)):
    return "model_conflict"
  numbers = [set(re.findall(r"[0-9]+", name)) for name in (a, b)]
  if numbers[0].isdisjoint(numbers[1]):
    return "model_conflict"

  def tags(words):
    groups = {}
    for word in words:
      match = re.fullmatch(r"([a-z]+)([0-9]+)([a-z0-9]*)", word)
      if match:
        groups.setdefault(match[1], set()).add((match[2], match[3]))
    return groups

  x, y = tags(first), tags(second)
  if any(x[p].isdisjoint(y[p]) for p in x.keys() & y.keys()):
    return "model_conflict"
  if not codes(first) and not codes(second) and not any(left <= right for left, right in (numbers, numbers[::-1])):
    return "model_conflict"
  return "alias_pending"


def log_record(frame, document, declared):
  if not isinstance(document, dict):
    return {"state": "incomplete", "fields": {}}
  values = {}
  issues = {}
  for key in ("units", "devices", "cpus", "cpu_model", "device_model"):
    col = frame.fields[key]
    try:
      if key in ("units", "devices", "cpus"):
        val = count(document.get(col), key)
        values[key] = val
        if val != declared[key]:
          issues[key] = "count_conflict"
      else:
        val = label(document.get(col), key)
        values[key] = val
        outcome = match_models(declared[key], val)
        if outcome != "exact":
          issues[key] = outcome
    except Unresolved:
      issues[key] = "unknown"
  for k in frame.optional["total"]:
    if k not in document:
      continue
    try:
      values[k] = count(document[k], "total")
      if values[k] != declared["units"] * declared["devices"]:
        issues[k] = "count_conflict"
    except Unresolved:
      issues[k] = "unknown"
  if any(k in document for k in frame.optional["mixtures"]):
    issues["scope"] = "mixture"
  return dict(state="exact", fields=values, issues=issues)


PRIORITY = (
  "allocation_conflict",
  "count_conflict",
  "model_conflict",
  "mixture",
  "malformed_record",
  "truncated_record",
  "unknown",
  "incomplete",
  "local_scope",
  "alias_pending",
  "exact",
)


def reconcile(frame, declared, raw, complete=True):
  if raw is None:
    return "no_log", []
  if len(raw) > frame.max_bytes:
    raise ValueError("Unbounded observation prefix")
  lines = raw.splitlines(keepends=True)
  records = []
  flags = set()
  offset = 0
  for i, line in enumerate(lines):
    first = offset
    offset += len(line)
    if line.startswith(b":::DLPAL "):
      census = allocation(line, i + 1)
      if census["status"] != "unknown" and (census["status"] != "consistent" or census["units"] != declared["units"]):
        flags.add("allocation_conflict")
        records.append(
          {"line": i + 1, "start": first, "end": offset, "allocation": census, "state": "allocation_conflict"}
        )
    if len(records) > 100:
      return "observation_overflow", []
    if not line.startswith(frame.marker):
      continue
    if not complete and offset == len(raw) and not line.endswith(b"\n"):
      item = {"state": "truncated_record"}
    else:
      try:
        value = loads(line[len(frame.marker) :].decode("utf-8"))
        item = log_record(frame, value, declared)
        attach(lines, i, frame, declared, item)
        states = {item["state"], *item.get("issues", {}).values()}
        item["state"] = next(s for s in PRIORITY if s in states)
      except ValueError:
        item = {"state": "malformed_record"}
    records.append({"line": i + 1, "start": first, "end": offset, **item})
    flags.add(item["state"])
    if len(records) > 100:
      return "observation_overflow", []
  if not records:
    return "no_observation", []
  return next(x for x in PRIORITY if x in flags), records


def materialize(frame, raw, info, log):
  parsed, totals = declaration(frame, raw)
  observation = info["run"] or {}
  status, rows = reconcile(frame, parsed, log, observation.get("complete", False))
  case = dict(
    fields=parsed,
    comparison=status,
    observations=len(rows),
    allocation_supported=any(
      item.get("allocation", {}).get("status") == "consistent" and item["allocation"]["units"] == parsed["units"]
      for item in rows
    )
    and status != "allocation_conflict",
    local_probe=any(item.get("local_probe", False) for item in rows),
  )
  if parsed["units"] < 2:
    case["blocker"] = "no_multi_node_problem"
  if status in (
    "allocation_conflict",
    "count_conflict",
    "model_conflict",
    "mixture",
    "malformed_record",
    "observation_overflow",
    "truncated_record",
  ):
    case["blocker"] = status
  evidence = dict(
    source=info["system"]["seal"],
    readings={frame.fields[k]: v for k, v in parsed.items()},
    totals=totals,
    profile=frame.name,
    scope=frame.scope,
    run=observation,
    comparison=status,
    rows=rows,
  )
  fact = {
    "nodes": parsed["units"],
    "packages_per_node": parsed["devices"],
    "aggregate_packages": parsed["units"] * parsed["devices"],
    "scope": frame.scope,
  }
  if totals:
    fact["reconciled_total"] = next(iter(totals.values()))
  return case, {"compute_pool": fact}, evidence
