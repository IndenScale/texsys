"""Route unlabelled interface documents and derive independently checked resource blocks."""

from collections import Counter, defaultdict
from functools import lru_cache
import json
from pathlib import Path
import re
import subprocess
import sys
import tomllib
import yaml

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "interchange"), str(HERE.parent / "scoped")]
import sonic_tables as sonic  # noqa:E402
from sonic_tables import need, Outside  # noqa:E402
import decode as baseline  # noqa:E402
from cluster import file_sha, fingerprint, check  # noqa:E402

FIELDS = frozenset(("type", "name", "mgmt_only", "enabled", "speed", "duplex", "mgmt-only", "bridge"))


@lru_cache(maxsize=1)
def rates():
  table = tomllib.loads((HERE / "ethernet.toml").read_text())["gbps"]
  catalog = {s: int(k) for k, terms in table.items() for s in terms}
  check(
    len(catalog) == sum(map(len, table.values()))
    and all(s.startswith(str(k) + "gbase-") and k in sonic.RATES for s, k in catalog.items()),
    "Rate definition changed",
  )
  return catalog


def labelled(value):
  return type(value) is str and 0 < len(value) <= 256 and value == value.strip() and value.isprintable()


def named(raw):
  try:
    baseline.yaml_fields(raw, ())
    d = yaml.load(raw, Loader=yaml.CSafeLoader)
  except (ValueError, TypeError, RecursionError, yaml.YAMLError) as e:
    raise Outside("ambiguous_yaml") from e
  need(type(d) is dict and "manufacturer" in d and "model" in d, "not_device_template")
  need(all(labelled(d[k]) for k in ("manufacturer", "model")), "unconfirmed_identity")
  rows = d.get("interfaces")
  need(type(rows) is list and 0 < len(rows) <= 4096, "no_template_interfaces")
  need(all(type(v) is dict for v in rows), "interface_shape")
  entries = [{k: v[k] for k in FIELDS.intersection(v)} for v in rows]
  return dict(manufacturer=d["manufacturer"], model=d["model"], interfaces=entries)


def corroborate(docs):
  if not docs:
    return []
  operation = subprocess.run(
    [str(baseline.reader()), str(HERE / "interfaces.ts")],
    input=json.dumps(docs).encode(),
    capture_output=True,
    timeout=80,
    check=True,
    env={"BUN_INSTALL_AUTO": "disable", "LANG": "en_US.UTF-8"},
    cwd=HERE,
  )
  other = json.loads(operation.stdout)
  check(type(other) is list and len(other) == len(docs), "Unexpected YAML evidence")
  return other


def netbox(document, other):
  try:
    proof = fingerprint(document)
  except (TypeError, ValueError) as e:
    raise Outside("unsupported_value") from e
  need(proof == fingerprint(other), "yaml_disagreement")
  rows = document["interfaces"]
  available = {}
  taken = set()
  excluded = Counter()
  for item in rows:
    name = item.get("name")
    kind = item.get("type")
    need(labelled(name) and labelled(kind), "interface_identity")
    need(name.casefold() not in taken, "duplicate_interface")
    taken.add(name.casefold())
    if kind not in rates():
      excluded["unsupported_type"] += 1
      continue
    need(not ({"mgmt-only", "speed", "duplex", "bridge"} & item.keys()), "restricted_interface")
    need(all(type(item.get(k, False)) is bool for k in ("enabled", "mgmt_only")), "interface_flags")
    if not item.get("enabled", True) or item.get("mgmt_only", False):
      excluded["management_or_off"] += 1
      continue
    need(not re.search(r"(?:^|[^A-Za-z])(?:mgmt|management|oob|vcp|stack)", name, re.I), "role_unclear")
    rate = rates()[kind]
    need(int(kind.split("gbase-")[0]) == rate, "nominal_speed")
    available[name] = rate
  check(len(available) + sum(excluded.values()) == len(rows), "Inventory leak")
  cells = [[[name, t]] for name, t in sorted(available.items())]
  return cells, dict(
    total=len(rows),
    eligible=len(cells),
    view="template",
    excluded=dict(excluded),
    projection=proof,
    model=[document["manufacturer"], document["model"]],
  )


def route(raw):
  need(0 < len(raw) <= 4 * 1024 * 1024 and b"\x00" not in raw, "document_extent")
  try:
    text = raw.decode("utf-8-sig")
  except UnicodeError as e:
    raise Outside("text_encoding") from e
  sample = text.strip()
  if sample.startswith("{"):
    doc = sonic.strict(text)
    if "manufacturer" in doc and "model" in doc and type(doc.get("interfaces")) is list:
      return "template", text
    fields = doc.get("interfaces")
    need(type(fields) is dict and fields and all(type(v) is dict for v in fields.values()), "not_interface_table")
    kinds = {key for v in fields.values() for key in ("default_brkout_mode", "breakout_modes") if key in v}
    if kinds == {"default_brkout_mode"}:
      return "defaults", text
    if kinds == {"breakout_modes"}:
      return "platform", text
    raise Outside("ambiguous_table")
  if re.search(r"(?m)^#.*\bname\b.*\blanes\b", text) and not re.search(r"(?m)^(manufacturer|interfaces|model):", text):
    return "fixed", text
  if re.search(r"(?m)^(?:manufacturer|interfaces|model):", text):
    return "template", text
  raise Outside("unsupported_content")


def observe(cells, info):
  need(cells, "no_service_ports")
  slots = defaultdict(list)
  ports = set()
  for block in cells:
    need(0 < len(block) <= 32, "group_size")
    for name, rate in block:
      need(name not in ports and rate in sonic.RATES, "inconsistent_port")
      ports.add(name)
    slots[tuple(sorted(rate for _, rate in block))].append(block)
  rows = []
  names = []
  for key in sorted(slots, key=lambda s: (sum(s), len(s), s)):
    members = sorted(slots[key])
    rows.append([list(key), len(members)])
    names.append([[k for k, _ in sorted(block, key=lambda v: (v[1], v[0]))] for block in members])
  check(len(ports) == info["eligible"] == sum(len(k) * n for k, n in rows), "Not a partition")
  return dict(
    status="pass",
    facts=dict(kind="interface" if info["view"] == "template" else "panel", classes=rows),
    origin=info,
    names=names,
  )


def unresolved(reason):
  return dict(status="indeterminate", reason=str(reason))


def read_many(groups, code):
  parser = sonic.official(code)
  results = {}
  queue = {}
  for key, files in groups.items():
    try:
      need(1 <= len(files) <= 3, "file_count")
      roles = sonic.unique(route(b) for b in files)
      if "template" in roles:
        need(len(roles) == 1, "mixed_profiles")
        queue[key] = (roles["template"], named(roles["template"]))
      else:
        results[key] = observe(*sonic.confirm(roles, parser))
    except Outside as e:
      results[key] = unresolved(e)
  keys = list(queue)
  for i in range(0, len(keys), 128):
    batch = keys[i : i + 128]
    others = corroborate([queue[k][0] for k in batch])
    for k, t in zip(batch, others, strict=True):
      try:
        results[k] = observe(*netbox(queue[k][1], t))
      except Outside as e:
        results[k] = unresolved(e)
  check(results.keys() == groups.keys(), "Omitted source")
  return dict(sorted(results.items()))


def method():
  return dict(
    version="43.1.0",
    upstream="sha256:" + sonic.UPSTREAM,
    base=baseline.toolchain(),
    scripts={
      p.name: file_sha(p)
      for p in [Path(__file__), Path(sonic.__file__), HERE / "interfaces.ts", HERE / "ethernet.toml"]
    },
    locks=[file_sha(HERE.parent / "collection" / k) for k in ("pyproject.toml", "uv.lock")],
  )
