"""Use the locked SONiC offline routines and independently witness the assumed fault blocks."""

from __future__ import annotations
import ast
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
import io
import json
import re
import sys

UPSTREAM = "81fdea19ebc5372d05fdcd32a5aceabc8fce2e7b3659aa0db8e342a1797e9e3f"
ROLES = ("Ext", "Int", "Inb", "Rec", "Dpc")
RATES = (10, 25, 40, 50, 100, 200, 400, 800, 1600)


class Outside(ValueError):
  """Known limitation of a source or configuration."""


def need(condition, reason):
  if not condition:
    raise Outside(reason)


@dataclass(frozen=True)
class Port:
  name: str
  lanes: tuple[int, ...]
  index: int
  rate: int | None
  role: str


def decimal(v, maximum=65535):
  need(type(v) is str and re.fullmatch(r"(0|[1-9][0-9]{0,7})", v) and int(v) <= maximum, "numeric_field")
  return int(v)


def unique(items):
  out = {}
  for k, v in items:
    need(k not in out, "repeated_key")
    out[k] = v
  return out


def fail(value):
  raise Outside("nonfinite")


def strict(raw):
  try:
    v = json.loads(raw, object_pairs_hook=unique, parse_constant=fail)
  except (json.JSONDecodeError, RecursionError, OverflowError) as e:
    raise Outside("bad_json") from e
  need(type(v) is dict, "document_kind")
  return v


def numbers(source):
  need(type(source) is str and 0 < len(source) < 8000, "missing_lane_or_index")
  return tuple(decimal(x) for x in source.split(","))


def universal(raw):
  return io.StringIO(raw)


@lru_cache(maxsize=2)
def official(code):
  # No module initialization, host, database or path access. Only approved file readers.
  # The official source is an immutable build dependency, never a material from a task.
  if sha256(code).hexdigest() != UPSTREAM:
    raise ValueError("SONiC reader is not the registered tool")
  methods = {"parse_port_config_file", "BreakoutCfg", "readJson", "parse_platform_json_file", "get_child_ports"}
  constants = {
    "PORT_STR",
    "BRKOUT_MODE",
    "INTF_KEY",
    "OPTIONAL_HWSKU_ATTRIBUTES",
    "BRKOUT_PATTERN",
    "BRKOUT_PATTERN_GROUPS",
  }
  tree = ast.parse(code)
  selected = []
  values = {}
  for node in tree.body:
    if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in methods:
      selected.append(node)
    if (
      isinstance(node, ast.Assign)
      and len(node.targets) == 1
      and isinstance(node.targets[0], ast.Name)
      and node.targets[0].id in constants
    ):
      values[node.targets[0].id] = ast.literal_eval(node.value)
  if set(values) != constants or {n.name for n in selected} != methods:
    raise ValueError("Changed offline dependency")
  selected_tree = ast.Module(body=selected, type_ignores=[])
  namespace = dict(values, open=universal, json=json, re=re, sys=sys, __name__="pinned_sonic_parser")
  exec(compile(selected_tree, "sonic-config-engine/portconfig.py", "exec"), namespace)
  return namespace


def row(name, lanes, index, speed, role):
  need(role in ROLES, "unknown_role")
  need(re.fullmatch(r"Ethernet(?:[0-9]{1,6}|-[A-Za-z]+[0-9]+)", name), "unsupported_port_name")
  need(role != "Ext" or re.fullmatch(r"Ethernet[0-9]+", name), "unknown_external")
  need(len(lanes) == len(set(lanes)) and 0 < len(lanes) <= 32, "bad_lanes")
  need(speed is None or 1 <= speed <= 1600000, "bad_speed")
  return Port(name, lanes, index, speed, role)


def normalized(ports):
  out = {}
  lanes = set()
  for p in ports:
    need(p.name not in out, "duplicate_port")
    need(not lanes.intersection(p.lanes), "reused_lane")
    out[p.name] = p
    lanes.update(p.lanes)
  need(0 < len(out) <= 4096, "port_count")
  return out


def reconcile(entries, native):
  observed = normalized(entries)
  need(observed.keys() == native.keys(), "reader_port_names")
  aliases = set()
  for name, p in observed.items():
    d = native[name]
    need(d["alias"] not in aliases, "alias_collision")
    aliases.add(d["alias"])
    need(
      d["lanes"] == ",".join(map(str, p.lanes))
      and int(d["index"]) == p.index
      and d.get("role", "Ext") == p.role
      and (int(d["speed"]) if "speed" in d else None) == p.rate,
      "reader_fields",
    )
  return observed


def fixed(text, reader):
  header = None
  values = []
  for raw in text.splitlines():
    if not raw.strip():
      continue
    if raw.startswith("#"):
      names = raw.lstrip("#").split()
      if "name" in names:
        need(
          header is None and not values and len(set(names)) == len(names) and {"lanes", "name", "index"} <= set(names),
          "column_names",
        )
        header = names
      continue
    fields = raw.split()
    need(header and len(fields) == len(header), "short_or_unlabelled_row")
    d = dict(zip(header, fields, strict=True))
    need("admin_status" not in d, "administrative_override")
    values.append(
      row(
        d["name"],
        numbers(d["lanes"]),
        decimal(d["index"]),
        decimal(d["speed"], 1600000) if "speed" in d else None,
        d.get("role", "Ext"),
      )
    )
  need(header and values, "no_ports")
  native = reader["parse_port_config_file"](text)[0]
  return reconcile(values, native)


def rate(token):
  return decimal(token[:-1], 1600) * 1000 if token.endswith("G") else decimal(token, 1600000)


def parts(text, n, *, active=True):
  need(type(text) is str and 0 < len(text) <= 512, "mode_notation")
  fields = []
  for field in text.split("+"):
    m = re.fullmatch(
      r"([1-9][0-9]?)x([1-9][0-9]{0,5}G?)(?:\[([1-9][0-9]{0,5}G?(?:,[1-9][0-9]{0,5}G?)*)\])?(?:\(([1-9][0-9]?)\))?",
      field,
    )
    need(m, "mode_notation")
    count, speed, other, width = m.groups()
    total = int(width or n)
    count = int(count)
    need(0 < total <= n and total % count == 0, "fractional_lane")
    alternatives = tuple(rate(v) for v in other.split(",")) if other else ()
    need(len(set(alternatives)) == len(alternatives), "mode_alias")
    fields.append((count, rate(speed), alternatives, total))
  assigned = sum(v[-1] for v in fields)
  need(assigned == n if active else assigned <= n, "partial_parent")
  return tuple(fields)


def parent_rows(platform):
  roots = strict(platform).get("interfaces")
  need(type(roots) is dict and 0 < len(roots) <= 1024, "missing_platform")
  bank = {}
  seen = set()
  for name, info in roots.items():
    need(re.fullmatch(r"Ethernet(?:0|[1-9][0-9]{0,5})", name) and type(info) is dict, "platform_port")
    lanes = numbers(info.get("lanes"))
    idx = numbers(info.get("index"))
    need(
      len(lanes) == len(idx) == len(set(lanes)) and not seen.intersection(lanes) and 0 < len(lanes) <= 32,
      "platform_conflict",
    )
    seen.update(lanes)
    bank[name] = (lanes, idx, info.get("breakout_modes"))
  return bank


def dynamic(hwsku, platform, reader):
  roots = parent_rows(platform)
  start = strict(hwsku).get("interfaces")
  need(type(start) is dict and start and start.keys() <= roots.keys(), "unknown_default")
  listed = []
  for name, data in start.items():
    lanes, index, modes = roots[name]
    need(type(modes) is dict and 0 < len(modes) <= 256 and type(data) is dict, "no_modes")
    need(
      data.keys() <= {"default_brkout_mode", "fec", "autoneg", "link_training", "role", "port_type", "subport"},
      "unknown_child_attribute",
    )
    chosen = parts(data.get("default_brkout_mode"), len(lanes))
    # Require a unique explicit mode with the same widths, speeds and options.
    matches = []
    for mode, names in modes.items():
      if parts(mode, len(lanes), active=False) == chosen:
        matches.append(names)
    need(
      len(matches) == 1
      and type(matches[0]) is list
      and len(matches[0]) == sum(v[0] for v in chosen)
      and all(type(v) is str and v for v in matches[0]),
      "unconfirmed_mode",
    )
    offset = 0
    for count, speed, alternates, width in chosen:
      segment = width // count
      for _ in range(count):
        child = "Ethernet" + str(int(name[8:]) + offset)
        listed.append(row(child, lanes[offset : offset + segment], index[offset], speed, data.get("role", "Ext")))
        offset += segment
    need(offset == len(lanes), "lane_accounting")
  normalized(listed)
  try:
    native = reader["parse_platform_json_file"](hwsku, platform)[0]
  except (ValueError, IndexError, TypeError, RuntimeError, KeyError, AttributeError) as e:
    raise Outside("native_disagreement") from e
  return reconcile(listed, native)


def combine(a, b):
  need(a.keys() == b.keys(), "static_dynamic_population")
  for k, p in a.items():
    other = b[k]
    need(
      p.lanes == other.lanes and p.role == other.role and (p.rate is None or p.rate == other.rate),
      "static_dynamic_conflict",
    )
    need(p.index == other.index, "static_dynamic_index")
  return b


def groups(ports, bank):
  # Compute the transitive closure of physical-index and parent-lane equivalences.
  parent = {v: k for k, (lanes, _, _) in bank.items() for v in lanes}
  components = {}

  def find(i):
    components.setdefault(i, i)
    while components[i] != i:
      components[i] = components[components[i]]
      i = components[i]
    return i

  chosen = []
  for name, p in ports.items():
    need(p.rate is not None or p.role != "Ext", "missing_rate")
    key = "index/" + str(p.index)
    find(key)
    if bank and (p.role == "Ext" or any(x in parent for x in p.lanes)):
      need(all(x in parent for x in p.lanes) and len({parent[x] for x in p.lanes}) == 1, "unknown_parent_lanes")
      left, right = sorted([find(key), find("parent/" + parent[p.lanes[0]])])
      components[right] = left
    # An ineligible row may still bridge a panel index to a lane parent.
    if p.role != "Ext" or p.rate < 10000:
      continue
    need(p.rate % 1000 == 0 and p.rate // 1000 in RATES, "speed_domain")
    chosen.append((name, key, p.rate // 1000))
  result = {}
  for name, key, value in sorted(chosen):
    result.setdefault(find(key), []).append([name, value])
  return [v for _, v in sorted(result.items())], dict(
    total=len(ports), eligible=len(chosen), occupied_lanes=sum(len(p.lanes) for p in ports.values())
  )


def confirm(inputs, reader):
  need(
    inputs.keys() <= {"fixed", "defaults", "platform"} and ("fixed" in inputs or "defaults" in inputs),
    "missing_port_map",
  )
  need("defaults" not in inputs or "platform" in inputs, "missing_platform")
  board = parent_rows(inputs["platform"]) if "platform" in inputs else {}
  table = fixed(inputs["fixed"], reader) if "fixed" in inputs else None
  profile = dynamic(inputs["defaults"], inputs["platform"], reader) if "defaults" in inputs else None
  view = "both" if table and profile else "static" if table else "breakout"
  selected = combine(table, profile) if table and profile else table or profile
  cells, proof = groups(selected, board)
  return cells, dict(proof, view=view, platform=bool(board), physical_groups=len(cells))
