"""Read the logical equipment inventory and reciprocal outlet schedule. Locations and endpoint names stay local."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from functools import lru_cache
import re
import tomllib
import unicodedata

from bootstrap import HOME
from pint import UnitRegistry
from texsys.strict_json import loads
from texsys.environments.contracts import Outside, require
from texsys.evidence import canonical_json_digest as fingerprint

PROFILE = tomllib.loads((HOME / "roles.toml").read_text())


@lru_cache(maxsize=1)
def registry():
  return UnitRegistry(non_int_type=Decimal)


def power(text, allowed):
  """Parse only explicit power units. No default when a number is dimensionless."""
  require(type(text) is str and len(text) <= 40, "limit_untyped")
  match = re.fullmatch(r"\s*([0-9]{1,8}(?:\.[0-9]{1,9})?)\s*(mW|W|kW)\s*", text)
  require(match and match[2] in allowed, "limit_unit")
  mw = registry().Quantity(Decimal(match[1]), match[2]).to("mW").magnitude
  require(0 < mw <= 100_000_000 and mw == mw.to_integral_exact(), "limit_range_or_precision")
  return int(mw)


def token(value):
  require(
    isinstance(value, str)
    and 0 < len(value) <= 180
    and value == value.strip()
    and value.casefold() not in {"tbd", "none", "null", "unknown", "n/a", "?"}
    and all(unicodedata.category(c) not in ("Cc", "Cf") for c in value),
    "invalid_token",
  )
  return value


def port(value):
  require(
    type(value) is int
    and 0 <= value <= 1_000_000
    or isinstance(value, str)
    and re.fullmatch(r"0|[1-9][0-9]{0,5}|1000000", value),
    "invalid_outlet",
  )
  return int(value)


@dataclass
class Device:
  source: str
  name: str
  group: str | None = None
  modules: tuple = ()
  demand: int | None = None
  plugs: set = field(default_factory=set)
  instruments: set = field(default_factory=set)
  issues: set = field(default_factory=set)

  @property
  def supported(self):
    return (
      bool(self.modules) and self.demand is not None and bool(self.plugs) and not self.issues - {"unassigned_group"}
    )


def modules(vocab, doc, item):
  schema = vocab["module"]
  values = doc.get(vocab["equipment"]["modules"])
  if values is None or values == {}:
    item.issues.add("no_module_declaration")
    return
  require(isinstance(values, dict) and len(values) <= vocab["exercise"]["max_modules"], "invalid_modules")
  parts = []
  keys = set()
  power_values = []
  for k, p in sorted(values.items()):
    token(k)
    require(isinstance(p, dict), "invalid_module")
    identifier = token(p.get(schema["identity"]))
    require(identifier not in keys, "duplicate_module")
    keys.add(identifier)
    m = p.get(schema["memory_bytes"])
    require(type(m) is int and 0 < m < 2**60, "module_capacity")
    maker = token(p.get(schema["maker"]))
    model = token(p.get(schema["model"]))
    require(
      not re.search(r"\b(?:virtual|vGPU|MIG|partition|slice|logical|shared)\b", model, re.I), "nonphysical_module"
    )
    parts.append((maker, model, m))
    try:
      power_values.append(power(p.get(schema["limit"]), schema["units"]))
    except Outside as exc:
      item.issues.add(str(exc))
  item.modules = tuple(sorted(parts))
  if len(power_values) == len(parts):
    item.demand = sum(power_values)


def input_edges(vocab, doc, item):
  schema = vocab["connection"]
  slots = doc.get(vocab["equipment"]["network"])
  require(isinstance(slots, list) and bool(slots), "no_input_schedule")
  require(len(slots) <= vocab["exercise"]["max_connectors"], "oversized_input_schedule")
  for slot in slots:
    require(isinstance(slot, dict), "invalid_input")
    pair = (token(slot.get(schema["key"])), port(slot.get(schema["outlet"])))
    require(pair not in item.plugs | item.instruments, "duplicate_input")
    if schema["role"] in slot:
      require(slot[schema["role"]] in schema["instrument"], "unknown_input_role")
      item.instruments.add(pair)
    else:
      item.plugs.add(pair)
  require(item.plugs, "only_instruments")


def output_edges(vocab, doc):
  schema = vocab["source"]
  mapping = doc.get(schema["loads"])
  require(isinstance(mapping, dict) and bool(mapping), "absent_output_schedule")
  require(len(mapping) <= vocab["exercise"]["max_devices"], "oversized_output_schedule")
  positions = {}
  for outlet, v in mapping.items():
    key = port(outlet)
    values = v if isinstance(v, list) else [v]
    require(0 < len(values) <= vocab["exercise"]["max_devices"], "empty_or_oversize_outlet")
    ids = [token(x.get(schema["member"]) if isinstance(x, dict) else x) for x in values]
    require(len(set(ids)) == len(ids), "duplicate_output")
    require(key not in positions, "ambiguous_outlet")
    positions[key] = set(ids)
  return positions


def classify(doc, vocab):
  require(isinstance(doc, dict), "unsupported_record")
  kinds = [k for k in ("equipment", "source") if doc.get(vocab[k]["role"]) == vocab[k]["kind"]]
  require(len(kinds) == 1, "unknown_or_ambiguous_record")
  role = kinds[0]
  return role, token(doc.get(vocab[role]["key"]))


def records(units, vocab):
  index = defaultdict(list)
  failures = {}
  for u in units.values():
    try:
      require(not u.log and u.source.size <= 4 * 1024**2, "unbound_attachment_or_size")
      doc = loads(u.source.read().decode("utf-8-sig"))
      role, name = classify(doc, vocab)
      index[(role, name)].append((u.source.seal, doc))
    except Outside as exc:
      failures[u.key] = str(exc)
    except ValueError:
      failures[u.key] = "malformed_object"
  machines = {}
  sockets = {}
  skipped = {}
  duplicates = set()
  for (role, name), group in sorted(index.items()):
    if len(group) > 1:
      duplicates.add((role, name))
      failures.update({key: "conflicting_" + role + "_id" for key, _ in group})
      continue
    key, doc = group[0]
    if role == "source":
      try:
        sockets[name] = output_edges(vocab, doc)
      except Outside as exc:
        skipped[name] = str(exc)
      continue
    row = Device(key, name)
    try:
      row.group = token(doc.get(vocab["equipment"]["group"]))
    except Outside:
      row.issues.add("unassigned_group")
    for action in (modules, input_edges):
      try:
        action(vocab, doc, row)
      except Outside as exc:
        row.issues.add(str(exc))
    machines[name] = row
  return machines, sockets, skipped, failures, duplicates


def inverse(devices, sources):
  """A named device must account for *all* its receipts. Failures do not drop a conflicting outlet."""
  reported = defaultdict(set)
  modes = defaultdict(set)
  active = set()
  for name, ports in sources.items():
    for outlet, claims in ports.items():
      for load in claims:
        reported[load].add((name, outlet))
  for uid, device in devices.items():
    for p in device.plugs:
      modes[p[0]].add("supply")
      active.add((uid, *p))
    for p in device.instruments:
      modes[p[0]].add("meter")
  for uid, device in devices.items():
    incoming = device.plugs | device.instruments
    claimed = reported.get(uid, set())
    if incoming - claimed:
      device.issues.add("missing_inverse_claim")
    if claimed - incoming:
      device.issues.add("extra_inverse_claim")
    if any(len(modes[p]) != 1 for p, q in incoming):
      device.issues.add("mixed_resource_roles")
    for p, q in incoming:
      coowners = sources.get(p, {}).get(q, set())
      if any(
        other not in devices or (p, q) not in devices[other].plugs | devices[other].instruments for other in coowners
      ):
        device.issues.add("unresolved_shared_outlet")
  outgoing = {(u, p, q) for u, source in reported.items() for p, q in source}
  probes = {(u, p, q) for u, d in devices.items() for p, q in d.instruments}
  return dict(
    supply_claims=len(active),
    instrument_claims=len(probes),
    reverse_claims=len(outgoing),
    reciprocal_supply=len(outgoing & active),
    reciprocal_instruments=len(outgoing & probes),
    unmatched_outgoing=len(outgoing - active - probes),
    unmatched_incoming=len((active | probes) - outgoing),
    out_of_scope_loads=len(reported.keys() - devices.keys()),
    mixed_sources=sum(len(roles) > 1 for roles in modes.values()),
  )


def populations(devices):
  groups = defaultdict(list)
  for dev in devices.values():
    if dev.group:
      groups[dev.group].append(dev)
  census = {}
  for group, items in groups.items():
    candidates = [x.modules for x in items]
    status = "complete"
    if not any(candidates):
      status = "no_valid_modules"
    elif not all(candidates):
      status = "incomplete_population"
    elif len(set(candidates)) != 1:
      status = "mixed_population"
    elif len(items) < 2:
      status = "single_member"
    elif len(set(candidates[0])) != 1:
      status = "mixed_modules"
    census[group] = (status, items)
  return census


def projection(devices, sources):
  values = [v for v in devices.values() if v.supported]
  # Freeze an order that depends on physical statements, never on the submitted filenames or path order.
  values.sort(key=lambda x: x.source)
  refs = {k for v in values for k, _ in v.plugs}
  names = sorted(refs, key=fingerprint)
  index = {k: i for i, k in enumerate(names)}
  require(refs <= sources.keys(), "missing_reverse_table")
  facts = {
    "weights": [v.demand for v in values],
    "exclusive": [sorted({index[k] for k, p in v.plugs}) for v in values],
  }
  trace = dict(
    members=[v.source for v in values],
    modules=[len(v.modules) for v in values],
    connector_counts=[len(v.plugs) for v in values],
    n_resources=len(refs),
  )
  return facts, trace


def assemble(units, vocab=PROFILE):
  require(vocab.get("version") == 1, "unsupported_vocabulary")
  equipment, outputs, skipped, errors, duplicates = records(units, vocab)
  links = inverse(equipment, outputs)
  groups = populations(equipment)
  results = []
  # A corrupt or duplicate object can hide a member or an inverse claim. Neither aggregation is safe.
  tainted = bool(errors or duplicates)
  if not tainted:
    for status, members in groups.values():
      if status != "complete":
        continue
      n = len(members)
      count = len(members[0].modules)
      facts = {"nodes": n, "packages_per_node": count, "aggregate_packages": n * count}
      receipts = sorted(m.source for m in members)
      results.append((facts, receipts))
  results.sort(key=lambda pair: fingerprint(pair[1]))
  facts, trace = projection(equipment, outputs)
  concealed = any(reason != "absent_output_schedule" for reason in skipped.values())
  observations = dict(
    files=len(units),
    classified=len(equipment) + len(outputs) + len(skipped),
    devices=len(equipment),
    resources=len(outputs) + len(skipped),
    with_modules=sum(bool(d.modules) for d in equipment.values()),
    modules=sum(len(d.modules) for d in equipment.values()),
    with_ratings=sum(d.demand is not None for d in equipment.values()),
    matched_with_ratings=len(facts["weights"]),
    groups=len(groups),
    cohorts=dict(Counter(status for status, items in groups.values())),
    populations=len(results),
    connections=links,
    issues=dict(Counter(key for d in equipment.values() for key in d.issues)),
    roles_rejected=dict(Counter([*errors.values(), *skipped.values()])),
    tainted=tainted,
    unreadable_outlets=concealed,
  )
  return observations, results, None if tainted or concealed else (facts, trace)
