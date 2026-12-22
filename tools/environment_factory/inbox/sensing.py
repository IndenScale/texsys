"""Content dispatch for non-executable materials. Only the local frozen readers can issue facts."""

from __future__ import annotations
from copy import deepcopy
from dataclasses import dataclass, field, replace
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import tomllib

import contacts
from intake import STUDY, digest, encode
import resources
import system_records
import table_reader
from texsys.environments.contracts import Outside, recipes
from texsys.strict_json import load, loads

HOME = Path(__file__).resolve().parent
RULES = tomllib.loads((HOME / "profiles.toml").read_text())
LIMITS = RULES["policy"]
EVIDENCE = STUDY / "evidence/native/bridge-v2.json"


@dataclass
class Report:
  medium: str
  facts: dict = field(default_factory=dict)
  evidence: dict = field(default_factory=dict)
  stage: str = "facts"
  issues: list[str] = field(default_factory=list)
  support: dict = field(default_factory=dict)


def withheld(medium, reason, *, stage="partial", **evidence):
  return Report(medium, stage=stage, issues=[reason], evidence=evidence)


def decode(raw):
  try:
    return loads(raw.decode("utf-8-sig"))
  except ValueError as exc:
    raise Outside("duplicate_field" if str(exc).startswith("Duplicate JSON field:") else "malformed_json") from exc


def choose_json(doc):
  if not isinstance(doc, dict):
    return "unrecognized"
  layouts = doc.get("layouts")
  options = []
  if isinstance(layouts, dict):
    if isinstance(doc.get("matrix"), dict) and "keymap" in layouts:
      options.append("via")
    if set(RULES["qmk"]["identity"]).intersection(doc) and (
      "keymap" not in layouts or any(k.startswith("LAYOUT") for k in layouts)
    ):
      options.append("qmk")
  if set(RULES["training"]["required"]) <= doc.keys():
    # Both templates may carry division and system_type. The availability vocabulary disambiguates the two.
    training = system_records.Frame.read(STUDY / "structured/profile.toml")
    status = doc.get(training.fields["availability"])
    supported = isinstance(status, str) and status.strip().casefold() in training.available
    detailed = set(RULES["inference"]["required"]) <= doc.keys()
    options.append("inference" if detailed and not supported else "training")
  if len(options) > 1:
    return "ambiguous_json"
  return options[0] if options else "unrecognized"


def sniff(raw):
  sample = raw.removeprefix(b"\xef\xbb\xbf").lstrip()
  if sample.startswith(b"%PDF-"):
    return "pdf", None
  if re.match(rb"\(kicad_pcb(?:\s|\()", sample):
    return "board", None
  if sample.startswith((b"{", b"[")):
    if len(sample) > LIMITS["max_json_bytes"]:
      raise Outside("oversize_json")
    data = decode(raw)
    return choose_json(data), data
  if re.search(rb"(?i)<(?:!doctype\s+html|html|head|body|table)\b", sample[:8192]):
    return "html", None
  if b'"zmk,matrix-transform"' in sample and b"{" in sample:
    return "zmk", None
  return "unrecognized", None


def safe_keys(doc):
  keys = doc.get("layouts")
  if not isinstance(keys, dict) or not 1 <= len(keys) <= LIMITS["max_layouts"]:
    raise Outside("unresolved_layout")
  if not all(re.fullmatch(r"[\w]{1,96}", n, re.ASCII) for n in keys):
    raise Outside("layout_identity")
  return keys


def size_from_declaration(doc):
  size = doc.get("matrix_size")
  dims = None
  if size is not None:
    if not isinstance(size, dict) or not all(
      type(size.get(k)) is int and 1 <= size[k] <= 128 for k in ("rows", "cols")
    ):
      raise Outside("invalid_matrix_size")
    dims = (size["rows"], size["cols"])
  pins = doc.get("matrix_pins", {})
  split = doc.get("split", {})
  if not isinstance(split, dict) or not isinstance(pins, dict):
    raise Outside("matrix_attributes")
  factor = split.get("enabled", False)
  if type(factor) is not bool:
    raise Outside("split_flag")
  rows, cols, direct = (pins.get(k) for k in ("rows", "cols", "direct"))
  inferred = None
  if direct is not None:
    if (
      rows is not None
      or cols is not None
      or not isinstance(direct, list)
      or not direct
      or not all(isinstance(r, list) for r in direct)
      or len(set(map(len, direct))) != 1
    ):
      raise Outside("ambiguous_pins")
    inferred = (len(direct) * (1 + factor), len(direct[0]))
  elif rows is not None or cols is not None:
    if not isinstance(rows, list) or not isinstance(cols, list):
      raise Outside("incomplete_pin_banks")
    inferred = (len(rows) * (1 + factor), len(cols))
  if dims and inferred and dims != inferred:
    raise Outside("conflicting_matrix_size")
  return dims or inferred, direct


def qmk(doc):
  """Only explicit row and column tuples. Prefer a named published layout, never merge mutually exclusive options."""
  layouts = safe_keys(doc)
  dims, direct = size_from_declaration(doc)
  # Stable under a permutation of object keys. Alternate encodings remain named in the trace.
  title = "LAYOUT" if "LAYOUT" in layouts else sorted(layouts)[0]
  choice = layouts[title]
  keys = choice.get("layout") if isinstance(choice, dict) else None
  if (
    not isinstance(keys, list)
    or not keys
    or len(keys) > 512
    or not all(isinstance(k, dict) and "matrix" in k for k in keys)
  ):
    raise Outside("missing_logical_addresses")
  sites = [k["matrix"] for k in keys]
  if not all(isinstance(p, list) and len(p) == 2 and all(type(i) is int and 0 <= i < 128 for i in p) for p in sites):
    raise Outside("invalid_matrix_address")
  size = dims or (1 + max(p[0] for p in sites), 1 + max(p[1] for p in sites))
  obj = contacts.checked(*size, sites)
  if direct and any(not direct[r % len(direct)][c] for r, c in sites):
    raise Outside("direct_contact_missing_pin")
  obj.update(layout=title, variant="named_declaration", scan="logical", scope=RULES["qmk"]["scope"])
  trace = dict(
    selector="/layouts/" + title + "/layout",
    options=sorted(layouts),
    scope=obj["scope"],
    extents="declaration" if dims else "minimum_index_span",
    count=len(sites),
  )
  return Report("qmk", dict(matrix=obj), trace)


def firmware(kind, path, doc):
  if kind == "via":
    if not set(RULES["via"]["identity"]) <= doc.keys():
      raise Outside("incomplete_via_identity")
    if not isinstance(doc["layouts"].get("keymap"), list):
      raise Outside("via_format")
    for k in ("vendorId", "productId"):
      if not re.fullmatch(r"0x[0-9a-f]{1,4}", str(doc[k]), re.I):
        raise Outside("via_hardware_id")
    if not all(k in doc["matrix"] for k in ("rows", "cols")):
      raise Outside("via_dimensions")
    if not isinstance(doc["layouts"].get("labels", []), list):
      raise Outside("via_option_labels")
    if path.read_bytes().startswith(b"\xef\xbb\xbf"):
      raise Outside("via_input_encoding")
    matrix, trace = contacts.via(path, path.parent, None)
  else:
    body = contacts.strip_comments(path.read_text())
    if re.search(r"(?m)^\s*#\s*(?:if|ifdef|ifndef|elif|else)\b", body) or re.search(r"(?:col|row)-offset\s*=", body):
      raise Outside("conditional_transform")
    matrix, trace = contacts.zmk(path.parent, path.parent, None)
  matrix["scope"] = RULES[kind]["scope"]
  trace["scope"] = matrix["scope"]
  return Report(kind, dict(matrix=matrix), trace)


def submitted(kind, doc, raw, seal, observation):
  spec = RULES[kind]
  frame = system_records.Frame.read(STUDY / "structured/profile.toml")
  if kind == "inference":
    if doc.get("division") not in spec["divisions"]:
      raise Outside("outside_division")
    if not isinstance(doc.get("system_type"), str) or not doc["system_type"].strip():
      raise Outside("system_type_unknown")
    frame = replace(frame, name=spec["profile"], available=frozenset(spec["available"]), scope=spec["scope"])
  if frame.name != spec["profile"] or frame.scope != spec["scope"]:
    raise ValueError("Unsupported vocabulary")
  run = None
  if observation is not None:
    run = dict(seal=digest(observation), size=len(observation), complete=True)
    if not observation:
      raise Outside("empty_observation")
    if len(observation) > frame.max_bytes:
      raise Outside("observation_bound")
    if any(
      line.lstrip().startswith(frame.marker.rstrip()) and not line.startswith(frame.marker)
      for line in observation.splitlines()
    ):
      return withheld(kind, "malformed_marker", stage="quarantine")
  source = {"system": {"seal": seal}, "run": run}
  try:
    case, facts, trace = system_records.materialize(frame, raw, source, observation)
  except system_records.Unresolved as exc:
    return withheld(kind, str(exc), stage="quarantine" if "conflict" in str(exc) else "partial")
  if observation is not None and case["comparison"] in {"no_observation", "incomplete", "unknown"}:
    reason = "no_observation" if case["comparison"] == "no_observation" else "incomplete_observation"
    return Report(kind, facts, trace, "partial", [reason], {"observation": case["comparison"]})
  status, issues = "facts", []
  if "blocker" in case:
    issues = [case["blocker"]]
    status = "unsupported" if issues[0] == "no_multi_node_problem" else "quarantine"
  if status == "quarantine":
    facts = {}
  return Report(
    kind, facts, trace, status, issues, dict(observation=case["comparison"], multi_node=case["fields"]["units"] > 1)
  )


def support_inventory(known, records, claims):
  """Only matching roles at matching locations count. A subset of named partitions is not a second aggregate."""

  def amounts(x):
    return (x["nodes"], x["packages_per_node"], x["aggregate_packages"])

  def station(item):
    return (item["locator"].split("/")[0], *amounts(item["value"]))

  if isinstance(known, list):
    prior = claims.get("partition", [])
    if [x["value"] for x in prior] != known or len({x["locator"] for x in prior}) != len(prior):
      return None
    if len({station(x)[0] for x in records}) != len(records):
      return None
    original = {station(p) for p in prior}
    tier = {station(p) for p in records}
    if tier == original:
      return "all_named_partitions"
    if tier < original:
      return "subset_of_named_partitions"
    return None
  inventory = known.get("inventory", [])
  lines = claims.get("node_group", [])
  actual = sorted((v["locator"], v["value"]["nodes"], v["value"]["packages_per_node"]) for v in records)
  declared = sorted((v["locator"], v["value"]["nodes"], v["value"]["accelerators"]) for v in lines)
  if (
    inventory
    and actual == declared
    and len({x[0] for x in declared}) == len(declared)
    and sorted((v["nodes"], v["accelerators"]) for v in inventory) == sorted((x[1], x[2]) for x in actual)
    and sum(x[1] for x in actual) == known["nodes"]
    and all(x[2] == known["packages_per_node"] for x in actual)
  ):
    return "row_membership_and_aggregate"
  return None


def document(kind, path, seal):
  facts, trace = resources.extract(path.parent, dict(source=kind, path=path.name, seal=seal))
  warnings = trace["warnings"]
  if kind == "html":
    records, flags = table_reader.extract(path.read_bytes())
    trace["second_reading"] = dict(partitions=records, exceptions=flags)
    if records:
      new = [v["value"] for v in records]
      if facts.get("compute_pool"):
        closure = support_inventory(facts["compute_pool"], records, trace["claims"])
        if not closure:
          return Report(kind, {}, trace, "quarantine", ["competing_inventory_scopes"])
        trace["second_reading"]["closure"] = closure
      elif not facts and not any(s.startswith("conflict_") for s in warnings):
        facts = {"compute_pool": new}
        trace["warnings"] = [*warnings, "partition_only"]
  if not facts:
    return Report(kind, {}, trace, "partial", warnings or ["unresolved_document"])
  # Keep free text and document headings in the evidence layer, outside the agent's action context.
  list(recipes(facts))
  trace["selected_digest"] = digest(encode(facts))
  facts = deepcopy(facts)
  for role, observed in facts.items():
    for index, entity in enumerate(observed if isinstance(observed, list) else [observed], 1):
      if entity.get("scope"):
        trace.setdefault("object_labels", {})[f"{role}/{index}"] = entity["scope"]
        entity["scope"] = f"Material object {index}, role {role}"
      if role == "plant" and entity.get("distribution"):
        trace.setdefault("schedule_labels", {})[str(index)] = [row.get("type") for row in entity["distribution"]]
        entity["distribution"] = [dict(count=row["count"], kw=row["kw"]) for row in entity["distribution"]]
  trace["projected_digest"] = digest(encode(facts))
  return Report(kind, facts, trace)


def native(path, out, seal):
  from native import circuits, read_boards

  target = load(EVIDENCE)["environment"]
  actual = read_boards.environment()
  if any(actual[k] != target[k] for k in ("image", "kicad", "adapter", "plugin")):
    raise ValueError("Native bridge differs from frozen proof")
  out.mkdir()
  if read_boards.launch(path, actual["image"], out) != 0:
    return withheld("board", "native_load", stage="error")
  record = load(out / "report.json", max_bytes=48 * 1024**2)
  if record.get("source") != seal:
    raise ValueError("Board changed during readback")
  review = dict(native=circuits.drc_gate(record))
  try:
    facts, trace = circuits.observable(record)
  except Outside as exc:
    return Report("board", {}, {}, "unsupported", [str(exc)], review)
  trace.update(drc=review["native"], image=actual["image"])
  return Report("board", facts, trace, support=review)


def extract(raw: bytes, companion: bytes | None = None):
  """The parser sees neutral names in an empty directory, never the input directory or a Python module from it."""
  medium = "unknown"
  if not raw:
    return withheld(medium, "empty_source")
  if len(raw) > LIMITS["max_bytes"]:
    return withheld(medium, "exceeds_reader_bound", stage="unsupported")
  seal = digest(raw)
  try:
    medium, doc = sniff(raw)
    if medium == "unrecognized":
      return withheld(medium, "format_unknown", stage="unsupported")
    if medium == "ambiguous_json":
      return withheld(medium, "competing_input_types", stage="quarantine")
    if medium in ("training", "inference"):
      return submitted(medium, doc, raw, seal, companion)
    if companion is not None:
      return withheld(medium, "unexpected_companion", stage="quarantine")
    if medium == "qmk":
      return qmk(doc)
    suffix = {"board": ".kicad_pcb", "zmk": ".dtsi", "via": ".json", "html": ".html", "pdf": ".pdf"}[medium]
    with TemporaryDirectory() as tmp:
      folder = Path(tmp)
      path = folder / ("source" + suffix)
      path.write_bytes(raw)
      if medium in ("html", "pdf"):
        return document(medium, path, seal)
      if medium == "board":
        return native(path, folder / "observation", seal)
      return firmware(medium, path, doc)
  except (Outside, contacts.Unsupported) as exc:
    reason = str(exc)
    return withheld(
      medium, reason, stage="quarantine" if reason in {"conflicting_matrix_size", "duplicate_field"} else "unsupported"
    )
  except (subprocess.SubprocessError, FileNotFoundError) as exc:
    return withheld(medium, type(exc).__name__, stage="error")
