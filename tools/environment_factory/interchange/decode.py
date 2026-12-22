"""Two decoders per table family. No filename, supplier or model selects engineering equations."""

from __future__ import annotations
from collections import defaultdict
import csv
from decimal import Decimal
from fractions import Fraction
from functools import lru_cache
from io import StringIO
import json
import math
from pathlib import Path
import re
import os
from shutil import which
import subprocess
import sys
import tomllib

import pint
import pyarrow as pa
from pyarrow import csv as arrow
import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from source_units import identity  # noqa:E402
from intake import encode, digest, file_sha  # noqa:E402


def fingerprint(obj):
  return digest(encode(obj))


class Unsupported(ValueError):
  pass


def expect(value, why):
  if not value:
    raise Unsupported(why)


def rules():
  doc = tomllib.loads((HERE / "fields.toml").read_text())
  expect(doc.pop("schema") == 1, "field_schema")
  return doc


def reader():
  exe = which("bun")
  if not exe:
    raise RuntimeError("Bun runtime unavailable")
  return Path(exe).resolve()


def toolchain():
  bun = reader()
  return dict(
    fields=file_sha(HERE / "fields.toml"),
    reader=file_sha(Path(__file__)),
    identity=file_sha(HERE / "source_units.py"),
    bridge=file_sha(HERE / "independent.ts"),
    bun=file_sha(bun),
    bun_version=subprocess.check_output([str(bun), "--version"], text=True).strip(),
    lock=file_sha(HERE.parent / "time_series/uv.lock"),
    decoder=[yaml.__version__, pa.__version__, pint.__version__],
  )


def supported_names(specs):
  names = set()
  for v in specs.values():
    names.update(v["match"])
    names.update(v["identity"])
    for rule in v["fields"].values():
      names.add(rule[1])
      if rule[0].startswith("mass_"):
        names.add(rule[2])
  return sorted(names)


def yaml_fields(text, names):
  # No aliases, custom tags, merge keys or duplicate keys, including unused nested fields.
  depth = 0
  for i, ev in enumerate(yaml.parse(text, Loader=yaml.CSafeLoader)):
    expect(
      i < 200000
      and not isinstance(ev, yaml.AliasEvent)
      and getattr(ev, "anchor", None) is None
      and getattr(ev, "tag", None) is None,
      "yaml_indirection",
    )
    if isinstance(ev, yaml.CollectionStartEvent):
      depth += 1
    elif isinstance(ev, yaml.CollectionEndEvent):
      depth -= 1
    expect(0 <= depth <= 48, "yaml_depth")
  root = yaml.compose(text, Loader=yaml.CSafeLoader)
  expect(isinstance(root, yaml.MappingNode), "object_expected")
  stack = [root]
  while stack:
    node = stack.pop()
    if isinstance(node, yaml.SequenceNode):
      stack.extend(node.value)
    elif isinstance(node, yaml.MappingNode):
      seen = set()
      for name, child in node.value:
        expect(isinstance(name, yaml.ScalarNode) and name.value != "<<" and name.value not in seen, "ambiguous_yaml")
        seen.add(name.value)
        stack.append(child)
  values = {}
  positions = {}
  for name, node in root.value:
    k = name.value
    if k not in names:
      continue
    expect(isinstance(node, yaml.ScalarNode), "scalar_required")
    v = node.value
    t = node.tag.rsplit(":", 1)[-1]
    if t in ("int", "float"):
      expect(len(v) <= 20 and re.fullmatch(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?", v), "noncanonical_number")
      v = Decimal(v)
    elif t == "bool":
      expect(v.lower() in ("true", "false"), "ambiguous_bool")
      v = v.lower() == "true"
    elif t != "str":
      raise Unsupported("unknown_scalar")
    values[k] = v
    positions[k] = [
      node.start_mark.line + 1,
      node.start_mark.column + 1,
      node.end_mark.line + 1,
      node.end_mark.column + 1,
    ]
  return values, positions


def same_fields(a, b):
  if not isinstance(b, dict) or a.keys() != b.keys():
    return False
  for k, v in a.items():
    if type(v) is Decimal:
      if type(b[k]) not in (int, Decimal) or b[k] != v:
        return False
    elif type(v) is not type(b[k]) or b[k] != v:
      return False
  return True


def yaml_replay(texts, names):
  if not texts:
    return []
  exe = reader()
  bridge = HERE / "independent.ts"
  process = subprocess.run(
    [str(exe), str(bridge), json.dumps(names)],
    input=encode(texts),
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
    timeout=120,
    cwd=HERE,
    env={"PATH": os.environ.get("PATH", ""), "BUN_CONFIG_NO_INSTALL": "1", "DO_NOT_TRACK": "1"},
  )
  if process.returncode:
    raise RuntimeError("Independent reader failed")
  data = json.loads(process.stdout, parse_float=Decimal)
  if type(data) is not list or len(data) != len(texts):
    raise RuntimeError("Short reader response")
  return data


def table(text, names):
  rows = csv.reader(StringIO(text, newline=""), strict=True)
  header = next(rows, [])
  expect(2 <= len(header) <= 256 and all(header) and len(set(header)) == len(header), "invalid_columns")
  values = next(rows, [])
  expect(len(values) == len(header) and next(rows, None) is None, "expected_one_record")
  alt = arrow.read_csv(
    pa.BufferReader(text.encode()),
    read_options=arrow.ReadOptions(use_threads=False),
    parse_options=arrow.ParseOptions(newlines_in_values=True),
    convert_options=arrow.ConvertOptions(column_types=dict.fromkeys(header, pa.string()), strings_can_be_null=False),
  )
  data = dict(zip(header, values, strict=True))
  expect(alt.column_names == header and alt.to_pylist() == [data], "table_divergence")
  return {k: v for k, v in data.items() if k in names}, {k: j + 1 for j, k in enumerate(header) if k in names}


@lru_cache(maxsize=1)
def units():
  return pint.UnitRegistry(non_int_type=Decimal)


MASS = {"kg": 1000, "g": 1, "lb": Fraction(45359237, 100000), "oz": Fraction(45359237, 1600000)}


@lru_cache(maxsize=8)
def factor(u):
  expect(type(u) is str and u in MASS, "unsupported_mass_unit")
  alternate = Fraction(units().Quantity(Decimal(1), u).to("gram").magnitude)
  if alternate != MASS[u]:
    raise RuntimeError("Unit registry disagrees with exact conversion")
  return alternate


def quantity(fields, rule):
  op, key, *extra = rule
  expect(key in fields, "missing_" + key)
  v = fields[key]
  if op == "positive_grid":
    multiplier, limit = extra
    expect(type(v) is Decimal, "nonnumeric_" + key)
    n = Fraction(v) * multiplier
    expect(n > 0, "nonpositive_" + key)
    expect(n.denominator == 1 and n <= limit, "outside_grid_" + key)
    return int(n)
  if op == "boolean":
    expect(type(v) is bool, "invalid_" + key)
    return v
  if op in ("mass_up", "mass_down"):
    expect(type(v) is Decimal and v > 0, "invalid_" + key)
    value = Fraction(v) * factor(fields.get(extra[0]))
    expect(0 < value <= 5_000_000, "outside_mass")
    return math.ceil(value) if op == "mass_up" else math.floor(value)
  if op == "count":
    expect(type(v) is str and re.fullmatch("[1-9][0-9]{0,3}", v) and int(v) <= extra[0], "invalid_" + key)
    return int(v)
  if op in ("labels", "one_label"):
    choices = extra[0]
    expect(type(v) is str, "invalid_" + key)
    selected = [j + 1 for j, token in enumerate(choices) if token in (v.split() if op == "one_label" else [v])]
    expect(len(selected) == 1, "alternative_or_missing_" + key)
    return selected[0]
  raise RuntimeError("Undefined projection")


def project(result, values, coords, specs, medium):
  choices = [(key, s) for key, s in specs.items() if s["source"] == medium and set(s["match"]) <= values.keys()]
  expect(len(choices) == 1, "unrecognised_or_mixed_format")
  key, spec = choices[0]
  result.update(schema=key, namespace=spec["namespace"], coordinates=coords, read=True)
  parts = []
  for n in spec["identity"]:
    v = values.get(n)
    expect(type(v) is str and identity(v), "ambiguous_identity")
    parts.append(identity(v))
  result["entity"] = fingerprint([spec["namespace"], parts])
  # Retain only measurements used by this projection, with original scalar precision.
  result["signals"] = {
    k: str(v) if type(v) is Decimal else v
    for k, v in values.items()
    if k not in spec["identity"] and k not in {"id", "slug"}
  }
  for label, rule in spec["fields"].items():
    try:
      result["facts"][label] = quantity(values, rule)
    except Unsupported as e:
      result["issues"].append(str(e))


def raw_batch(batch, specs=None):
  specs = rules() if specs is None else specs
  names = supported_names(specs)
  pending = {}
  out = {}
  for k, raw in sorted(batch.items()):
    r = out[k] = dict(source=digest(raw), issues=[], read=False, facts={})
    try:
      expect(1 <= len(raw) <= 1024**2 and b"\0" not in raw, "unsupported_media")
      text = raw.decode("utf-8-sig")
      first = text.strip().split("\n", 1)[0]
      if "," in first and not first.startswith(("#", "---")) and ":" not in first:
        project(r, *table(text, names), specs, "csv")
      else:
        pending[k] = (*yaml_fields(text, names), text)
    except Unsupported as e:
      r["issues"].append(str(e))
    except (yaml.YAMLError, pa.ArrowInvalid, UnicodeError, csv.Error, RecursionError):
      r["issues"].append("malformed_document")
  again = yaml_replay([d[2] for d in pending.values()], names)
  for (k, (values, coordinates, _)), b in zip(pending.items(), again, strict=True):
    try:
      expect(same_fields(values, b), "yaml_divergence")
      project(out[k], values, coordinates, specs, "yaml")
    except Unsupported as e:
      out[k]["issues"].append(str(e))
  return out


def reconcile(entries):
  buckets = defaultdict(list)
  for key, r in entries.items():
    buckets[r.get("entity", ("isolated", key))].append(key)
  result = {}
  for keys in buckets.values():
    sources = sorted(entries[k]["source"] for k in keys)
    strong = {fingerprint(entries[k]["facts"]) for k in keys if not entries[k]["issues"]}
    if len(strong) > 1:
      issue = "conflicting_declarations"
    elif len(keys) > 1 and any(entries[k]["issues"] for k in keys):
      issue = "incomplete_or_ambiguous_peer"
    else:
      issue = None
    for k in keys:
      r = entries[k]
      problems = r["issues"] + ([issue] if issue else [])
      result[k] = dict(
        r,
        issues=problems,
        peer_count=len(keys),
        support=fingerprint(sources),
        status="indeterminate" if problems else "pass",
      )
  return result


def decode(batch, chunk=256):
  rows = {}
  keys = sorted(batch)
  for a in range(0, len(keys), chunk):
    rows.update(raw_batch({k: batch[k] for k in keys[a : a + chunk]}))
  return reconcile(rows)
